"""Contrôle d'accès centralisé : la SEULE fonction qui décide (ADR, § 4).

    peut(utilisateur, action, domaine, objet=None) -> bool

- `action` : "lire" ou "ecrire".
- `domaine` : une entrée de DOMAINES.
- `objet` : si fourni, le périmètre est vérifié sur l'objet (anti-IDOR) :
  un objet rattaché à un bâtiment (attribut `batiment_id`) n'est accessible
  qu'aux affectations de toute la copropriété ou de ce bâtiment.

Toute vue passe par le décorateur `exige`, qui marque la vue : le banc
(tests/test_acces.py) parcourt toutes les routes et échoue sur une vue non
marquée. Les règles fines propres à un domaine (incident transmis au
syndic, document public) s'ajoutent ici, jamais dans une vue.
"""

from functools import wraps

from django.core.exceptions import PermissionDenied
from django.db.models import Q

from acces.models import Role
from copro.models import Detention

LIRE = "lire"
ECRIRE = "ecrire"

DOMAINES = {
    "structure",  # bâtiments, lots, parties communes, tantièmes
    "personnes",  # fiches des personnes, détentions, occupations
    "incidents",
    "documents",
    "agenda",
    "echeances",
    "carnet",  # carnet d'entretien : lecture seule, tirée des échéances qu'on y inscrit
    "eau",  # compteurs et relevés d'index d'eau
    "ag",
    "signalements",  # ses propres signalements, pour un copropriétaire
    "comptes",  # comptes utilisateurs, affectations, invitations
    "audit",
    "historique",  # états d'avant de toutes les données, et leur retour
    "identite",  # nom et commune de l'instance : pages, expéditeur des mails
}
# Domaines qui ne se lisent qu'avec une affectation sur toute la copropriété :
# le journal d'audit mêle des entrées qu'aucun bâtiment ne porte (invitations,
# connexions) ; le filtrer par bâtiment, entrée par entrée, laisserait passer
# tout type d'objet non classé (F5 de l'audit sécurité, lot 2). L'identité
# de l'instance vaut pour tous les bâtiments : un président de bâtiment ne la
# renomme pas (F12 de l'audit sécurité, lot 3). Une assemblée réunit toute la
# copropriété : un compte limité à un bâtiment n'en prépare pas l'ordre du jour.
# Un compte limité à un bâtiment ne gère pas les accès : il en donnerait de plus
# larges que le sien. Une personne n'est rattachée à aucun bâtiment (elle a
# souvent un parking ailleurs) : ses coordonnées ne se filtrent pas par bâtiment.
DOMAINES_COPRO_ENTIERE = {"audit", "historique", "identite", "ag", "comptes", "personnes"}
METIER = {"structure", "personnes", "incidents", "documents", "agenda", "echeances", "carnet", "eau", "ag"}

# Réservé au rôle copropriétaire : les autres suivent tous les problèmes par le
# domaine « incidents ».
DOMAINES_COPROPRIETAIRE = {"signalements"}
DOMAINES_GESTION = DOMAINES - DOMAINES_COPROPRIETAIRE

# Table des droits par rôle : domaine -> actions. Reprend le tableau de l'ADR.
# Le syndic professionnel n'a encore aucun accès : ses règles arriveront avec
# le besoin.
DROITS = {
    # Admin technique : lit tout, n'écrit que les comptes (pas de donnée métier).
    Role.ADMIN: {d: {LIRE} for d in DOMAINES_GESTION} | {"comptes": {LIRE, ECRIRE}},
    Role.PRESIDENT: {d: {LIRE, ECRIRE} for d in DOMAINES_GESTION - {"audit"}} | {"audit": {LIRE}},
    # Syndic non professionnel (ADR domaine et instances, § 7) : copropriétaire
    # désigné par l'AG, pouvoirs de gestion du syndic, pas forcément membre du
    # CS. Mêmes droits de domaine que le président, sans les documents réservés
    # au CS (le CS contrôle le syndic). En coopératif, le président du CS est
    # syndic : il cumule les deux affectations.
    # Ni l'historique : il montre aussi ces documents.
    Role.SYNDIC_NON_PRO: {d: {LIRE, ECRIRE} for d in DOMAINES_GESTION - {"audit", "historique"}}
    | {"audit": {LIRE}},
    Role.MEMBRE_CS: {d: {LIRE} for d in METIER}
    | {d: {LIRE, ECRIRE} for d in ("incidents", "documents", "agenda", "echeances", "eau", "ag")},
    # Contrôleur des comptes : lit les relevés qui fondent la clé eau.
    Role.CONTROLEUR: {"documents": {LIRE}, "ag": {LIRE}, "eau": {LIRE}, "carnet": {LIRE}},
    Role.SYNDIC: {},
    # Agent (intelligence artificielle) : droits du président, choix du propriétaire
    # de l'instance (2026-12-26), sauf les comptes : il inviterait un compte qui
    # n'aurait plus rien d'un agent. Il ne se connecte pas : il passe par la commande
    # `agent`, qui n'annule que ses propres gestes.
    Role.AGENT: {d: {LIRE, ECRIRE} for d in DOMAINES_GESTION - {"audit", "historique", "comptes"}}
    | {"audit": {LIRE}, "historique": {LIRE}},
    # Copropriétaire : ce que la loi met à la disposition de tous (documents de
    # l'immeuble et carnet d'entretien, loi n° 65-557, art. 18 I), plus ses
    # propres signalements. Des problèmes des autres (ils nomment des voisins), il
    # ne lit que le titre public écrit par le conseil. Ni les fiches des
    # personnes, ni l'agenda du conseil. S'y ajoute la condition de `en_vigueur` :
    # posséder un lot aujourd'hui.
    Role.COPROPRIETAIRE: {"documents": {LIRE}, "carnet": {LIRE}, "signalements": {LIRE, ECRIRE}},
}


# Documents : rôles qui lisent chaque niveau de visibilité (champ
# `Document.visibilite`). Le droit de domaine reste exigé en plus : un rôle
# sans « lire documents » ne lit rien, même un document « tous ».
VISIBILITE_DOCUMENTS = {
    "cs": {Role.ADMIN, Role.PRESIDENT, Role.MEMBRE_CS, Role.AGENT},
    "comptes": {
        Role.ADMIN,
        Role.PRESIDENT,
        Role.MEMBRE_CS,
        Role.CONTROLEUR,
        Role.SYNDIC_NON_PRO,
        Role.AGENT,
    },
    "tous": set(Role),
}


# Documents qu'un décret réserve au conseil syndical et qui nomment des personnes
# (décret n° 2019-502, art. 3, lu sur Légifrance le 2026-12-25 : liste des
# copropriétaires, assignations et décisions de justice, relevés bancaires) :
# jamais lus par un copropriétaire, même déposés « tous » par erreur.
CATEGORIES_CONSEIL = {"liste_coproprietaires", "contentieux", "releves_bancaires"}


def visibilite_permise(categorie, visibilite):
    """Faux si ce niveau promettrait aux copropriétaires un document réservé."""
    return visibilite != "tous" or categorie not in CATEGORIES_CONSEIL


def _visible(role, domaine, objet):
    if domaine != "documents" or objet is None:
        return True
    if role == Role.COPROPRIETAIRE and objet.categorie in CATEGORIES_CONSEIL:
        return False
    return role in VISIBILITE_DOCUMENTS[objet.visibilite]


def _le_sien(utilisateur, domaine, objet):
    """Un signalement ne se lit que par le compte qui l'a fait."""
    return domaine != "signalements" or objet is None or objet.signale_par_id == utilisateur.pk


def en_vigueur(affectation):
    """L'accès d'un copropriétaire suit la propriété : sans fiche, ou une fois
    son dernier lot vendu, il ne donne plus rien, sans geste de personne."""
    if affectation.role != Role.COPROPRIETAIRE:
        return True
    return (
        affectation.personne_id is not None
        and Detention.objects.actives().filter(personne_id=affectation.personne_id).exists()
    )


def _dans_le_perimetre(affectation, objet):
    if affectation.batiment_id is None or objet is None:
        return True
    batiment_id = getattr(objet, "batiment_id", None)
    return batiment_id is None or batiment_id == affectation.batiment_id


def _accorde(affectation, action, domaine):
    if domaine in DOMAINES_COPRO_ENTIERE and affectation.batiment_id is not None:
        return False
    return action in DROITS[affectation.role].get(domaine, ()) and en_vigueur(affectation)


def peut(utilisateur, action, domaine, objet=None):
    if domaine not in DOMAINES or action not in (LIRE, ECRIRE):
        raise ValueError(f"Droit inconnu : {action} {domaine}")
    if not utilisateur.is_authenticated or not utilisateur.is_active:
        return False
    for affectation in utilisateur.affectations.all():
        if (
            _accorde(affectation, action, domaine)
            and _dans_le_perimetre(affectation, objet)
            and _visible(affectation.role, domaine, objet)
            and _le_sien(utilisateur, domaine, objet)
        ):
            return True
    return False


def est_agent(utilisateur):
    return any(a.role == Role.AGENT for a in utilisateur.affectations.all())


def verifier(utilisateur, action, domaine, objet=None):
    """Lève PermissionDenied (403) si `peut` refuse : à appeler dans une vue
    sur chaque objet chargé depuis l'URL."""
    if not peut(utilisateur, action, domaine, objet):
        raise PermissionDenied


def exige(action, domaine):
    """Décorateur obligatoire de toute vue métier : refuse l'anonyme (redirigé
    vers la connexion) et vérifie le droit sur le domaine. Le droit sur l'objet
    se vérifie en plus dans la vue avec `verifier`."""
    if domaine not in DOMAINES or action not in (LIRE, ECRIRE):
        raise ValueError(f"Droit inconnu : {action} {domaine}")

    def decorateur(vue):
        @wraps(vue)
        def enveloppe(request, *args, **kwargs):
            if not request.user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login

                return redirect_to_login(request.get_full_path())
            verifier(request.user, action, domaine)
            return vue(request, *args, **kwargs)

        enveloppe.controle_acces = (action, domaine)
        return enveloppe

    return decorateur


def public(vue):
    """Marque explicitement une vue accessible sans compte (accueil, sonde,
    acceptation d'invitation) : le banc l'accepte, et la liste se relit en diff."""
    vue.controle_acces = "public"
    return vue


def visibilites_lisibles(utilisateur):
    """Niveaux de visibilité de documents que le compte lit : un dépôt ne
    propose que ceux-là (un document déposé doit rester lisible par son auteur)."""
    roles = {a.role for a in utilisateur.affectations.all()}
    return [niveau for niveau, lecteurs in VISIBILITE_DOCUMENTS.items() if roles & lecteurs]


def batiments_visibles(utilisateur, action, domaine):
    """Pour filtrer une liste : None = toute la copropriété, sinon l'ensemble
    des identifiants de bâtiments autorisés (vide = rien)."""
    ids = set()
    for affectation in utilisateur.affectations.all():
        if _accorde(affectation, action, domaine):
            if affectation.batiment_id is None:
                return None
            ids.add(affectation.batiment_id)
    return ids


def filtre_signalements_publies(utilisateur):
    """Filtre (Q) des problèmes que le conseil montre à ce copropriétaire : ceux
    des bâtiments où il possède un lot aujourd'hui et ceux de toute la copropriété
    (panel du 2026-12-25). Un accès limité à un bâtiment ne s'élargit pas. Le reste
    de la fiche ne se lit pas : la vue n'en montre que le titre public."""
    lieux = Q(pk__in=[])
    for affectation in utilisateur.affectations.all():
        if affectation.role != Role.COPROPRIETAIRE or not _accorde(affectation, LIRE, "signalements"):
            continue
        batiments = set(
            Detention.objects.actives()
            .filter(personne_id=affectation.personne_id)
            .values_list("lot__batiment_id", flat=True)
        )
        if affectation.batiment_id is not None:
            batiments &= {affectation.batiment_id}
        lieux |= Q(batiment__isnull=True) | Q(batiment_id__in=batiments)
    return lieux & Q(lot__isnull=True) & ~Q(titre_public="")


def filtre_documents(utilisateur):
    """Filtre (Q) des documents lisibles, même règle que `peut` : droit de
    lecture, visibilité du rôle et périmètre de bâtiment, affectation par
    affectation."""
    filtre = Q(pk__in=[])
    for affectation in utilisateur.affectations.all():
        if not _accorde(affectation, LIRE, "documents"):
            continue
        niveaux = [niveau for niveau, roles in VISIBILITE_DOCUMENTS.items() if affectation.role in roles]
        condition = Q(visibilite__in=niveaux)
        if affectation.role == Role.COPROPRIETAIRE:
            condition &= ~Q(categorie__in=CATEGORIES_CONSEIL)
        if affectation.batiment_id is not None:
            condition &= Q(batiment__isnull=True) | Q(batiment_id=affectation.batiment_id)
        filtre |= condition
    return filtre
