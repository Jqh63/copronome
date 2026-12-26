"""Joue une page de l'application au nom de l'agent, sans session ni réseau.

L'agent passe par les vues existantes : mêmes formulaires, mêmes droits
(`acces.droits.peut`), même journal qu'une personne. Seules les vues métier
(posées par `exige`) lui sont ouvertes : ni connexion, ni admin Django.

Une écriture est d'abord contrôlée : jouée en entier, mails retenus, puis
défaite. Elle n'est enregistrée que sur demande, et jamais si elle enverrait
un mail sans que ce soit demandé aussi. Ce qu'elle change se lit dans
l'historique que tient la base, qui permet aussi de l'annuler.
"""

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
from audit.models import Action, journaliser
from historique.annulation import Refus, fichiers
from historique.contexte import geste
from historique.models import Ligne

NOM = "agent"
# Adresse à jeton, lisible depuis Internet sans compte : elle survivrait à la coupure.
VUES_REFUSEES = {"agenda:lien_ical"}


@dataclass
class Resultat:
    statut: int
    type: str
    corps: bytes
    redirection: str = ""
    messages: list = field(default_factory=list)
    mails: list = field(default_factory=list)
    lignes: list = field(default_factory=list)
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
    """Joue tout, effets d'après validation compris (les mails en font partie),
    puis défait tout. Aucun effet n'efface de fichier : ce geste est refusé à
    l'agent (documents.views)."""
    courrier.captures.clear()
    origine = requete.resolver_match.view_name
    with (
        override_settings(EMAIL_BACKEND="agent.courrier.Capture"),
        geste(requete.user, origine) as identifiant,
        transaction.atomic(),
    ):
        deja = len(connection.run_on_commit)
        resultat = _jouer(requete)
        if resultat.statut < 400:
            for _, effet, _ in connection.run_on_commit[deja:]:
                effet()
        resultat.lignes = list(Ligne.objects.filter(geste=identifiant))
        transaction.set_rollback(True)
        # Dans une transaction englobante, les effets différés survivraient.
        del connection.run_on_commit[deja:]
    resultat.mails = [adresse for m in courrier.captures for adresse in m.recipients()]
    for ligne in resultat.lignes:
        if ligne.avant is None:
            for nom in fichiers([ligne.apres], ligne.table_nom):
                default_storage.delete(nom)
    return resultat


def executer(methode, chemin, donnees=None, fichier=None, appliquer=False, avec_mails=False):
    if methode not in ("GET", "POST"):
        raise Refus("méthode attendue : GET ou POST.")
    if connection.vendor != "postgresql":
        raise Refus("Postgres seulement : sans historique, un geste ne s'annulerait pas.")
    utilisateur = compte_agent()
    trouvee = _vue(chemin)

    def requete():
        return _requete(utilisateur, trouvee, methode, chemin, donnees or {}, fichier)

    controle = _controler(requete())
    if methode == "GET" or not appliquer or controle.statut >= 400:
        return controle
    if controle.mails and not avec_mails:
        raise Refus(f"ce geste enverrait {len(controle.mails)} mail(s) : à demander avec « avec-mails ».")
    if not controle.lignes and not controle.mails:
        return controle

    relais = settings.EMAIL_BACKEND if avec_mails else "django.core.mail.backends.dummy.EmailBackend"
    with (
        override_settings(EMAIL_BACKEND=relais),
        geste(utilisateur, trouvee.view_name) as identifiant,
        transaction.atomic(),
    ):
        resultat = _jouer(requete())
        if resultat.statut >= 400:
            transaction.set_rollback(True)
            return resultat
        resultat.lignes = list(Ligne.objects.filter(geste=identifiant))
        resultat.mails = controle.mails
        resultat.geste = resultat.lignes[0].pk if resultat.lignes else None
        # Jamais les valeurs saisies : le journal, en ajout seul, échappe à la purge.
        journaliser(
            Action.AGENT_GESTE,
            acteur=utilisateur,
            geste=resultat.geste,
            page=trouvee.view_name,
            lignes=len(resultat.lignes),
            mails=len(resultat.mails),
        )
    return resultat
