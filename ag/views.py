from functools import wraps

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from acces.droits import ECRIRE, LIRE, exige, peut, verifier
from ag import convocation as regles_convocation
from ag import envois as regles_envois
from ag import proces_verbal as regles_pv
from ag import seance
from ag.forms import (
    AssembleeForm,
    ConvocationForm,
    EnvoiForm,
    EnvoisForm,
    FeuilleForm,
    ParticipationForm,
    ProcesVerbalForm,
    ReouvertureForm,
    ReservesForm,
    ResolutionForm,
    RetraitForm,
    VoteForm,
)
from ag.models import (
    EXPLICATIONS_MAJORITE,
    AssembleeClose,
    AssembleeGenerale,
    Envoi,
    Majorite,
    Resolution,
    Votant,
    ajouter,
    deplacer,
    verrouiller,
)
from ag.resolutions_types import PAR_CODE, RESOLUTIONS_TYPES
from copro.models import Copropriete

# Décret n° 67-223, art. 10 : la demande vient d'un ou plusieurs
# copropriétaires, ou du conseil syndical.
DEMANDEURS = {"cs": "Le conseil syndical", "coproprietaires": "Un ou plusieurs copropriétaires"}


def refuse_si_close(vue):
    """Toute écriture se fait sous le verrou de l'assemblée (`verrouiller`) :
    close, elle renvoie à sa page avec l'explication. À placer sous `exige`."""

    @wraps(vue)
    def enveloppe(request, *args, **kwargs):
        try:
            with transaction.atomic():
                return vue(request, *args, **kwargs)
        except AssembleeClose as erreur:
            messages.error(request, erreur.message)
            return redirect("ag:detail", pk=erreur.assemblee.pk)

    return enveloppe


def _assemblee(request, pk, action=LIRE):
    assemblee = get_object_or_404(AssembleeGenerale, pk=pk)
    verifier(request.user, action, "ag", assemblee)
    return verrouiller(assemblee) if action == ECRIRE else assemblee


def _peut_ecrire(request, assemblee):
    return not assemblee.close_le and peut(request.user, ECRIRE, "ag", assemblee)


def _sous_verrou(request, modele, pk):
    """L'objet à modifier, relu une fois le verrou obtenu : la copie d'avant
    l'attente effacerait à l'enregistrement ce qu'une autre écriture vient de poser."""
    objets = modele.objects.select_related("assemblee")
    objet = get_object_or_404(objets, pk=pk)
    verifier(request.user, ECRIRE, "ag", objet.assemblee)
    verrouiller(objet.assemblee)
    return get_object_or_404(objets, pk=pk)


def _resolution(request, pk):
    return _sous_verrou(request, Resolution, pk)


@exige(LIRE, "ag")
def liste(request):
    assemblees = AssembleeGenerale.objects.annotate(nombre=Count("resolutions"))
    return render(
        request,
        "ag/liste.html",
        {"assemblees": assemblees, "peut_ecrire": peut(request.user, ECRIRE, "ag")},
    )


@exige(LIRE, "ag")
def detail(request, pk):
    assemblee = _assemblee(request, pk)
    resolutions = assemblee.ordre_du_jour()
    feuille_prete = assemblee.votants.exists()
    for resolution in resolutions:
        resolution.tours = seance.resultats(resolution)
        issue = seance.issue(resolution)
        resolution.issue = issue
        resolution.libelle_issue = seance.LIBELLES_ISSUE[issue]
        resolution.votable = feuille_prete and issue in (seance.Issue.A_VOTER, seance.Issue.SECOND_VOTE)
    return render(
        request,
        "ag/detail.html",
        {
            "assemblee": assemblee,
            "resolutions": resolutions,
            "feuille_prete": feuille_prete,
            "types": RESOLUTIONS_TYPES,
            "peut_ecrire": _peut_ecrire(request, assemblee),
        },
    )


def _formulaire_assemblee(request, assemblee, titre):
    form = AssembleeForm(request.POST or None, instance=assemblee)
    if request.method == "POST" and form.is_valid():
        assemblee = form.save()
        messages.success(request, f"« {assemblee.titre} » enregistrée.")
        if "date" in form.changed_data and assemblee.votants.exists():
            messages.warning(request, "La date a changé : refaites la feuille de présence.")
        if "date" in form.changed_data and assemblee.envois.exists():
            messages.warning(request, "La convocation déjà envoyée porte l'ancienne date.")
        return redirect("ag:detail", pk=assemblee.pk)
    return render(
        request,
        "ag/assemblee.html",
        {"form": form, "assemblee": assemblee, "titre": titre},
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "ag")
@refuse_si_close
def creer(request):
    return _formulaire_assemblee(request, None, "Préparer une assemblée")


@exige(ECRIRE, "ag")
@refuse_si_close
def modifier(request, pk):
    return _formulaire_assemblee(request, _assemblee(request, pk, ECRIRE), "Modifier l'assemblée")


@exige(ECRIRE, "ag")
@refuse_si_close
def ajouter_resolution(request, pk):
    assemblee = _assemblee(request, pk, ECRIRE)
    modele = request.GET.get("modele")
    if modele and modele not in PAR_CODE:
        raise Http404("Résolution type inconnue.")
    form = ResolutionForm(
        request.POST or None,
        instance=Resolution(assemblee=assemblee),
        initial=PAR_CODE[modele].initial() if modele else None,
    )
    if request.method == "POST" and form.is_valid():
        resolution = ajouter(form.save(commit=False))
        messages.success(request, f"Résolution « {resolution.titre} » ajoutée.")
        return redirect("ag:detail", pk=assemblee.pk)
    return render(
        request,
        "ag/resolution.html",
        {"form": form, "assemblee": assemblee, "titre": "Ajouter une résolution"},
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "ag")
@refuse_si_close
def modifier_resolution(request, pk):
    resolution = _resolution(request, pk)
    if resolution.votes.exists():
        messages.error(request, "Cette résolution est votée : son texte ne change plus.")
        return redirect("ag:detail", pk=resolution.assemblee_id)
    form = ResolutionForm(request.POST or None, instance=resolution)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Résolution « {resolution.titre} » enregistrée.")
        return redirect("ag:detail", pk=resolution.assemblee_id)
    return render(
        request,
        "ag/resolution.html",
        {
            "form": form,
            "assemblee": resolution.assemblee,
            "resolution": resolution,
            "titre": "Modifier la résolution",
        },
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "ag")
@require_POST
@refuse_si_close
def deplacer_resolution(request, pk):
    resolution = _resolution(request, pk)
    sens = {"monter": -1, "descendre": 1}.get(request.POST.get("sens"))
    if sens is None:
        raise Http404("Sens inconnu.")
    try:
        deplacer(resolution, sens)
    except ValidationError as erreur:
        messages.error(request, erreur.message)
    return redirect("ag:detail", pk=resolution.assemblee_id)


@exige(ECRIRE, "ag")
@require_POST
@refuse_si_close
def supprimer_resolution(request, pk):
    resolution = _resolution(request, pk)
    try:
        resolution.delete()
    except ProtectedError:
        messages.error(
            request,
            "Cette résolution est votée."
            if resolution.votes.exists()
            else "Une autre résolution dépend de celle-ci (repli ou suite) : "
            "modifiez ou supprimez-la d'abord.",
        )
    else:
        messages.success(request, f"Résolution « {resolution.titre} » supprimée.")
    return redirect("ag:detail", pk=resolution.assemblee_id)


@exige(LIRE, "ag")
def demande(request, pk):
    """Demande d'inscription à l'ordre du jour, à imprimer ou à enregistrer
    en PDF depuis le navigateur (décret, art. 10)."""
    assemblee = _assemblee(request, pk)
    demandeur = request.GET.get("demandeur", "cs")
    if demandeur not in DEMANDEURS:
        raise Http404("Demandeur inconnu.")
    resolutions = assemblee.ordre_du_jour()
    return render(
        request,
        "ag/demande.html",
        {
            "assemblee": assemblee,
            "resolutions": resolutions,
            "a_completer": [r for r in resolutions if r.a_completer],
            "copropriete": Copropriete.courante(),
            "demandeur": demandeur,
            "demandeurs": DEMANDEURS,
            "aujourdhui": timezone.localdate(),
        },
    )


# Convocation


@exige(LIRE, "ag")
def convocation(request, pk):
    """Convocation à imprimer ou à enregistrer en PDF (décret, art. 9 et 11)."""
    assemblee = _assemblee(request, pk)
    resolutions = assemblee.ordre_du_jour()
    limite = regles_convocation.date_limite_envoi(assemblee.date) if assemblee.date else None
    envoyee = assemblee.convocation_envoyee_le
    return render(
        request,
        "ag/convocation.html",
        {
            "assemblee": assemblee,
            "resolutions": resolutions,
            "manques": regles_convocation.manques(assemblee, resolutions),
            "limite_envoi": limite,
            "envoi_tardif": bool(limite and envoyee and envoyee > limite),
            "limite_formulaire": seance.date_limite_formulaire(assemblee.date) if assemblee.date else None,
            "copropriete": Copropriete.courante(),
            "aujourdhui": timezone.localdate(),
            "peut_ecrire": _peut_ecrire(request, assemblee),
            "peut_voir_envois": peut(request.user, LIRE, "personnes"),
        },
    )


@exige(ECRIRE, "ag")
@refuse_si_close
def modifier_convocation(request, pk):
    assemblee = _assemblee(request, pk, ECRIRE)
    form = ConvocationForm(request.POST or None, instance=assemblee)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Convocation enregistrée.")
        return redirect("ag:convocation", pk=pk)
    return render(
        request,
        "ag/modifier_convocation.html",
        {"form": form, "assemblee": assemblee},
        status=400 if form.errors else 200,
    )


@exige(LIRE, "ag")
def formulaire_vote(request, pk):
    """Formulaire de vote par correspondance, au modèle de l'arrêté du 2 juillet 2020."""
    assemblee = _assemblee(request, pk)
    resolutions = assemblee.ordre_du_jour()
    copropriete = Copropriete.courante()
    lieu = [copropriete.nom, *copropriete.adresse.splitlines(), copropriete.commune] if copropriete else []
    return render(
        request,
        "ag/formulaire_vote.html",
        {
            "adresse_immeuble": ", ".join(ligne.strip() for ligne in lieu if ligne.strip()) or "………………",
            "assemblee": assemblee,
            "lignes": regles_convocation.lignes_du_formulaire(resolutions),
            "manques": regles_convocation.manques(assemblee, resolutions),
            "limite_formulaire": seance.date_limite_formulaire(assemblee.date) if assemblee.date else None,
        },
    )


@exige(LIRE, "ag")
def pouvoir(request, pk):
    """Pouvoir vierge à imprimer (loi, art. 22 I ; décret, art. 15-1)."""
    return render(
        request,
        "ag/pouvoir.html",
        {"assemblee": _assemblee(request, pk), "copropriete": Copropriete.courante()},
    )


# Suivi des envois


def _envois(request, pk, nature):
    """Liste des destinataires, et formulaire pour noter un envoi groupé. Elle
    nomme les copropriétaires : il faut aussi le droit de lire les personnes."""
    assemblee = _assemblee(request, pk)
    verifier(request.user, LIRE, "personnes")
    peut_ecrire = peut(request.user, ECRIRE, "ag", assemblee)
    if request.method == "POST":
        verifier(request.user, ECRIRE, "ag", assemblee)
    destinataires = regles_envois.destinataires(assemblee, nature)
    obstacle = regles_envois.obstacle(assemblee, nature)
    form = None
    if peut_ecrire and not obstacle:
        form = EnvoisForm(
            request.POST or None, utilisateur=request.user, nature=nature, destinataires=destinataires
        )
        if request.method == "POST" and form.is_valid():
            valeurs = dict(form.cleaned_data)
            try:
                nombre = regles_envois.noter(
                    assemblee, nature, valeurs.pop("personnes"), valeurs, request.user
                )
            except ValidationError as erreur:
                form.add_error(None, erreur)
            else:
                pluriel = "s" if nombre > 1 else ""
                messages.success(request, f"{nombre} envoi{pluriel} noté{pluriel}.")
                return redirect(request.path)
    elif request.method == "POST":
        messages.error(request, obstacle)
        return redirect(request.path)
    for destinataire in destinataires:
        preuve = destinataire.envoi and destinataire.envoi.preuve
        destinataire.preuve_lisible = bool(
            preuve and not preuve.retire_le and peut(request.user, LIRE, "documents", preuve)
        )
    pv = nature == Envoi.Nature.PROCES_VERBAL
    limite = None
    if assemblee.date:
        limite = (regles_envois.limite_notification_pv if pv else regles_convocation.date_limite_envoi)(
            assemblee.date
        )
    return render(
        request,
        "ag/envois.html",
        {
            "assemblee": assemblee,
            "pv": pv,
            "obstacle": obstacle,
            "envoyes": [d for d in destinataires if d.envoi],
            "a_envoyer": [d for d in destinataires if not d.envoi and d.requis],
            "facultatifs": [d for d in destinataires if not d.envoi and not d.requis],
            "sans_fiche": regles_envois.votants_sans_fiche(assemblee) if pv else [],
            "limite": limite,
            "form": form,
            "peut_ecrire": peut_ecrire,
        },
        status=400 if form is not None and form.errors else 200,
    )


@exige(LIRE, "ag")
def envois_convocation(request, pk):
    return _envois(request, pk, Envoi.Nature.CONVOCATION)


@exige(LIRE, "ag")
def envois_proces_verbal(request, pk):
    return _envois(request, pk, Envoi.Nature.PROCES_VERBAL)


def _envoi(request, pk):
    envoi = get_object_or_404(Envoi.objects.select_related("assemblee", "personne", "preuve"), pk=pk)
    verifier(request.user, ECRIRE, "ag", envoi.assemblee)
    verifier(request.user, LIRE, "personnes")
    page = "envois_proces_verbal" if envoi.nature == Envoi.Nature.PROCES_VERBAL else "envois_convocation"
    return envoi, redirect(f"ag:{page}", pk=envoi.assemblee_id)


@exige(ECRIRE, "ag")
def modifier_envoi(request, pk):
    envoi, retour = _envoi(request, pk)
    form = EnvoiForm(request.POST or None, instance=envoi, utilisateur=request.user, nature=envoi.nature)
    if request.method == "POST" and form.is_valid():
        try:
            regles_envois.modifier(envoi, form.cleaned_data, request.user)
        except ValidationError as erreur:
            form.add_error(None, erreur)
        else:
            messages.success(request, "Envoi enregistré.")
            return retour
    return render(
        request,
        "ag/envoi.html",
        {"form": form, "envoi": envoi, "retour": retour.url},
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "ag")
@require_POST
def effacer_envoi(request, pk):
    envoi, retour = _envoi(request, pk)
    regles_envois.effacer(envoi, request.user)
    messages.success(request, "Envoi effacé : il est de nouveau à faire.")
    return retour


# Séance


def _refus(request, erreur):
    for texte in erreur.messages:
        messages.error(request, texte)


@exige(LIRE, "ag")
def feuille(request, pk):
    assemblee = _assemblee(request, pk)
    peut_ecrire = _peut_ecrire(request, assemblee)
    if request.method == "POST":
        verifier(request.user, ECRIRE, "ag", assemblee)
        form = FeuilleForm(request.POST)
        if form.is_valid():
            try:
                seance.ouvrir_feuille(assemblee, form.cleaned_data["cle"], request.user)
            except ValidationError as erreur:
                _refus(request, erreur)
            else:
                messages.success(request, "Feuille de présence prête.")
        return redirect("ag:feuille", pk=pk)
    votants = list(assemblee.votants.select_related("mandataire"))
    participants = [v for v in votants if v.participe]
    return render(
        request,
        "ag/feuille.html",
        {
            "assemblee": assemblee,
            "votants": votants,
            "voix_total": sum(v.voix for v in votants),
            "participants": participants,
            "voix_participants": sum(v.voix for v in participants),
            "form": FeuilleForm(initial={"cle": assemblee.cle_voix_id}),
            "refaisable": not Resolution.objects.filter(assemblee=assemblee, votes__isnull=False).exists(),
            "peut_ecrire": peut_ecrire,
        },
    )


@exige(ECRIRE, "ag")
@refuse_si_close
def participation(request, pk):
    votant = _sous_verrou(request, Votant, pk)
    form = ParticipationForm(request.POST or None, instance=votant)
    if request.method == "POST" and form.is_valid():
        try:
            seance.noter_participation(form.save(commit=False), request.user)
        except ValidationError as erreur:
            form.add_error(None, erreur)
        else:
            messages.success(request, f"{votant.nom} : {votant.get_mode_display().lower()}.")
            return redirect("ag:feuille", pk=votant.assemblee_id)
    return render(
        request,
        "ag/participation.html",
        {"form": form, "votant": votant, "assemblee": votant.assemblee},
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "ag")
@refuse_si_close
def voter(request, pk):
    resolution = _resolution(request, pk)
    tour = seance.tour_a_voter(resolution)
    participants = [v for v in resolution.assemblee.votants.all() if v.participe]
    if tour is None or not participants:
        messages.error(
            request,
            "Remplissez d'abord la feuille de présence."
            if tour
            else "Cette résolution n'est pas à voter maintenant.",
        )
        return redirect("ag:detail", pk=resolution.assemblee_id)
    if tour == 1 and resolution.a_completer:
        messages.error(request, seance.TRAME_A_COMPLETER)
        return redirect("ag:modifier_resolution", pk=resolution.pk)
    form = VoteForm(
        request.POST or None,
        participants=participants,
        tour=tour,
        amendee=resolution.amendee,
        texte_vote=resolution.texte_vote,
    )
    if request.method == "POST" and form.is_valid():
        # Une page restée ouverte ne doit pas saisir le second vote à la place du premier.
        if request.POST.get("tour") != str(tour):
            messages.error(request, "Ce vote est déjà enregistré.")
            return redirect("ag:detail", pk=resolution.assemblee_id)
        try:
            resultat = seance.enregistrer_vote(
                resolution,
                form.sens,
                request.user,
                amendee=form.cleaned_data.get("amendee", False),
                texte_vote=form.cleaned_data.get("texte_vote", ""),
            )
        except ValidationError as erreur:
            _refus(request, erreur)
        else:
            if resultat.adoptee:
                messages.success(request, f"« {resolution.titre} » : adoptée.")
            elif resultat.second_vote:
                messages.warning(
                    request, f"« {resolution.titre} » : pas adoptée, second vote à faire maintenant."
                )
            else:
                messages.warning(request, f"« {resolution.titre} » : rejetée.")
        return redirect("ag:detail", pk=resolution.assemblee_id)
    majorite = resolution.majorite if tour == 1 else seance.resultats(resolution)[-1].second_vote
    return render(
        request,
        "ag/voter.html",
        {
            "form": form,
            "resolution": resolution,
            "tour": tour,
            "majorite": Majorite(majorite).label,
            "explication": EXPLICATIONS_MAJORITE[majorite],
        },
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "ag")
@require_POST
@refuse_si_close
def effacer_vote(request, pk):
    resolution = _resolution(request, pk)
    try:
        seance.effacer_vote(resolution, request.user)
    except ValidationError as erreur:
        _refus(request, erreur)
    else:
        messages.success(request, "Dernier vote effacé.")
    return redirect("ag:detail", pk=resolution.assemblee_id)


def _formulaire_resolution(request, resolution, form, titre, explication, enregistrer):
    """Petite page à un champ sur une résolution : réserves ou retrait."""
    if request.method == "POST" and form.is_valid():
        try:
            enregistrer()
        except ValidationError as erreur:
            _refus(request, erreur)
        else:
            messages.success(request, f"« {resolution.titre} » : enregistré.")
        return redirect("ag:detail", pk=resolution.assemblee_id)
    return render(
        request,
        "ag/note_resolution.html",
        {"form": form, "resolution": resolution, "titre": titre, "explication": explication},
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "ag")
@refuse_si_close
def noter_reserves(request, pk):
    resolution = _resolution(request, pk)
    form = ReservesForm(request.POST or None, instance=resolution)
    return _formulaire_resolution(
        request,
        resolution,
        form,
        "Réserves",
        "Elles figureront au procès-verbal, sous le résultat du vote.",
        lambda: form.save(),
    )


@exige(ECRIRE, "ag")
@refuse_si_close
def noter_retrait(request, pk):
    resolution = _resolution(request, pk)
    form = RetraitForm(request.POST if request.method == "POST" else None, instance=resolution)
    return _formulaire_resolution(
        request,
        resolution,
        form,
        "Ne pas mettre au vote",
        "La résolution reste au procès-verbal, avec la raison. Si une autre lui sert de repli, "
        "le repli est alors mis au vote ; une suite devient sans objet. "
        "Pour la remettre au vote, videz ce champ.",
        lambda: seance.noter_retrait(
            Resolution.objects.get(pk=resolution.pk), form.cleaned_data["retrait_motif"], request.user
        ),
    )


# Procès-verbal et clôture


@exige(LIRE, "ag")
def proces_verbal(request, pk):
    """Procès-verbal à imprimer et à faire signer (décret, art. 17)."""
    assemblee = _assemblee(request, pk)
    resolutions = assemblee.ordre_du_jour()
    for resolution in resolutions:
        resolution.tours = regles_pv.tours_detailles(resolution)
        resolution.issue = seance.issue(resolution)
        resolution.libelle_issue = seance.LIBELLES_ISSUE[resolution.issue]
    votants = list(assemblee.votants.select_related("mandataire"))
    return render(
        request,
        "ag/proces_verbal.html",
        {
            "assemblee": assemblee,
            "resolutions": resolutions,
            "presence": regles_pv.presence(votants),
            "voix_total": sum(v.voix for v in votants),
            "pouvoirs_attribues": [v for v in votants if v.pouvoir_attribue_par],
            "obstacles": [] if assemblee.close_le else regles_pv.obstacles(assemblee, resolutions),
            "copropriete": Copropriete.courante(),
            "peut_ecrire": _peut_ecrire(request, assemblee),
            "peut_rouvrir": regles_pv.peut_rouvrir(assemblee) and peut(request.user, ECRIRE, "ag", assemblee),
            "peut_voir_envois": peut(request.user, LIRE, "personnes"),
            "limite_correction": regles_pv.limite_correction(assemblee) if assemblee.date else None,
            "reouverture": ReouvertureForm(),
        },
    )


@exige(ECRIRE, "ag")
@refuse_si_close
def modifier_proces_verbal(request, pk):
    assemblee = _assemblee(request, pk, ECRIRE)
    form = ProcesVerbalForm(request.POST or None, instance=assemblee)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Procès-verbal complété.")
        return redirect("ag:proces_verbal", pk=pk)
    return render(
        request,
        "ag/modifier_proces_verbal.html",
        {"form": form, "assemblee": assemblee},
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "ag")
@require_POST
@refuse_si_close
def cloturer(request, pk):
    assemblee = _assemblee(request, pk, ECRIRE)
    try:
        regles_pv.cloturer(assemblee, request.user)
    except ValidationError as erreur:
        _refus(request, erreur)
    else:
        messages.success(request, "Assemblée clôturée : imprimez le procès-verbal et faites-le signer.")
    return redirect("ag:proces_verbal", pk=pk)


@exige(ECRIRE, "ag")
@require_POST
def rouvrir(request, pk):
    """Seule écriture permise sur une assemblée close."""
    assemblee = _assemblee(request, pk)
    verifier(request.user, ECRIRE, "ag", assemblee)
    form = ReouvertureForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Dites ce qu'il faut corriger.")
        return redirect("ag:proces_verbal", pk=pk)
    try:
        regles_pv.rouvrir(assemblee, form.cleaned_data["motif"], request.user)
    except ValidationError as erreur:
        _refus(request, erreur)
    else:
        messages.success(request, "Assemblée rouverte : corrigez, puis clôturez de nouveau.")
    return redirect("ag:detail", pk=pk)
