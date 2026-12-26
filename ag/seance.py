"""La séance : feuille de présence, pouvoirs, votes et résultats.

Loi n° 65-557 du 10 juillet 1965 et décret n° 67-223 du 17 mars 1967, lus sur
Légifrance le 2026-12-23. Non couvert : les votes réservés à certains
copropriétaires (loi, art. 10, dernier alinéa) et les syndicats secondaires.
"""

import datetime
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction

from ag.majorites import Decompte, adoptee, majorite_du_second_vote
from ag.models import Majorite, Resolution, Votant, Vote, dependantes, verrouiller
from audit.models import Action, journaliser

POUVOIRS_MAX = 3  # loi, art. 22 I, al. 3


# Feuille de présence


def _groupes(cle, date):
    """{titulaires: lots et voix} : les cotitulaires d'un lot forment un seul
    votant ; les lots d'un même copropriétaire se cumulent."""
    groupes, sans_titulaire = {}, []
    for tantieme in cle.tantiemes.select_related("lot").prefetch_related("lot__detentions__personne"):
        if not tantieme.valeur:
            continue
        actives = [
            d for d in tantieme.lot.detentions.all() if d.debut <= date and (d.fin is None or d.fin >= date)
        ]
        if not actives:
            sans_titulaire.append(tantieme.lot.numero)
            continue
        titulaires = {d.personne_id: d.personne for d in actives}
        groupe = groupes.setdefault(frozenset(titulaires), {"titulaires": titulaires, "lots": [], "voix": 0})
        groupe["lots"].append(tantieme.lot.numero)
        groupe["voix"] += tantieme.valeur
    if sans_titulaire:
        raise ValidationError(
            f"Aucun propriétaire à la date de l'assemblée pour : {', '.join(sorted(sans_titulaire))}."
        )
    return groupes


@transaction.atomic
def ouvrir_feuille(assemblee, cle, acteur):
    """Crée la feuille de présence ; la refait tant qu'aucun vote n'existe."""
    assemblee = verrouiller(assemblee)
    if assemblee.date is None:
        raise ValidationError("Fixez d'abord la date de l'assemblée : elle dit qui est copropriétaire.")
    if Vote.objects.filter(resolution__assemblee=assemblee).exists():
        raise ValidationError("Des votes sont enregistrés : la feuille ne peut plus être refaite.")
    if not cle.est_complete():
        raise ValidationError(
            f"La clé « {cle} » est incomplète : {cle.total_attribue()} tantièmes attribués sur {cle.base}."
        )
    groupes = _groupes(cle, assemblee.date)
    total = sum(g["voix"] for g in groupes.values())
    # Mandataires d'abord détachés : la clé vers soi-même est protégée.
    assemblee.votants.update(mandataire=None)
    assemblee.votants.all().delete()
    for groupe in groupes.values():
        personnes = sorted(groupe["titulaires"].values(), key=lambda p: (p.nom, p.prenom, p.pk))
        voix = groupe["voix"]
        if 2 * voix > total:
            voix = total - voix  # loi, art. 22 I, al. 2 : ramené aux voix de tous les autres
        votant = Votant.objects.create(
            assemblee=assemblee,
            nom=" et ".join(str(p) for p in personnes)[:500],
            adresse="\n".join(dict.fromkeys(p.adresse_postale for p in personnes if p.adresse_postale)),
            lots=", ".join(sorted(groupe["lots"])),
            voix=voix,
            cotitulaires=len(personnes) > 1,
        )
        votant.personnes.set(personnes)
    assemblee.cle_voix = cle
    assemblee.save(update_fields=["cle_voix"])
    journaliser(Action.AG_FEUILLE_OUVERTE, acteur, assemblee, cle=cle.nom, votants=len(groupes))


def date_limite_formulaire(date_assemblee):
    """Décret, art. 9 bis : reçu au plus tard trois jours francs avant la
    réunion. Ni le jour de réception ni celui de la réunion ne comptent."""
    return date_assemblee - datetime.timedelta(days=4)


def _verifier_pouvoirs(votant, votants):
    """Loi, art. 22 I, al. 3 : trois pouvoirs au plus, sauf si le mandataire
    et ses mandants n'excèdent pas ensemble 10 % des voix."""
    mandataire = votant.mandataire
    if mandataire is not None:
        if mandataire.assemblee_id != votant.assemblee_id or mandataire.pk == votant.pk:
            raise ValidationError({"mandataire": "Choisissez un autre copropriétaire de cette assemblée."})
        if mandataire.mode not in (Votant.Mode.PRESENT, Votant.Mode.DISTANCE):
            raise ValidationError({"mandataire": f"{mandataire} doit d'abord être noté présent."})
        champ, propres = "mandataire", mandataire.voix
        mandants = [v for v in votants if v.mandataire_id == mandataire.pk and v.pk != votant.pk]
    else:
        nom = " ".join(votant.mandataire_externe.split()).casefold()
        champ, propres = "mandataire_externe", 0
        mandants = [
            v
            for v in votants
            if v.pk != votant.pk and " ".join(v.mandataire_externe.split()).casefold() == nom
        ]
    if len(mandants) + 1 > POUVOIRS_MAX:
        voix = propres + votant.voix + sum(v.voix for v in mandants)
        if 10 * voix > sum(v.voix for v in votants):
            raise ValidationError(
                {champ: "Cette personne a déjà trois pouvoirs, et l'ensemble dépasse 10 % des voix."}
            )


@transaction.atomic
def noter_participation(votant, acteur):
    """Contrôle et enregistre la participation saisie sur `votant`."""
    assemblee = verrouiller(votant.assemblee)
    Mode = Votant.Mode
    if votant.mode != Mode.REPRESENTE:
        votant.mandataire, votant.mandataire_externe, votant.pouvoir_attribue_par = None, "", ""
    if votant.mode != Mode.CORRESPONDANCE:
        votant.formulaire_recu_le = None
    votants = list(assemblee.votants.all())
    if votant.mode not in (Mode.PRESENT, Mode.DISTANCE):
        mandants = [v.nom for v in votants if v.mandataire_id == votant.pk]
        if mandants:
            raise ValidationError({"mode": f"Il porte le pouvoir de : {', '.join(mandants)}."})
    if votant.mode == Mode.REPRESENTE:
        if bool(votant.mandataire_id) == bool(votant.mandataire_externe.strip()):
            raise ValidationError(
                "Indiquez à qui le pouvoir est donné : un copropriétaire ou une autre personne."
            )
        _verifier_pouvoirs(votant, votants)
    if votant.mode == Mode.CORRESPONDANCE:
        limite = date_limite_formulaire(assemblee.date)
        if votant.formulaire_recu_le is None:
            raise ValidationError({"formulaire_recu_le": "Indiquez la date de réception du formulaire."})
        if votant.formulaire_recu_le > limite:
            raise ValidationError(
                {"formulaire_recu_le": f"Trop tard : il devait arriver au plus tard le {limite:%d/%m/%Y}."}
            )
    votant.save()
    # Le journal ne s'efface jamais : l'identifiant du votant, pas son nom.
    journaliser(Action.AG_PRESENCE, acteur, assemblee, votant=votant.pk, participation=votant.mode)


# Votes


@dataclass(frozen=True)
class Resultat:
    tour: int
    majorite: str
    decompte: Decompte
    adoptee: bool
    second_vote: str | None  # majorité du second vote ouvert par ce tour

    @property
    def libelle_majorite(self):
        return Majorite(self.majorite).label


def _compte(vote, resolution):
    """Faux si le votant est assimilé à un défaillant : « pour » par
    correspondance sur un texte modifié en séance (loi, art. 17-1 A), ou s'il
    n'a rien coché pour cette question."""
    if vote.sens == Vote.Sens.VIDE:
        return False
    return not (resolution.amendee and vote.par_correspondance and vote.sens == Vote.Sens.POUR)


def _decompte(resolution, tour, votants):
    votes = [v for v in resolution.votes.select_related("votant").filter(tour=tour) if _compte(v, resolution)]
    voix = {sens: sum(v.votant.voix for v in votes if v.sens == sens) for sens in Vote.Sens}
    return Decompte(
        voix_pour=voix[Vote.Sens.POUR],
        voix_contre=voix[Vote.Sens.CONTRE],
        voix_abstention=voix[Vote.Sens.ABSTENTION],
        membres_pour=sum(v.sens == Vote.Sens.POUR for v in votes),
        participants=len(votes),
        voix_total=sum(v.voix for v in votants),
        membres_total=len(votants),
    )


def resultats(resolution):
    """Résultat de chaque tour voté, dans l'ordre (liste vide : pas voté)."""
    tours = set(resolution.votes.values_list("tour", flat=True))
    if not tours:
        return []
    votants = list(resolution.assemblee.votants.all())
    sortie, majorite = [], resolution.majorite
    for tour in sorted(tours):
        decompte = _decompte(resolution, tour, votants)
        second = majorite_du_second_vote(majorite, decompte) if tour == 1 else None
        sortie.append(Resultat(tour, majorite, decompte, adoptee(majorite, decompte), second))
        majorite = second
    return sortie


class Issue:
    ADOPTEE = "adoptee"
    REJETEE = "rejetee"
    SECOND_VOTE = "second_vote"
    A_VOTER = "a_voter"
    SANS_OBJET = "sans_objet"
    EN_ATTENTE = "en_attente"
    SANS_VOTE = "sans_vote"
    RETIREE = "retiree"


TRAME_A_COMPLETER = "Remplacez d'abord les « … » : ce texte figurera au procès-verbal."

LIBELLES_ISSUE = {
    Issue.ADOPTEE: "Adoptée",
    Issue.REJETEE: "Rejetée",
    Issue.SECOND_VOTE: "Second vote à faire",
    Issue.A_VOTER: "À voter",
    Issue.SANS_OBJET: "Sans objet",
    Issue.EN_ATTENTE: "En attente",
    Issue.SANS_VOTE: "Sans vote",
    Issue.RETIREE: "Pas mise au vote",
}


def issue(resolution):
    if resolution.majorite == Majorite.SANS_VOTE:
        return Issue.SANS_VOTE
    tours = resultats(resolution)
    if tours:
        dernier = tours[-1]
        if dernier.adoptee:
            return Issue.ADOPTEE
        return Issue.SECOND_VOTE if dernier.second_vote else Issue.REJETEE
    if resolution.retrait_motif:
        return Issue.RETIREE
    if resolution.si_rejet_de_id:
        visee = issue(resolution.si_rejet_de)
        if visee in (Issue.ADOPTEE, Issue.SANS_OBJET):
            return Issue.SANS_OBJET
        # Retirée (candidat qui renonce…) : pas adoptée, donc le repli se vote.
        if visee not in (Issue.REJETEE, Issue.RETIREE):
            return Issue.EN_ATTENTE
    if resolution.si_adoption_de_id:
        visee = issue(resolution.si_adoption_de)
        if visee in (Issue.REJETEE, Issue.RETIREE, Issue.SANS_OBJET):
            return Issue.SANS_OBJET
        if visee != Issue.ADOPTEE:
            return Issue.EN_ATTENTE
    return Issue.A_VOTER


def tour_a_voter(resolution):
    """1 ou 2 si un vote peut être saisi maintenant, sinon None."""
    return {Issue.A_VOTER: 1, Issue.SECOND_VOTE: 2}.get(issue(resolution))


def _refuser_si_dependante_votee(resolution):
    if Vote.objects.filter(resolution__in=dependantes(resolution)).exists():
        raise ValidationError(
            "Une résolution qui dépend de celle-ci (repli ou suite) est déjà votée : "
            "effacez d'abord son vote."
        )


@transaction.atomic
def enregistrer_vote(resolution, sens_par_votant, acteur, amendee=False, texte_vote=""):
    """Enregistre un tour : un sens pour chaque participant, ni plus ni moins."""
    verrouiller(resolution.assemblee)
    resolution = Resolution.objects.select_related("assemblee", "si_rejet_de", "si_adoption_de").get(
        pk=resolution.pk
    )
    tour = tour_a_voter(resolution)
    if tour is None:
        raise ValidationError("Cette résolution n'est pas à voter maintenant.")
    if tour == 1 and resolution.a_completer:
        raise ValidationError(TRAME_A_COMPLETER)
    participants = {v.pk: v for v in resolution.assemblee.votants.all() if v.participe}
    if not participants:
        raise ValidationError("Personne n'est noté présent, représenté ou votant par correspondance.")
    if set(sens_par_votant) != set(participants):
        raise ValidationError("La feuille de présence a changé : vérifiez les votes puis recommencez.")
    if any(
        sens == Vote.Sens.VIDE and participants[pk].mode != Votant.Mode.CORRESPONDANCE
        for pk, sens in sens_par_votant.items()
    ):
        raise ValidationError("« Rien de coché » ne vaut que pour un vote par correspondance.")
    if tour == 1:
        resolution.amendee = amendee
        resolution.texte_vote = texte_vote if amendee else ""
        resolution.save(update_fields=["amendee", "texte_vote"])
    Vote.objects.bulk_create(
        Vote(
            resolution=resolution,
            votant=participants[pk],
            tour=tour,
            sens=sens,
            par_correspondance=participants[pk].mode == Votant.Mode.CORRESPONDANCE,
        )
        for pk, sens in sens_par_votant.items()
    )
    resultat = resultats(resolution)[-1]
    d = resultat.decompte
    journaliser(
        Action.AG_VOTE,
        acteur,
        resolution,
        tour=tour,
        majorite=str(resultat.majorite),
        pour=d.voix_pour,
        contre=d.voix_contre,
        abstention=d.voix_abstention,
        adoptee=resultat.adoptee,
    )
    return resultat


@transaction.atomic
def noter_retrait(resolution, motif, acteur):
    """Une résolution inscrite mais pas mise au vote ; motif vide = remise au vote."""
    verrouiller(resolution.assemblee)
    if resolution.votes.exists():
        raise ValidationError("Cette résolution est votée.")
    _refuser_si_dependante_votee(resolution)
    resolution.retrait_motif = motif
    resolution.save(update_fields=["retrait_motif"])
    journaliser(Action.AG_RETRAIT, acteur, resolution, retiree=bool(motif))


@transaction.atomic
def effacer_vote(resolution, acteur):
    """Efface le dernier tour saisi, pour corriger une erreur ; tracé au journal."""
    verrouiller(resolution.assemblee)
    _refuser_si_dependante_votee(resolution)
    tour = resolution.votes.order_by("-tour").values_list("tour", flat=True).first()
    if tour is None:
        raise ValidationError("Aucun vote à effacer.")
    resolution.votes.filter(tour=tour).delete()
    journaliser(Action.AG_VOTE_EFFACE, acteur, resolution, tour=tour)
