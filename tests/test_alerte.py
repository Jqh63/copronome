"""Alerte sur erreur : dit où, jamais les données ; une par heure ; ne casse rien."""

import subprocess
from pathlib import Path

import pytest
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command

from acces.models import Role
from copronome import alerte
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db
ENTRYPOINT = Path(__file__).resolve().parent.parent / "docker" / "entrypoint.sh"


@pytest.fixture(autouse=True)
def cache_vide():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def page_en_erreur(client, monkeypatch):
    def casser(*args, **kwargs):
        raise RuntimeError("secret de Mme Exemple")

    monkeypatch.setattr("copronome.views.render", casser)
    client.raise_request_exception = False
    return lambda: client.get("/aide/?jeton=abc123")


def test_page_en_erreur_previent_sans_donnee(page_en_erreur):
    _compte("president@example.org", Role.PRESIDENT)
    _compte("membre@example.org", Role.MEMBRE_CS)
    assert page_en_erreur().status_code == 500
    (message,) = mail.outbox
    assert message.to == ["president@example.org"]
    texte = message.subject + message.body
    assert "RuntimeError" in texte and "vue aide" in texte
    assert "copronome/views.py:" in texte or "tests/test_alerte.py:" in texte
    for interdit in ("secret", "Exemple", "abc123", "jeton", "/aide/"):
        assert interdit not in texte


def test_administrateur_avant_president_et_compte_inactif_exclu(page_en_erreur):
    _compte("president@example.org", Role.PRESIDENT)
    _compte("admin@example.org", Role.ADMIN)
    parti = _compte("parti@example.org", Role.ADMIN)
    parti.is_active = False
    parti.save()
    page_en_erreur()
    assert [m.to for m in mail.outbox] == [["admin@example.org"]]


def test_meme_erreur_un_seul_mail_par_heure(page_en_erreur):
    _compte("president@example.org", Role.PRESIDENT)
    page_en_erreur()
    page_en_erreur()
    assert len(mail.outbox) == 1
    assert alerte.alerter("une autre erreur")
    assert len(mail.outbox) == 2


def test_page_introuvable_ne_previent_pas(client):
    _compte("president@example.org", Role.PRESIDENT)
    assert client.get("/absente/").status_code == 404
    assert mail.outbox == []


def test_relais_en_panne_ne_casse_pas_la_reponse(page_en_erreur, settings):
    _compte("president@example.org", Role.PRESIDENT)
    settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    settings.EMAIL_HOST, settings.EMAIL_PORT = "127.0.0.1", 1  # rien n'écoute
    assert page_en_erreur().status_code == 500
    assert mail.outbox == []


def test_passe_en_echec_previent():
    _compte("president@example.org", Role.PRESIDENT)
    call_command("alerter_echec", "rappels", "purge")
    assert "rappels, purge" in mail.outbox[0].body


@pytest.mark.parametrize(("en_echec", "attendu"), [("envoyer_recap", ["recap"]), ("rien", [])])
def test_entrypoint_alerte_la_tache_en_echec(tmp_path, en_echec, attendu):
    trace = tmp_path / "trace"
    faux = tmp_path / "python"
    faux.write_text(f'#!/bin/sh\necho "$*" >> "{trace}"\n[ "$2" != "{en_echec}" ]\n')
    faux.chmod(0o755)
    sommeil = tmp_path / "sleep"  # arrête la boucle après une passe
    sommeil.write_text("#!/bin/sh\nexit 9\n")
    sommeil.chmod(0o755)
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin"}
    fini = subprocess.run(["/bin/sh", str(ENTRYPOINT), "rappels"], env=env, timeout=10, capture_output=True)  # noqa: S603
    assert fini.returncode == 9
    alertes = [ligne for ligne in trace.read_text().splitlines() if "alerter_echec" in ligne]
    assert alertes == [f"manage.py alerter_echec {t}" for t in attendu]
