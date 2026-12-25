"""Suivi des envois : qui a reçu la convocation et le procès-verbal, quand, avec
quelle preuve.

Loi n° 65-557 du 10 juillet 1965, art. 17-1 A, 23, 42 et 42-1 ; décret n° 67-223
du 17 mars 1967, art. 9, 18, 64, 64-1, 64-3 et 65 ; code de procédure civile,
art. 641 et 642. Lus sur Légifrance le 2026-12-25.

L'application n'envoie rien : elle garde la trace d'envois faits par ailleurs.
Chaque titulaire d'un lot est suivi (indivisaires, usufruitier et
nu-propriétaire) : c'est plus que l'envoi au seul mandataire commun, jamais
moins. Non couvert : la notification au représentant légal d'une société
d'attribution (loi, art. 23, al. 1 ; décret, art. 18).
"""

import datetime
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from acces.droits import LIRE, peut
from ag import seance
from ag.convocation import date_limite_envoi
from ag.models import AssembleeGenerale, Envoi, Majorite, Votant, Vote
from audit.models import Action, journaliser
from copro.models import Detention, Personne
from documents.models import Document
from echeances.models import ajouter_mois

Nature, Moyen = Envoi.Nature, Envoi.Moyen
UN_JOUR = datetime.timedelta(days=1)

# Décret, art. 64-3 : la remise contre récépissé ou émargement vaut pour les
# convocations ; il ne cite pas le procès-verbal.
MOYENS = {
    Nature.CONVOCATION: (Moyen.ELECTRONIQUE, Moyen.POSTAL, Moyen.MAIN_PROPRE),
    Nature.PROCES_VERBAL: (Moyen.ELECTRONIQUE, Moyen.POSTAL),
}


@dataclass
class Destinataire:
    personne: Personne
    lots: list = field(default_factory=list)
    raisons: list = field(default_factory=list)  # procès-verbal : pourquoi l'envoi est dû
    requis: bool = True
    envoi: Envoi | None = None
    tardif: bool = False
    contestable_jusquau: datetime.date | None = None


def limite_notification_pv(date_assemblee):
    """Loi, art. 42, al. 2 : un mois à compter de la tenue de l'assemblée."""
    return ajouter_mois(date_assemblee, 1)


def fin_de_contestation(notifie_le):
    """Loi, art. 42, al. 2 : deux mois. Le délai part du lendemain de la
    présentation (décret, art. 64 et 64-1) et finit le jour de même quantième
    (CPC, art. 641), reporté du week-end au lundi (art. 642). Les jours fériés
    ne sont pas connus ici : l'écran le dit."""
    fin = ajouter_mois(notifie_le + UN_JOUR, 2)
    while fin.weekday() >= 5:
        fin += UN_JOUR
    return fin


def _titulaires(date):
    """{personne: numéros de ses lots} à cette date."""
    sortie = {}
    for detention in Detention.objects.actives(date).select_related("personne", "lot"):
        lots = sortie.setdefault(detention.personne, [])
        if detention.lot.numero not in lots:
            lots.append(detention.lot.numero)
    return sortie


def _raisons(votant, resolutions):
    """Pourquoi le procès-verbal est dû à ce votant : opposant ou défaillant
    (loi, art. 42, al. 2). La loi ne définit pas ces mots ; les cas ajoutés par
    prudence (« pour » une décision rejetée, rien de coché) coûtent un envoi,
    leur oubli laisserait la décision contestable."""
    if not votant.participe:
        return ["absent"]
    sortie = []
    for resolution in resolutions:
        if resolution.majorite == Majorite.SANS_VOTE or not resolution.tour_final:
            continue
        ou = f"résolution n° {resolution.numero}"
        vote = resolution.votes_finals.get(votant.pk)
        if vote is None:
            sortie.append(f"n'a pas voté la {ou}")
        elif vote.sens == Vote.Sens.VIDE:
            sortie.append(f"n'a rien coché pour la {ou}")
        elif resolution.amendee and vote.par_correspondance and vote.sens == Vote.Sens.POUR:
            sortie.append(f"compté absent pour la {ou}, modifiée en séance")  # loi, art. 17-1 A
        elif vote.sens == Vote.Sens.CONTRE and resolution.tour_final.adoptee:
            sortie.append(f"a voté contre la {ou}, adoptée")
        elif vote.sens == Vote.Sens.POUR and not resolution.tour_final.adoptee:
            sortie.append(f"a voté pour la {ou}, rejetée")
    return sortie


def _destinataires_pv(assemblee):
    resolutions = assemblee.ordre_du_jour()
    for resolution in resolutions:
        tours = seance.resultats(resolution)
        resolution.tour_final = tours[-1] if tours else None
        resolution.votes_finals = (
            {v.votant_id: v for v in resolution.votes.filter(tour=tours[-1].tour)} if tours else {}
        )
    par_personne = {}
    for votant in assemblee.votants.prefetch_related("personnes"):
        raisons = _raisons(votant, resolutions)
        for personne in votant.personnes.all():
            destinataire = par_personne.setdefault(personne.pk, Destinataire(personne, requis=False))
            destinataire.lots += [n for n in votant.lots.split(", ") if n not in destinataire.lots]
            destinataire.raisons += [r for r in raisons if r not in destinataire.raisons]
            destinataire.requis = destinataire.requis or bool(raisons)
    return par_personne


def destinataires(assemblee, nature):
    """À qui l'envoi est dû ou a été fait, par nom. La convocation suit les
    propriétaires du jour (de l'assemblée, une fois passée) : l'acheteur d'un
    lot vendu entre-temps apparaît donc comme pas encore convoqué."""
    if nature == Nature.CONVOCATION:
        jour = min(timezone.localdate(), assemblee.date) if assemblee.date else timezone.localdate()
        par_personne = {p.pk: Destinataire(p, lots) for p, lots in _titulaires(jour).items()}
    else:
        par_personne = _destinataires_pv(assemblee)
    for envoi in assemblee.envois.filter(nature=nature).select_related("personne", "preuve"):
        destinataire = par_personne.setdefault(envoi.personne_id, Destinataire(envoi.personne, requis=False))
        destinataire.envoi = envoi
        if envoi.notifie_le and nature == Nature.PROCES_VERBAL:
            destinataire.contestable_jusquau = fin_de_contestation(envoi.notifie_le)
        if envoi.notifie_le and assemblee.date:
            limite = (
                date_limite_envoi(assemblee.date)
                if nature == Nature.CONVOCATION
                else limite_notification_pv(assemblee.date)
            )
            destinataire.tardif = envoi.notifie_le > limite
    return sorted(par_personne.values(), key=lambda d: (d.personne.nom, d.personne.prenom, d.personne.pk))


def votants_sans_fiche(assemblee):
    """Feuilles faites avant ce suivi : leurs noms ne mènent à aucune fiche."""
    return list(Votant.objects.filter(assemblee=assemblee, personnes__isnull=True))


def obstacle(assemblee, nature):
    """Pourquoi aucun envoi ne peut encore être noté, ou None."""
    if assemblee.date is None:
        return "Fixez d'abord la date de l'assemblée : elle donne la date limite d'envoi."
    if nature == Nature.PROCES_VERBAL and not assemblee.close_le:
        return "Clôturez d'abord l'assemblée : le procès-verbal envoyé ne doit plus changer."
    return None


def _verrouiller(assemblee):
    # Pas `ag.models.verrouiller` : le procès-verbal part après la clôture, et
    # une preuve de convocation peut revenir après elle.
    return AssembleeGenerale.objects.select_for_update().get(pk=assemblee.pk)


def _controler(envoi, acteur, preuve_deja_notee=None):
    """Règles d'un envoi, sous le verrou de l'assemblée."""
    assemblee, nature = envoi.assemblee, envoi.nature
    if envoi.moyen not in MOYENS[nature]:
        raise ValidationError(
            {"moyen": "Le procès-verbal ne se remet pas en main propre (décret, art. 64-3)."}
        )
    if envoi.moyen == Moyen.MAIN_PROPRE:
        envoi.notifie_le = envoi.envoye_le
    aujourdhui = timezone.localdate()
    if envoi.envoye_le > aujourdhui:
        raise ValidationError({"envoye_le": "Notez l'envoi une fois fait : cette date est à venir."})
    if envoi.notifie_le and envoi.notifie_le > aujourdhui:
        raise ValidationError({"notifie_le": "Cette date est à venir."})
    if envoi.notifie_le and envoi.notifie_le < envoi.envoye_le:
        raise ValidationError({"notifie_le": "La présentation ne peut pas précéder l'envoi."})
    if nature == Nature.CONVOCATION and envoi.envoye_le > assemblee.date:
        raise ValidationError({"envoye_le": "L'assemblée a déjà eu lieu à cette date."})
    if nature == Nature.PROCES_VERBAL and envoi.envoye_le < assemblee.date:
        raise ValidationError({"envoye_le": "L'assemblée n'avait pas encore eu lieu à cette date."})
    if envoi.preuve_id and envoi.preuve_id != preuve_deja_notee:
        # Relu sous verrou : le document a pu être retiré, ou caché à ce compte,
        # depuis l'affichage de la liste.
        preuve = Document.objects.select_for_update().get(pk=envoi.preuve_id)
        if preuve.retire_le or not peut(acteur, LIRE, "documents", preuve):
            raise ValidationError({"preuve": "Ce document n'est plus disponible : choisissez-en un autre."})


@transaction.atomic
def noter(assemblee, nature, personnes, valeurs, acteur):
    """Note le même envoi pour plusieurs personnes ; tout ou rien."""
    assemblee = _verrouiller(assemblee)
    raison = obstacle(assemblee, nature)
    if raison:
        raise ValidationError(raison)
    attendus = {d.personne.pk: d for d in destinataires(assemblee, nature)}
    choisies = {p.pk for p in personnes}
    if not choisies:
        raise ValidationError("Cochez au moins une personne.")
    if not choisies <= set(attendus):
        raise ValidationError("La liste des copropriétaires a changé : vérifiez-la, puis recommencez.")
    if any(attendus[pk].envoi for pk in choisies):
        raise ValidationError("Un envoi est déjà noté pour l'une de ces personnes : rouvrez la page.")
    for pk in sorted(choisies):
        envoi = Envoi(assemblee=assemblee, nature=nature, personne_id=pk, **valeurs)
        _controler(envoi, acteur)
        envoi.save()
    # Le journal ne s'efface jamais : des numéros de fiche, pas des noms.
    journaliser(
        Action.AG_ENVOIS_NOTES,
        acteur,
        assemblee,
        nature=str(nature),
        moyen=str(valeurs["moyen"]),
        envoye_le=valeurs["envoye_le"].isoformat(),
        personnes=sorted(choisies),
    )
    return len(choisies)


@transaction.atomic
def modifier(envoi, valeurs, acteur):
    assemblee = _verrouiller(envoi.assemblee)
    envoi = Envoi.objects.filter(pk=envoi.pk).first()
    if envoi is None:
        raise ValidationError("Cet envoi vient d'être effacé.")
    raison = obstacle(assemblee, envoi.nature)  # la date a pu être retirée depuis
    if raison:
        raise ValidationError(raison)
    envoi.assemblee = assemblee
    preuve_deja_notee = envoi.preuve_id
    for champ, valeur in valeurs.items():
        setattr(envoi, champ, valeur)
    _controler(envoi, acteur, preuve_deja_notee)
    envoi.save()
    journaliser(
        Action.AG_ENVOI_MODIFIE,
        acteur,
        assemblee,
        nature=envoi.nature,
        personne=envoi.personne_id,
        moyen=str(envoi.moyen),
        envoye_le=envoi.envoye_le.isoformat(),
        notifie_le=envoi.notifie_le.isoformat() if envoi.notifie_le else None,
        preuve=envoi.preuve_id,
    )


@transaction.atomic
def effacer(envoi, acteur):
    """Pour une erreur de saisie ; tracé au journal."""
    assemblee = _verrouiller(envoi.assemblee)
    if not Envoi.objects.filter(pk=envoi.pk).delete()[0]:
        return
    journaliser(Action.AG_ENVOI_EFFACE, acteur, assemblee, nature=envoi.nature, personne=envoi.personne_id)
