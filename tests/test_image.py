"""Digest de l'image approuvée (exploitation.image), sans réseau.

La fixture est la réponse réelle de ghcr.io pour sha-214cce0… (2026-11-30) :
index OCI, un manifeste linux/amd64 et une attestation unknown/unknown.
"""

import io
import json
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from exploitation import image

INDEX = (Path(__file__).parent / "fixtures" / "ghcr-index-214cce0.json").read_bytes()
DIGEST_REEL = "bbddf0ca4059c6e1de6f77505c943c10f20e0708ee04d92f9dbde565ad8233c0"
SHA = "214cce08996334ced63d08753f87250a733e31cd"
TYPE_INDEX = "application/vnd.oci.image.index.v1+json"


def test_index_reel_de_ghcr():
    assert image.verifier(INDEX, TYPE_INDEX, f"sha256:{DIGEST_REEL}") == DIGEST_REEL


def _index(manifestes):
    return json.dumps({"mediaType": TYPE_INDEX, "manifests": manifestes}).encode()


@pytest.mark.parametrize(
    ("corps", "type_contenu", "annonce", "motif"),
    [
        (INDEX, TYPE_INDEX, "sha256:" + "0" * 64, "≠ calculé"),
        (INDEX, "application/vnd.oci.image.manifest.v1+json", None, "multi-plateforme"),
        (b"{", TYPE_INDEX, None, "illisible"),
        (_index([]), TYPE_INDEX, None, "linux/amd64"),
        (
            _index(
                [
                    {
                        "mediaType": "application/vnd.oci.image.manifest.v1+json",
                        "platform": {"os": "linux", "architecture": "arm64"},
                    }
                ]
            ),
            TYPE_INDEX,
            None,
            "linux/amd64",
        ),
        (
            json.dumps({"mediaType": "autre", "manifests": []}).encode(),
            TYPE_INDEX,
            None,
            "incohérent",
        ),
    ],
)
def test_refus(corps, type_contenu, annonce, motif):
    with pytest.raises(image.ImageRefusee, match=motif):
        image.verifier(corps, type_contenu, annonce)


class _Reponse(io.BytesIO):
    def __init__(self, corps, entetes=None):
        super().__init__(corps)
        self.headers = Message()
        for cle, valeur in (entetes or {}).items():
            self.headers[cle] = valeur

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def _registre(manifeste=None, erreur=None):
    demandes = []

    def ouvrir(requete, timeout):
        url = requete if isinstance(requete, str) else requete.full_url
        demandes.append(requete)
        if "/token" in url:
            return _Reponse(b'{"token": "anonyme"}')
        if erreur:
            raise erreur
        return _Reponse(*manifeste)

    return ouvrir, demandes


def test_resoudre_lit_le_tag_du_commit():
    ouvrir, demandes = _registre((INDEX, {"Content-Type": TYPE_INDEX}))
    assert image.resoudre(SHA, ouvrir) == DIGEST_REEL
    requete = demandes[1]
    assert requete.full_url == f"https://ghcr.io/v2/jqh63/copronome/manifests/sha-{SHA}"
    assert requete.get_header("Authorization") == "Bearer anonyme"
    assert TYPE_INDEX in requete.get_header("Accept")


@pytest.mark.parametrize(
    "erreur",
    [
        urllib.error.HTTPError("u", 404, "absent", Message(), None),
        urllib.error.URLError("injoignable"),
        TimeoutError("délai"),
    ],
)
def test_resoudre_refuse_sans_image(erreur):
    ouvrir, _ = _registre(erreur=erreur)
    with pytest.raises(image.ImageRefusee):
        image.resoudre(SHA, ouvrir)


@pytest.mark.parametrize("sha", ["214cce0", SHA.upper(), SHA + "\n", "../" + SHA[3:]])
def test_resoudre_refuse_un_sha_mal_forme(sha):
    ouvrir, demandes = _registre((INDEX, {"Content-Type": TYPE_INDEX}))
    with pytest.raises(image.ImageRefusee, match="40 caractères"):
        image.resoudre(sha, ouvrir)
    assert demandes == []


def test_reponse_trop_grande_refusee(monkeypatch):
    monkeypatch.setattr(image, "CORPS_MAX", 10)
    ouvrir, _ = _registre((INDEX, {"Content-Type": TYPE_INDEX}))
    with pytest.raises(image.ImageRefusee, match="trop grande"):
        image.resoudre(SHA, ouvrir)
