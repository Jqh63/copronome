"""Pose de l'identifiant SMTP d'une instance sur le serveur (exploitation/mail.py)."""

import stat

import pytest

from exploitation import creer as c
from exploitation import mail as m
from exploitation import registre as r

ID = "i3f9a0c1d2e4b"
INSTANCE = {"id": ID, "slug": "les-tilleuls", "nom": "Les Tilleuls", "commune": "Vichy", "etat": "active"}


def registre():
    return r.valider({"version": 1, "domaine": "copro.example.org", "instance": [INSTANCE]})


@pytest.fixture
def instance_env(tmp_path):
    reg = registre()
    c.creer(reg, reg.instances[0], tmp_path)
    return tmp_path / ID / "instance.env"


def test_pose_puis_creer_conserve(instance_env, monkeypatch, capsys):
    avant = c.lire_env(instance_env)
    monkeypatch.setattr("builtins.input", lambda _: " projet-1234 ")
    monkeypatch.setattr(m.getpass, "getpass", lambda _: "cle-0000-aaaa")
    assert m.main(["poser", str(instance_env)]) == 0
    valeurs = c.lire_env(instance_env)
    pose = {"COPRONOME_EMAIL_USER": "projet-1234", "COPRONOME_EMAIL_PASSWORD": "cle-0000-aaaa"}
    assert valeurs == avant | pose
    assert stat.S_IMODE(instance_env.stat().st_mode) == 0o600
    assert "cle-0000-aaaa" not in capsys.readouterr().out  # jamais affiché
    reg = registre()
    assert c.creer(reg, reg.instances[0], instance_env.parent.parent) == "inchangée"


@pytest.mark.parametrize("secret", ["", "a b", "a$b", "a#b", 'a"b', "a'b", "a\\b", "é"])
def test_valeur_refusee_rien_ecrit(instance_env, monkeypatch, capsys, secret):
    avant = instance_env.read_text()
    monkeypatch.setattr("builtins.input", lambda _: "projet")
    monkeypatch.setattr(m.getpass, "getpass", lambda _: secret)
    assert m.main(["poser", str(instance_env)]) == 1
    assert instance_env.read_text() == avant
    assert "rien écrit" in capsys.readouterr().err


def test_fichier_qui_n_est_pas_une_instance(tmp_path):
    autre = tmp_path / "autre.env"
    autre.write_text("X=1\n")
    with pytest.raises(m.SaisieInvalide):
        m.poser(autre, "projet", "cle")
    assert autre.read_text() == "X=1\n"


def test_usage_et_absent(tmp_path):
    assert m.main([]) == 2
    assert m.main(["poser", str(tmp_path / "absent.env")]) == 1
