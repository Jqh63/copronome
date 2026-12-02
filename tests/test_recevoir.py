"""Récepteur du pin (recevoir.sh), joué hors root dans une racine de test.

Chaque test monte un petit dépôt git local (servi à la place de GitHub par
COPRONOME_DEPOT_URL) dont les commits portent des doublures d'amorcer.sh,
d'aiguillage.sh et d'exploitation/image.py qui notent leurs appels ; le vrai
exploitation/registre.py y est recopié (liste des instances actives).
"""

import stat
import subprocess
from pathlib import Path

import pytest

DEPOT = Path(__file__).resolve().parent.parent
RECEVOIR = DEPOT / "exploitation" / "serveur" / "recevoir.sh"
DIGEST = "ab" * 32
ACTIVE = "i3f9a0c1d2e4b"
ACTIVE_NEUVE = "i5c6d7e8f9a0b"
TIR = "20261130T210000Z-42"
REGISTRE = f"""version = 1
domaine = "copro.example.org"

[[instance]]
id = "{ACTIVE}"
slug = "les-tilleuls"
nom = "Les Tilleuls"
commune = "Clermont-Ferrand"
etat = "active"

[[instance]]
id = "{ACTIVE_NEUVE}"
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

# Doublure d'amorcer.sh : vérifie le verrou hérité, pose aiguillage.sh et le code.
AMORCER = """#!/usr/bin/env bash
set -eu
R="$COPRONOME_RACINE"
ICI="$(cd "$(dirname "$0")" && pwd)"
flock -n 9 || { echo "verrou non hérité" >&2; exit 1; }
echo "amorcer $* herite=${COPRONOME_VERROU_HERITE:-}" >>"$R/trace"
[ ! -e "$ICI/ko" ] || exit 3
mkdir -p "$R/opt/copronome/serveur/code"
cp "$ICI/aiguillage.sh" "$R/opt/copronome/serveur/aiguillage.sh"
cp -r "$ICI/../../exploitation" "$R/opt/copronome/serveur/code/"
"""

# Doublure d'aiguillage.sh : note la route et l'image qu'on lui fait déployer.
AIGUILLAGE = """#!/usr/bin/env bash
set -eu
R="$(cd "$(dirname "$0")/../../.." && pwd)"
flock -n 9 || { echo "verrou non hérité" >&2; exit 1; }
image="$(cat "$COPRONOME_IMAGE_APPROUVEE")"
echo "aiguillage $SSH_ORIGINAL_COMMAND herite=$COPRONOME_VERROU_HERITE image=$image" >>"$R/trace"
[ ! -e "$R/deploiement-ko" ]
"""


def git(depot, *args):
    # git absolu, arguments du banc
    return subprocess.run(  # noqa: S603
        ["/usr/bin/git", "-C", str(depot), *args],
        check=True,
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "HOME": str(depot), "GIT_CONFIG_NOSYSTEM": "1"},
    ).stdout.strip()


@pytest.fixture
def depot(tmp_path):
    """Dépôt « GitHub » : c0 puis c1 sur main ; commit(…) en ajoute."""
    d = tmp_path / "github"
    d.mkdir()
    git(d, "init", "-q", "-b", "main")
    git(d, "config", "user.email", "banc@example.org")
    git(d, "config", "user.name", "banc")

    def ecrire(fichiers):
        for chemin, contenu in fichiers.items():
            f = d / chemin
            f.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(contenu, tuple):  # (« lien », cible)
                f.unlink(missing_ok=True)
                f.symlink_to(contenu[1])
            else:
                f.write_text(contenu)
                if chemin.endswith(".sh"):
                    f.chmod(f.stat().st_mode | stat.S_IXUSR)

    compteur = []

    def commit(fichiers=None, branche="main"):
        if branche != "main":
            git(d, "checkout", "-q", "-B", branche)
        compteur.append(1)
        ecrire(fichiers or {"note.txt": f"{len(compteur)}\n"})
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "commit")
        sha = git(d, "rev-parse", "HEAD")
        if branche != "main":
            git(d, "checkout", "-q", "main")
        return sha

    commit(
        {
            "exploitation/__init__.py": "",
            "exploitation/registre.py": (DEPOT / "exploitation/registre.py").read_text(),
            "exploitation/image.py": f"print('{DIGEST}')\n",
            "exploitation/serveur/amorcer.sh": AMORCER,
            "exploitation/serveur/aiguillage.sh": AIGUILLAGE,
        }
    )
    depot.c0 = git(d, "rev-parse", "HEAD")
    depot.c1 = commit()
    depot.commit = commit
    depot.chemin = d
    return depot


@pytest.fixture
def racine(tmp_path):
    r = tmp_path / "r"
    (r / "run/lock").mkdir(parents=True)
    (r / "etc/copronome").mkdir(parents=True)
    (r / "etc/copronome/registre.toml").write_text(REGISTRE)
    env = r / "srv/copronome/instances" / ACTIVE / "instance.env"
    env.parent.mkdir(parents=True)
    env.write_text("")
    return r


@pytest.fixture
def recevoir(tmp_path, racine, depot):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for nom, corps in {
        "logger": "exit 0\n",
        "systemd-run": f'echo "systemd-run $*" >> "{racine}/trace"\n',
    }.items():
        (bin_dir / nom).write_text(f"#!/bin/sh\n{corps}")
        (bin_dir / nom).chmod(0o755)

    def _recevoir(*args, commande=None):
        env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "COPRONOME_RACINE": str(racine),
            "COPRONOME_DEPOT_URL": str(depot.chemin),
        }
        if commande is not None:
            env["SSH_ORIGINAL_COMMAND"] = commande
        # bash absolu, script versionné du dépôt, arguments du banc
        res = subprocess.run(  # noqa: S603
            ["/bin/bash", str(RECEVOIR), *args],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        trace = racine / "trace"
        appels = trace.read_text().splitlines() if trace.exists() else []
        trace.unlink(missing_ok=True)
        return res, appels

    return _recevoir


def etat(racine, nom):
    f = racine / "var/lib/copronome-pin" / nom
    return f.read_text().strip() if f.exists() else None


def installer(racine, sha):
    (racine / "var/lib/copronome-pin").mkdir(parents=True, exist_ok=True)
    (racine / "var/lib/copronome-pin/installe").write_text(sha + "\n")


def test_tir_accepte(recevoir, racine, depot):
    installer(racine, depot.c0)
    res, appels = recevoir("--tir", depot.c1, TIR)
    assert res.returncode == 0, etat(racine, "journal")
    assert appels == [
        "amorcer --garder-cles herite=1",
        f"aiguillage deployer-instance {ACTIVE} herite=1 image={DIGEST}",
    ]  # instance active jamais déployée ignorée, suspendue ignorée
    assert etat(racine, "installe") == depot.c1
    assert etat(racine, "image") == DIGEST
    dernier = etat(racine, "dernier").split()
    assert dernier[:3] == ["ACCEPTE", TIR, depot.c1]
    assert f"{depot.c0} → {depot.c1}" in etat(racine, "dernier")
    assert f"{ACTIVE_NEUVE} jamais déployée" in etat(racine, "journal")


def test_sha_deja_installe_sans_effet(recevoir, racine, depot):
    installer(racine, depot.c1)
    res, appels = recevoir("--tir", depot.c1, TIR)
    assert res.returncode == 0
    assert appels == []
    assert etat(racine, "dernier").startswith(f"SANS_EFFET {TIR} {depot.c1}")


def refuse(res, appels, racine, motif, installe):
    assert res.returncode == 1
    dernier = etat(racine, "dernier")
    assert dernier.startswith("REFUSE"), dernier
    assert motif in dernier
    assert appels == []
    assert etat(racine, "installe") == installe
    assert etat(racine, "image") is None


def test_commit_hors_de_main_refuse(recevoir, racine, depot):
    installer(racine, depot.c1)
    branche = depot.commit({"note.txt": "piège\n"}, branche="piege")
    refuse(*recevoir("--tir", branche, TIR), racine, "inconnu", depot.c1)


def test_retour_en_arriere_refuse(recevoir, racine, depot):
    installer(racine, depot.c1)
    refuse(*recevoir("--tir", depot.c0, TIR), racine, "pas descendant", depot.c1)


def test_plancher_au_premier_tir(recevoir, racine, depot):
    # Dépôt sans le commit plancher (214cce0…) : rien n'en descend.
    refuse(*recevoir("--tir", depot.c1, TIR), racine, "pas descendant de 214cce089963", None)


@pytest.mark.parametrize(
    ("fichiers", "motif"),
    [
        ({"lien": ("lien", "/etc/shadow")}, "mode 120000"),
        ({"exploitation/serveur/casse.sh": "if then\n"}, "bash -n refuse"),
        ({"exploitation/image.py": "import sys\nsys.exit(1)\n"}, "image sha-"),
        ({"exploitation/image.py": "print('pas-un-digest')\n"}, "digest illisible"),
    ],
)
def test_commit_refuse_avant_tout_changement(recevoir, racine, depot, fichiers, motif):
    installer(racine, depot.c0)
    sha = depot.commit(fichiers)
    refuse(*recevoir("--tir", sha, TIR), racine, motif, depot.c0)


def test_echec_de_l_amorcage(recevoir, racine, depot):
    installer(racine, depot.c0)
    sha = depot.commit({"exploitation/serveur/ko": ""})
    res, appels = recevoir("--tir", sha, TIR)
    assert res.returncode == 1
    assert etat(racine, "dernier").startswith("ECHEC")
    assert appels == ["amorcer --garder-cles herite=1"]
    assert etat(racine, "installe") == depot.c0
    assert etat(racine, "image") is None


def test_echec_du_redeploiement(recevoir, racine, depot):
    installer(racine, depot.c0)
    (racine / "deploiement-ko").touch()
    res, appels = recevoir("--tir", depot.c1, TIR)
    assert res.returncode == 1
    assert "redéploiement" in etat(racine, "dernier")
    assert etat(racine, "installe") == depot.c0
    assert etat(racine, "image") is None
    # Rejouable : le même SHA repasse une fois la cause levée.
    (racine / "deploiement-ko").unlink()
    assert recevoir("--tir", depot.c1, TIR)[0].returncode == 0
    assert etat(racine, "installe") == depot.c1


def test_pin_lance_le_tir_detache(recevoir, racine, depot):
    res, appels = recevoir(commande=f"pin {depot.c1}")
    assert res.returncode == 0, res.stderr
    assert len(appels) == 1
    lance = appels[0].split()
    assert lance[:5] == ["systemd-run", "--quiet", "--collect", "--unit=copronome-pin", "--service-type=exec"]
    assert lance[5:9] == ["/bin/bash", str(RECEVOIR), "--tir", depot.c1]
    assert lance[9] in res.stdout


def test_etat_lisible(recevoir, racine, depot):
    res, _ = recevoir(commande="etat")
    assert res.returncode == 0
    assert res.stdout.splitlines() == [
        "dernier AUCUN",
        "installe aucun (plancher 214cce08996334ced63d08753f87250a733e31cd)",
        "image aucune",
    ]


@pytest.mark.parametrize(
    "commande",
    [
        "pin",
        "pin 214cce0",
        "pin " + "A" * 40,
        "pin " + "a" * 40 + " encore",
        "pin $(reboot)",
        "pin " + "a" * 40 + "; reboot",
        "pin " + "a" * 40 + "\nreboot",
        "etat encore",
        "deployer-instance i3f9a0c1d2e4b",
        "--tir " + "a" * 40,
    ],
)
def test_commandes_refusees(recevoir, commande):
    res, appels = recevoir(commande=commande)
    assert res.returncode == 2
    assert "refusé" in res.stderr
    assert appels == []


@pytest.mark.parametrize("args", [("--tir",), ("--tir", "a" * 40), ("--tir", "a" * 40, "x;y"), ("autre",)])
def test_arguments_refuses(recevoir, args):
    res, appels = recevoir(*args)
    assert res.returncode == 2
    assert appels == []


def test_arbre_du_depot_recevable():
    """Le dépôt reste « pinnable » : fichiers ordinaires, chemins simples."""
    sortie = subprocess.run(  # noqa: S603
        ["/usr/bin/git", "-C", str(DEPOT), "ls-tree", "-r", "--full-tree", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    for ligne in sortie.splitlines():
        meta, chemin = ligne.split("\t", 1)
        assert meta.split()[0] in ("100644", "100755"), ligne
        assert ".." not in chemin and not chemin.startswith('"'), ligne


# --- Lecture des sauvegardes chiffrées (ADR knowledge-base 2026-12-01) ---

HORO = "20261201T123000Z"
HORO_2 = "20261202T123000Z"


@pytest.fixture
def sauvegardes(racine):
    base = racine / "srv/copronome/sauvegardes"
    for horo in (HORO, HORO_2):
        d = base / ACTIVE / horo
        d.mkdir(parents=True)
        (d / "base.dump.age").write_bytes(b"age-base-" + horo.encode())
        (d / "fichiers.tar.age").write_bytes(b"age-fichiers")
        (d / "MANIFESTE").write_text('{"format": 1}\n')
    (base / ACTIVE / "20261203T123000Z.partiel").mkdir()
    (base / ACTIVE / "pas-un-horodatage").mkdir()
    etat_dir = racine / "var/lib/copronome-sauvegarde"
    etat_dir.mkdir(parents=True)
    (etat_dir / "dernier").write_text("2026-12-02T12:31:00Z OK 1 0 0\n")
    return base


def test_sauvegardes_liste_les_completes(recevoir, sauvegardes):
    res, appels = recevoir(commande="sauvegardes")
    assert res.returncode == 0, res.stderr
    lignes = res.stdout.splitlines()
    assert lignes[0] == "etat 2026-12-02T12:31:00Z OK 1 0 0"
    assert lignes[1].startswith("disque ") and lignes[1].endswith("%")
    assert lignes[2:] == [f"sauvegarde {ACTIVE} {HORO}", f"sauvegarde {ACTIVE} {HORO_2}"]
    assert appels == []


def test_sauvegardes_sans_aucune(recevoir, racine):
    res, _ = recevoir(commande="sauvegardes")
    assert res.returncode == 0, res.stderr
    assert res.stdout.splitlines()[0] == "etat AUCUN"
    assert len(res.stdout.splitlines()) == 2


@pytest.mark.parametrize(
    ("partie", "contenu"),
    [
        ("base", b"age-base-" + HORO.encode()),
        ("fichiers", b"age-fichiers"),
        ("manifeste", b'{"format": 1}\n'),
    ],
)
def test_sauvegarde_lit_une_partie(recevoir, sauvegardes, partie, contenu):
    res = subprocess.run(  # noqa: S603
        ["/bin/bash", str(RECEVOIR)],
        env={
            "PATH": "/usr/bin:/bin",
            "COPRONOME_RACINE": str(sauvegardes.parent.parent.parent),
            "SSH_ORIGINAL_COMMAND": f"sauvegarde {ACTIVE} {HORO} {partie}",
        },
        capture_output=True,
        timeout=30,
    )
    assert res.returncode == 0, res.stderr
    assert res.stdout == contenu


def test_lecture_sans_le_verrou_du_canal(recevoir, sauvegardes, racine):
    """Un tir en cours (verrou tenu) ne bloque pas la lecture des sauvegardes."""
    verrou = racine / "run/lock/copronome-aiguillage"
    with subprocess.Popen(["flock", str(verrou), "sleep", "20"]) as tenu:  # noqa: S603, S607
        try:
            res, _ = recevoir(commande=f"sauvegarde {ACTIVE} {HORO} manifeste")
        finally:
            tenu.kill()
    assert res.returncode == 0, res.stderr


@pytest.mark.parametrize(
    "commande",
    [
        "sauvegardes encore",
        f"sauvegarde {ACTIVE} {HORO}",
        f"sauvegarde {ACTIVE} {HORO} base encore",
        f"sauvegarde {ACTIVE} {HORO} instance",
        f"sauvegarde {ACTIVE} {HORO} env",
        f"sauvegarde {ACTIVE} 20261203T123000Z base",
        f"sauvegarde {ACTIVE} pasunhorodatage base",
        f"sauvegarde {ACTIVE} {HORO.lower()} base",
        f"sauvegarde I3F9A0C1D2E4B {HORO} base",
        f"sauvegarde i0000000000000 {HORO} base",
        f"sauvegarde .. {HORO} base",
        f"sauvegarde {ACTIVE}/.. {HORO} base",
        f"sauvegarde {ACTIVE} {HORO}/../.. base",
        f"sauvegarde {ACTIVE} {HORO} base.dump.age",
    ],
)
def test_sauvegarde_refusee(recevoir, sauvegardes, commande):
    res, appels = recevoir(commande=commande)
    assert res.returncode == 2, (commande, res.stdout, res.stderr)
    assert "refusé" in res.stderr
    assert res.stdout == ""
    assert appels == []


def test_sauvegarde_lien_symbolique_refuse(recevoir, sauvegardes, racine):
    cible = racine / "etc/copronome/registre.toml"
    lien = sauvegardes / ACTIVE / HORO / "MANIFESTE"
    lien.unlink()
    lien.symlink_to(cible)
    res, _ = recevoir(commande=f"sauvegarde {ACTIVE} {HORO} manifeste")
    assert res.returncode == 2
    assert res.stdout == ""


def test_sauvegarde_dossier_lien_refuse(recevoir, sauvegardes, racine):
    horo = "20261204T123000Z"
    (sauvegardes / ACTIVE / horo).symlink_to(racine / "srv/copronome/instances" / ACTIVE)
    res, _ = recevoir(commande="sauvegardes")
    assert f"sauvegarde {ACTIVE} {horo}" not in res.stdout
    res, _ = recevoir(commande=f"sauvegarde {ACTIVE} {horo} manifeste")
    assert res.returncode == 2
