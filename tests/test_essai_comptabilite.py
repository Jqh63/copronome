"""Essai de comptabilité : routes du canal (docker factice), contrôle de l'archive, bornes du compose."""

import importlib.util
import io
import re
import stat
import subprocess
import tarfile
from pathlib import Path

import pytest

DEPOT = Path(__file__).resolve().parent.parent
AIGUILLAGE = DEPOT / "exploitation" / "serveur" / "aiguillage.sh"
IMAGE = "ghcr.io/jqh63/copronome@sha256:" + "0123456789abcdef" * 4

_spec = importlib.util.spec_from_file_location("gerer", DEPOT / "comptabilite" / "gerer.py")
gerer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gerer)


@pytest.fixture
def canal(tmp_path):
    """Lance une route ; docker note ses appels, garde l'entrée de `run`, échoue si `ko` existe."""
    bin_dir, code = tmp_path / "bin", tmp_path / "code" / "comptabilite"
    bin_dir.mkdir()
    code.mkdir(parents=True)
    (code / "image").write_text(IMAGE + "\n")
    trace = tmp_path / "trace"
    docker = f'echo "docker $*" >> "{trace}"\n[ "$1" = run ] || exit 0\n'
    docker += f'cat > "{tmp_path}/recu"\n[ ! -e "{tmp_path}/ko" ]\n'
    for nom, corps in {"docker": docker, "chown": f'echo "chown $*" >> "{trace}"\n', "logger": ""}.items():
        faux = bin_dir / nom
        faux.write_text("#!/bin/sh\n" + corps)
        faux.chmod(faux.stat().st_mode | stat.S_IXUSR)

    def _canal(commande, entree=b""):
        trace.unlink(missing_ok=True)
        # bash absolu, script versionné du dépôt, commande de test fixe
        res = subprocess.run(  # noqa: S603
            ["/bin/bash", str(AIGUILLAGE)],
            env={
                "PATH": f"{bin_dir}:/usr/bin:/bin",
                "COPRONOME_CODE_DIR": str(tmp_path / "code"),
                "COPRONOME_DONNEES_DIR": str(tmp_path / "donnees"),
                "COPRONOME_VERROU": str(tmp_path / "verrou"),
                "SSH_ORIGINAL_COMMAND": commande,
            },
            input=entree,
            capture_output=True,
            timeout=30,
        )
        return res, trace.read_text() if trace.exists() else ""

    _canal.essai = tmp_path / "donnees" / "essai-comptabilite"
    _canal.racine = tmp_path
    return _canal


def test_premier_chargement_isole_puis_demarre(canal):
    res, appels = canal("charger-comptabilite", b"archive")
    assert res.returncode == 0, res.stderr
    run = next(x for x in appels.splitlines() if x.startswith("docker run"))
    for option in ("--network none", "--read-only", "--cap-drop ALL", "--memory 768m", "--memory-swap 768m"):
        assert option in run
    assert run.endswith(f"-v {canal.essai}/neuf:/srv/essai {IMAGE} charger")
    assert f"chown 10002:10002 {canal.essai}/neuf" in appels
    assert appels.index("docker run") < appels.index(" down") < appels.index(" up -d --wait")
    secret = canal.essai / "motdepasse"
    assert re.fullmatch(r"[0-9a-f]{64}\n", secret.read_text())
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    # Mot de passe transmis par l'entrée standard, ni en argument ni à l'écran.
    assert (canal.racine / "recu").read_bytes() == secret.read_bytes() + b"archive"
    assert secret.read_text().strip() not in appels + res.stdout.decode() + res.stderr.decode()
    assert (canal.essai / "instance").is_dir()


def test_deuxieme_chargement_refuse_sans_remplacer(canal):
    canal("charger-comptabilite", b"archive")
    (canal.essai / "instance" / "saisie").write_text("mois de février")
    avant = (canal.essai / "motdepasse").read_text()
    res, appels = canal("charger-comptabilite", b"autre")
    assert res.returncode == 2
    assert "déjà chargé" in res.stderr.decode()
    assert appels == ""
    res, _ = canal("charger-comptabilite remplacer", b"autre")
    assert res.returncode == 0, res.stderr
    assert (canal.essai / "precedente" / "saisie").read_text() == "mois de février"
    assert not (canal.essai / "instance" / "saisie").exists()
    assert (canal.essai / "motdepasse").read_text() == avant


def test_chargement_en_echec_laisse_l_essai_en_place(canal):
    canal("charger-comptabilite", b"archive")
    (canal.essai / "instance" / "saisie").write_text("x")
    (canal.racine / "ko").touch()
    res, appels = canal("charger-comptabilite remplacer", b"mauvaise")
    assert res.returncode == 2
    assert "inchangé" in res.stderr.decode()
    assert (canal.essai / "instance" / "saisie").exists()
    assert not (canal.essai / "neuf").exists()
    assert " down" not in appels


def test_deployer_et_arreter(canal):
    res, appels = canal("deployer-comptabilite")
    assert res.returncode == 0, res.stderr
    assert "aucun jeu chargé" in res.stdout.decode()
    assert " up " not in appels
    canal("charger-comptabilite", b"archive")
    _, appels = canal("deployer-comptabilite")
    assert " up -d --wait" in appels
    res, appels = canal("deployer-comptabilite arreter")
    assert res.returncode == 0, res.stderr
    assert appels.rstrip().endswith(" down")
    assert (canal.essai / "instance").is_dir()


@pytest.mark.parametrize(
    ("commande", "entree", "motif"),
    [
        ("charger-comptabilite", b"", "vide"),
        ("charger-comptabilite", b"x" * 20971521, "octets"),
        ("charger-comptabilite forcer", b"x", "attendu"),
        ("charger-comptabilite remplacer encore", b"x", "trop d'arguments"),
        ("deployer-comptabilite effacer", b"", "attendu"),
    ],
)
def test_refus_sans_toucher_a_docker(canal, commande, entree, motif):
    res, appels = canal(commande, entree)
    assert res.returncode == 2
    assert motif in res.stderr.decode()
    assert appels == ""


@pytest.mark.parametrize(
    "contenu", ["aucune", "ghcr.io/jqh63/copronome:latest", IMAGE.replace("jqh63", "autre")]
)
def test_image_non_epinglee_refusee(canal, contenu):
    (canal.racine / "code/comptabilite/image").write_text(contenu + "\n")
    for commande in ("charger-comptabilite", "deployer-comptabilite"):
        res, appels = canal(commande, b"archive")
        assert res.returncode == 2
        assert "aucune image" in res.stderr.decode()
        assert appels == ""


def _archive(chemin, membres):
    with tarfile.open(chemin, "w:gz") as tar:
        for nom, contenu in membres:
            info = tarfile.TarInfo(nom)
            if contenu is None:
                info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
                tar.addfile(info)
            else:
                info.size = len(contenu)
                tar.addfile(info, io.BytesIO(contenu))
    return chemin


BONNE = [("dump.json", b"[]"), ("target", b"[('CORE', '0001_initial')]")]


def test_archive_ordinaire_acceptee(tmp_path):
    gerer.verifier_archive(_archive(tmp_path / "a", [*BONNE, ("usr/documents/container_1", b"x")]))


@pytest.mark.parametrize(
    "membres",
    [
        [],
        BONNE[:1],
        [BONNE[0], ("target", b"__import__('os').system('id')")],
        [BONNE[0], ("target", b"{'a': 1}")],
        [*BONNE, ("../essai/settings.py", b"x")],
        [*BONNE, ("/srv/essai/x", b"x")],
        [*BONNE, ("usr/lien", None)],
        [*BONNE, ("target", b"__import__('os')")],
        [*BONNE, ("./target", b"__import__('os')")],
    ],
)
def test_archive_piegee_refusee(tmp_path, membres):
    with pytest.raises((ValueError, SyntaxError)):
        gerer.verifier_archive(_archive(tmp_path / "a", membres))


def test_archive_trop_grosse_une_fois_ouverte(tmp_path, monkeypatch):
    monkeypatch.setattr(gerer, "CLAIR_MAX", 1000)
    with pytest.raises(ValueError, match="trop grosse"):
        gerer.verifier_archive(_archive(tmp_path / "a", [*BONNE, ("usr/zeros", b"\0" * 5000)]))


def test_compose_ferme_et_borne():
    texte = (DEPOT / "comptabilite" / "compose.yaml").read_text()
    assert re.search(r"^    internal: true$", texte, re.M)
    assert not re.search(r"^\s+ports:", texte, re.M)
    assert "external:" not in texte
    for ligne in ("read_only: true", "cap_drop: [ALL]", "mem_limit: 768m", "memswap_limit: 768m"):
        assert re.search(rf"^    {re.escape(ligne)}$", texte, re.M)


def test_image_versionnee_aucune_ou_epinglee():
    contenu = (DEPOT / "comptabilite" / "image").read_text().strip()
    assert contenu == "aucune" or re.fullmatch(r"ghcr\.io/jqh63/copronome@sha256:[0-9a-f]{64}", contenu)
