"""Essai de comptabilité (Diacamma Syndic) : ce qui tourne dans son conteneur.

gerer.py charger   lit sur l'entrée standard le mot de passe de « admin » (une ligne) puis une
                   archive Diacamma (.lbkf), et prépare une instance neuve dans /srv/essai.
gerer.py web       sert l'instance préparée ; refuse si `charger` n'est pas allé au bout.

Pourquoi ces contrôles : la restauration de Diacamma évalue comme du code le fichier `target` de
l'archive, crée d'abord un compte admin/admin, et finit sans erreur sur une archive vide. Ici
l'archive est vérifiée avant, et l'instance ne devient servable (fichier PRETE) qu'après avoir
fermé les autres comptes et prouvé qu'admin/admin est refusé.
"""

import ast
import os
import subprocess
import sys
import tarfile
from pathlib import Path

RACINE = Path(os.environ.get("ESSAI_RACINE", "/srv/essai"))
PRETE = RACINE / "PRETE"
PORT = 8123
CLAIR_MAX = 200 * 1024 * 1024  # archive décompressée ; le jeu d'essai en fait 10
FICHIERS_MAX = 5000
MODULES = (
    "lucterios.contacts,lucterios.documents,lucterios.mailing,"
    "diacamma.accounting,diacamma.payoff,diacamma.condominium"
)


def verifier_archive(chemin):
    """Fichiers et dossiers ordinaires, chemins relatifs, taille bornée, `target` = données seules."""
    total = 0
    noms = set()
    with tarfile.open(chemin, "r:gz") as tar:
        for membre in tar:
            parties = Path(membre.name).parts
            # Forme canonique exigée : « ./target » échapperait au contrôle de `target`.
            if membre.name.startswith("/") or ".." in parties or membre.name != "/".join(parties):
                raise ValueError("chemin hors de l'archive ou détourné")
            if not (membre.isreg() or membre.isdir()):
                raise ValueError("lien ou fichier spécial")
            if membre.name in noms:
                raise ValueError("fichier en double")
            total += membre.size
            noms.add(membre.name)
            if total > CLAIR_MAX or len(noms) > FICHIERS_MAX:
                raise ValueError("archive trop grosse une fois ouverte")
            if membre.name == "target":
                if membre.size > 65536:
                    raise ValueError("liste des migrations trop grosse")
                cible = ast.literal_eval(tar.extractfile(membre).read().decode())
                if not isinstance(cible, list):
                    raise ValueError("liste des migrations illisible")
    if not {"dump.json", "target"} <= noms:
        raise ValueError("ce n'est pas une archive Diacamma")


def admin(*args):
    # Outil de l'éditeur, arguments fixes.
    res = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "lucterios.install.lucterios_admin", "-i", str(RACINE), *args],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        # Dernières lignes seulement ; sur l'erreur standard, relue par l'exploitant.
        sys.exit("échec de Diacamma :\n" + "\n".join((res.stdout + res.stderr).splitlines()[-15:]))


def finaliser(mot_de_passe):
    """Un seul compte ouvert, sessions vidées, soldes par numéro de compte (aucun nom)."""
    os.environ["DJANGO_SETTINGS_MODULE"] = "essai.settings"
    sys.path.insert(0, str(RACINE))
    import django

    django.setup()
    from diacamma.accounting.models import EntryLineAccount
    from diacamma.condominium.models import Owner
    from django.contrib.auth import authenticate
    from django.contrib.sessions.models import Session
    from django.db.models import Sum
    from lucterios.CORE.models import LucteriosUser

    # Restauration muette sur échec : sans copropriétaire, rien n'a été chargé.
    if not Owner.objects.exists():
        sys.exit("archive sans copropriétaire : rien n'a été chargé")
    LucteriosUser.objects.exclude(username="admin").update(is_active=False)
    compte = LucteriosUser.objects.get(username="admin")
    compte.is_active = True
    compte.set_password(mot_de_passe)
    compte.save()
    Session.objects.all().delete()
    if authenticate(username="admin", password="admin") is not None:  # noqa: S106
        sys.exit("admin/admin encore accepté : instance refusée")
    if authenticate(username="admin", password=mot_de_passe) is None:
        sys.exit("mot de passe non pris en compte : instance refusée")
    soldes = EntryLineAccount.objects.values("account__code").annotate(s=Sum("amount"))
    for ligne in soldes.order_by("account__code"):
        print(f"compte {ligne['account__code']} : {round(ligne['s'], 2) + 0.0:.2f}")
    print(f"copropriétaires : {Owner.objects.count()}")


def charger():
    if any(RACINE.iterdir()):
        sys.exit("dossier non vide : une instance se prépare toujours dans un dossier neuf")
    entree = sys.stdin.buffer
    mot_de_passe = entree.readline(200).decode("ascii").strip()
    if len(mot_de_passe) < 32:
        sys.exit("mot de passe absent ou trop court")
    archive = RACINE / "archive.lbkf"
    with archive.open("wb") as f:
        while bloc := entree.read(1 << 20):
            f.write(bloc)
    try:
        verifier_archive(archive)
    except (ValueError, SyntaxError, tarfile.TarError, OSError, EOFError) as e:
        sys.exit(f"archive refusée : {e}")
    admin("add", "-n", "essai", "-p", "diacamma.syndic", "-d", "sqlite", "-m", MODULES, "-e", "DEBUG=False")
    admin("restore", "-n", "essai", "-f", str(archive))
    archive.unlink()
    finaliser(mot_de_passe)
    PRETE.touch()


def web():
    if not PRETE.exists():
        sys.exit("aucun jeu chargé")
    os.environ["DJANGO_SETTINGS_MODULE"] = "essai.settings"
    sys.path.insert(0, str(RACINE))
    os.chdir(RACINE)
    import waitress
    from django.contrib.staticfiles.handlers import StaticFilesHandler
    from lucterios.framework.wsgi import application

    # Hors débogage, Django ne sert plus les images de l'interface : ce module, si.
    waitress.serve(StaticFilesHandler(application), host=os.environ.get("ESSAI_ECOUTE", "0.0.0.0"), port=PORT)  # noqa: S104


if __name__ == "__main__":
    actions = {"charger": charger, "web": web}
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        sys.exit("usage : gerer.py charger | web")
    actions[sys.argv[1]]()
