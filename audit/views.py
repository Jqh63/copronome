"""Consultation et export du journal d'audit (droit « lire audit » :
admin technique et président du CS, cf. acces.droits)."""

import csv
import json

from django import forms
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse, StreamingHttpResponse
from django.shortcuts import render
from django.utils import timezone

from acces.droits import LIRE, exige, filtre_documents
from audit.models import Action, JournalAudit, journaliser
from documents.models import Document

PAR_PAGE = 100


class FiltreForm(forms.Form):
    action = forms.ChoiceField(choices=[("", "Toutes")] + Action.choices, required=False)
    acteur = forms.CharField(max_length=254, required=False, help_text="Identifiant, ou une partie")
    du = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    au = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))


def _filtrer(request):
    form = FiltreForm(request.GET or None)
    # Une entrée sur un document ne se montre qu'à qui peut lire ce document
    # (visibilité, bâtiment) : son titre et son détail (catégorie, motif de
    # retrait) en disent autant que le document. Le syndic non professionnel
    # lit le journal mais pas les documents réservés au CS (acces.droits).
    lisibles = Document.objects.filter(filtre_documents(request.user)).values_list("pk", flat=True)
    entrees = JournalAudit.objects.exclude(
        Q(objet_type="documents.document") & ~Q(objet_id__in=[str(pk) for pk in lisibles])
    )
    filtres = {}
    if form.is_valid():
        filtres = {k: v for k, v in form.cleaned_data.items() if v}
        if "action" in filtres:
            entrees = entrees.filter(action=filtres["action"])
        if "acteur" in filtres:
            entrees = entrees.filter(acteur_nom__icontains=filtres["acteur"])
        if "du" in filtres:
            entrees = entrees.filter(cree_le__date__gte=filtres["du"])
        if "au" in filtres:
            entrees = entrees.filter(cree_le__date__lte=filtres["au"])
    return form, entrees, filtres


@exige(LIRE, "audit")
def journal(request):
    form, entrees, _ = _filtrer(request)
    page = Paginator(entrees, PAR_PAGE).get_page(request.GET.get("page"))
    # Paramètres de filtre à garder dans les liens de pagination et d'export.
    parametres = request.GET.copy()
    parametres.pop("page", None)
    return render(
        request,
        "audit/journal.html",
        {"form": form, "page": page, "parametres": parametres.urlencode()},
        status=400 if form.errors else 200,
    )


def _cellule(valeur):
    # Un tableur exécute une cellule qui commence par = + - @ (injection de
    # formule, OWASP « CSV Injection ») : on la préfixe d'une apostrophe.
    texte = str(valeur)
    return "'" + texte if texte[:1] in ("=", "+", "-", "@", "\t", "\r") else texte


@exige(LIRE, "audit")
def exporter(request):
    form, entrees, filtres = _filtrer(request)
    if form.errors:
        return HttpResponse("Filtre invalide.", status=400, content_type="text/plain; charset=utf-8")
    # Le journal croît sans borne (ajout seul, échecs de connexion anonymes
    # compris) : l'export part en flux, sans charger toutes les lignes en
    # mémoire. Il est figé à la dernière entrée existante, pour que le
    # décompte journalisé et les lignes envoyées coïncident.
    derniere = JournalAudit.objects.order_by("-pk").values_list("pk", flat=True).first() or 0
    entrees = entrees.filter(pk__lte=derniere)
    # L'export fait sortir le journal de l'application : il se journalise
    # lui-même, avant l'envoi, avec les filtres et le nombre de lignes.
    journaliser(
        Action.JOURNAL_EXPORTE,
        acteur=request.user,
        filtres={k: str(v) for k, v in filtres.items()},
        lignes=entrees.count(),
    )
    nom = f"journal-audit-{timezone.localdate():%Y-%m-%d}.csv"
    reponse = StreamingHttpResponse(_lignes_csv(entrees), content_type="text/csv; charset=utf-8")
    reponse["Content-Disposition"] = f'attachment; filename="{nom}"'
    reponse["Cache-Control"] = "private, no-store"
    return reponse


class _Tampon:
    """Pseudo-fichier pour csv.writer : rend la ligne au lieu de l'écrire."""

    def write(self, valeur):
        return valeur


def _lignes_csv(entrees):
    yield "\ufeff"  # BOM : accents lisibles à l'ouverture dans un tableur
    ecrivain = csv.writer(_Tampon(), delimiter=";")
    yield ecrivain.writerow(["date", "acteur", "action", "objet_type", "objet_id", "objet", "detail"])
    for e in entrees.iterator(chunk_size=2000):
        yield ecrivain.writerow(
            _cellule(v)
            for v in (
                timezone.localtime(e.cree_le).isoformat(timespec="seconds"),
                e.acteur_nom,
                e.get_action_display(),
                e.objet_type,
                e.objet_id,
                e.objet_libelle,
                json.dumps(e.detail, ensure_ascii=False, sort_keys=True),
            )
        )
