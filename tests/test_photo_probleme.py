"""Photo jointe à un problème (panel du 2026-12-19) : JPEG ou PNG détecté sur
le contenu, métadonnées retirées, mêmes droits que la fiche, quota commun avec
les documents, affichée dans la page sans pouvoir exécuter de script."""

from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse

from acces.models import Role
from copro.models import Batiment, Lot
from documents.models import volume_occupe
from incidents.models import Incident
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db

FIXTURES = Path(__file__).parent / "fixtures"
JPEG_GPS = (FIXTURES / "photo-gps.jpg").read_bytes()
PNG_GPS = (FIXTURES / "photo-gps.png").read_bytes()
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def demo():
    call_command("charger_demo")


def _signaler(client, contenu, nom="IMG_0001.jpg", **champs):
    donnees = {"titre": "Fuite escalier B", "priorite": "urgente", **champs}
    if contenu is not None:
        donnees["photo"] = SimpleUploadedFile(nom, contenu, content_type="image/jpeg")
    return client.post(reverse("incidents:creer"), donnees)


@pytest.mark.parametrize("contenu, extension", [(JPEG_GPS, ".jpg"), (PNG_GPS, ".png")])
def test_photo_enregistree_sans_metadonnees_sous_un_nom_aleatoire(client, demo, contenu, extension):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    assert _signaler(client, contenu, nom="chez-moi.pdf").status_code == 302
    incident = Incident.objects.get()
    assert incident.photo.name.startswith("incidents/") and incident.photo.name.endswith(extension)
    assert "chez-moi" not in incident.photo.name
    enregistre = incident.photo.read()
    for secret in (b"GPSLatitude", b"Fabricant", b"secret", b"xmpmeta"):
        assert secret not in enregistre
    assert incident.photo_taille == len(enregistre)


def test_signalement_sans_photo_reste_possible(client, demo):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    assert _signaler(client, None).status_code == 302
    assert not Incident.objects.get().photo


@pytest.mark.parametrize("contenu", [PDF, b"<html><script>alert(1)</script></html>"])
def test_autre_chose_qu_une_photo_refuse(client, demo, contenu):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    reponse = _signaler(client, contenu)
    assert reponse.status_code == 200
    assert not Incident.objects.exists()


def test_photo_comptee_dans_le_quota_des_documents(client, demo, settings):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    _signaler(client, JPEG_GPS)
    taille = Incident.objects.get().photo_taille
    assert volume_occupe() == taille
    settings.DOCUMENTS_QUOTA = taille + 10
    reponse = _signaler(client, JPEG_GPS)
    assert "quota" in reponse.content.decode()
    assert Incident.objects.count() == 1


def test_photo_affichee_dans_la_fiche_sans_script_possible(client, demo):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    _signaler(client, JPEG_GPS)
    incident = Incident.objects.get()
    url = reverse("incidents:photo", args=[incident.pk])
    assert f'<img src="{url}"' in client.get(reverse("incidents:detail", args=[incident.pk])).content.decode()
    reponse = client.get(url)
    assert reponse.status_code == 200
    assert reponse["Content-Type"] == "image/jpeg"
    assert reponse["Content-Disposition"] == "inline"
    assert reponse["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" in reponse["Content-Security-Policy"]
    assert "default-src 'none'" in reponse["Content-Security-Policy"]


def test_photo_soumise_aux_droits_de_la_fiche(client, demo):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    _signaler(client, JPEG_GPS, lot=Lot.objects.get(numero="B01").pk)
    url = reverse("incidents:photo", args=[Incident.objects.get().pk])
    membre_a = _compte(
        "membre-a@example.org", Role.MEMBRE_CS, batiment=Batiment.objects.get(nom="Bâtiment A")
    )
    client.force_login(membre_a)
    assert client.get(url).status_code == 403
    client.force_login(_compte("copro@example.org", Role.COPROPRIETAIRE))
    assert client.get(url).status_code == 403
    client.logout()
    assert client.get(url).status_code in (302, 403)


def test_fiche_sans_photo_404(client, demo):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    _signaler(client, None)
    assert client.get(reverse("incidents:photo", args=[Incident.objects.get().pk])).status_code == 404
