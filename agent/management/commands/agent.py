"""Un geste de l'agent sur l'application, lu sur l'entrée standard.

Première ligne : la demande en JSON, puis le contenu du fichier s'il y en a un.

    {"methode": "GET", "chemin": "/echeances/"}
    {"methode": "POST", "chemin": "/agenda/nouveau/", "donnees": {"titre": "…"}}
    {"methode": "POST", "chemin": "/documents/deposer/", "donnees": {…},
     "fichier": {"champ": "fichier", "nom": "pv.pdf"}}   (sur une ligne)

Sortie : une ligne JSON (statut, redirection, messages, mails, lignes changées,
numéro du geste dans l'historique), puis la page telle que l'application la rend.
Sans --appliquer, contrôle seul : rien n'est enregistré, aucun mail ne part.

    manage.py agent [--appliquer [--avec-mails]] < demande
    manage.py agent --gestes
    manage.py agent --annuler N [--appliquer]
    manage.py agent --rouvrir      (accès retiré : geste de l'administrateur du serveur)
"""

import json
import sys

from django.core.management.base import BaseCommand, CommandError
from django.db import OperationalError
from django.utils import timezone

from agent.execution import compte_agent, executer
from historique.annulation import Refus, annuler, gestes_annules
from historique.contexte import geste
from historique.gestes import derniers

DEMANDE_MAX = 65536


def _demande(flux):
    ligne = flux.readline(DEMANDE_MAX + 1)
    if len(ligne) > DEMANDE_MAX:
        raise CommandError(f"Demande de plus de {DEMANDE_MAX} octets.")
    try:
        demande = json.loads(ligne)
    except (ValueError, RecursionError) as erreur:
        raise CommandError("Première ligne attendue : une demande JSON.") from erreur
    if not isinstance(demande, dict) or demande.keys() - {"methode", "chemin", "donnees", "fichier"}:
        raise CommandError("Attendu : methode, chemin, donnees, fichier ; rien d'autre.")
    if not all(isinstance(demande.get(c), str) for c in ("methode", "chemin")):
        raise CommandError("methode et chemin : texte attendu.")
    donnees = demande.setdefault("donnees", {})
    valeurs = donnees.values() if isinstance(donnees, dict) else [None]
    if not all(isinstance(x, str) for v in valeurs for x in (v if isinstance(v, list) else [v])):
        raise CommandError("donnees : textes ou listes de textes attendus.")
    fichier = demande.get("fichier")
    if fichier is not None:
        if (
            not isinstance(fichier, dict)
            or fichier.keys() != {"champ", "nom"}
            or not all(isinstance(v, str) and v for v in fichier.values())
        ):
            raise CommandError("fichier : champ et nom attendus.")
        fichier["contenu"] = flux.read()
    return demande


class Command(BaseCommand):
    help = "Joue un geste de l'agent, le liste ou l'annule."

    def add_arguments(self, parser):
        parser.add_argument("--appliquer", action="store_true", help="Enregistrer (sinon : contrôle seul)")
        parser.add_argument("--avec-mails", action="store_true", help="Laisser partir les mails du geste")
        parser.add_argument("--gestes", action="store_true", help="Derniers gestes")
        parser.add_argument("--annuler", type=int, metavar="N", help="Annuler le geste N")
        parser.add_argument("--rouvrir", action="store_true", help="Rendre un accès retiré")

    def handle(self, *args, appliquer, avec_mails, gestes, annuler, rouvrir, **options):
        try:
            if rouvrir:
                compte_agent(rouvrir=True)
                self.stdout.write("accès de l'agent ouvert")
            elif gestes:
                self._lister()
            elif annuler is not None:
                self._annuler(annuler, appliquer)
            else:
                self._executer(appliquer, avec_mails)
        except Refus as refus:
            raise CommandError(f"Refusé : {refus}") from refus
        except OperationalError as erreur:
            raise CommandError(
                "Base occupée par une autre écriture : rien n'a changé, à relancer."
            ) from erreur

    def _executer(self, appliquer, avec_mails):
        resultat = executer(**_demande(sys.stdin.buffer), appliquer=appliquer, avec_mails=avec_mails)
        entete = {
            "statut": resultat.statut,
            "type": resultat.type,
            "enregistre": resultat.geste is not None,
            "geste": resultat.geste,
            "redirection": resultat.redirection,
            "messages": resultat.messages,
            "mails": len(resultat.mails),
            "changements": [str(ligne) for ligne in resultat.lignes],
        }
        sortie = getattr(self.stdout, "_out", self.stdout)
        sortie = getattr(sortie, "buffer", sortie)
        sortie.write(json.dumps(entete, ensure_ascii=False).encode() + b"\n" + resultat.corps)

    def _lister(self):
        annules = gestes_annules()
        for g in derniers(acteur=compte_agent())[:50]:
            suite = ", annulé" if g["geste"] in annules else ""
            self.stdout.write(
                f"{g['numero']}  {timezone.localtime(g['le']):%d/%m/%Y %H:%M}  {g['origine']}  "
                f"{g['nombre']} ligne(s){suite}"
            )

    def _annuler(self, numero, appliquer):
        agent = compte_agent()
        with geste(agent, "agent --annuler"):
            lignes = annuler(numero, agent, appliquer, les_siens=True)
        fait = "annulé" if appliquer else "annulable (relancer avec --appliquer)"
        self.stdout.write(f"geste n° {numero} {fait} : {len(lignes)} ligne(s). Un mail parti le reste.")
