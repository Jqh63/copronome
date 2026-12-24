"""Restauration sur place (exploitation/restaurer_sur_place.py) : ordre et refus.

Faux `docker` et `age`, comme test_restaurer.py ; la vraie restauration sur
place est jouée par docker/essai-conteneurs.sh."""

import datetime as dt

import pytest

from exploitation import restaurer_sur_place as p
from exploitation.restaurer import EchecRestauration
from tests.test_restaurer import IID, env, faux, journal  # noqa: F401 — fixture

QUAND = dt.datetime(2026, 12, 24, 10, 0, 0, tzinfo=dt.UTC)
DATE = "20261224100000"


@pytest.fixture
def lieu(faux):  # noqa: F811
    docker = faux / "bin" / "docker"
    ajout = (
        'if a[0] == "ps":\n    print("c1\\nc2"); sys.exit(0)\n'
        'if a[0] == "stop" or a[:2] == ["volume", "create"]:\n    sys.exit(0)\n'
        'if "-i" in a and "psql" in a:\n'
        '    open(journal + ".sql", "a").write(sys.stdin.read()); sys.exit(0)\n'
    )
    repere = 'if a[:2] == ["volume", "inspect"]:'
    code = docker.read_text()
    assert repere in code
    docker.write_text(code.replace(repere, ajout + repere))
    return faux


def jouer(lieu, **autres):
    autres = {
        "COPRONOME_DB_APP_USER": f"copronome_{IID}_app",
        "COPRONOME_DB_APP_PASSWORD": "mdp-app",
    } | autres
    return p.restaurer_sur_place(lieu / "sauvegarde", lieu / "cle", env(**autres), maintenant=QUAND)


def test_met_de_cote_puis_restaure(lieu):
    base = env()["COPRONOME_DB_NAME"]
    assert jouer(lieu) == (f"{base}_avant_{DATE}", f"copronome-{IID}_media_avant_{DATE}")
    appels = journal(lieu).splitlines()
    rangs = [
        next(i for i, a in enumerate(appels) if motif in a)
        for motif in ("stop c1 c2", "-d postgres", "volume create", "cp -a", "pg_restore")
    ]
    assert rangs == sorted(rangs)
    sql = (lieu / "journal.sql").read_text()
    assert sql.startswith(f'ALTER DATABASE "{base}" RENAME TO "{base}_avant_{DATE}";')
    assert "CREATE DATABASE" in sql


def rien_touche(lieu):
    appels = journal(lieu).splitlines()
    return not [a for a in appels if a.startswith(("stop", "run", "exec", "volume create"))]


def test_sauvegarde_d_une_autre_instance_refusee(lieu):
    with pytest.raises(EchecRestauration, match="pas de"):
        jouer(lieu, COPRONOME_INSTANCE_ID="iautre0000000")
    assert rien_touche(lieu)


def test_cle_qui_n_ouvre_pas_rien_arrete(lieu, monkeypatch):
    monkeypatch.setenv("FAUX_ECHEC", "age")
    with pytest.raises(EchecRestauration, match="no identity"):
        jouer(lieu)
    assert rien_touche(lieu)


@pytest.mark.parametrize("args", [[], ["a", "b"], ["a", "b", "c", "--projet"]])
def test_usage(args, capsys):
    assert p.main(args) == 2
    assert "usage" in capsys.readouterr().err
