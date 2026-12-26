"""Documents : liste blanche sur le contenu, taille, quota, empreinte, service
en pièce jointe, et matrice rôle × visibilité × périmètre."""

import hashlib
import io
import warnings
import zipfile

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse

from acces.models import Role
from copro.models import Batiment
from documents.models import Categorie, Document, Visibilite
from documents.validation import detecter_type
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db

PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
# PNG 1×1 valide, sans métadonnées (le nettoyage le laisse intact).
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x00\x00\x00\x00:~\x9bU"
    b"\x00\x00\x00\nIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _zip(entrees, premiere=None):
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as archive:
        if premiere:
            archive.writestr(*premiere)
        for nom, contenu in entrees.items():
            archive.writestr(nom, contenu)
    return tampon.getvalue()


DOCX = _zip({"[Content_Types].xml": "<Types/>", "word/document.xml": "<w:document/>"})
ODT = _zip({"content.xml": "<office/>"}, premiere=("mimetype", "application/vnd.oasis.opendocument.text"))
DOCM = _zip({"[Content_Types].xml": "<Types/>", "word/document.xml": "<w/>", "word/vbaProject.bin": "x"})


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def demo():
    call_command("charger_demo")


@pytest.mark.parametrize(
    "contenu, attendu",
    [
        (PDF, "application/pdf"),
        (PNG, "image/png"),
        (b"\xff\xd8\xff\xe0" + b"\x00" * 16, "image/jpeg"),
        (DOCX, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        (ODT, "application/vnd.oasis.opendocument.text"),
    ],
)
def test_types_acceptes_reconnus_sur_le_contenu(contenu, attendu):
    assert detecter_type(io.BytesIO(contenu)) == attendu


@pytest.mark.parametrize(
    "contenu",
    [
        b"<!doctype html><script>alert(1)</script>",
        b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>',
        b"MZ\x90\x00" + b"\x00" * 16,  # exécutable Windows
        b"#!/bin/sh\nrm -rf /\n",
        _zip({"a.txt": "x"}),  # archive quelconque
        DOCM,  # Word à macros
        # Macros sous un autre nom de partie, trouvées par Office via les relations.
        _zip(
            {
                "[Content_Types].xml": "<Types/>",
                "word/document.xml": "<w/>",
                "word/_rels/document.xml.rels": '<Relationships><Relationship Id="r1" '
                'Type="http://schemas.microsoft.com/office/2006/relationships/vbaProject" Target="b.bin"/>'
                "</Relationships>",
                "word/b.bin": "x",
            }
        ),
        # Type de contenu principal « macroEnabled » (.docm/.xlsm renommé).
        _zip(
            {
                "[Content_Types].xml": '<Types><Override PartName="/xl/workbook.xml" '
                'ContentType="application/vnd.ms-excel.sheet.macroEnabled.main+xml"/></Types>',
                "xl/workbook.xml": "<w/>",
            }
        ),
        # Feuille de macros Excel 4.0, contrôle ActiveX.
        _zip({"[Content_Types].xml": "<Types/>", "xl/workbook.xml": "<w/>", "xl/macrosheets/f.xml": "<x/>"}),
        _zip({"[Content_Types].xml": "<Types/>", "word/document.xml": "<w/>", "word/activeX/a.xml": "<x/>"}),
        # Macros Basic ou scripts OpenDocument.
        _zip(
            {"Basic/Standard/Module1.xml": "<x/>", "content.xml": "<office/>"},
            premiere=("mimetype", "application/vnd.oasis.opendocument.text"),
        ),
        _zip(
            {"Scripts/python/x.py": "import os", "content.xml": "<office/>"},
            premiere=("mimetype", "application/vnd.oasis.opendocument.spreadsheet"),
        ),
        # Événement OpenDocument qui lance un script déjà installé chez le
        # lecteur, sans macro embarquée (préfixe d'espace de noms libre).
        _zip(
            {
                "content.xml": "<office:document-content><office:scripts><office:event-listeners>"
                '<s:event-listener s:event-name="dom:load"'
                ' xlink:href="vnd.sun.star.script:x?location=share"/>'
                "</office:event-listeners></office:scripts></office:document-content>"
            },
            premiere=("mimetype", "application/vnd.oasis.opendocument.text"),
        ),
        # Lien qui appelle une macro au clic, dans les styles.
        _zip(
            {"content.xml": "<office/>", "styles.xml": '<a xlink:href="macro:///Standard.M.x"/>'},
            premiere=("mimetype", "application/vnd.oasis.opendocument.text"),
        ),
        # Objet embarqué porteur de l'événement.
        _zip(
            {"content.xml": "<office/>", "Object 1/content.xml": "<script:event-listener/>"},
            premiere=("mimetype", "application/vnd.oasis.opendocument.spreadsheet"),
        ),
        # XML en UTF-16 : la recherche d'octets n'y verrait rien.
        _zip(
            {"content.xml": "<script:event-listener/>".encode("utf-16")},
            premiere=("mimetype", "application/vnd.oasis.opendocument.text"),
        ),
        b"PK\x03\x04 pas une archive",
        b"",
    ],
)
def test_types_refuses(contenu):
    with pytest.raises(ValidationError):
        detecter_type(io.BytesIO(contenu))


def test_odf_sans_script_accepte():
    """Contrôle positif : un lien web, les mots « Macro: event-listener » en
    texte et un contenu plus gros que le tampon de lecture passent."""
    contenu = _zip(
        {
            "content.xml": '<text:a xlink:href="https://example.org/"/><text:p>Macro: event-listener</text:p>'
            + "x" * 300_000
        },
        premiere=("mimetype", "application/vnd.oasis.opendocument.text"),
    )
    assert detecter_type(io.BytesIO(contenu)) == "application/vnd.oasis.opendocument.text"


def _office(descripteur):
    return _zip({"[Content_Types].xml": descripteur, "word/document.xml": "<w:document/>"})


def _odf(contenu):
    return _zip({"content.xml": contenu}, premiere=("mimetype", "application/vnd.oasis.opendocument.text"))


MARQUE_OFFICE = '<Types><Default ContentType="application/vnd.ms-office.vbaProject"/></Types>'
LIEN_EN_REFERENCES = "".join(f"&#x{ord(c):08x};" for c in "vnd.sun.star.script:")


@pytest.mark.parametrize(
    "contenu",
    [
        # Descripteur Office qui n'est pas compatible ASCII, avec ou sans BOM.
        _office(MARQUE_OFFICE.encode("utf-16")),
        _office(MARQUE_OFFICE.encode("utf-16-le")),
        # Encodage déclaré hors liste.
        _office('<?xml version="1.0" encoding="UTF-7"?><Types/>'),
        _odf("<?xml version='1.0' encoding='UTF-7'?><office/>"),
        _odf('<?xml version="1.0" encoding="IBM037"?><office/>'.encode("cp037")),
        # Références de caractères, décimales et hexadécimales.
        _office(MARQUE_OFFICE.replace("P", "&#80;")),
        _office(MARQUE_OFFICE.replace("P", "&#x50;")),
        _office(MARQUE_OFFICE.replace("P", "&#0000000000080;")),
        _odf('<a xlink:href="macro&#58;///Standard.M.x"/>'),
        # Marque entièrement en références, à cheval sur deux blocs lus.
        _odf("<a>" + "x" * 65_400 + '</a><a b="' + LIEN_EN_REFERENCES + '"/>'),
        # Entité déclarée dans le document.
        _odf('<!DOCTYPE a [<!ENTITY e "macro">]><a xlink:href="&e;:///Standard.M.x"/>'),
        # Événement sans préfixe d'espace de noms.
        _odf('<event-listener xmlns="urn:oasis:names:tc:opendocument:xmlns:script:1.0"/>'),
    ],
)
def test_macros_cherchees_quelle_que_soit_l_ecriture_du_xml(contenu):
    with pytest.raises(ValidationError):
        detecter_type(io.BytesIO(contenu))


@pytest.mark.parametrize(
    "contenu",
    [
        _office('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n<Types/>'),
        _office("\ufeff<?xml version='1.0' encoding='utf-8'?><Types/>"),
        _odf('<?xml version="1.0" encoding="UTF-8"?><p a="l&#39;eau&#10;">&#233;t&#xe9; &amp;#80;</p>'),
    ],
)
def test_xml_ordinaire_accepte(contenu):
    """Contrôle positif : déclaration, BOM UTF-8 et références courantes passent."""
    assert detecter_type(io.BytesIO(contenu)).startswith("application/vnd.")


def _zip_en_double(nom):
    """Archive OpenDocument où `nom` répète `content.xml`, à la casse près."""
    tampon = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(tampon, "w") as archive:
        warnings.simplefilter("ignore")
        archive.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        archive.writestr("content.xml", "<office/>")
        archive.writestr(nom, "<office/>")
    return tampon.getvalue()


@pytest.mark.parametrize(
    "contenu",
    [
        _zip_en_double("content.xml"),
        _zip_en_double("CONTENT.xml"),
        _zip(
            {f"{i}.xml": "" for i in range(5_001)},
            premiere=("mimetype", "application/vnd.oasis.opendocument.text"),
        ),
        _odf("&#233;" * 5_000),
        _office("&#233;" * 5_000),
        # Contenu illisible : document protégé par mot de passe.
        _zip(
            {"content.xml": "x", "META-INF/manifest.xml": "<manifest:encryption-data/>"},
            premiere=("mimetype", "application/vnd.oasis.opendocument.text"),
        ),
        # Descripteur dont le nom change de casse.
        _zip(
            {
                "[Content_Types].xml": "<Types/>",
                "word/document.xml": "<w/>",
                "word/_rels/Document.xml.rels": '<Relationship Type="x/vbaProject"/>',
            }
        ),
    ],
)
def test_archive_anormale_refusee(contenu):
    with pytest.raises(ValidationError):
        detecter_type(io.BytesIO(contenu))


def test_document_volumineux_accepte():
    """Contrôle positif : beaucoup d'images, texte long aux accents en références."""
    images = {f"Pictures/{i}.png": PNG for i in range(800)}
    contenu = _zip(
        {"content.xml": ("<p>" + "x" * 60 + "&#233;t&#233;</p>") * 20_000, **images},
        premiere=("mimetype", "application/vnd.oasis.opendocument.text"),
    )
    assert detecter_type(io.BytesIO(contenu)) == "application/vnd.oasis.opendocument.text"


def _deposer(client, contenu, nom="devis.pdf", **champs):
    donnees = {"titre": "Devis toiture", "categorie": Categorie.DEVIS, "visibilite": Visibilite.CS}
    donnees.update(champs)
    donnees["fichier"] = SimpleUploadedFile(nom, contenu, content_type="application/pdf")
    return client.post(reverse("documents:deposer"), donnees)


def test_depot_enregistre_empreinte_taille_et_type_detecte(client, demo):
    membre = _compte("cs@example.org", Role.MEMBRE_CS)
    client.force_login(membre)
    assert _deposer(client, PDF).status_code == 302
    document = Document.objects.get()
    assert document.empreinte == hashlib.sha256(PDF).hexdigest()
    assert document.taille == len(PDF)
    assert document.type_mime == "application/pdf"
    assert document.nom_origine == "devis.pdf"
    assert document.depose_par == membre
    # Nom aléatoire sur disque, extension du type détecté.
    assert document.fichier.name.startswith("documents/") and document.fichier.name.endswith(".pdf")
    assert "devis" not in document.fichier.name


def test_nom_trompeur_ignore_html_deguise_en_pdf_refuse(client, demo):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    reponse = _deposer(client, b"<html><script>x</script></html>", nom="facture.pdf")
    assert reponse.status_code == 400
    assert Document.objects.count() == 0


def test_extension_enregistree_vient_du_contenu(client, demo):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    _deposer(client, PNG, nom="photo.pdf", categorie=Categorie.PHOTO)
    assert Document.objects.get().fichier.name.endswith(".png")


def test_taille_maximale(client, demo, settings):
    settings.DOCUMENT_TAILLE_MAX = len(PDF) - 1
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    reponse = _deposer(client, PDF)
    assert reponse.status_code == 400
    assert "trop gros" in reponse.content.decode()
    assert Document.objects.count() == 0


def test_quota_global(client, demo, settings):
    settings.DOCUMENTS_QUOTA = len(PDF) + 10
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    assert _deposer(client, PDF).status_code == 302
    reponse = _deposer(client, PDF)
    assert reponse.status_code == 400
    assert "quota" in reponse.content.decode()
    assert Document.objects.count() == 1


def test_telechargement_en_piece_jointe(client, demo):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    _deposer(client, PDF)
    reponse = client.get(reverse("documents:telecharger", args=[Document.objects.get().pk]))
    assert reponse.status_code == 200
    assert reponse["Content-Disposition"].startswith("attachment;")
    assert reponse["Content-Type"] == "application/pdf"
    assert reponse["X-Content-Type-Options"] == "nosniff"
    assert reponse["Cache-Control"] == "private, no-store"
    assert b"".join(reponse.streaming_content) == PDF


@pytest.mark.parametrize(
    "nom, attendu",
    [
        ("PV AG 2026.pdf.hta", "PV AG 2026.pdf"),
        ("convocation.html", "convocation.pdf"),
        ("devis.pdf", "devis.pdf"),
        ("rapport", "rapport.pdf"),
        (".bat", "document.pdf"),
    ],
)
def test_telechargement_extension_du_type_detecte(client, demo, nom, attendu):
    """Le nom proposé au téléchargement porte l'extension du type détecté,
    jamais celle choisie par le déposant : un PDF polyglotte déposé en
    « .hta » ne repart pas en exécutable."""
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    _deposer(client, PDF, nom=nom)
    reponse = client.get(reverse("documents:telecharger", args=[Document.objects.get().pk]))
    assert reponse["Content-Disposition"] == f'attachment; filename="{attendu}"'


def _document(visibilite, batiment=None):
    return Document.objects.create(
        titre=f"doc {visibilite}",
        categorie=Categorie.AUTRE,
        visibilite=visibilite,
        batiment=batiment,
        fichier=SimpleUploadedFile("x.pdf", PDF),
        nom_origine="x.pdf",
        type_mime="application/pdf",
        taille=len(PDF),
        empreinte=hashlib.sha256(PDF).hexdigest(),
    )


# Lecture d'un document selon sa visibilité, rôle par rôle (ADR, § 4).
# 404 : document existant mais non lisible, indiscernable d'un identifiant absent ;
# 403 : aucun droit de lecture des documents pour ce rôle.
ATTENDU_LECTURE = {
    Role.ADMIN: {"cs": 200, "comptes": 200, "tous": 200},
    Role.PRESIDENT: {"cs": 200, "comptes": 200, "tous": 200},
    Role.AGENT: {"cs": 200, "comptes": 200, "tous": 200},
    Role.MEMBRE_CS: {"cs": 200, "comptes": 200, "tous": 200},
    Role.CONTROLEUR: {"cs": 404, "comptes": 200, "tous": 200},
    # Pas encore de droit « lire documents » : rien, même un document « tous ».
    Role.SYNDIC_NON_PRO: {"cs": 404, "comptes": 200, "tous": 200},
    Role.SYNDIC: {"cs": 403, "comptes": 403, "tous": 403},
    Role.COPROPRIETAIRE: {"cs": 403, "comptes": 403, "tous": 403},
}


@pytest.mark.parametrize("role", list(Role))
def test_matrice_role_visibilite(client, demo, role):
    assert set(ATTENDU_LECTURE) == set(Role), "chaque rôle doit avoir son attendu"
    documents = {v: _document(v) for v in Visibilite.values}
    client.force_login(_compte(f"{role}@example.org", role))
    obtenu = {
        v: client.get(reverse("documents:telecharger", args=[d.pk])).status_code for v, d in documents.items()
    }
    assert obtenu == ATTENDU_LECTURE[role]
    # La liste montre exactement les documents lisibles.
    liste = client.get(reverse("documents:liste"))
    if liste.status_code == 200:
        visibles = {d.visibilite for d in liste.context["documents"]}
        assert visibles == {v for v, code in ATTENDU_LECTURE[role].items() if code == 200}
    else:
        assert liste.status_code == 403


def test_perimetre_batiment(client, demo):
    a, b = Batiment.objects.get(nom="Bâtiment A"), Batiment.objects.get(nom="Bâtiment B")
    doc_a, doc_b, doc_commun = _document("cs", a), _document("cs", b), _document("cs")
    client.force_login(_compte("cs-a@example.org", Role.MEMBRE_CS, batiment=a))
    assert client.get(reverse("documents:telecharger", args=[doc_b.pk])).status_code == 404
    assert client.get(reverse("documents:telecharger", args=[doc_a.pk])).status_code == 200
    liste = client.get(reverse("documents:liste")).context["documents"]
    assert set(liste) == {doc_a, doc_commun}
    # Dépôt hors de son bâtiment refusé.
    reponse = _deposer(client, PDF, batiment=b.pk)
    assert reponse.status_code == 400
    assert not Document.objects.filter(titre="Devis toiture").exists()


@pytest.mark.parametrize("role", [Role.ADMIN, Role.CONTROLEUR, Role.SYNDIC, Role.COPROPRIETAIRE])
def test_depot_refuse_sans_droit_d_ecriture(client, demo, role):
    client.force_login(_compte(f"{role}@example.org", role))
    assert _deposer(client, PDF).status_code == 403
    assert Document.objects.count() == 0


def test_depot_ne_propose_que_les_niveaux_lisibles(client, demo):
    """Le syndic non professionnel ne lit pas les documents réservés au CS : il
    ne peut pas en déposer un (il ne le reverrait plus)."""
    client.force_login(_compte("syndic-np@example.org", Role.SYNDIC_NON_PRO))
    choix = {
        v for v, _ in client.get(reverse("documents:deposer")).context["form"].fields["visibilite"].choices
    }
    assert choix == {Visibilite.COMPTES, Visibilite.TOUS}
    assert _deposer(client, PDF, visibilite=Visibilite.CS).status_code == 400
    assert _deposer(client, PDF, visibilite=Visibilite.COMPTES).status_code == 302


@pytest.mark.parametrize("vue", ["documents:telecharger", "documents:remplacer", "documents:retirer"])
def test_document_cache_indiscernable_d_un_document_absent(client, demo, vue):
    """Un document que l'on ne peut pas lire répond comme un document qui
    n'existe pas : parcourir les identifiants ne révèle pas les documents
    réservés au conseil syndical, ni ceux des autres bâtiments."""
    cache = _document("cs")
    client.force_login(_compte("snp@example.org", Role.SYNDIC_NON_PRO))
    absent = client.get(reverse(vue, args=[cache.pk + 1000]))
    obtenu = client.get(reverse(vue, args=[cache.pk]))
    assert (obtenu.status_code, absent.status_code) == (404, 404)
