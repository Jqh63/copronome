"""Démarrage du rôle web : arguments passés à gunicorn (faux binaire sur le PATH)."""

import stat
import subprocess
from pathlib import Path

ENTRYPOINT = Path(__file__).resolve().parent.parent / "docker" / "entrypoint.sh"


def _args_gunicorn(tmp_path):
    faux = tmp_path / "gunicorn"
    trace = tmp_path / "args"
    faux.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{trace}"\n')
    faux.chmod(faux.stat().st_mode | stat.S_IXUSR)
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin"}
    # /bin/sh absolu, script versionné du dépôt, arguments fixes
    subprocess.run(  # noqa: S603
        ["/bin/sh", str(ENTRYPOINT), "web"], env=env, check=True, timeout=10
    )
    return trace.read_text().splitlines()


def test_web_sans_socket_de_controle(tmp_path):
    # gunicorn 27 ouvre par défaut une socket de contrôle sous $HOME/.gunicorn :
    # système de fichiers en lecture seule (read_only: true) => « Control server
    # error: [Errno 30] » au journal. Personne n'utilise gunicornc : désactivée.
    assert "--no-control-socket" in _args_gunicorn(tmp_path)


def test_web_sans_journal_d_acces(tmp_path):
    # Les URL portent des jetons : aucun journal d'accès côté gunicorn.
    args = _args_gunicorn(tmp_path)
    assert not any(a.startswith("--access-logfile") for a in args)
