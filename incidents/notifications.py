"""Mails du suivi des problèmes (panel du 2026-12-19 : sans mail, l'app ne
donne aucune raison d'y revenir ; WhatsApp et le mail, si).

`prevenir_nouveau` : un mail par compte qui peut lire le problème, l'auteur
exclu, envoyé après la validation de la transaction. Un relais en panne est
journalisé et n'empêche jamais d'enregistrer un signalement.
`recapitulatif` : le texte du récap hebdomadaire d'un compte (problèmes en
cours, relances du syndic dues, rendez-vous des 7 jours), vide s'il n'y a rien.
Une adresse par mail : les destinataires ne voient pas les adresses des autres.
"""

import datetime
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.urls import reverse
from django.utils import timezone

from acces.droits import LIRE, peut
from copro.identite import expediteur, nom_affiche, pied_de_mail, une_ligne
from incidents.models import Incident, Statut

journal = logging.getLogger(__name__)

OUVERTS = [Statut.NOUVEAU, Statut.TRANSMIS, Statut.EN_COURS]


def _lien(chemin):
    base = getattr(settings, "URL_PUBLIQUE", "") or ""
    return f"{base.rstrip('/')}{chemin}" if base else ""


def _lecteurs(incident, sauf=None):
    """Comptes actifs, avec une adresse, qui voient ce problème."""
    from incidents.views import visibles

    for utilisateur in get_user_model().objects.filter(is_active=True).prefetch_related("affectations"):
        if utilisateur == sauf or not utilisateur.email or not peut(utilisateur, LIRE, "incidents"):
            continue
        if visibles(utilisateur).filter(pk=incident.pk).exists():
            yield utilisateur


def _lieu(incident):
    morceaux = [str(incident.batiment or "Toute la copropriété")]
    if incident.partie_commune:
        morceaux.append(incident.partie_commune.nom)
    if incident.lot:
        morceaux.append(f"lot {incident.lot.numero}")
    return une_ligne(" · ".join(morceaux))


def prevenir_nouveau(incident):
    urgent = incident.priorite == Incident.Priorite.URGENTE
    sujet = (
        f"{nom_affiche()} : {'URGENT — ' if urgent else ''}nouveau problème « {une_ligne(incident.titre)} »"
    )
    lien = _lien(reverse("incidents:detail", args=[incident.pk]))
    corps = (
        f"Un problème vient d'être signalé.\n\n"
        f"{une_ligne(incident.titre)}\n"
        f"Où : {_lieu(incident)}\n"
        f"Priorité : {incident.get_priorite_display()}\n"
        + (f"\nVoir la fiche et son suivi :\n{lien}\n" if lien else "")
        + "\n"
        + pied_de_mail()
    )
    envoyes = 0
    for utilisateur in _lecteurs(incident, sauf=incident.signale_par):
        try:
            send_mail(sujet, corps, expediteur(), [utilisateur.email])
            envoyes += 1
        except Exception:
            journal.exception("mail « nouveau problème » %s non envoyé à un destinataire", incident.pk)
    return envoyes


def recapitulatif(utilisateur, aujourdhui=None):
    """Lignes du récap hebdomadaire de ce compte ; chaîne vide s'il n'y a rien."""
    from agenda.views import visibles as rendez_vous_visibles
    from incidents.views import visibles

    aujourdhui = aujourdhui or timezone.localdate()
    parties = []
    if peut(utilisateur, LIRE, "incidents"):
        ouverts = list(visibles(utilisateur).filter(statut__in=OUVERTS).order_by("cree_le"))
        urgents = [i for i in ouverts if i.priorite == Incident.Priorite.URGENTE]
        relances = [i for i in ouverts if i.relance_prevue_le and i.relance_prevue_le <= aujourdhui]
        if ouverts:
            lignes = [f"Problèmes en cours : {len(ouverts)}, dont {len(urgents)} urgent(s)."]
            for i in urgents + [i for i in ouverts if i not in urgents][: max(0, 5 - len(urgents))]:
                prefixe = "URGENT — " if i in urgents else ""
                lignes.append(f"- {prefixe}{une_ligne(i.titre)} ({i.get_statut_display().lower()})")
            parties.append("\n".join(lignes))
        if relances:
            lignes = ["Relances du syndic à faire :"]
            for i in relances:
                lignes.append(f"- {une_ligne(i.titre)} (prévue le {i.relance_prevue_le:%d/%m/%Y})")
            parties.append("\n".join(lignes))
    if peut(utilisateur, LIRE, "agenda"):
        maintenant = timezone.now()
        rdv = list(
            rendez_vous_visibles(utilisateur)
            .filter(annule=False, debut__gte=maintenant, debut__lte=maintenant + datetime.timedelta(days=7))
            .order_by("debut")
        )
        if rdv:
            lignes = ["Rendez-vous des 7 prochains jours :"]
            for r in rdv:
                lignes.append(f"- {timezone.localtime(r.debut):%d/%m à %Hh%M} : {une_ligne(r.titre)}")
            parties.append("\n".join(lignes))
    return "\n\n".join(parties)
