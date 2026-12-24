"""Alerte par mail sur erreur : page en échec (500) ou passe des rappels ratée.

Le mail dit quoi et où dans le code : classe d'exception, vue, fichier:ligne,
instance. Jamais l'URL, le message, les variables ni la requête, qui portent des
données de copropriétaires ou des jetons : d'où ce module, et pas l'AdminEmailHandler
de Django. Le détail reste au journal du conteneur.

Destinataires : comptes administrateurs actifs, à défaut les présidents. Un mail
par signature et par heure. Base ou relais en panne : pas d'alerte d'ici, la
sonde /sante/ de l'extérieur couvre la base.
"""

import logging
import traceback
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.core.mail import EmailMessage, get_connection

DELAI = 3600
RACINE = Path(__file__).resolve().parent.parent
journal = logging.getLogger(__name__)


def _destinataires():
    from django.contrib.auth import get_user_model

    from acces.models import Role

    actifs = get_user_model().objects.filter(is_active=True).exclude(email="")
    for role in (Role.ADMIN, Role.PRESIDENT):
        adresses = actifs.filter(affectations__role=role).values_list("email", flat=True).distinct()
        if adresses:
            return list(adresses)
    return []


def alerter(signature):
    """Envoie l'alerte ; ne lève jamais : une panne d'alerte ne casse rien d'autre."""
    from copro.identite import expediteur

    try:
        if not cache.add(f"alerte:{signature}", 1, DELAI):
            return False
        # Une adresse par mail, relais borné : le processus web attend l'envoi.
        with get_connection(timeout=10) as connexion:
            envoyes = 0
            for adresse in _destinataires():
                envoyes += EmailMessage(
                    f"Copronome : erreur sur l'instance {settings.INSTANCE_ID}",
                    f"{signature}\n\nLe détail est au journal du conteneur. "
                    "Même erreur : pas d'autre mail avant une heure.\n",
                    expediteur(),
                    [adresse],
                    connection=connexion,
                ).send()
        return bool(envoyes)
    except Exception as erreur:
        # Hors `django.request` : pas de boucle avec AlerteErreur.
        journal.warning("alerte non envoyée : %s", type(erreur).__name__)
        return False


def _lieu(trace):
    """fichier:ligne du dernier appel dans notre code, sinon du dernier tout court."""
    appels = traceback.extract_tb(trace)
    if not appels:
        return "lieu inconnu"
    maison = [
        a for a in appels if Path(a.filename).is_relative_to(RACINE) and "site-packages" not in a.filename
    ]
    appel = (maison or appels)[-1]
    return f"{'/'.join(Path(appel.filename).parts[-2:])}:{appel.lineno}"


class AlerteErreur(logging.Handler):
    """Branché sur `django.request`, niveau ERROR : une réponse 5xx."""

    def emit(self, record):
        try:
            resolue = getattr(getattr(record, "request", None), "resolver_match", None)
            vue = resolue.view_name if resolue else "vue inconnue"
            if record.exc_info and record.exc_info[0]:
                quoi = f"{record.exc_info[0].__name__} ({_lieu(record.exc_info[2])})"
            else:
                quoi = f"réponse {getattr(record, 'status_code', '5xx')}"
            alerter(f"{quoi}, vue {vue}")
        except Exception:
            self.handleError(record)
