"""Joue une page de l'application au nom de l'agent, sans session ni réseau.

L'agent passe par les vues existantes : mêmes formulaires, mêmes droits
(`acces.droits.peut`), même journal qu'une personne. Seules les vues métier
(posées par `exige`) lui sont ouvertes : ni connexion, ni admin Django.

Une écriture est d'abord contrôlée : jouée en entier, mails retenus, puis
défaite. Elle n'est enregistrée que sur demande, et jamais si elle enverrait
un mail sans que ce soit demandé aussi.
"""

from contextlib import contextmanager
from dataclasses import dataclass, field

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.contrib.messages.storage import default_storage as stockage_messages
from django.contrib.sessions.backends.db import SessionStore
from django.core.exceptions import PermissionDenied
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, transaction
from django.http import Http404
from django.test import RequestFactory, override_settings
from django.urls import Resolver404, resolve

from acces.models import Affectation, Role
from agent import courrier
from agent.etats import comparer, fichiers_crees, photographier
from agent.models import Geste
from audit.models import Action, journaliser

NOM = "agent"
# Adresse à jeton, lisible depuis Internet sans compte : elle survivrait à la coupure.
VUES_REFUSEES = {"agenda:lien_ical"}


class Refus(Exception):
    """Demande refusée : rien n'a changé."""


@dataclass
class Resultat:
    statut: int
    type: str
    corps: bytes
    redirection: str = ""
    messages: list = field(default_factory=list)
    mails: list = field(default_factory=list)
    etats: list = field(default_factory=list)
    geste: int | None = None


def compte_agent(rouvrir=False):
    """Le compte de l'agent, créé au premier usage : ni adresse, ni mot de passe,
    donc aucune connexion possible. Un accès retiré ne revient pas tout seul."""
    utilisateur, cree = get_user_model().objects.get_or_create(username=NOM)
    if cree:
        utilisateur.set_unusable_password()
        utilisateur.save()
    if (
        utilisateur.email
        or utilisateur.has_usable_password()
        or utilisateur.is_staff
        or utilisateur.is_superuser
    ):
        raise Refus("le compte « agent » n'est pas celui de l'agent : à vérifier à la main.")
    if cree or rouvrir:
        Affectation.objects.get_or_create(utilisateur=utilisateur, role=Role.AGENT, batiment=None)
    if not utilisateur.is_active or not utilisateur.affectations.filter(role=Role.AGENT).exists():
        raise Refus("accès de l'agent retiré.")
    return utilisateur


@contextmanager
def transaction_isolee():
    """Transaction qui ne voit pas les écritures des autres : elles ne sont pas
    prises pour celles de l'agent."""
    dehors = not connection.in_atomic_block
    with transaction.atomic():
        if dehors and connection.vendor == "postgresql":
            with connection.cursor() as curseur:
                curseur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        yield


def _vue(chemin):
    if not chemin.startswith("/") or chemin.startswith("//"):
        raise Refus("chemin attendu : /…")
    try:
        trouvee = resolve(chemin.partition("?")[0])
    except Resolver404 as erreur:
        raise Refus("aucune page à cette adresse.") from erreur
    if not isinstance(getattr(trouvee.func, "controle_acces", None), tuple):
        raise Refus("page hors de portée de l'agent.")
    if trouvee.view_name in VUES_REFUSEES:
        raise Refus("page refusée à l'agent : elle crée une adresse à jeton.")
    return trouvee


def _requete(utilisateur, trouvee, methode, chemin, donnees, fichier):
    hote = (settings.ALLOWED_HOSTS or ["localhost"])[0]
    fabrique = RequestFactory(headers={"host": hote})
    if methode == "GET":
        requete = fabrique.get(chemin, secure=True)
    else:
        champs = dict(donnees)
        if fichier:
            champs[fichier["champ"]] = SimpleUploadedFile(fichier["nom"], fichier["contenu"])
        requete = fabrique.post(chemin, champs, secure=True)
    requete.user = utilisateur
    requete.session = SessionStore()  # jamais enregistrée
    requete._messages = stockage_messages(requete)
    requete.resolver_match = trouvee
    # Fichiers qu'une vue effacerait : gardés, le geste doit pouvoir s'annuler.
    requete.fichiers_a_garder = []
    return requete


def _jouer(requete):
    trouvee = requete.resolver_match
    try:
        reponse = trouvee.func(requete, *trouvee.args, **trouvee.kwargs)
    except Http404:
        return Resultat(404, "text/plain", b"Introuvable.")
    except PermissionDenied:
        return Resultat(403, "text/plain", "Refusé à l'agent.".encode())
    corps = b"".join(reponse.streaming_content) if reponse.streaming else reponse.content
    return Resultat(
        reponse.status_code,
        reponse.headers.get("Content-Type", ""),
        corps,
        reponse.headers.get("Location", ""),
        [str(m) for m in get_messages(requete)],
    )


def _controler(requete):
    """Joue tout, effets d'après validation compris, puis défait tout."""
    courrier.captures.clear()
    with override_settings(EMAIL_BACKEND="agent.courrier.Capture"), transaction_isolee():
        avant = photographier()
        deja = len(connection.run_on_commit)
        resultat = _jouer(requete)
        if resultat.statut < 400:
            for _, effet, _ in connection.run_on_commit[deja:]:
                effet()
        resultat.etats = comparer(avant, photographier())
        transaction.set_rollback(True)
        # Dans une transaction englobante, les effets différés survivraient.
        del connection.run_on_commit[deja:]
    resultat.mails = [adresse for m in courrier.captures for adresse in m.recipients()]
    for nom in fichiers_crees(resultat.etats):
        default_storage.delete(nom)
    return resultat


def executer(methode, chemin, donnees=None, fichier=None, appliquer=False, avec_mails=False):
    if methode not in ("GET", "POST"):
        raise Refus("méthode attendue : GET ou POST.")
    utilisateur = compte_agent()
    trouvee = _vue(chemin)

    def requete():
        return _requete(utilisateur, trouvee, methode, chemin, donnees or {}, fichier)

    controle = _controler(requete())
    if methode == "GET" or not appliquer or controle.statut >= 400:
        return controle
    if controle.mails and not avec_mails:
        raise Refus(f"ce geste enverrait {len(controle.mails)} mail(s) : à demander avec « avec-mails ».")
    if not controle.etats and not controle.mails:
        return controle

    relais = settings.EMAIL_BACKEND if avec_mails else "django.core.mail.backends.dummy.EmailBackend"
    with override_settings(EMAIL_BACKEND=relais), transaction_isolee():
        avant = photographier()
        demande = requete()
        resultat = _jouer(demande)
        if resultat.statut >= 400:
            transaction.set_rollback(True)
            return resultat
        resultat.etats = comparer(avant, photographier())
        resultat.mails = controle.mails
        geste = Geste.objects.create(
            vue=trouvee.view_name,
            chemin=chemin.partition("?")[0][:255],
            etats=resultat.etats,
            fichiers=demande.fichiers_a_garder,
            mails=len(controle.mails),
        )
        resultat.geste = geste.pk
        # Jamais les valeurs saisies : le journal, en ajout seul, échappe à la purge.
        journaliser(Action.AGENT_GESTE, acteur=utilisateur, objet=geste, mails=geste.mails)
    return resultat
