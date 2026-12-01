"""Sauvegarde quotidienne (sauvegarde-quotidienne.sh), jouée hors root dans une racine de test.

Le vrai exploitation/registre.py liste les instances actives ; sauvegarder.py est
remplacé par une doublure qui note ses appels et échoue sur demande.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

DEPOT = Path(__file__).resolve().parent.parent
SCRIPT = DEPOT / "exploitation" / "serveur" / "sauvegarde-quotidienne.sh"
A = "i3f9a0c1d2e4b"
B = "i5c6d7e8f9a0b"
CLE = "age1" + "q" * 58
REGISTRE = f"""version = 1
domaine = "copro.example.org"

[[instance]]
id = "{A}"
slug = "les-tilleuls"
nom = "Les Tilleuls"
commune = "Clermont-Ferrand"
etat = "active"

[[instance]]
id = "{B}"
slug = "le-parc"
nom = "Le Parc"
commune = "Vichy"
etat = "active"

[[instance]]
id = "i7b20e5f61a08"
slug = "le-mail"
nom = "Le Mail"
commune = "Riom"
etat = "suspendue"
"""
SAUVEGARDER = """import sys
from pathlib import Path
env, dest = sys.argv[1], sys.argv[2]
r = Path(dest).parent.parent.parent
with open(r / "trace", "a") as t:
    t.write("sauvegarder " + " ".join(sys.argv[1:]) + "\\n")
if (Path(env).parent / "ko").exists():
    print("sauvegarder : ECHEC : simulé", file=sys.stderr)
    sys.exit(1)
"""


@pytest.fixture
def racine(tmp_path):
    r = tmp_path / "r"
    (r / "run/lock").mkdir(parents=True)
    (r / "etc/copronome").mkdir(parents=True)
    (r / "etc/copronome/registre.toml").write_text(REGISTRE)
    code = r / "opt/copronome/serveur/code/exploitation"
    code.mkdir(parents=True)
    shutil.copy(DEPOT / "exploitation/registre.py", code / "registre.py")
    (code / "__init__.py").write_text("")
    (code / "sauvegarder.py").write_text(SAUVEGARDER)
    for i in (A, B):
        d = r / "srv/copronome/instances" / i
        d.mkdir(parents=True)
        (d / "instance.env").write_text(
            f"COPRONOME_INSTANCE_ID={i}\nCOPRONOME_SAUVEGARDE_DESTINATAIRE={CLE}\n"
        )
    return r


def lancer(tmp_path, racine):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "logger").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "logger").chmod(0o755)
    res = subprocess.run(  # noqa: S603
        ["/bin/bash", str(SCRIPT)],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin", "COPRONOME_RACINE": str(racine)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    trace = racine / "trace"
    appels = trace.read_text().splitlines() if trace.exists() else []
    trace.unlink(missing_ok=True)
    dernier = (racine / "var/lib/copronome-sauvegarde/dernier").read_text().split()
    return res, appels, dernier


def test_toutes_les_actives_sauvegardees(tmp_path, racine):
    res, appels, dernier = lancer(tmp_path, racine)
    assert res.returncode == 0, res.stderr
    dest = racine / "srv/copronome/sauvegardes"
    assert appels == [
        f"sauvegarder {racine}/srv/copronome/instances/{i}/instance.env {dest} --garder 14" for i in (A, B)
    ]
    assert dernier[1:] == ["OK", "2", "0", "0"]


def test_un_echec_est_un_echec(tmp_path, racine):
    (racine / "srv/copronome/instances" / A / "ko").write_text("")
    res, appels, dernier = lancer(tmp_path, racine)
    assert res.returncode == 1
    assert len(appels) == 2  # B est sauvegardée malgré l'échec de A
    assert dernier[1:] == ["ECHEC", "1", "1", "0"]
    assert "ÉCHEC" in (racine / "var/lib/copronome-sauvegarde/journal").read_text()


def test_instance_sans_cle_signalee(tmp_path, racine):
    (racine / "srv/copronome/instances" / B / "instance.env").write_text(f"COPRONOME_INSTANCE_ID={B}\n")
    res, appels, dernier = lancer(tmp_path, racine)
    assert res.returncode == 0
    assert len(appels) == 1
    assert dernier[1:] == ["SANS-CLE", "1", "0", "1"]


@pytest.mark.parametrize("valeur", ["age1court", CLE + "x", "AGE1" + "q" * 58, f"{CLE} ; reboot"])
def test_cle_malformee_comptee_sans_cle(tmp_path, racine, valeur):
    for i in (A, B):
        (racine / "srv/copronome/instances" / i / "instance.env").write_text(
            f"COPRONOME_SAUVEGARDE_DESTINATAIRE={valeur}\n"
        )
    res, appels, dernier = lancer(tmp_path, racine)
    assert appels == []
    assert dernier[1:] == ["SANS-CLE", "0", "0", "2"]


def test_instance_jamais_deployee_ignoree(tmp_path, racine):
    shutil.rmtree(racine / "srv/copronome/instances" / B)
    res, appels, dernier = lancer(tmp_path, racine)
    assert res.returncode == 0
    assert dernier[1:] == ["OK", "1", "0", "0"]


def test_sans_registre(tmp_path, racine):
    (racine / "etc/copronome/registre.toml").unlink()
    res, appels, dernier = lancer(tmp_path, racine)
    assert res.returncode == 0
    assert appels == []
    assert dernier[1] == "AUCUNE-INSTANCE"


def test_registre_illisible(tmp_path, racine):
    (racine / "etc/copronome/registre.toml").write_text("pas du toml [[")
    res, appels, dernier = lancer(tmp_path, racine)
    assert res.returncode == 1
    assert appels == []
    assert dernier[1] == "ECHEC"


def test_journal_borne(tmp_path, racine):
    journal = racine / "var/lib/copronome-sauvegarde/journal"
    journal.parent.mkdir(parents=True)
    journal.write_text("vieux\n" * 5000)
    lancer(tmp_path, racine)
    assert len(journal.read_text().splitlines()) <= 2000
