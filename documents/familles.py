"""Familles de catégories : les 20 catégories restent (la plupart viennent du
décret n° 2019-502), seules la liste et le choix au dépôt les regroupent."""

from documents.models import Categorie as C

FAMILLES = (
    ("Assemblées et syndic", (C.PV_AG, C.CONTRAT_SYNDIC, C.ATTESTATIONS_SYNDIC)),
    ("Immeuble", (C.REGLEMENT, C.FICHE_SYNTHETIQUE, C.CARNET_ENTRETIEN, C.DIAGNOSTICS, C.PHOTO)),
    ("Contrats, assurance et devis", (C.CONTRATS, C.CONTRATS_ENTRETIEN, C.ASSURANCE, C.DEVIS)),
    ("Comptes", (C.COMPTES, C.RELEVES_BANCAIRES, C.FACTURE)),
    ("Conseil syndical", (C.COMPTE_RENDU_CS, C.COURRIER, C.CONTENTIEUX, C.LISTE_COPROPRIETAIRES)),
    ("Autres", (C.AUTRE,)),
)
# En dessous, une liste simple se lit d'un coup d'œil.
SEUIL = 10
NB_DERNIERS = 3


def choix_par_famille(valeurs):
    """Choix d'une liste déroulante, groupés, limités à `valeurs`."""
    groupes = ((nom, [(c.value, c.label) for c in cs if c.value in valeurs]) for nom, cs in FAMILLES)
    return [(nom, choix) for nom, choix in groupes if choix]


def sections(documents):
    """[(titre, documents)] des familles non vides, l'ordre reçu gardé dans chacune."""
    groupes = ((nom, [d for d in documents if d.categorie in cs]) for nom, cs in FAMILLES)
    return [(nom, liste) for nom, liste in groupes if liste]
