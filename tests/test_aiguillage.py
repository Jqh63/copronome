"""Commande forcée du canal d'exploitation : liste blanche, arguments validés.

Les commandes système (docker, apt, logger…) sont de faux binaires sur le PATH
qui notent leurs arguments ; le script tourne sans root.
"""

import stat
import subprocess
from pathlib import Path

import pytest

AIGUILLAGE = Path(__file__).resolve().parent.parent / "exploitation" / "serveur" / "aiguillage.sh"
FAUX = ["docker", "logger", "uptime", "free", "df", "apt", "sha256sum"]


@pytest.fixture
def lancer(tmp_path):
    trace = tmp_path / "trace"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    journal = tmp_path / "journal"
    for nom in FAUX:
        faux = bin_dir / nom
        cible = journal if nom == "logger" else trace
        faux.write_text(f'#!/bin/sh\necho "{nom} $*" >> "{cible}"\n')
        faux.chmod(faux.stat().st_mode | stat.S_IXUSR)

    def _lancer(commande):
        env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "COPRONOME_SERVEUR_DIR": str(tmp_path),
        }
        if commande is not None:
            env["SSH_ORIGINAL_COMMAND"] = commande
        # bash absolu, script versionné du dépôt, commande de test fixe
        res = subprocess.run(  # noqa: S603
            ["/bin/bash", str(AIGUILLAGE)],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        appels = trace.read_text().splitlines() if trace.exists() else []
        _lancer.journal = journal.read_text() if journal.exists() else ""
        return res, appels

    return _lancer


def test_sans_commande_affiche_l_aide(lancer):
    res, appels = lancer(None)
    assert res.returncode == 0
    assert "journaux <conteneur> [n]" in res.stdout
    assert appels == []


def test_journaux_arguments_transmis_tels_quels(lancer):
    res, appels = lancer("journaux copronome-postgres 500")
    assert res.returncode == 0, res.stderr
    assert appels == ["docker logs --timestamps --tail 500 copronome-postgres"]


def test_journaux_cent_lignes_par_defaut(lancer):
    _, appels = lancer("journaux copronome-frontal-caddy-1")
    assert appels == ["docker logs --timestamps --tail 100 copronome-frontal-caddy-1"]


def test_etat_lit_sans_ecrire(lancer):
    res, appels = lancer("etat")
    assert res.returncode == 0, res.stderr
    assert [a.split()[0] for a in appels] == ["uptime", "free", "df", "docker"]
    assert appels[-1].startswith("docker ps -a")


@pytest.mark.parametrize(
    "commande",
    [
        "inconnue",
        "journaux copronome-x; reboot",
        "journaux copronome-x && reboot",
        "journaux copronome-x | sh",
        "journaux $(reboot)",
        "journaux `reboot`",
        "journaux copronome-x\nreboot",
        "journaux plex",  # hors des conteneurs Copronome
        "journaux copronome-x 99999",  # longueur non prévue
        "journaux copronome-x 100 encore",
        "journaux",
        "etat --all",
        "ETAT",
        "x" * 121,
    ],
)
def test_refus_sans_aucun_appel(lancer, commande):
    res, appels = lancer(commande)
    assert res.returncode == 2
    assert "refusé" in res.stderr
    assert appels == []
    assert "REFUS" in lancer.journal
