"""Retrait des métadonnées des photos (documents/metadonnees.py) et lecture
bornée de l'entrée `mimetype` des fichiers OpenDocument.

Les fixtures sont de vraies images écrites par Pillow 12.2 (le 2026-11-28) :
GPS 45°46'30"N 3°5'10"E, fabricant, orientation 6, XMP avec GPS, commentaire
(JPEG) ; texte, XMP et eXIf (PNG). Vérifié ce jour-là avec Pillow, hors banc :
images nettoyées décodées, pixels identiques, EXIF réduit à {Orientation: 6}."""

import io
import struct
import zipfile
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from acces.models import Role
from documents.metadonnees import _orientation, nettoyer_jpeg, nettoyer_png
from documents.models import Categorie, Document, Visibilite
from documents.validation import detecter_type
from tests.test_acces import _compte

FIXTURES = Path(__file__).parent / "fixtures"
JPEG = (FIXTURES / "photo-gps.jpg").read_bytes()
PNG_GPS = (FIXTURES / "photo-gps.png").read_bytes()
SECRETS = (b"GPSLatitude", b"Fabricant", b"secret", b"xmpmeta")


def _segments_jpeg(donnees):
    """(marqueur, contenu) jusqu'au début des données, puis (0xDA, reste)."""
    i, sortie = 2, []
    while True:
        marqueur = donnees[i + 1]
        if marqueur == 0xDA:
            return sortie + [(0xDA, donnees[i:])]
        (longueur,) = struct.unpack_from(">H", donnees, i + 2)
        sortie.append((marqueur, donnees[i + 4 : i + 2 + longueur]))
        i += 2 + longueur


def _blocs_png(donnees):
    i, sortie = 8, []
    while i < len(donnees):
        (longueur,) = struct.unpack_from(">I", donnees, i)
        sortie.append((donnees[i + 4 : i + 8], donnees[i + 8 : i + 8 + longueur]))
        i += 12 + longueur
    return sortie


def test_fixtures_portent_bien_les_metadonnees():
    """Contrôle positif : sans lui, « secret absent » ne prouverait rien."""
    assert all(s in JPEG for s in SECRETS)
    assert b"secret" in PNG_GPS and b"eXIf" in PNG_GPS


def test_jpeg_sans_gps_ni_xmp_ni_commentaire_orientation_gardee():
    propre = nettoyer_jpeg(JPEG)
    assert not any(s in propre for s in SECRETS)
    avant, apres = _segments_jpeg(JPEG), _segments_jpeg(propre)
    assert [m for m, _ in apres if m in (0xE1, 0xED, 0xFE)] == [0xE1], "un seul APP1 : l'EXIF minimal"
    exif = next(c for m, c in apres if m == 0xE1)
    assert _orientation(exif) == 6
    assert len(exif) < 40
    # Tables, profil couleur (APP2) et données d'image recopiés à l'identique.
    garder = [(m, c) for m, c in avant if m not in (0xE1, 0xED, 0xFE)]
    assert [(m, c) for m, c in apres if m != 0xE1] == garder
    assert any(m == 0xE2 for m, _ in apres)


def test_jpeg_sans_orientation_pas_d_exif():
    sans = b"\xff\xd8" + b"".join(
        b"\xff" + bytes([m]) + struct.pack(">H", len(c) + 2) + c
        for m, c in _segments_jpeg(JPEG)[:-1]
        if m != 0xE1
    )
    sans += _segments_jpeg(JPEG)[-1][1]
    assert not any(m == 0xE1 for m, _ in _segments_jpeg(nettoyer_jpeg(sans)))


def test_png_sans_texte_ni_exif_image_intacte():
    propre = nettoyer_png(PNG_GPS)
    assert not any(s in propre for s in SECRETS)
    types = [t for t, _ in _blocs_png(propre)]
    assert not {b"eXIf", b"tEXt", b"zTXt", b"iTXt", b"tIME"} & set(types)
    assert types[0] == b"IHDR" and types[-1] == b"IEND"
    idat = [c for t, c in _blocs_png(PNG_GPS) if t == b"IDAT"]
    assert [c for t, c in _blocs_png(propre) if t == b"IDAT"] == idat


@pytest.mark.parametrize(
    ("nettoyeur", "donnees"),
    [
        (nettoyer_jpeg, JPEG[:40]),
        (nettoyer_jpeg, b"\xff\xd8\xff\xe0\xff\xff"),
        (nettoyer_jpeg, b"\xff\xd8\x00\x00\x00\x00"),
        (nettoyer_png, PNG_GPS[:-12]),
        (nettoyer_png, PNG_GPS[:30]),
    ],
)
def test_image_tronquee_refusee(nettoyeur, donnees):
    with pytest.raises(ValidationError, match="illisible"):
        nettoyeur(donnees)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("nom", "contenu", "type_mime"), [("p.jpg", JPEG, "image/jpeg"), ("p.png", PNG_GPS, "image/png")]
)
def test_photo_deposee_enregistree_sans_metadonnees(client, settings, tmp_path, nom, contenu, type_mime):
    settings.MEDIA_ROOT = tmp_path
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    donnees = {"titre": "Fuite", "categorie": Categorie.PHOTO, "visibilite": Visibilite.CS}
    donnees["fichier"] = SimpleUploadedFile(nom, contenu, content_type="application/octet-stream")
    assert client.post(reverse("documents:deposer"), donnees).status_code == 302
    document = Document.objects.get()
    with document.fichier.open("rb") as f:
        enregistre = f.read()
    assert document.type_mime == type_mime
    assert not any(s in enregistre for s in SECRETS)
    assert document.taille == len(enregistre) < len(contenu)
    assert document.nom_origine == nom


def _ods(mimetype):
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as archive:
        archive.writestr("mimetype", mimetype, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("content.xml", "<x/>")
    return io.BytesIO(tampon.getvalue())


def test_mimetype_geant_non_lu():
    """Bombe de décompression : une entrée `mimetype` de plusieurs Mo n'est pas
    décompressée (taille déclarée lue avant), le fichier est refusé."""
    bombe = _ods("application/vnd.oasis.opendocument.text" + " " * 5_000_000)
    assert len(bombe.getvalue()) < 50_000
    with pytest.raises(ValidationError):
        detecter_type(bombe)
    assert (
        detecter_type(_ods("application/vnd.oasis.opendocument.text"))
        == "application/vnd.oasis.opendocument.text"
    )


def _segment(marqueur, contenu):
    return b"\xff" + bytes([marqueur]) + struct.pack(">H", len(contenu) + 2) + contenu


def test_jpeg_traine_et_segments_app_non_surs_retires():
    """Seuls APP0 (JFIF), APP2 ICC et APP14 (Adobe) sont gardés ; ce qui suit
    la fin d'image (image MPF ajoutée, vidéo Motion Photo) est retiré, et les
    segments entre deux passes d'image sont filtrés comme les autres."""
    jfif_fin = 2 + 2 + 16
    fin_image = JPEG.rfind(b"\xff\xd9")
    piege = (
        JPEG[:jfif_fin]
        + _segment(0xE2, b"MPF\0secret-mpf")
        + _segment(0xEB, b"JP\0\0secret-c2pa")
        + _segment(0xE6, b"secret-gpmf")
        + _segment(0xEE, b"Adobe\0\x64\0\0\0\0\1")
        + JPEG[jfif_fin:fin_image]
        + _segment(0xFE, b"secret-entre-passes")
        + JPEG[fin_image:]
        + b"\xff\xd8"
        + _segment(0xE1, b"Exif\0\0GPSLatitude-traine")
        + b"ftypmp42 secret-video"
    )
    propre = nettoyer_jpeg(piege)
    assert b"secret" not in propre and b"GPSLatitude" not in propre
    assert propre.endswith(b"\xff\xd9") and propre.count(b"\xff\xd9") == 1
    assert b"ICC_PROFILE\0" in propre and b"Adobe\0" in propre and b"JFIF\0" in propre
    # Données d'image recopiées à l'identique.
    debut_image = JPEG.find(b"\xff\xda")
    assert JPEG[debut_image:fin_image] in propre


def test_jpeg_marqueurs_sans_longueur_avant_image_memoire_bornee():
    """Des millions de marqueurs RST (2 octets chacun) avant l'image : refusés
    d'emblée (invalides hors des données d'image), sans un objet par marqueur."""
    import tracemalloc

    donnees = b"\xff\xd8" + b"\xff\xd0" * 1_000_000
    tracemalloc.start()
    try:
        with pytest.raises(ValidationError):
            nettoyer_jpeg(donnees)
        _, pic = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert pic < 5_000_000


def _ods_taille_mentie(compression):
    """Entrée `mimetype` de 50 Mo dont l'annuaire central déclare 46 octets :
    la taille déclarée est écrite par l'auteur du fichier, indépendamment du flux."""
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as archive:
        contenu = b"application/vnd.oasis.opendocument.text" + b" " * 50_000_000
        archive.writestr("mimetype", contenu, compress_type=compression)
        archive.writestr("content.xml", "<x/>")
    donnees = bytearray(tampon.getvalue())
    struct.pack_into("<I", donnees, 22, 46)  # en-tête local
    central = donnees.find(b"PK\x01\x02")
    struct.pack_into("<I", donnees, central + 24, 46)  # annuaire central
    return io.BytesIO(bytes(donnees))


@pytest.mark.parametrize("compression", [zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2])
def test_mimetype_taille_mentie_lecture_bornee(compression):
    """Bombe de décompression dont la taille déclarée ment : la lecture reste
    bornée en mémoire, quelle que soit la méthode de compression."""
    import tracemalloc

    bombe = _ods_taille_mentie(compression)
    tracemalloc.start()
    try:
        try:
            detecter_type(bombe)
        except ValidationError:
            pass
        _, pic = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert pic < 5_000_000
