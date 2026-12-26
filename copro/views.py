from django import forms
from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import reverse

from acces.droits import ECRIRE, LIRE, batiments_visibles, exige
from audit.models import Action, journaliser
from copro.listes import par_batiment
from copro.models import Copropriete, Lot


@exige(LIRE, "structure")
def liste_lots(request):
    lots = Lot.objects.select_related("batiment").prefetch_related("tantiemes__cle")
    visibles = batiments_visibles(request.user, LIRE, "structure")
    if visibles is not None:
        lots = lots.filter(batiment_id__in=visibles)
    return render(request, "copro/lots.html", {"batiments": par_batiment(lots)})


class IdentiteForm(forms.ModelForm):
    class Meta:
        model = Copropriete
        fields = ["nom", "commune", "code_insee", "adresse", "immatriculation", "syndic", "contact_donnees"]


@exige(ECRIRE, "identite")
def identite(request):
    """Identité de l'instance, saisie dans l'app par qui gère la structure
    (président du CS, syndic non professionnel) sur toute la copropriété :
    sans commande ni admin. Le
    nom s'affiche dans les mails, d'où la trace de chaque changement."""
    copropriete = Copropriete.courante()
    form = IdentiteForm(request.POST or None, instance=copropriete)
    if request.method == "POST" and form.is_valid():
        # Le syndic et le contact peuvent être une personne : le journal, en ajout
        # seul, dit qu'ils ont changé sans recevoir leur nom ni leur adresse.
        changes = {
            c: "modifié"
            if c in ("syndic", "contact_donnees")
            else [str(form.initial.get(c, "")), str(form.cleaned_data[c])]
            for c in form.changed_data
        }
        copropriete = form.save()
        if changes:
            journaliser(Action.COPROPRIETE_MODIFIEE, request.user, copropriete, champs=changes)
        messages.success(request, "Identité enregistrée." if changes else "Rien n'a changé.")
        return redirect(reverse("identite"))
    return render(request, "copro/identite.html", {"form": form}, status=400 if form.errors else 200)
