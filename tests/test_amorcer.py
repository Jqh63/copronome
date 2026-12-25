"""Amorçage du serveur (amorcer.sh), joué hors root dans une racine de test.

`COPRONOME_RACINE` préfixe chaque chemin du système ; les commandes système
(apt-get, systemctl, nft, sshd, useradd, visudo…) sont de faux binaires sur le
PATH qui notent leurs arguments ; `install -o/-g` et `chown` sont neutralisés.
"""

import os
import stat
import subprocess
from pathlib import Path

import pytest

DEPOT = Path(__file__).resolve().parent.parent
AMORCER = DEPOT / "exploitation" / "serveur" / "amorcer.sh"
CLE = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFauxCanalFauxCanalFauxCanalFauxCanal canal"
CLE_PIN = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFauxPinFauxPinFauxPinFauxPinFauxP omv"
NOTES = ["apt-get", "systemctl", "nft", "iptables", "sshd", "useradd", "passwd", "docker"]

FAUX_SPECIAUX = {
    # id -u ⇒ 0 (root) ; id <compte> ⇒ existe si son dossier existe.
    "id": '[ "$1" = -u ] && { echo 0; exit 0; }\n[ -d "$RACINE/home/$1" ]\n',
    "getent": 'echo "$2:x:1000:1000::$RACINE/home/$2:/bin/bash"\n',
    "useradd": 'eval "n=\\${$#}"\nmkdir -p "$RACINE/home/$n"\n',
    "swapon": "echo /swapfile\n",
    "visudo": '[ ! -e "$RACINE/visudo-ko" ]\n',
    "chown": "exit 0\n",
    # install sans -o/-g (le banc ne tourne pas en root).
    "install": (
        'a=(); while [ $# -gt 0 ]; do case "$1" in -o|-g) shift 2;; '
        '*) a+=("$1"); shift;; esac; done; exec /usr/bin/install "${a[@]}"\n'
    ),
}


@pytest.fixture
def racine(tmp_path):
    r = tmp_path / "r"
    for d in ["etc/ssh/sshd_config.d", "etc/apt/apt.conf.d", "etc/sudoers.d", "run/lock"]:
        (r / d).mkdir(parents=True)
    (r / "etc/os-release").write_text("ID=debian\nVERSION_CODENAME=trixie\n")
    admin = r / "home/admin/.ssh"
    admin.mkdir(parents=True)
    (admin / "authorized_keys").write_text("ssh-ed25519 AAAAadmin admin\n")
    (tmp_path / "canal.pub").write_text(CLE + "\n")
    (tmp_path / "pin.pub").write_text(CLE_PIN + "\n")
    return r


@pytest.fixture
def amorcer(tmp_path, racine):
    trace = tmp_path / "trace"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for nom in [*NOTES, *FAUX_SPECIAUX]:
        corps = f'echo "{nom} $*" >> "{trace}"\n' if nom in NOTES else ""
        corps += FAUX_SPECIAUX.get(nom, "exit 0\n")
        faux = bin_dir / nom
        faux.write_text(f'#!/bin/bash\nRACINE="{racine}"\n{corps}')
        faux.chmod(faux.stat().st_mode | stat.S_IXUSR)

    def _amorcer(*args, env_plus=None, enveloppe=None):
        env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "COPRONOME_RACINE": str(racine),
            "SUDO_USER": "admin",
            **(env_plus or {}),
        }
        # bash absolu, script versionné du dépôt, arguments du banc
        res = subprocess.run(  # noqa: S603
            ["/bin/bash", "-c", enveloppe or 'exec /bin/bash "$0" "$@"', str(AMORCER), *args],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            cwd=tmp_path,
        )
        appels = trace.read_text().splitlines() if trace.exists() else []
        if trace.exists():
            trace.unlink()
        return res, appels

    return _amorcer


def lire(racine, chemin):
    return (racine / chemin).read_text()


def test_premier_amorcage_pose_le_canal(amorcer, racine):
    res, appels = amorcer("canal.pub")
    assert res.returncode == 0, res.stderr
    serveur = racine / "opt/copronome/serveur"
    assert (serveur / "aiguillage.sh").read_bytes() == (AMORCER.parent / "aiguillage.sh").read_bytes()
    assert (serveur / "code/exploitation/registre.py").is_file()
    assert (serveur / "code/compose.yaml").is_file()
    assert (serveur / "code/comptabilite/compose.yaml").is_file()
    assert (serveur / "code/comptabilite/image").is_file()
    cles = lire(racine, "home/deploiement/.ssh/authorized_keys")
    assert cles == f'restrict,command="sudo -n {serveur}/aiguillage.sh" {CLE}\n'
    assert f"deploiement ALL=(root) NOPASSWD: {serveur}/aiguillage.sh" in lire(
        racine, "etc/sudoers.d/copronome-deploiement"
    )
    assert "systemctl reload ssh" in appels
    assert any(a.startswith("apt-get install") for a in appels)


@pytest.mark.parametrize(
    ("args", "env_plus", "motif"),
    [
        ((), None, "usage"),
        (("canal.pub",), {"SUDO_USER": ""}, "compte d'administration"),
        (("canal.pub",), {"SUDO_USER": "root"}, "compte d'administration"),
        (("absent.pub",), None, ""),
    ],
)
def test_refus_avant_tout_changement(amorcer, racine, args, env_plus, motif):
    res, appels = amorcer(*args, env_plus=env_plus)
    assert res.returncode != 0
    assert motif in res.stderr
    assert appels == []
    assert not (racine / "opt").exists()


def test_refus_si_l_administrateur_n_a_pas_de_cle(amorcer, racine):
    (racine / "home/admin/.ssh/authorized_keys").write_text("")
    res, appels = amorcer("canal.pub")
    assert res.returncode != 0
    assert "pas de clé SSH" in res.stderr
    assert appels == []


def test_cle_du_canal_invalide_refusee(amorcer, tmp_path):
    (tmp_path / "canal.pub").write_text("ssh-rsa AAAA x\n")
    res, appels = amorcer("canal.pub")
    assert res.returncode != 0
    assert "ssh-ed25519 attendue" in res.stderr
    assert appels == []


def test_rejouable(amorcer, racine):
    assert amorcer("canal.pub")[0].returncode == 0
    res, _ = amorcer("canal.pub")
    assert res.returncode == 0, res.stderr
    assert sorted(os.listdir(racine / "opt/copronome/serveur")) == [
        "aiguillage.sh",
        "code",
        "sauvegarde-quotidienne.sh",
    ]


# --- ADR 2026-11-30 (VPS par ack OMV) : compte d'approbation, --garder-cles,
# préparer puis basculer, verrou du canal.


def test_compte_d_approbation_pose_avec_sa_cle(amorcer, racine):
    res, _ = amorcer("canal.pub", "pin.pub")
    assert res.returncode == 0, res.stderr
    recevoir = racine / "opt/copronome/pin/recevoir.sh"
    assert recevoir.read_bytes() == (AMORCER.parent / "recevoir.sh").read_bytes()
    cles = lire(racine, "home/approbation/.ssh/authorized_keys")
    assert cles == f'restrict,command="sudo -n {recevoir}" {CLE_PIN}\n'
    sudoers = lire(racine, "etc/sudoers.d/copronome-approbation")
    assert f'approbation ALL=(root) NOPASSWD: {recevoir} ""' in sudoers
    # La clé du canal n'a aucun droit sur le récepteur, et inversement.
    assert "recevoir" not in lire(racine, "etc/sudoers.d/copronome-deploiement")
    assert CLE_PIN not in lire(racine, "home/deploiement/.ssh/authorized_keys")
    # Récepteur et état hors du dossier que lit la route `empreintes`.
    assert sorted(os.listdir(racine / "opt/copronome/serveur")) == [
        "aiguillage.sh",
        "code",
        "sauvegarde-quotidienne.sh",
    ]
    assert (racine / "var/lib/copronome-pin").is_dir()


def test_cle_d_approbation_invalide_refusee(amorcer, racine, tmp_path):
    (tmp_path / "pin.pub").write_text(CLE + "\n" + CLE_PIN + "\n")
    res, appels = amorcer("canal.pub", "pin.pub")
    assert res.returncode != 0
    assert "une seule clé" in res.stderr
    assert appels == []


def test_sans_cle_d_approbation_le_compte_est_desactive(amorcer, racine):
    assert amorcer("canal.pub", "pin.pub")[0].returncode == 0
    res, _ = amorcer("canal.pub")
    assert res.returncode == 0, res.stderr
    assert lire(racine, "home/approbation/.ssh/authorized_keys") == ""
    assert not (racine / "etc/sudoers.d/copronome-approbation").exists()
    assert "désactivé" in res.stdout


def test_garder_cles_rejoue_sans_argument_ni_sudo_user(amorcer, racine):
    assert amorcer("canal.pub", "pin.pub")[0].returncode == 0
    avant = {c: lire(racine, f"home/{c}/.ssh/authorized_keys") for c in ["deploiement", "approbation"]}
    (racine / "opt/copronome/serveur/code/vieux.py").write_text("")
    res, appels = amorcer("--garder-cles", env_plus={"SUDO_USER": ""})
    assert res.returncode == 0, res.stderr
    for compte, contenu in avant.items():
        assert lire(racine, f"home/{compte}/.ssh/authorized_keys") == contenu
    assert not (racine / "opt/copronome/serveur/code/vieux.py").exists()
    assert any(a.startswith("apt-get install") for a in appels)


def test_garder_cles_refuse_sans_amorcage_prealable(amorcer, racine):
    res, appels = amorcer("--garder-cles")
    assert res.returncode != 0
    assert "--garder-cles" in res.stderr
    assert appels == []


def test_rien_ne_change_si_la_preparation_echoue(amorcer, racine):
    assert amorcer("canal.pub", "pin.pub")[0].returncode == 0
    serveur = racine / "opt/copronome/serveur"
    (serveur / "aiguillage.sh").write_text("ancien\n")
    (racine / "visudo-ko").touch()
    res, appels = amorcer("canal.pub", "pin.pub")
    assert res.returncode != 0
    assert "sudoers invalide" in res.stderr
    assert appels == []  # ni paquet, ni pare-feu, ni sshd
    assert (serveur / "aiguillage.sh").read_text() == "ancien\n"
    assert sorted(os.listdir(racine / "opt/copronome")) == ["pin", "serveur"]


def test_bascule_ne_laisse_rien_a_cote(amorcer, racine):
    assert amorcer("canal.pub", "pin.pub")[0].returncode == 0
    assert amorcer("canal.pub", "pin.pub")[0].returncode == 0
    assert sorted(os.listdir(racine / "opt/copronome")) == ["pin", "serveur"]
    assert sorted(os.listdir(racine / "opt/copronome/pin")) == ["recevoir.sh"]


def test_verrou_herite_exige_le_descripteur(amorcer, racine):
    assert amorcer("canal.pub", "pin.pub")[0].returncode == 0
    res, appels = amorcer("--garder-cles", env_plus={"COPRONOME_VERROU_HERITE": "1", "SUDO_USER": ""})
    assert res.returncode != 0
    assert "verrou" in res.stderr
    assert appels == []


def test_verrou_herite_tenu_par_le_parent(amorcer, racine):
    assert amorcer("canal.pub", "pin.pub")[0].returncode == 0
    verrou = racine / "run/lock/copronome-aiguillage"
    # Le parent tient le verrou sur le descripteur 9, comme recevoir.sh.
    res, _ = amorcer(
        "--garder-cles",
        env_plus={"COPRONOME_VERROU_HERITE": "1", "SUDO_USER": ""},
        enveloppe=f'exec 9>"{verrou}"; flock -n 9 && exec /bin/bash "$0" "$@"',
    )
    assert res.returncode == 0, res.stderr


def test_amorcage_manuel_attend_l_ecriture_en_cours(amorcer, racine):
    import fcntl

    fd = os.open(racine / "run/lock/copronome-aiguillage", os.O_WRONLY | os.O_CREAT)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        res, appels = amorcer("canal.pub", "pin.pub", env_plus={"COPRONOME_VERROU_ATTENTE": "1"})
    finally:
        os.close(fd)
    assert res.returncode != 0
    assert "écriture du canal" in res.stderr
    assert appels == []


def test_pose_la_sauvegarde_quotidienne(amorcer, racine):
    res, appels = amorcer("canal.pub")
    assert res.returncode == 0, res.stderr
    serveur = racine / "opt/copronome/serveur"
    script = serveur / "sauvegarde-quotidienne.sh"
    assert script.read_bytes() == (AMORCER.parent / "sauvegarde-quotidienne.sh").read_bytes()
    assert script.stat().st_mode & 0o777 == 0o755
    for u in ("copronome-sauvegarde.service", "copronome-sauvegarde.timer"):
        assert lire(racine, f"etc/systemd/system/{u}") == (AMORCER.parent / u).read_text()
    assert "ExecStart=/opt/copronome/serveur/sauvegarde-quotidienne.sh" in lire(
        racine, "etc/systemd/system/copronome-sauvegarde.service"
    )
    assert "systemctl enable -q --now copronome-sauvegarde.timer" in appels
    assert appels.index("systemctl daemon-reload") < appels.index(
        "systemctl enable -q --now copronome-sauvegarde.timer"
    )
