"""Frontal Caddy généré depuis le registre (exploitation/frontal.py), ADR § 2."""

import re
from pathlib import Path

import pytest
from django.urls import reverse

from copronome.journal import PREFIXES_A_JETON
from exploitation import frontal as f
from exploitation import registre as r

EXEMPLE = Path(__file__).resolve().parent.parent / "exploitation" / "registre.exemple.toml"


def reg(*instances):
    return r.valider({"version": 1, "domaine": "copro.example.org", "instance": list(instances)})


def inst(iid, slug, etat="active", anciens=()):
    return {"id": iid, "slug": slug, "nom": "N", "commune": "C", "etat": etat, "anciens_slugs": list(anciens)}


def blocs(conf):
    """Blocs de site : en-tête de bloc → contenu, hors options globales et extraits."""
    sortie, cle = {}, None
    for ligne in conf.splitlines():
        if ligne.endswith("{") and not ligne.startswith(("\t", "{", "(")):
            cle = ligne[:-1].strip()
            sortie[cle] = []
        elif ligne == "}":
            cle = None
        elif cle:
            sortie[cle].append(ligne.strip())
    return sortie


def test_un_bloc_par_etat():
    conf = f.generer(
        reg(
            inst("iaaaa00000001", "active-vichy", anciens=["ancien-vichy"]),
            inst("iaaaa00000002", "en-pause-vichy", etat="suspendue"),
            inst("iaaaa00000003", "partie-vichy", etat="supprimee", anciens=["tres-ancien-vichy"]),
        )
    )
    b = blocs(conf)
    assert b["active-vichy.copro.example.org"] == ["import instance copronome-iaaaa00000001"]
    assert b["ancien-vichy.copro.example.org"] == ["redir https://active-vichy.copro.example.org{uri} 308"]
    assert b["en-pause-vichy.copro.example.org"] == ['respond "Instance suspendue" 503']
    assert b["http://"] == ["abort"]
    # Une instance supprimée n'est plus servie, ni par son slug ni par ses anciens.
    assert "partie-vichy" not in conf and "tres-ancien-vichy" not in conf


def test_aucune_instance_seulement_le_refus():
    assert list(blocs(f.generer(reg()))) == ["http://"]


def test_tls_interne_en_option():
    assert "local_certs" not in f.generer(reg())
    assert "\tlocal_certs\n" in f.generer(reg(), tls_interne=True)


def test_options_de_securite():
    conf = f.generer(reg(inst("iaaaa00000001", "a-vichy")))
    assert "strict_sni_host on" in conf
    assert "admin localhost:2019" in conf
    assert "{$COPRONOME_CORPS_MAX_MO:21}MiB" in conf
    assert "reverse_proxy {args[0]}:8000" in conf


def test_un_client_lent_n_atteint_pas_l_app():
    """Le corps est gardé en entier par le frontal, à la même borne que le refus."""
    conf = f.generer(reg(inst("iaaaa00000001", "a-vichy")))
    for borne in ("{$COPRONOME_CORPS_MAX_MO:21}MiB", "256KiB"):
        assert conf.count(f"max_size {borne}\n") == conf.count(f"request_buffers {borne}\n") == 1
    assert "\t\t\tread_body 5m\n" in conf


def test_gros_corps_reserve_aux_comptes_connectes():
    """La question à l'app précède la réception, et rien d'autre n'accepte un gros corps."""
    conf = f.generer(reg(inst("iaaaa00000001", "a-vichy")))
    envoi, reste = conf.split("\thandle @envoi {\n")[1].split("\n\thandle {\n")
    assert envoi.index("uri /envoi-autorise/") < envoi.index("max_size {$COPRONOME_CORPS_MAX_MO")
    assert "COPRONOME_CORPS_MAX_MO" not in reste
    assert "\t\tpath " + " ".join(f.CHEMINS_ENVOI) + "\n" in conf


def test_pages_d_envoi_completes():
    """Un nouveau formulaire de fichier doit entrer dans CHEMINS_ENVOI, sinon 413."""
    racine = Path(__file__).resolve().parent.parent
    gabarits = {
        str(p.relative_to(racine))
        for p in racine.glob("*/templates/**/*.html")
        if "multipart/form-data" in p.read_text(encoding="utf-8")
    }
    assert gabarits == {
        "documents/templates/documents/deposer.html",
        "documents/templates/documents/remplacer.html",
        "incidents/templates/incidents/creer.html",
        "incidents/templates/incidents/signaler.html",
    }
    vraies = [
        reverse("documents:deposer"),
        reverse("documents:remplacer", args=[7]).replace("7", "*"),
        reverse("incidents:creer"),
        reverse("signalements:creer"),
    ]
    assert list(f.CHEMINS_ENVOI) == vraies


@pytest.mark.django_db
def test_envoi_autorise(client, django_user_model):
    refus = client.get(reverse("envoi_autorise"))
    assert (refus.status_code, refus["Location"]) == (302, reverse("account_login"))
    client.force_login(django_user_model.objects.create_user("a@example.org", "a@example.org"))
    assert client.get(reverse("envoi_autorise")).status_code == 204


def test_journal_masque_les_memes_prefixes_que_django():
    conf = f.generer(reg())
    ligne = next(x for x in conf.splitlines() if "request>uri regexp" in x)
    assert "/(" + "|".join(PREFIXES_A_JETON) + ")/[^?&]* /${1}/[jeton]" in ligne
    for entete in ("Referer", "Cookie", "Authorization"):
        assert f"request>headers>{entete} delete" in conf
    assert "resp_headers>Set-Cookie delete" in conf


def test_ecriture_seulement_si_change(tmp_path):
    sortie = tmp_path / "Caddyfile"
    assert f.ecrire(sortie, "a") is True
    inode = sortie.stat().st_ino
    assert f.ecrire(sortie, "a") is False
    assert sortie.stat().st_ino == inode
    assert f.ecrire(sortie, "b") is True
    assert sortie.read_text() == "b"


def test_cli(tmp_path, capsys):
    sortie = tmp_path / "Caddyfile"
    assert f.main([str(EXEMPLE), str(sortie), "--tls-interne"]) == 0
    assert "écrit (1 instance(s) active(s))" in capsys.readouterr().out
    assert "les-tilleuls-clermont.copro.example.org {" in sortie.read_text()
    assert f.main([str(EXEMPLE), str(sortie), "--tls-interne"]) == 0
    assert "inchangé" in capsys.readouterr().out
    assert f.main([str(EXEMPLE), str(tmp_path / "absent" / "Caddyfile")]) == 1
    assert f.main([str(EXEMPLE), str(sortie), "--autre"]) == 2
    assert f.main([str(EXEMPLE)]) == 2


def _filtres(conf, cible):
    """(motif, remplacement) des filtres `regexp` de Caddy sur `cible`, en Python."""
    for ligne in conf.splitlines():
        mots = ligne.split()
        if mots[:2] == [cible, "regexp"]:
            yield re.compile(mots[2]), mots[3].replace("${1}", r"\1")


# Jeton d'invitation recopié dans `?next=` par la redirection vers la
# connexion (acces/views.py) : le filtre ancré `^/…` ne le masquait ni dans
# l'URI suivante ni dans l'en-tête Location (scan du 2026-12-11, vérifié le
# 2026-12-13). Le motif reste du RE2 simple, que `re` lit à l'identique.
@pytest.mark.parametrize("cible", ["request>uri", "resp_headers>Location"])
def test_journal_masque_le_jeton_recopie_dans_next(cible):
    conf = f.generer(reg())
    filtres = list(_filtres(conf, cible))
    assert filtres, f"aucun filtre sur {cible}"
    valeur = "/compte/login/?next=/invitation/JETONSECRET123"
    for motif, remplacement in filtres:
        valeur = motif.sub(remplacement, valeur)
    assert "JETONSECRET123" not in valeur
    assert valeur == "/compte/login/?next=/invitation/[jeton]"
