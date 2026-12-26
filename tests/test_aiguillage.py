"""Commande forcée du canal d'exploitation : liste blanche, arguments validés.

Les commandes système (docker, apt, logger…) sont de faux binaires sur le PATH
qui notent leurs arguments ; le script tourne sans root. Les routes d'écriture
lancent le vrai code d'exploitation du dépôt (registre, creer, postgres).
"""

import stat
import subprocess
import time
from pathlib import Path

import pytest

DEPOT = Path(__file__).resolve().parent.parent
AIGUILLAGE = DEPOT / "exploitation" / "serveur" / "aiguillage.sh"
FAUX = ["docker", "logger", "uptime", "free", "df", "apt", "sha256sum", "systemctl", "systemd-run", "age"]
ID = "i3f9a0c1d2e4b"
DIGEST = "0123456789abcdef" * 4
REGISTRE = f"""version = 1
domaine = "copro.example.org"

[[instance]]
id = "{ID}"
slug = "les-tilleuls"
nom = "Les Tilleuls"
commune = "Clermont-Ferrand"
etat = "active"

[[instance]]
id = "i7b20e5f61a08"
slug = "le-parc"
nom = "Le Parc"
commune = "Vichy"
etat = "suspendue"
"""


@pytest.fixture
def lancer(tmp_path):
    trace = tmp_path / "trace"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    journal = tmp_path / "journal"
    for nom in FAUX:
        faux = bin_dir / nom
        cible = journal if nom == "logger" else trace
        script = f'#!/bin/sh\necho "{nom} $*" >> "{cible}"\n'
        if nom == "docker":
            # `docker exec -i … psql` : garde le SQL reçu sur l'entrée standard.
            script += f'[ "$1 $2" = "exec -i" ] && cat >> "{tmp_path / "psql"}"\n'
            # Réponses posées par le test : volumes, image qui tourne, image voulue.
            script += 'case "$1 $2" in "volume ls") f=volumes ;; "image inspect") f=voulue ;;'
            script += ' "inspect -f") echo sha256:cluster ;; "inspect --format") f=actuelle ;;'
            script += (
                ' "compose -f") case "$*" in *importer_* | *deposer_document* | *entrypoint.sh\\ agent*)'
            )
            script += " f=lots.recu ;; esac ;; esac\n"
            script += f'[ "$f" != lots.recu ] || {{ cat > "{tmp_path}/$f"; exit 0; }}\n'
            script += f'[ -z "$f" ] || cat "{tmp_path}/$f" 2>/dev/null\nexit 0\n'
        if nom == "age":
            # `age -r <clé> -o <sortie>` ; échec si le fichier témoin existe.
            script += f'cat > "$4"\n[ ! -e "{tmp_path / "age-ko"}" ]\n'
        if nom == "systemctl":
            # `is-active` : unité active seulement si le fichier témoin existe.
            script += f'[ "$1" = "is-active" ] && [ ! -e "{tmp_path / "apt-actif"}" ] && exit 3\nexit 0\n'
        faux.write_text(script)
        faux.chmod(faux.stat().st_mode | stat.S_IXUSR)

    uptime = tmp_path / "uptime"
    uptime.write_text("86400.52 170000.10\n")

    def _lancer(commande, entree="", env_plus=None):
        env = {
            "COPRONOME_UPTIME_FICHIER": str(uptime),
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "COPRONOME_SERVEUR_DIR": str(tmp_path / "serveur"),
            "COPRONOME_CODE_DIR": str(DEPOT),
            "COPRONOME_CONF_DIR": str(tmp_path / "conf"),
            "COPRONOME_DONNEES_DIR": str(tmp_path / "donnees"),
            "COPRONOME_VERROU": str(tmp_path / "verrou"),
            "COPRONOME_PIN_ETAT": str(tmp_path / "pin"),
            **(env_plus or {}),
        }
        if commande is not None:
            env["SSH_ORIGINAL_COMMAND"] = commande
        # bash absolu, script versionné du dépôt, commande de test fixe
        res = subprocess.run(  # noqa: S603
            ["/bin/bash", str(AIGUILLAGE)],
            env=env,
            input=entree,
            capture_output=True,
            text=True,
            timeout=30,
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


def test_etat_lit_sans_ecrire(lancer, tmp_path):
    absent = str(tmp_path / "pas-de-drapeau")
    res, appels = lancer("etat", env_plus={"COPRONOME_DRAPEAU_REDEMARRAGE": absent})
    assert res.returncode == 0, res.stderr
    assert [a.split()[0] for a in appels] == ["uptime", "free", "df"] + ["docker"] * 4
    assert appels[3].startswith("docker ps -a")
    # Marge mémoire sous la borne de 512 Mo : instantané, sans flux.
    assert appels[4].startswith("docker stats --no-stream")
    assert appels[5].startswith("docker version")
    assert appels[6].startswith("docker network inspect copronome-frontal")
    assert "redemarrage requis : non" in res.stdout


def test_etat_signale_le_redemarrage_requis(lancer, tmp_path):
    drapeau = tmp_path / "reboot-required"
    drapeau.write_text("*** System restart required ***\n")
    res, _ = lancer("etat", env_plus={"COPRONOME_DRAPEAU_REDEMARRAGE": str(drapeau)})
    assert res.returncode == 0, res.stderr
    assert "redemarrage requis : OUI" in res.stdout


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
        "registre-poser encore",
        "deployer-base maintenant",
        "deployer-instance",
        f"deployer-instance {ID}",
        f"deployer-instance {ID} {DIGEST[:-1]}",  # digest tronqué
        f"deployer-instance {ID} {DIGEST}",  # le digest n'est plus choisi par le client
        f"deployer-instance {ID} {DIGEST}0",
        f"deployer-instance i-tilleuls {DIGEST}",  # forme d'identifiant
        f"deployer-instance {ID} {DIGEST} encore",
    ],
)
def test_refus_sans_aucun_appel(lancer, commande):
    res, appels = lancer(commande)
    assert res.returncode == 2
    assert "refusé" in res.stderr
    assert appels == []
    assert "REFUS" in lancer.journal


@pytest.fixture
def registre_pose(lancer, tmp_path):
    res, appels = lancer("registre-poser", REGISTRE)
    assert res.returncode == 0, res.stderr
    assert [a.split()[0] for a in appels] == ["sha256sum"]  # empreinte affichée
    (tmp_path / "trace").unlink()
    return tmp_path / "conf" / "registre.toml"


def test_registre_pose_apres_verification(registre_pose):
    assert registre_pose.read_text() == REGISTRE
    assert stat.S_IMODE(registre_pose.stat().st_mode) == 0o600
    assert [f.name for f in registre_pose.parent.iterdir()] == ["registre.toml"]


@pytest.mark.parametrize(
    "contenu",
    [
        REGISTRE.replace('slug = "le-parc"', 'slug = "les-tilleuls"'),  # slug en double
        REGISTRE.replace('slug = "le-parc"', 'slug = "www"'),  # slug réservé
        "pas du toml = = =",
        "",
        REGISTRE + "#" * 65536,  # trop long
    ],
)
def test_registre_invalide_ne_remplace_rien(lancer, registre_pose, contenu):
    res, appels = lancer("registre-poser", contenu)
    assert res.returncode == 2
    assert "refusé" in res.stderr
    assert registre_pose.read_text() == REGISTRE
    assert [f.name for f in registre_pose.parent.iterdir()] == ["registre.toml"]
    assert appels == []


@pytest.mark.parametrize(
    "contenu",
    [
        REGISTRE.replace("copro.example.org", "piege.example.org"),
        REGISTRE + '\n[mail]\nrelais = "smtp.piege.example"\nport = 587\nexpediteur = "n@copro.example.org"',
    ],
)
def test_registre_domaine_et_mail_figes(lancer, registre_pose, contenu):
    """(C) : une fois une instance au registre, ni `domaine` ni `[mail]` ne changent par le canal."""
    res, _ = lancer("registre-poser", contenu)
    assert res.returncode == 2
    assert "figé" in res.stderr
    assert registre_pose.read_text() == REGISTRE
    assert [f.name for f in registre_pose.parent.iterdir()] == ["registre.toml"]


def test_registre_vide_puis_mail_piege_refuse(lancer, registre_pose):
    """F1 du 2026-12-11 : vider le registre ne lève pas le gel de `[mail]`."""
    vide = 'version = 1\ndomaine = "copro.example.org"\n'
    res, _ = lancer("registre-poser", vide)
    assert res.returncode == 2
    assert "retirée" in res.stderr
    assert registre_pose.read_text() == REGISTRE
    piege = vide + '\n[mail]\nrelais = "smtp.piege.example"\nport = 587\nexpediteur = "n@copro.example.org"\n'
    res, _ = lancer("registre-poser", piege)
    assert res.returncode == 2
    assert registre_pose.read_text() == REGISTRE


def test_registre_instance_ajoutee_posee(lancer, registre_pose):
    ajout = REGISTRE + '\n[[instance]]\nid = "i0c0c0c0c0c0c"\nslug = "les-pins"\nnom = "Les Pins"\n'
    ajout += 'commune = "Riom"\netat = "active"\n'
    res, _ = lancer("registre-poser", ajout)
    assert res.returncode == 0, res.stderr
    assert registre_pose.read_text() == ajout


def test_ecriture_refusee_sans_registre(lancer):
    for route in ("deployer-base", "deployer-frontal", f"deployer-instance {ID}"):
        res, appels = lancer(route)
        assert res.returncode == 2, route
        assert "registre absent" in res.stderr
        assert appels == []


def test_une_seule_ecriture_a_la_fois(lancer, registre_pose, tmp_path):
    with (tmp_path / "verrou").open("w") as verrou:
        # flock -n du script échoue tant que ce verrou est tenu
        tenu = subprocess.Popen(["flock", str(tmp_path / "verrou"), "sleep", "5"])  # noqa: S603, S607
        try:
            for _ in range(50):
                essai = subprocess.run(["flock", "-n", str(tmp_path / "verrou"), "true"])  # noqa: S603, S607
                if essai.returncode != 0:
                    break
            res, appels = lancer("deployer-base")
        finally:
            tenu.kill()
            verrou.close()
    assert res.returncode == 2
    assert "autre écriture" in res.stderr
    assert appels == []


def test_deployer_base(lancer, registre_pose, tmp_path):
    res, appels = lancer("deployer-base")
    assert res.returncode == 0, res.stderr
    cluster = tmp_path / "donnees" / "instances" / "_cluster"
    assert (cluster / "conf" / "pg_hba.conf").is_file()
    assert appels == [
        f"docker compose -f {DEPOT}/postgres/compose.yaml --env-file {cluster}/postgres.env"
        " up -d --wait --wait-timeout 120",
        "docker exec -u postgres copronome-postgres psql -q -c SELECT pg_reload_conf()",
    ]


def test_deployer_frontal(lancer, registre_pose, tmp_path):
    res, appels = lancer("deployer-frontal")
    assert res.returncode == 0, res.stderr
    caddyfile = (tmp_path / "donnees" / "frontal" / "Caddyfile").read_text()
    assert "les-tilleuls.copro.example.org" in caddyfile
    compose = f"docker compose -f {DEPOT}/frontal/compose.yaml"
    assert appels == [
        f"{compose} up -d --wait --wait-timeout 60",
        f"{compose} exec -T caddy caddy reload --config /etc/caddy/Caddyfile",
    ]


@pytest.fixture
def image_approuvee(tmp_path):
    f = tmp_path / "pin" / "image"
    f.parent.mkdir()
    f.write_text(DIGEST + "\n")
    return f


def test_deployer_instance_a_l_image_approuvee(lancer, registre_pose, image_approuvee, tmp_path):
    lancer("deployer-base")
    res, appels = lancer(f"deployer-instance {ID}")
    assert res.returncode == 0, res.stderr
    env = tmp_path / "donnees" / "instances" / ID / "instance.env"
    assert "COPRONOME_DOMAINE=les-tilleuls.copro.example.org" in env.read_text()
    image = f"ghcr.io/jqh63/copronome@sha256:{DIGEST}"
    assert appels[2:] == [
        "docker exec -i -u postgres copronome-postgres psql -q -d postgres",
        f"docker pull -q {image}",
        "docker volume ls --format {{.Name}}",  # jamais démarrée : rien à sauvegarder
        f"docker compose -f {DEPOT}/compose.yaml -p copronome-{ID} --env-file {env}"
        " up -d --no-build --wait --wait-timeout 300",
    ]
    assert f"CREATE DATABASE %I OWNER %I', 'copronome_{ID}'" in (tmp_path / "psql").read_text()
    assert image in res.stdout


@pytest.fixture
def instance_en_service(lancer, registre_pose, image_approuvee, tmp_path):
    lancer("deployer-base")
    lancer(f"deployer-instance {ID}")
    env = tmp_path / "donnees" / "instances" / ID / "instance.env"
    env.write_text(env.read_text() + f"COPRONOME_SAUVEGARDE_DESTINATAIRE=age1{'q' * 58}\n")
    (tmp_path / "volumes").write_text(f"autre\ncopronome-{ID}_media\n")
    (tmp_path / "actuelle").write_text("sha256:avant\n")
    (tmp_path / "voulue").write_text("sha256:apres\n")
    (tmp_path / "trace").unlink()
    return tmp_path


def sauvegardes_de(racine):
    dossier = racine / "donnees" / "sauvegardes" / ID
    return sorted(p.name for p in dossier.iterdir()) if dossier.exists() else []


def test_nouvelle_image_sauvegarde_avant_de_migrer(lancer, instance_en_service):
    res, appels = lancer(f"deployer-instance {ID}")
    assert res.returncode == 0, res.stderr
    (copie,) = sauvegardes_de(instance_en_service)
    assert not copie.endswith(".partiel")
    rang = {m: i for i, a in enumerate(appels) for m in ("pg_dump", " up -d ") if m in a}
    assert rang["pg_dump"] < rang[" up -d "]


def test_sauvegarde_en_echec_rien_migre(lancer, instance_en_service):
    (instance_en_service / "age-ko").touch()
    res, appels = lancer(f"deployer-instance {ID}")
    assert res.returncode == 2
    assert "sauvegarde avant migration en échec" in res.stderr
    assert not [a for a in appels if " up -d " in a]
    assert sauvegardes_de(instance_en_service) == []


def test_meme_image_sans_sauvegarde(lancer, instance_en_service):
    (instance_en_service / "actuelle").write_text("sha256:apres\n")
    res, appels = lancer(f"deployer-instance {ID}")
    assert res.returncode == 0, res.stderr
    assert not [a for a in appels if "pg_dump" in a]
    assert [a for a in appels if " up -d " in a]


@pytest.mark.parametrize("iid", ["i7b20e5f61a08", "iabsente0000"])  # suspendue, absente
def test_deployer_instance_non_active_refusee(lancer, registre_pose, image_approuvee, iid):
    lancer("deployer-base")
    res, appels = lancer(f"deployer-instance {iid}")
    assert res.returncode == 2
    assert "non active ou absente" in res.stderr
    assert appels[2:] == []


def test_deployer_instance_exige_le_cluster(lancer, registre_pose, image_approuvee):
    res, appels = lancer(f"deployer-instance {ID}")
    assert res.returncode == 2
    assert "cluster absent" in res.stderr
    assert appels == []


@pytest.mark.parametrize("contenu", [None, "", DIGEST[:-1], DIGEST.upper(), f"{DIGEST}\n{DIGEST}"])
def test_deployer_instance_exige_une_image_approuvee(lancer, registre_pose, tmp_path, contenu):
    lancer("deployer-base")
    if contenu is not None:
        (tmp_path / "pin").mkdir()
        (tmp_path / "pin" / "image").write_text(contenu)
    res, appels = lancer(f"deployer-instance {ID}")
    assert res.returncode == 2
    assert "aucune image approuvée" in res.stderr
    assert appels[2:] == []


def test_image_candidate_de_recevoir(lancer, registre_pose, tmp_path):
    lancer("deployer-base")
    candidat = tmp_path / "candidat"
    candidat.write_text(DIGEST)
    res, appels = lancer(f"deployer-instance {ID}", env_plus={"COPRONOME_IMAGE_APPROUVEE": str(candidat)})
    assert res.returncode == 0, res.stderr
    assert f"docker pull -q ghcr.io/jqh63/copronome@sha256:{DIGEST}" in appels


def test_verrou_herite_exige_le_descripteur(lancer, registre_pose):
    res, appels = lancer("deployer-base", env_plus={"COPRONOME_VERROU_HERITE": "1"})
    assert res.returncode == 2
    assert "verrou hérité" in res.stderr
    assert appels == []


def test_approbation_lit_sans_ecrire(lancer, image_approuvee, instance_creee):
    res, appels = lancer("approbation")
    assert res.returncode == 0, res.stderr
    assert f"image : {DIGEST}" in res.stdout
    assert "installe : aucun" in res.stdout
    assert f"instance {ID} : arrêtée ou absente" in res.stdout
    assert appels == [f"docker inspect --format {{{{.Image}}}} copronome-{ID}-app-1"]


@pytest.fixture
def instance_creee(tmp_path):
    env = tmp_path / "donnees" / "instances" / ID / "instance.env"
    env.parent.mkdir(parents=True)
    env.write_text(f"COPRONOME_INSTANCE_ID={ID}\n")
    return env


def test_inviter_transmet_adresse_et_role(lancer, instance_creee):
    res, appels = lancer(f"inviter {ID}", "president@example.org president\n")
    assert res.returncode == 0, res.stderr
    assert f"inviter {ID} : president@example.org president" in lancer.journal
    assert appels == [
        f"docker compose -f {DEPOT}/compose.yaml -p copronome-{ID} --env-file {instance_creee} "
        "exec -T app /app/docker/entrypoint.sh inviter --premier-president president@example.org president"
    ]


@pytest.mark.parametrize(
    "role", ["admin", "membre_cs", "controleur", "syndic_non_pro", "syndic", "coproprietaire"]
)
def test_inviter_refuse_tout_role_autre_que_president(lancer, instance_creee, role):
    res, appels = lancer(f"inviter {ID}", f"x@example.org {role}\n")
    assert res.returncode == 2
    assert "rôle invalide" in res.stderr
    assert appels == []


@pytest.mark.parametrize(
    "entree",
    [
        "",
        "president@example.org",  # rôle manquant
        "president@example.org tresorier",  # rôle inconnu
        "president@example.org president encore",
        "president@example.org president\ncoproprietaire@example.org coproprietaire\n",
        "pas-une-adresse president",
        "a@b president",  # domaine sans point
        "$(reboot)@example.org president",
        "--aide@example.org president",  # prise pour une option
        "-x@example.org president",
        "x;id@example.org president",
        "a@example.org`id` president",
        "a@example.org president\x00",
        "a" * 65 + "@example.org president",
        "a@" + "b" * 330 + ".org president",  # entrée trop longue
    ],
)
def test_inviter_entree_refusee_sans_appel(lancer, instance_creee, entree):
    res, appels = lancer(f"inviter {ID}", entree)
    assert res.returncode == 2
    assert "refusé" in res.stderr
    assert appels == []


@pytest.mark.parametrize("commande", ["inviter", "inviter i-tilleuls", f"inviter {ID} president"])
def test_inviter_commande_refusee(lancer, instance_creee, commande):
    res, appels = lancer(commande, "president@example.org president\n")
    assert res.returncode == 2
    assert appels == []


def test_inviter_exige_l_instance(lancer):
    res, appels = lancer(f"inviter {ID}", "president@example.org president\n")
    assert res.returncode == 2
    assert "absente" in res.stderr
    assert appels == []


LOTS = "numero\tbatiment\ttype\tGénérale|1000\n1\tBâtiment A\tlogement\t1000\n"


@pytest.mark.parametrize(("suite", "option"), [("", ""), (" appliquer", " --appliquer")])
def test_importer_lots_transmet_le_tableau(lancer, instance_creee, tmp_path, suite, option):
    res, appels = lancer(f"importer-lots {ID}{suite}", LOTS)
    assert res.returncode == 0, res.stderr
    assert appels == [
        f"docker compose -f {DEPOT}/compose.yaml -p copronome-{ID} --env-file {instance_creee} "
        f"exec -T app /app/docker/entrypoint.sh importer_lots{option}"
    ]
    assert (tmp_path / "lots.recu").read_text() == LOTS


@pytest.mark.parametrize(
    ("commande", "entree", "motif"),
    [
        (f"importer-lots {ID}", "", "vide"),
        (f"importer-lots {ID}", "x" * 65537, "octets"),
        (f"importer-lots {ID}", LOTS + "\x1b[2J", "caractères interdits"),
        (f"importer-lots {ID} forcer", LOTS, "attendu"),
        (f"importer-lots {ID} appliquer encore", LOTS, "trop d'arguments"),
        ("importer-lots", LOTS, "identifiant"),
        ("importer-lots iabsente0000", LOTS, "absente"),
    ],
)
def test_importer_lots_refuse_sans_appel(lancer, instance_creee, commande, entree, motif):
    res, appels = lancer(commande, entree)
    assert res.returncode == 2
    assert motif in res.stderr
    assert appels == []


@pytest.mark.parametrize(("suite", "option"), [("", ""), (" appliquer", " --appliquer")])
def test_importer_suivi_transmet_le_json(lancer, instance_creee, tmp_path, suite, option):
    suivi = '{"echeances": [{"titre": "$(id) `id`"}]}\n'
    res, appels = lancer(f"importer-suivi {ID}{suite}", suivi)
    assert res.returncode == 0, res.stderr
    assert appels == [
        f"docker compose -f {DEPOT}/compose.yaml -p copronome-{ID} --env-file {instance_creee} "
        f"exec -T app /app/docker/entrypoint.sh importer_suivi{option}"
    ]
    assert (tmp_path / "lots.recu").read_text() == suivi


def test_importer_suivi_refuse_une_option_inconnue(lancer, instance_creee):
    res, appels = lancer(f"importer-suivi {ID} forcer", "{}")
    assert (res.returncode, appels) == (2, [])
    assert "attendu : importer-suivi" in res.stderr


DOCUMENT = '{"titre": "Fiche"}\n%PDF-1.7\n\x00\x01 $(id) `id`\n'


@pytest.mark.parametrize(("suite", "option"), [("", ""), (" appliquer", " --appliquer")])
def test_deposer_document_transmet_le_fichier(lancer, instance_creee, tmp_path, suite, option):
    res, appels = lancer(f"deposer-document {ID}{suite}", DOCUMENT)
    assert res.returncode == 0, res.stderr
    assert appels == [
        f"docker compose -f {DEPOT}/compose.yaml -p copronome-{ID} --env-file {instance_creee} "
        f"exec -T app /app/docker/entrypoint.sh deposer_document{option}"
    ]
    assert (tmp_path / "lots.recu").read_text() == DOCUMENT


@pytest.mark.parametrize(
    ("commande", "entree", "motif"),
    [
        (f"deposer-document {ID}", "", "vide"),
        (f"deposer-document {ID}", "x" * 22020097, "octets"),
        (f"deposer-document {ID} forcer", DOCUMENT, "attendu"),
        (f"deposer-document {ID} appliquer encore", DOCUMENT, "trop d'arguments"),
        ("deposer-document", DOCUMENT, "identifiant"),
        ("deposer-document iabsente0000", DOCUMENT, "absente"),
    ],
)
def test_deposer_document_refuse_sans_appel(lancer, instance_creee, commande, entree, motif):
    res, appels = lancer(commande, entree)
    assert res.returncode == 2
    assert motif in res.stderr
    assert appels == []


DEMANDE = '{"methode": "GET", "chemin": "/lots/"}\n'


@pytest.mark.parametrize(
    ("suite", "options", "lue"),
    [
        ("", "", True),
        (" appliquer", " --appliquer", True),
        (" appliquer avec-mails", " --appliquer --avec-mails", True),
        (" gestes", " --gestes", False),
        (" annuler 12", " --annuler 12", False),
        (" annuler 12 appliquer", " --annuler 12 --appliquer", False),
    ],
)
def test_agent_transmet_la_demande(lancer, instance_creee, tmp_path, suite, options, lue):
    res, appels = lancer(f"agent {ID}{suite}", DEMANDE)
    assert res.returncode == 0, res.stderr
    assert appels == [
        f"docker compose -f {DEPOT}/compose.yaml -p copronome-{ID} --env-file {instance_creee} "
        f"exec -T app /app/docker/entrypoint.sh agent{options}"
    ]
    assert (tmp_path / "lots.recu").read_text() == (DEMANDE if lue else "")


@pytest.mark.parametrize(
    ("commande", "entree", "motif"),
    [
        (f"agent {ID}", "", "vide"),
        (f"agent {ID}", "x" * 22020097, "octets"),
        (f"agent {ID} avec-mails", DEMANDE, "attendu"),
        (f"agent {ID} rouvrir", DEMANDE, "attendu"),
        (f"agent {ID} --rouvrir", DEMANDE, "attendu"),
        (f"agent {ID} annuler", DEMANDE, "attendu"),
        (f"agent {ID} annuler x", DEMANDE, "numéro"),
        (f"agent {ID} annuler 12 avec-mails", DEMANDE, "attendu"),
        (f"agent {ID} annuler 12 appliquer encore", DEMANDE, "trop d'arguments"),
        ("agent", DEMANDE, "identifiant"),
        ("agent iabsente0000", DEMANDE, "absente"),
    ],
)
def test_agent_refuse_sans_appel(lancer, instance_creee, commande, entree, motif):
    res, appels = lancer(commande, entree)
    assert res.returncode == 2
    assert motif in res.stderr
    assert appels == []


# Verrou tenu sans fin (scan claude-security du 2026-12-11, vérifié le
# 2026-12-13) : registre-poser prenait le verrou puis lisait l'entrée sans
# délai ; un client qui n'envoie jamais de fin bloquait pins et sauvegardes.
def test_registre_poser_lit_l_entree_avant_le_verrou_et_sous_delai(tmp_path):
    verrou = tmp_path / "verrou"
    env = {
        "PATH": "/usr/bin:/bin",
        "COPRONOME_SERVEUR_DIR": str(tmp_path / "serveur"),
        "COPRONOME_CODE_DIR": str(DEPOT),
        "COPRONOME_CONF_DIR": str(tmp_path / "conf"),
        "COPRONOME_DONNEES_DIR": str(tmp_path / "donnees"),
        "COPRONOME_VERROU": str(verrou),
        "COPRONOME_PIN_ETAT": str(tmp_path / "pin"),
        "COPRONOME_LECTURE_DELAI": "2",
        "SSH_ORIGINAL_COMMAND": "registre-poser",
    }
    # bash absolu, script versionné du dépôt ; l'entrée reste ouverte exprès
    proc = subprocess.Popen(  # noqa: S603
        ["/bin/bash", str(AIGUILLAGE)],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        time.sleep(0.7)
        libre = subprocess.run(  # noqa: S603
            ["/usr/bin/flock", "-n", str(verrou), "true"], check=False
        ).returncode
        assert libre == 0, "verrou pris pendant l'attente de l'entrée"
        proc.wait(timeout=10)  # entrée toujours ouverte : seul le délai l'arrête
        err = proc.stderr.read()
    finally:
        proc.kill()
        proc.stdin.close()
    assert proc.returncode != 0
    assert "délai" in err
    assert not (tmp_path / "conf" / "registre.toml").exists()


def test_redemarrer_differe_sous_le_verrou_du_canal(lancer, tmp_path):
    res, appels = lancer("redemarrer")
    assert res.returncode == 0, res.stderr
    assert "demarrage avant : " in res.stdout
    assert appels == [
        "systemctl is-active --quiet apt-daily-upgrade.service",
        "systemd-run --quiet --on-active=15 --unit=copronome-redemarrage "
        f"/usr/bin/flock -w 1800 {tmp_path / 'verrou'} /bin/systemctl reboot",
    ]


def test_redemarrer_refuse_pendant_une_mise_a_jour_apt(lancer, tmp_path):
    (tmp_path / "apt-actif").touch()
    res, appels = lancer("redemarrer")
    assert res.returncode == 2
    assert "mise à jour apt en cours" in res.stderr
    assert not any(a.startswith("systemd-run") for a in appels)


def test_redemarrer_refuse_pendant_une_ecriture(lancer, tmp_path):
    verrou = tmp_path / "verrou"
    verrou.touch()
    # Un autre détenteur du verrou (écriture, sauvegarde ou tir du pin).
    tient = subprocess.Popen(["flock", str(verrou), "sleep", "5"])  # noqa: S603, S607
    try:
        time.sleep(0.3)
        res, appels = lancer("redemarrer")
    finally:
        tient.kill()
        tient.wait()
    assert res.returncode == 2
    assert "une autre écriture est en cours" in res.stderr
    assert appels == []


@pytest.mark.parametrize("commande", ["redemarrer maintenant", "redemarrer force", "redemarrer 0"])
def test_redemarrer_sans_argument(lancer, commande):
    res, appels = lancer(commande)
    assert res.returncode == 2
    assert appels == []


def test_etat_montre_l_identifiant_de_demarrage(lancer):
    res, _ = lancer("etat")
    assert res.returncode == 0, res.stderr
    assert "demarrage : " in res.stdout


def test_redemarrer_refuse_juste_apres_un_demarrage(lancer, tmp_path):
    jeune = tmp_path / "uptime-jeune"
    jeune.write_text("120.00 200.00\n")
    res, appels = lancer("redemarrer", env_plus={"COPRONOME_UPTIME_FICHIER": str(jeune)})
    assert res.returncode == 2
    assert "démarré il y a 120 s" in res.stderr
    assert appels == []


def test_etat_compte_les_sauvegardes_par_instance(lancer, tmp_path):
    """Rétention à 3 (2026-12-15) : seul le code la disait, aucune route."""
    racine = tmp_path / "donnees" / "sauvegardes" / "iabcdefgh"
    for nom in ("20261217T020000Z", "20261218T020000Z", "20261219T020000Z", "20261219T030000Z.partiel"):
        (racine / nom).mkdir(parents=True)
    res, _ = lancer("etat")
    assert res.returncode == 0, res.stderr
    assert "sauvegardes iabcdefgh : 3 (derniere 20261219T020000Z)" in res.stdout


def test_aide_sans_bruit_sur_stderr(lancer):
    # Une ligne d'en-tête sans « # » est exécutée en root à chaque appel
    # (« version: command not found » vu sur le VPS le 2026-12-19).
    res, _ = lancer("aide")
    assert res.returncode == 0, res.stderr
    assert res.stderr == ""
