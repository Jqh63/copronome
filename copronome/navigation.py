"""Menu principal : une entrée n'apparaît que si sa vue l'accepterait.

Le droit n'est pas recopié ici : il se lit sur la vue cible (`controle_acces`,
posé par `exige`), puis passe par `peut`, la seule fonction qui décide. Une
entrée vers une vue sans contrôle déclaré lève une erreur plutôt que de
s'afficher.
"""

from django.conf import settings
from django.urls import resolve, reverse

from acces.droits import peut

ENTREES = (
    ("Problèmes", "incidents:liste"),
    ("Mes signalements", "signalements:liste"),
    ("Documents", "documents:liste"),
    ("Échéances", "echeances:liste"),
    ("Agenda", "agenda:liste"),
    ("Assemblées", "ag:liste"),
    ("Lots", "lots"),
    ("Propriétaires", "proprietaires:liste"),
    ("Carnet d'entretien", "carnet"),
    ("Eau", "eau:liste"),
    ("Membres", "membres:liste"),
    ("Copropriété", "identite"),
    ("Historique", "historique:liste"),
    ("Journal", "audit:journal"),
)

# Rubriques rangées sous une seule entrée du menu, puis en onglets en tête de
# leurs pages. Simple affichage : ni vue, ni adresse, ni droit de plus. Un groupe
# dont le rôle ne voit qu'une rubrique s'efface devant elle.
GROUPES = {
    "lots": "Immeuble",
    "proprietaires:liste": "Immeuble",
    "carnet": "Immeuble",
    "eau:liste": "Immeuble",
    "membres:liste": "Gestion",
    "identite": "Gestion",
    "historique:liste": "Gestion",
    "audit:journal": "Gestion",
}


# Tuiles de l'accueil : titre en verbe d'action, une ligne d'exemples, un
# symbole décoratif (masqué aux lecteurs d'écran). Mêmes vues que le menu, donc
# mêmes droits : une tuile n'existe que si son entrée de menu est visible.
TUILES = {
    "incidents:creer": ("Signaler un problème", "Fuite, panne, porte qui ferme mal…", "!"),
    "incidents:liste": ("Suivre les problèmes", "Ce qui est signalé et où on en est", "✚"),
    "signalements:creer": ("Signaler un problème", "Fuite, panne, porte qui ferme mal…", "!"),
    "signalements:liste": ("Suivre mes signalements", "Ce que vous avez signalé et où on en est", "✚"),
    "documents:liste": ("Consulter les documents", "Procès-verbaux d'AG, contrats, règlement", "≡"),
    "echeances:liste": ("Voir les échéances", "Contrôles obligatoires, contrats à renouveler", "◷"),
    "carnet": ("Carnet d'entretien", "Travaux faits, contrats, contrôles de l'immeuble", "▤"),
    "agenda:liste": ("Ouvrir l'agenda", "Réunions, visites, interventions", "▦"),
    "ag:liste": ("Préparer une assemblée", "Résolutions, majorités, demande au syndic", "✓"),
    "eau:liste": ("Relevés d'eau", "Saisir ou consulter un compteur", "≈"),
    "lots": ("Lots et tantièmes", "Appartements, caves, parkings", "⌂"),
    "proprietaires:liste": ("Propriétaires", "Qui possède quoi, vente d'un lot", "☺"),
    "audit:journal": ("Journal des actions", "Qui a fait quoi, et quand", "☰"),
    "historique:liste": ("Historique", "Ce qui a changé, et revenir en arrière", "↶"),
    "membres:liste": ("Membres et accès", "Inviter quelqu'un, retirer un accès", "＋"),
    "identite": ("Fiche de la copropriété", "Nom, adresse, immatriculation", "ⓘ"),
}


def _allumee(nom):
    """Faux pour une entrée d'un module éteint sur l'instance (sa route n'existe pas)."""
    return settings.MODULE_AG or not nom.startswith("ag:")


def _autorise(utilisateur, url):
    action, domaine = resolve(url).func.controle_acces
    return peut(utilisateur, action, domaine)


def entrees_visibles(utilisateur):
    menu = []
    for libelle, nom in ENTREES:
        if not _allumee(nom):
            continue
        url = reverse(nom)
        if _autorise(utilisateur, url):
            menu.append({"libelle": libelle, "url": url, "groupe": GROUPES.get(nom)})
    return menu


def tuiles_visibles(utilisateur):
    """Tuiles de l'accueil, dans l'ordre de `TUILES` ; « Signaler un problème »
    seulement pour qui peut écrire un problème (la vue de création le dit)."""
    tuiles = []
    for nom, (titre, aide, symbole) in TUILES.items():
        if not _allumee(nom):
            continue
        url = reverse(nom)
        if _autorise(utilisateur, url):
            tuiles.append(
                {
                    "titre": titre,
                    "aide": aide,
                    "symbole": symbole,
                    "url": url,
                    "principale": nom in ("incidents:creer", "signalements:creer"),
                }
            )
    return tuiles


def _courant(chemin, url):
    """Valeur d'`aria-current` : la page même, ou une page de la rubrique."""
    if chemin == url:
        return "page"
    return "true" if chemin.startswith(url) else ""


def menu_groupe(utilisateur, chemin):
    """Menu affiché et onglets du groupe où se trouve la page (vide hors groupe)."""
    groupes = {}
    for entree in entrees_visibles(utilisateur):
        entree["courant"] = _courant(chemin, entree["url"])
        groupes.setdefault(entree["groupe"] or entree["url"], []).append(entree)
    menu, onglets = [], []
    for nom, entrees in groupes.items():
        if len(entrees) == 1:
            menu.append(entrees[0])
            continue
        actif = any(e["courant"] for e in entrees)
        menu.append({"libelle": nom, "url": entrees[0]["url"], "courant": "true" if actif else ""})
        if actif:
            onglets = entrees
    return menu, onglets


def menu(request):
    """Processeur de contexte : rien pour l'anonyme (aucune requête en base)."""
    if not request.user.is_authenticated:
        return {"menu": [], "onglets": []}
    entrees, onglets = menu_groupe(request.user, request.path)
    return {"menu": entrees, "onglets": onglets}
