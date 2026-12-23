"""Module AG éteint (COPRONOME_MODULE_AG=0) : ni menu, ni tuile, ni route, ni admin."""

import importlib
import os
import subprocess
import sys

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from django.urls import clear_url_caches, set_urlconf

from acces.models import Role
from ag.models import AssembleeGenerale
from copronome import navigation, urls
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db


@pytest.fixture
def superutilisateur():
    return get_user_model().objects.create_superuser("admin@example.org", password="x")


@pytest.fixture
def recharger():
    """Relit urls.py sous le réglage courant, puis remet les routes d'origine."""

    def _recharger():
        importlib.reload(urls)
        clear_url_caches()
        set_urlconf(None)

    origine = list(urls.urlpatterns)
    yield _recharger
    urls.urlpatterns[:] = origine
    clear_url_caches()


@pytest.mark.parametrize("allume", [True, False])
def test_menu_tuiles_routes_et_admin_suivent_le_reglage(
    allume, settings, recharger, superutilisateur, client
):
    settings.MODULE_AG = allume
    recharger()
    president = _compte("president@example.org", Role.PRESIDENT)
    navigation_ag = [e for e in navigation.entrees_visibles(president) if e["libelle"] == "Assemblées"]
    tuiles_ag = [t for t in navigation.tuiles_visibles(president) if "assemblée" in t["titre"]]
    assert bool(navigation_ag) is allume
    assert bool(tuiles_ag) is allume
    # Anonyme : la route existante renvoie vers la connexion, la route éteinte n'existe pas.
    assert client.get("/assemblees/").status_code == (302 if allume else 404)
    requete = RequestFactory().get("/admin/")
    requete.user = superutilisateur
    assert admin.site._registry[AssembleeGenerale].has_view_permission(requete) is allume


@pytest.mark.parametrize(
    ("valeur", "debug", "attendu"),
    [(None, "0", "False"), ("0", "0", "False"), ("1", "0", "True"), (None, "1", "True")],
)
def test_eteint_par_defaut_hors_debug(valeur, debug, attendu):
    env = {k: v for k, v in os.environ.items() if not k.startswith("COPRONOME_")}
    env |= {
        "COPRONOME_DEBUG": debug,
        "COPRONOME_SECRET_KEY": "x" * 60,
        "COPRONOME_ALLOWED_HOSTS": "copro.example.org",
    }
    if valeur is not None:
        env["COPRONOME_MODULE_AG"] = valeur
    code = "from copronome import settings; print(settings.MODULE_AG)"
    lu = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)  # noqa: S603
    assert lu.stdout.strip() == attendu
