"""Nom de l'instance tel qu'il s'affiche : pages, mails, iCal (ADR domaine et
instances, § 4 et § 6). Le nom de la résidence n'est pas confidentiel ;
l'adresse et le numéro d'immatriculation ne s'affichent qu'aux comptes
connectés (gabarit d'accueil)."""

import re
from email.utils import formataddr, parseaddr

from django.conf import settings

from copro.models import Copropriete

PRODUIT = "Copronome"

_ESPACES = re.compile(r"\s+")


def une_ligne(texte):
    """Texte saisi ramené à une ligne : un saut de ligne ferait tomber l'envoi
    (en-tête multi-ligne refusé par Django) ou forgerait le corps d'un mail."""
    return _ESPACES.sub(" ", str(texte)).strip()


def nom_affiche(copropriete=None):
    """« nom (commune) », ou « Copronome » tant que l'identité n'est pas saisie."""
    copropriete = copropriete or Copropriete.courante()
    return une_ligne(copropriete) if copropriete else PRODUIT


def expediteur():
    """Adresse d'envoi de l'instance, nom affiché « <copro> via Copronome »."""
    adresse = parseaddr(settings.DEFAULT_FROM_EMAIL)[1] or settings.DEFAULT_FROM_EMAIL
    copropriete = Copropriete.courante()
    nom = f"{une_ligne(copropriete.nom)} via {PRODUIT}" if copropriete else PRODUIT
    # « =? » ouvre un encoded-word RFC 2047 : le backend SMTP le décode
    # (sanitize_address), un « =?utf-8?b?Cg==?= » y devient un saut de ligne
    # et tout envoi lève ValueError. Coupé, il reste du texte.
    return formataddr((nom.replace("=?", "= ?"), adresse))


def espace(copropriete=None):
    """« l'espace de <copro>, géré avec Copronome », ou « Copronome » seul tant
    que l'identité n'est pas saisie (pas de « Copronome, géré avec Copronome »)."""
    copropriete = copropriete or Copropriete.courante()
    return f"l'espace de {une_ligne(copropriete)}, géré avec {PRODUIT}" if copropriete else PRODUIT


def pied_de_mail(copropriete=None):
    """Pied commun à tous les mails de l'instance (invitation, rappels, allauth) :
    qui écrit, et la règle qui rend un hameçonnage reconnaissable."""
    copropriete = copropriete or Copropriete.courante()
    signature = f"{une_ligne(copropriete)}, espace géré avec {PRODUIT}" if copropriete else PRODUIT
    return f"-- \n{signature}\nNous ne vous demandons jamais votre mot de passe par mail.\n"


def contexte(request):
    """Processeur de contexte : identité de l'instance, une requête par page."""
    copropriete = Copropriete.courante()
    return {"copropriete": copropriete, "nom_instance": nom_affiche(copropriete)}
