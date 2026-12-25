"""Droits d'un copropriétaire : règles et banc rôle × vue, écrits avant l'écran.

Il lit les documents ouverts à tous et le carnet d'entretien, signale un
problème et suit les siens. Tout le reste lui est fermé, et tout se ferme
quand il ne possède plus de lot."""

import datetime

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from acces.droits import (
    CATEGORIES_CONSEIL,
    DOMAINES,
    ECRIRE,
    LIRE,
    filtre_documents,
    peut,
    visibilites_lisibles,
)
from acces.models import Affectation, Role
from copro.models import Batiment, Detention, Lot, Personne
from documents.models import Categorie, Document, Visibilite
from incidents.models import Incident
from tests.test_acces import MODULES_APP, _compte, _routes

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


HIER = datetime.timedelta(days=1)


def coproprietaire(email="copro@example.org", numero="1", fin=None, batiment=None, nature="pleine_propriete"):
    """Compte copropriétaire relié à une fiche qui possède un lot."""
    immeuble, _ = Batiment.objects.get_or_create(nom="Immeuble")
    lot = Lot.objects.create(numero=f"Z{numero}", type="logement", batiment=immeuble)
    personne = Personne.objects.create(nom=f"Fictif {numero}")
    Detention.objects.create(
        personne=personne, lot=lot, debut=datetime.date(2020, 1, 1), fin=fin, nature=nature
    )
    compte = _compte(email, mfa=False)
    Affectation.objects.create(
        utilisateur=compte, role=Role.COPROPRIETAIRE, personne=personne, batiment=batiment
    )
    return compte


def _document(categorie=Categorie.REGLEMENT, visibilite=Visibilite.TOUS, **champs):
    return Document.objects.create(
        titre=str(categorie),
        categorie=categorie,
        visibilite=visibilite,
        fichier=SimpleUploadedFile("x.pdf", b"%PDF-1.4"),
        type_mime="application/pdf",
        taille=8,
        **champs,
    )


# Banc rôle × domaine puis rôle × vue : la liste se relit en diff.
PERMIS = {("documents", LIRE), ("carnet", LIRE), ("signalements", LIRE), ("signalements", ECRIRE)}


def test_domaines_ouverts():
    compte = coproprietaire()
    assert {(d, a) for d in DOMAINES for a in (LIRE, ECRIRE) if peut(compte, a, d)} == PERMIS


VUES_OUVERTES = {
    "carnet/",
    "documents/",
    "documents/<int:pk>/fichier/",
    "signalements/",
    "signalements/<int:pk>/",
    "signalements/<int:pk>/photo/",
    "signalements/nouveau/",
}


def test_vues_ouvertes_toutes_routes_comprises():
    """Chaque route de l'app, à argument ou non : une vue nouvelle ouverte aux
    copropriétaires fait échouer ce test tant qu'on ne l'a pas listée."""
    compte = coproprietaire()
    ouvertes = {
        route
        for route, vue in _routes()
        if vue.__module__.startswith(MODULES_APP)
        and vue.controle_acces != "public"
        and peut(compte, *vue.controle_acces)
    }
    assert ouvertes == VUES_OUVERTES


@pytest.mark.parametrize("role", [r for r in Role if r != Role.COPROPRIETAIRE])
def test_signalements_reserves_au_role(role):
    """Les autres rôles passent par « incidents » : pas deux entrées de menu."""
    assert not peut(_compte(f"{role}@example.org", role), LIRE, "signalements")


# L'accès suit la propriété
def test_sans_fiche_aucun_droit():
    compte = _compte("x@example.org", Role.COPROPRIETAIRE)
    assert not any(peut(compte, a, d) for d in DOMAINES for a in (LIRE, ECRIRE))
    _document()
    assert not Document.objects.filter(filtre_documents(compte)).exists()


def test_vente_du_dernier_lot_ferme_l_acces(client):
    compte = coproprietaire()
    document = _document()
    client.force_login(compte)
    assert client.get(reverse("documents:telecharger", args=[document.pk])).status_code == 200
    Detention.objects.update(fin=timezone.localdate() - HIER)
    assert not any(peut(compte, a, d) for d, a in PERMIS)
    for url in (reverse("documents:liste"), reverse("carnet")):
        assert client.get(url).status_code == 403
    assert client.get(reverse("documents:telecharger", args=[document.pk])).status_code == 403


def test_acces_garde_jusqu_au_dernier_jour_et_tant_qu_un_lot_reste():
    dernier_jour = coproprietaire("a@example.org", "1", fin=timezone.localdate())
    assert peut(dernier_jour, LIRE, "documents")
    vendeur = coproprietaire("b@example.org", "2", fin=timezone.localdate() - HIER)
    assert not peut(vendeur, LIRE, "documents")
    cave = Lot.objects.create(numero="Z9", type="cave", batiment=Batiment.objects.get())
    Detention.objects.create(
        personne=vendeur.affectations.get().personne, lot=cave, debut=datetime.date(2020, 1, 1)
    )
    assert peut(vendeur, LIRE, "documents")


@pytest.mark.parametrize("nature", Detention.Nature.values)
def test_tout_titulaire_d_un_droit_est_coproprietaire(nature):
    assert peut(coproprietaire(nature=nature), LIRE, "carnet")


def test_compte_desactive_ou_anonyme_ferme():
    compte = coproprietaire()
    compte.is_active = False
    assert not peut(compte, LIRE, "documents")
    assert not peut(AnonymousUser(), LIRE, "carnet")


def test_un_autre_role_ne_depend_pas_d_un_lot():
    compte = coproprietaire(fin=datetime.date(2021, 1, 1))
    Affectation.objects.create(utilisateur=compte, role=Role.CONTROLEUR)
    assert peut(compte, LIRE, "eau") and not peut(compte, LIRE, "signalements")


# Documents
def test_ne_lit_que_les_documents_ouverts_a_tous(client):
    client.force_login(coproprietaire())
    ouvert, cs, comptes = (_document(visibilite=v) for v in ("tous", "cs", "comptes"))
    assert list(client.get(reverse("documents:liste")).context["documents"]) == [ouvert]
    codes = [
        client.get(reverse("documents:telecharger", args=[d.pk])).status_code for d in (ouvert, cs, comptes)
    ]
    assert codes == [200, 404, 404]


def test_categories_reservees_jamais_lues_meme_ouvertes_par_erreur(client):
    assert set(Categorie.values) >= CATEGORIES_CONSEIL
    compte = coproprietaire()
    client.force_login(compte)
    for categorie in CATEGORIES_CONSEIL:
        document = _document(categorie)
        assert not peut(compte, LIRE, "documents", document)
        assert client.get(reverse("documents:telecharger", args=[document.pk])).status_code == 404
    assert list(client.get(reverse("documents:liste")).context["documents"]) == []


def test_filtre_et_regle_disent_la_meme_chose():
    a, b = Batiment.objects.create(nom="A"), Batiment.objects.create(nom="B")
    comptes = [coproprietaire("t@example.org", "1"), coproprietaire("a@example.org", "2", batiment=a)]
    for categorie in Categorie.values:
        for visibilite in Visibilite.values:
            for batiment in (None, a, b):
                _document(categorie, visibilite, batiment=batiment)
    for compte in comptes:
        filtres = set(Document.objects.filter(filtre_documents(compte)))
        assert filtres == {d for d in Document.objects.all() if peut(compte, LIRE, "documents", d)}
        assert filtres


def test_ouvrir_a_tous_un_document_reserve_est_refuse(client):
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    for categorie in CATEGORIES_CONSEIL:
        fiche = {"titre": "x", "categorie": categorie, "visibilite": "tous"}
        fichier = SimpleUploadedFile("x.pdf", b"%PDF-1.4\n%%EOF")
        reponse = client.post(reverse("documents:deposer"), fiche | {"fichier": fichier})
        assert reponse.status_code == 400 and "visibilite" in reponse.context["form"].errors
        document = _document(categorie, Visibilite.CS)
        url = reverse("documents:visibilite", args=[document.pk])
        assert client.post(url, {"visibilite": "tous"}).status_code == 400
        document.refresh_from_db()
        assert document.visibilite == Visibilite.CS


def test_cumul_membre_du_conseil_garde_ses_documents():
    compte = coproprietaire()
    Affectation.objects.create(utilisateur=compte, role=Role.MEMBRE_CS)
    compte = get_user_model().objects.get(pk=compte.pk)
    assert peut(compte, LIRE, "documents", _document(Categorie.CONTENTIEUX, Visibilite.CS))
    assert "cs" in visibilites_lisibles(compte)


# Signalements
def test_un_signalement_ne_se_lit_que_par_son_auteur():
    auteur, voisin = coproprietaire("a@example.org", "1"), coproprietaire("b@example.org", "2")
    incident = Incident.objects.create(titre="Fuite", description="x", signale_par=auteur)
    anonyme = Incident.objects.create(titre="Ancien", description="x")
    for action in (LIRE, ECRIRE):
        assert peut(auteur, action, "signalements", incident)
        assert not peut(voisin, action, "signalements", incident)
        assert not peut(auteur, action, "signalements", anonyme)
    assert not peut(auteur, LIRE, "incidents", incident)
