"""Écran « Propriétaires » : import, vente d'un lot, correction, fiches, droits."""

import datetime

import pytest
from django.urls import reverse
from django.utils import timezone

from acces.models import Affectation, Role
from audit.models import Action, JournalAudit
from copro.models import Batiment, Detention, Lot, Occupation, Personne
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db

LISTE = "/proprietaires/"
IMPORTER = "/proprietaires/importer/"
ACHAT = datetime.date(2020, 3, 1)
VENTE = datetime.date(2026, 6, 15)
ENTETE = "lot\tnom\tprenom\ttype\temail\ttelephone\tadresse\tnature\tpart\tdepuis\n"
BON = (
    ENTETE
    + '1\tDupont\tAnne\t\tanne@example.org\t\t"1 rue Fictive\n00000 Ville"\t\t1/2\t01/03/2020\n'
    + "1\tDupont\tPaul\t\t\t\t\t\t1/2\t01/03/2020\n"
    + "2\tDupont\tAnne\t\t\t\t\t\t\t2021-05-02\n"
    + "3\tSCI Démo\t\tmorale\t\t\t\t\t\t02/05/2021\n"
)


@pytest.fixture
def lots():
    a = Batiment.objects.create(nom="A")
    return [Lot.objects.create(numero=str(n), type="logement", batiment=a) for n in (1, 2, 3)]


@pytest.fixture
def president(client):
    compte = _compte("president@example.org", Role.PRESIDENT)
    client.force_login(compte)
    return compte


def _personne(nom, **champs):
    return Personne.objects.create(nom=nom, **champs)


def _detient(personne, lot, debut=ACHAT, **champs):
    return Detention.objects.create(personne=personne, lot=lot, debut=debut, **champs)


def _changer(client, lot, *titulaires, lots=None, date=VENTE):
    donnees = {
        "lots": [autre.pk for autre in lots or [lot]],
        "date": date.isoformat(),
        "form-TOTAL_FORMS": 6,
        "form-INITIAL_FORMS": 0,
    }
    for i in range(6):
        personne, nature, part = titulaires[i] if i < len(titulaires) else (None, "pleine_propriete", "")
        donnees |= {
            f"form-{i}-personne": personne.pk if personne else "",
            f"form-{i}-nature": nature,
            f"form-{i}-part": part,
        }
    return client.post(reverse("proprietaires:changer", args=[lot.pk]), donnees)


def _seul(personne):
    return (personne, "pleine_propriete", "")


def _actuels(lot):
    return sorted(d.personne.nom for d in lot.detentions_actives())


def _journal(action):
    return JournalAudit.objects.filter(action=action)


# Droits
@pytest.mark.parametrize("role", list(Role))
def test_qui_lit_et_qui_modifie(client, lots, role):
    fiche = _personne("Dupont")
    attendu = {
        Role.PRESIDENT: (200, 200),
        Role.AGENT: (200, 200),
        Role.SYNDIC_NON_PRO: (200, 200),
        Role.ADMIN: (200, 403),
        Role.MEMBRE_CS: (200, 403),
    }.get(role, (403, 403))
    client.force_login(_compte(f"{role}@example.org", role))
    for url in (LISTE, reverse("proprietaires:personne", args=[fiche.pk])):
        assert client.get(url).status_code == attendu[0], url
    for nom, args in (
        ("importer", []),
        ("changer", [lots[0].pk]),
        ("ajouter_personne", []),
        ("modifier_personne", [fiche.pk]),
    ):
        assert client.get(reverse(f"proprietaires:{nom}", args=args)).status_code == attendu[1], nom
    if attendu[1] == 403:
        assert client.post(reverse("proprietaires:supprimer_personne", args=[fiche.pk])).status_code == 403
        assert client.post(reverse("proprietaires:annuler", args=[lots[0].pk])).status_code == 403
        assert Personne.objects.filter(pk=fiche.pk).exists()


@pytest.mark.parametrize("role", [Role.PRESIDENT, Role.MEMBRE_CS])
def test_compte_limite_a_un_batiment_ne_voit_aucune_coordonnee(client, lots, role):
    fiche = _personne("Dupont")
    client.force_login(_compte("a@example.org", role, lots[0].batiment))
    assert client.get(LISTE).status_code == 403
    assert client.get(reverse("proprietaires:personne", args=[fiche.pk])).status_code == 403


def test_un_membre_ne_voit_aucun_bouton_de_modification(client, lots):
    _detient(_personne("Dupont"), lots[0])
    client.force_login(_compte("membre@example.org", Role.MEMBRE_CS))
    page = client.get(LISTE).content.decode()
    assert "Dupont" in page and "Changer" not in page and "Ajouter une personne" not in page


# Vente
def test_vente_garde_l_historique(client, president, lots):
    vendeur, acheteur = _personne("Vendeur"), _personne("Acheteur")
    _detient(vendeur, lots[0])
    assert _changer(client, lots[0], _seul(acheteur)).status_code == 302
    veille = VENTE - datetime.timedelta(days=1)
    assert [d.personne for d in lots[0].detentions_actives(veille)] == [vendeur]
    assert [d.personne for d in lots[0].detentions_actives(VENTE)] == [acheteur]
    entree = _journal(Action.PROPRIETAIRES_CHANGES).get()
    assert entree.detail["personnes_avant"] == [vendeur.pk]
    assert entree.detail["personnes_apres"] == [acheteur.pk]


def test_vente_d_un_appartement_avec_sa_cave(client, president, lots):
    vendeur, voisin = _personne("Vendeur"), _personne("Voisin")
    _detient(vendeur, lots[0])
    _detient(vendeur, lots[1])
    _detient(voisin, lots[2])
    choix = client.get(reverse("proprietaires:changer", args=[lots[0].pk])).context["form"].fields["lots"]
    assert list(choix.queryset) == lots[:2]
    acheteur = _personne("Acheteur")
    # Le lot d'un voisin ne se glisse pas dans la vente.
    assert _changer(client, lots[0], _seul(acheteur), lots=lots).status_code == 400
    assert _actuels(lots[0]) == ["Vendeur"]
    assert _changer(client, lots[0], _seul(acheteur), lots=lots[:2]).status_code == 302
    assert [_actuels(lot) for lot in lots] == [["Acheteur"], ["Acheteur"], ["Voisin"]]


def test_couple_et_demembrement(client, president, lots):
    a, b, c = _personne("A"), _personne("B"), _personne("C")
    assert _changer(client, lots[0], (a, "indivision", "1/2"), (b, "indivision", "1/2")).status_code == 302
    assert sorted(d.quote_part for d in lots[0].detentions_actives()) == ["1/2", "1/2"]
    # Conjoint survivant : moitié en indivision, usufruit du reste ; l'enfant nu-propriétaire.
    titres = [(a, "indivision", "1/2"), (a, "usufruit", "1/2"), (c, "nue_propriete", "1/2")]
    assert _changer(client, lots[1], *titres).status_code == 302
    assert lots[1].detentions_actives().count() == 3


@pytest.mark.parametrize(
    ("titres", "motif"),
    [
        ([], "au moins un propriétaire"),
        ([("a", "indivision", "1/2")], "Les parts font 1/2"),
        ([("a", "indivision", "1/2"), ("b", "indivision", "2/3")], "Les parts font 7/6"),
        ([("a", "pleine_propriete", ""), ("b", "pleine_propriete", "")], "Les parts font 2"),
        ([("a", "pleine_propriete", "1/2"), ("b", "pleine_propriete", "1/2")], "« Indivision »"),
        ([("a", "indivision", "1/2"), ("a", "indivision", "1/2")], "deux fois"),
        ([("a", "usufruit", "")], "doivent être égaux"),
        ([("a", "indivision", "3/2")], "entre 0 et 1"),
        ([("a", "indivision", "1/0")], "entre 0 et 1"),
        ([("a", "indivision", "moitié")], "par exemple 1/2"),
        ([(None, "indivision", "1/2")], "Choisissez la personne"),
    ],
)
def test_parts_fausses_refusees(client, president, lots, titres, motif):
    _detient(_personne("Vendeur"), lots[0])
    gens = {"a": _personne("A"), "b": _personne("B"), None: None}
    reponse = _changer(client, lots[0], *[(gens[p], n, q) for p, n, q in titres])
    assert reponse.status_code == 400 and motif in reponse.content.decode()
    assert _actuels(lots[0]) == ["Vendeur"]


@pytest.mark.parametrize(
    ("date", "motif"),
    [
        (ACHAT, "déjà enregistré"),
        (ACHAT - datetime.timedelta(days=1), "déjà enregistré"),
        (timezone.localdate() + datetime.timedelta(days=1), "dans le futur"),
    ],
)
def test_date_impossible_refusee(client, president, lots, date, motif):
    _detient(_personne("Vendeur"), lots[0])
    reponse = _changer(client, lots[0], _seul(_personne("Acheteur")), date=date)
    assert reponse.status_code == 400 and motif in reponse.content.decode()
    assert _actuels(lots[0]) == ["Vendeur"]


def test_une_personne_effacee_ne_se_choisit_plus(client, president, lots):
    effacee = _personne("Personne effacée", efface_le=ACHAT)
    assert _changer(client, lots[0], _seul(effacee)).status_code == 400
    for nom in ("personne", "modifier_personne"):
        assert client.get(reverse(f"proprietaires:{nom}", args=[effacee.pk])).status_code == 404


# Correction d'une erreur
def _annuler(client, lot, date=VENTE):
    return client.post(reverse("proprietaires:annuler", args=[lot.pk]), {"date": date.isoformat()})


def test_annuler_rend_le_lot_a_l_ancien_proprietaire(client, president, lots):
    _detient(_personne("Vendeur"), lots[0])
    _changer(client, lots[0], _seul(_personne("Erreur")))
    page = client.get(reverse("proprietaires:annuler", args=[lots[0].pk])).content.decode()
    assert "Erreur" in page and "Vendeur" in page
    _annuler(client, lots[0])
    assert _actuels(lots[0]) == ["Vendeur"]
    assert lots[0].detentions.get().fin is None
    assert _journal(Action.PROPRIETAIRES_ANNULES).count() == 1


def test_annuler_une_page_perimee_ne_defait_rien(client, president, lots):
    """Deux clics, ou un autre changement entre-temps : l'historique ne se dépile pas."""
    _detient(_personne("Vendeur"), lots[0])
    _changer(client, lots[0], _seul(_personne("Acheteur")))
    _annuler(client, lots[0])
    _annuler(client, lots[0])
    assert _actuels(lots[0]) == ["Vendeur"]
    client.post(reverse("proprietaires:annuler", args=[lots[0].pk]))  # sans date
    assert _actuels(lots[0]) == ["Vendeur"]


def test_annuler_sans_rien_a_annuler(client, president, lots):
    url = reverse("proprietaires:annuler", args=[lots[0].pk])
    assert client.get(url).status_code == 302
    assert _annuler(client, lots[0]).status_code == 302
    assert not _journal(Action.PROPRIETAIRES_ANNULES).exists()


# Fiches
def test_fiche_ajoutee_modifiee_sans_nom_au_journal(client, president):
    donnees = {"type": "physique", "nom": "Dupont", "prenom": "Anne", "email": "anne@example.org"}
    client.post(reverse("proprietaires:ajouter_personne"), donnees)
    fiche = Personne.objects.get()
    url = reverse("proprietaires:modifier_personne", args=[fiche.pk])
    client.post(url, donnees | {"adresse_postale": "1 rue Fictive"})
    client.post(url, donnees | {"adresse_postale": "1 rue Fictive"})  # rien ne change
    assert _journal(Action.PERSONNE_MODIFIEE).get().detail["champs"] == ["adresse_postale"]
    client.post(reverse("proprietaires:supprimer_personne", args=[fiche.pk]))
    assert not Personne.objects.exists()
    for entree in JournalAudit.objects.all():
        texte = f"{entree.objet_libelle} {entree.detail}"
        assert "Dupont" not in texte and "Fictive" not in texte and "anne@" not in texte


def test_societe_avec_prenom_refusee(client, president):
    donnees = {"type": "morale", "nom": "SCI Démo", "prenom": "Anne"}
    assert client.post(reverse("proprietaires:ajouter_personne"), donnees).status_code == 400
    assert not Personne.objects.exists()


@pytest.mark.parametrize("lien", ["ancien_lot", "occupation", "compte"])
def test_une_fiche_liee_ne_se_supprime_pas(client, president, lots, lien):
    fiche = _personne("Dupont")
    if lien == "ancien_lot":
        _detient(fiche, lots[0], fin=VENTE)
    elif lien == "occupation":
        Occupation.objects.create(personne=fiche, lot=lots[0], debut=ACHAT)
    else:
        Affectation.objects.filter(utilisateur=president).update(personne=fiche)
    assert "Supprimer" not in client.get(f"{LISTE}personne/{fiche.pk}/").content.decode()
    client.post(reverse("proprietaires:supprimer_personne", args=[fiche.pk]))
    assert Personne.objects.filter(pk=fiche.pk).exists()


# Import
def test_import_controle_puis_enregistre(client, president, lots):
    assert "Importer un tableau" in client.get(LISTE).content.decode()
    controle = client.post(IMPORTER, {"tableau": BON, "verifier": ""})
    assert controle.status_code == 200 and "Anne Dupont" in controle.content.decode()
    assert not Personne.objects.exists() and not Detention.objects.exists()
    assert not _journal(Action.PROPRIETAIRES_IMPORTES).exists()
    assert client.post(IMPORTER, {"tableau": BON, "enregistrer": ""}).status_code == 302
    assert [_actuels(lot) for lot in lots] == [["Dupont", "Dupont"], ["Dupont"], ["SCI Démo"]]
    anne = Personne.objects.get(prenom="Anne")
    assert anne.detentions.count() == 2 and anne.adresse_postale == "1 rue Fictive\n00000 Ville"
    assert lots[0].detentions.first().nature == Detention.Nature.INDIVISION
    entree = _journal(Action.PROPRIETAIRES_IMPORTES).get()
    assert entree.detail == {"lots": 3, "personnes": 3}
    assert "Importer un tableau" not in client.get(LISTE).content.decode()


def test_import_dit_quels_lots_manquent(client, president, lots):
    tableau = "lot\tnom\tdepuis\n1\tDupont\t01/03/2020\n"
    reponse = client.post(IMPORTER, {"tableau": tableau, "verifier": ""})
    assert list(reponse.context["absents"]) == lots[1:]


@pytest.mark.parametrize(
    ("tableau", "motif"),
    [
        ("\n", "vide"),
        (ENTETE, "Aucune ligne"),
        (BON.replace("telephone", "iban"), "Colonnes inconnues : iban"),
        (BON.replace("depuis", "nature", 1), "manquantes en première ligne : depuis"),
        (BON.replace("telephone", "email"), "deux fois"),
        (BON.replace("\n2\t", "\n9\t"), "Ligne 4 : Lot « 9 » inconnu"),
        (BON.replace("02/05/2021", "31/02/2021"), "JJ/MM/AAAA"),
        (BON.replace("02/05/2021", "02/05/2999"), "dans le futur"),
        (BON.replace("1/2", "1-févr", 1), "par exemple 1/2"),
        (BON.replace("Paul\t\t\t\t\t\t1/2", "Paul\t\t\t\t\t\t1/3"), "Lot 1 : Les parts font 5/6"),
        (BON.replace("Paul\t\t\t\t\t\t1/2\t01/03/2020", "Paul\t\t\t\t\t\t1/2\t02/03/2020"), "une seule date"),
        (BON.replace("2\tDupont\tAnne\t\t", "2\tDupont\tAnne\t\tautre@example.org"), "deux valeurs"),
        (BON.replace("anne@example.org", "anne"), "adresse de courriel"),
        (BON.replace("\tmorale", "\tsci"), "physique ou morale"),
        (BON.replace("SCI Démo", ""), "Ligne 5"),
        (BON.replace("02/05/2021", "02/05/2021\tdébord"), "plus de cases"),
    ],
)
def test_tableau_faux_n_ecrit_rien(client, president, lots, tableau, motif):
    reponse = client.post(IMPORTER, {"tableau": tableau, "enregistrer": ""})
    assert reponse.status_code == 400
    texte = " ".join(sum(reponse.context["form"].errors.values(), []))
    assert motif in texte, texte
    assert not Personne.objects.exists() and not Detention.objects.exists()


def test_import_refuse_un_lot_deja_attribue(client, president, lots):
    _detient(_personne("Vendeur"), lots[0])
    reponse = client.post(IMPORTER, {"tableau": BON, "enregistrer": ""})
    assert reponse.status_code == 400 and "a déjà un propriétaire" in reponse.content.decode()
    assert Personne.objects.count() == 1


def test_le_contenu_du_tableau_est_echappe(client, president, lots):
    tableau = "lot\tnom\tdepuis\n1\t<script>x</script>\t01/03/2020\n"
    page = client.post(IMPORTER, {"tableau": tableau, "verifier": ""}).content.decode()
    assert "<script>x" not in page and "&lt;script&gt;x" in page
