from django.contrib import messages
from django.db import transaction
from django.http import FileResponse, HttpResponseGone
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from acces.droits import (
    ECRIRE,
    LIRE,
    batiments_visibles,
    est_agent,
    exige,
    filtre_documents,
    peut,
    verifier,
    visibilites_lisibles,
)
from audit.models import Action, journaliser
from documents.conservation import echeance, erreur_encore_possible, retrait_bloque
from documents.familles import NB_DERNIERS, SEUIL, choix_par_famille, sections
from documents.forms import (
    DocumentForm,
    RaisonRetrait,
    RemplacementForm,
    RetraitForm,
    VisibiliteForm,
    renseigner_fichier,
)
from documents.models import Document
from documents.validation import TYPES


@exige(LIRE, "documents")
def liste(request):
    # Seules les versions courantes : une version remplacée se lit depuis la
    # suivante, un document retiré n'a plus de fichier.
    documents = (
        Document.objects.filter(filtre_documents(request.user))
        .filter(retire_le__isnull=True, remplace_par__isnull=True)
        .select_related("batiment", "remplace")
    )
    # Filtre : seulement les catégories qui ont un document lisible (et celle choisie).
    presentes = {*documents.values_list("categorie", flat=True)}
    categorie = request.GET.get("categorie")
    if categorie:
        documents = documents.filter(categorie=categorie)
    documents = list(documents)
    for document in documents:
        document.modifiable = peut(request.user, ECRIRE, "documents", document)
        document.conservation = echeance(document)
    return render(
        request,
        "documents/liste.html",
        {
            "documents": documents,
            "derniers": documents[:NB_DERNIERS],
            "sections": sections(documents) if len(documents) > SEUIL and not categorie else [],
            "categorie": categorie,
            "familles": choix_par_famille({*presentes, categorie}),
            "peut_deposer": peut(request.user, ECRIRE, "documents"),
        },
    )


@exige(ECRIRE, "documents")
def deposer(request):
    form = DocumentForm(
        request.POST or None,
        request.FILES or None,
        batiments_visibles=batiments_visibles(request.user, ECRIRE, "documents"),
        visibilites=visibilites_lisibles(request.user),
    )
    if request.method == "POST" and form.is_valid():
        document = form.save(commit=False)
        verifier(request.user, ECRIRE, "documents", document)
        document.depose_par = request.user
        with transaction.atomic():
            document.save()
            journaliser(
                Action.DOCUMENT_DEPOSE,
                acteur=request.user,
                objet=document,
                empreinte=document.empreinte,
                categorie=document.categorie,
                visibilite=document.visibilite,
            )
        messages.success(request, f"Document « {document.titre} » déposé.")
        return redirect("documents:liste")
    return render(request, "documents/deposer.html", {"form": form}, status=400 if form.errors else 200)


def _document_lisible(request, pk):
    """Document chargé à travers le filtre de la liste : un document que l'on
    ne peut pas lire répond 404, comme un identifiant qui n'existe pas (sinon
    parcourir les identifiants révèle les documents cachés)."""
    return get_object_or_404(Document.objects.filter(filtre_documents(request.user)), pk=pk)


def _courant_a_modifier(request, pk):
    """Document chargé depuis l'URL, droit d'écriture vérifié sur l'objet
    avant tout autre test (un 410 ne révèle rien à qui n'a pas le droit)."""
    document = _document_lisible(request, pk)
    verifier(request.user, ECRIRE, "documents", document)
    return document


def _verrouiller(request, document):
    """Relit le document sous verrou et revérifie le droit sur cet état : sa
    visibilité a pu changer depuis le premier contrôle."""
    document = Document.objects.select_for_update().get(pk=document.pk)
    verifier(request.user, ECRIRE, "documents", document)
    return document


@exige(ECRIRE, "documents")
def remplacer(request, pk):
    ancien = _courant_a_modifier(request, pk)
    if not ancien.est_courant:
        return HttpResponseGone("Ce document a déjà été remplacé ou retiré.")
    form = RemplacementForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            # Verrou : deux remplacements simultanés ne créent pas deux suites.
            ancien = _verrouiller(request, ancien)
            if not ancien.est_courant:
                return HttpResponseGone("Ce document a déjà été remplacé ou retiré.")
            nouveau = Document(
                titre=ancien.titre,
                categorie=ancien.categorie,
                visibilite=ancien.visibilite,
                batiment=ancien.batiment,
                date_document=form.cleaned_data["date_document"] or ancien.date_document,
                valide_jusquau=form.cleaned_data["valide_jusquau"] or ancien.valide_jusquau,
                depose_par=request.user,
                remplace=ancien,
            )
            renseigner_fichier(nouveau, form.cleaned_data["fichier"], form.type_mime)
            nouveau.save()
            journaliser(
                Action.DOCUMENT_REMPLACE,
                acteur=request.user,
                objet=nouveau,
                remplace=ancien.pk,
                ancienne_empreinte=ancien.empreinte,
                empreinte=nouveau.empreinte,
            )
        messages.success(request, f"Nouvelle version de « {nouveau.titre} » déposée.")
        return redirect("documents:liste")
    return render(
        request,
        "documents/remplacer.html",
        {"form": form, "document": ancien},
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "documents")
def changer_visibilite(request, pk):
    """Change qui lit un document, versions précédentes comprises : sinon un
    document restreint resterait lisible par son ancienne version."""
    document = _courant_a_modifier(request, pk)
    if not document.est_courant:
        return HttpResponseGone("Ce document a déjà été remplacé ou retiré.")
    form = VisibiliteForm(
        request.POST or None,
        visibilites=visibilites_lisibles(request.user),
        categorie=document.categorie,
        initial={"visibilite": document.visibilite},
    )
    if request.method == "POST" and form.is_valid():
        nouvelle = form.cleaned_data["visibilite"]
        with transaction.atomic():
            # Verrou : un remplacement simultané copie la visibilité de l'ancienne version.
            document = _verrouiller(request, document)
            if not document.est_courant:
                return HttpResponseGone("Ce document a déjà été remplacé ou retiré.")
            changees = [v for v in (document, *document.versions_precedentes()) if v.visibilite != nouvelle]
            for version in changees:
                ancienne = version.visibilite
                version.visibilite = nouvelle
                # Celui qui change garde la main sur le document.
                verifier(request.user, ECRIRE, "documents", version)
                version.save(update_fields=["visibilite"])
                journaliser(
                    Action.DOCUMENT_VISIBILITE,
                    acteur=request.user,
                    objet=version,
                    avant=ancienne,
                    apres=nouvelle,
                )
        messages.success(
            request,
            f"« {document.titre} » est maintenant visible par : {document.get_visibilite_display()}."
            if changees
            else "Rien n'a changé.",
        )
        return redirect("documents:liste")
    return render(
        request,
        "documents/visibilite.html",
        {"form": form, "document": document, "versions": list(document.versions_precedentes())},
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "documents")
def retirer(request, pk):
    document = _courant_a_modifier(request, pk)
    if not document.est_courant:
        return HttpResponseGone("Ce document a déjà été remplacé ou retiré.")
    form = RetraitForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        motif = form.cleaned_data["motif"]
        raison = form.cleaned_data["raison"]
        with transaction.atomic():
            document = _verrouiller(request, document)
            if not document.est_courant:
                return HttpResponseGone("Ce document a déjà été remplacé ou retiré.")
            refus = _refus_conservation(document, raison, timezone.now(), request.user)
            if refus:
                form.add_error("raison", refus)
                return _page_retrait(request, form, document, status=409)
            # Le retrait emporte les versions précédentes : sinon un document
            # retiré pour données personnelles resterait lisible par l'ancienne.
            retires = [document, *document.versions_precedentes()]
            maintenant = timezone.now()
            stockage = document.fichier.storage
            for version in retires:
                fichier = version.fichier.name
                version.retire_le = maintenant
                version.retire_par = request.user
                version.motif_retrait = motif
                version.save(update_fields=["retire_le", "retire_par", "motif_retrait"])
                journaliser(
                    Action.DOCUMENT_RETIRE,
                    acteur=request.user,
                    objet=version,
                    empreinte=version.empreinte,
                    motif=motif,
                    raison=raison,
                )
                # Effacement imposé : tout de suite (après validation : un retrait en
                # échec garde son fichier). Sinon le fichier attend, pour que le retrait
                # s'annule (historique.annulation.purger).
                if raison == RaisonRetrait.EFFACEMENT:
                    transaction.on_commit(lambda nom=fichier: stockage.delete(nom))
        messages.success(request, f"Document « {document.titre} » retiré.")
        return redirect("documents:liste")
    return _page_retrait(request, form, document, status=400 if form.errors else 200)


def _page_retrait(request, form, document, status):
    return render(
        request,
        "documents/retirer.html",
        {
            "form": form,
            "document": document,
            "versions": list(document.versions_precedentes()),
            "conservation": echeance(document),
        },
        status=status,
    )


def _refus_conservation(document, raison, maintenant, utilisateur):
    """Seul décideur du blocage (conservation.py porte les durées)."""
    if raison == RaisonRetrait.EFFACEMENT:
        # Seul geste qui ne se défait pas : une personne le fait.
        return "L'effacement définitif est réservé à une personne." if est_agent(utilisateur) else None
    if raison == RaisonRetrait.ERREUR:
        if not erreur_encore_possible(document, maintenant):
            return "Le délai de 48 h pour une erreur de dépôt est passé."
        if document.remplace_id is not None:
            return "Ce document a des versions précédentes : déposez une version corrigée avec « Remplacer »."
        return None
    return retrait_bloque(document, maintenant)


def _nom_telechargement(document):
    """Nom proposé au téléchargement : celui du déposant, mais avec l'extension
    du type DÉTECTÉ. L'extension choisie par le déposant ne repart jamais : un
    PDF polyglotte déposé en « .hta » serait ouvert comme exécutable."""
    extension = TYPES.get(document.type_mime, "")
    nom = document.nom_origine
    base = nom.rpartition(".")[0] if "." in nom else nom  # « .bat » -> ""
    if extension and base.lower().endswith(extension):
        base = base[: -len(extension)]
    return f"{base or 'document'}{extension}"


@exige(LIRE, "documents")
def telecharger(request, pk):
    document = _document_lisible(request, pk)
    verifier(request.user, LIRE, "documents", document)
    if document.retire_le is not None:
        return HttpResponseGone("Ce document a été retiré.")
    # Toujours en pièce jointe, jamais affiché dans la page (ADR, fichier piégé).
    reponse = FileResponse(
        document.fichier.open("rb"),
        as_attachment=True,
        filename=_nom_telechargement(document),
        content_type=document.type_mime,
    )
    reponse["Cache-Control"] = "private, no-store"
    return reponse
