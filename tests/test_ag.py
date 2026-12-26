"""Assemblées générales, lot 1 : ordre du jour, repli conditionnel, demande
d'inscription à notifier au syndic, droits rôle par rôle."""

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db.models import ProtectedError
from django.urls import reverse

from acces.models import Role
from ag.models import EXPLICATIONS_MAJORITE, AssembleeGenerale, Majorite, Resolution, ajouter, deplacer
from ag.resolutions_types import RESOLUTIONS_TYPES
from copro.models import Batiment
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db


@pytest.fixture
def ag():
    return AssembleeGenerale.objects.create(titre="AG 2027", notes="note interne")


@pytest.fixture
def president(client):
    client.force_login(_compte("president@example.org", Role.PRESIDENT))
    return client


def _resolution(ag, titre, majorite=Majorite.ARTICLE_25, **champs):
    return ajouter(
        Resolution(assemblee=ag, titre=titre, texte=f"{titre} : texte.", majorite=majorite, **champs)
    )


def _titres(ag):
    return [(r.numero, r.titre) for r in ag.ordre_du_jour()]


# Ordre du jour et repli


def test_les_resolutions_se_numerotent_dans_l_ordre_d_ajout(ag):
    _resolution(ag, "Comptes")
    _resolution(ag, "Syndic")
    assert _titres(ag) == [(1, "Comptes"), (2, "Syndic")]


def test_deplacer_echange_deux_voisines_et_s_arrete_aux_bords(ag):
    a, b = _resolution(ag, "A"), _resolution(ag, "B")
    deplacer(b, -1)
    assert _titres(ag) == [(1, "B"), (2, "A")]
    deplacer(b, -1)
    deplacer(a, 1)
    assert _titres(ag) == [(1, "B"), (2, "A")]


def test_deplacer_apres_une_suppression_garde_des_rangs_distincts(ag):
    a, b, c = (_resolution(ag, t) for t in "ABC")
    b.delete()
    deplacer(c, -1)
    d = _resolution(ag, "D")
    assert _titres(ag) == [(1, "C"), (2, "A"), (3, "D")]
    assert len({r.rang for r in ag.resolutions.all()}) == 3
    assert d.rang == 3


def test_le_repli_cite_le_numero_a_jour_de_la_resolution_visee(ag):
    syndic = _resolution(ag, "Syndic")
    _resolution(ag, "Repli", si_rejet_de=syndic)
    comptes = _resolution(ag, "Comptes")
    deplacer(comptes, -1)
    deplacer(comptes, -1)
    ordre = ag.ordre_du_jour()
    assert [r.titre for r in ordre] == ["Comptes", "Syndic", "Repli"]
    assert ordre[2].condition.numero == 2


def test_un_repli_ne_passe_pas_avant_la_resolution_visee(ag):
    syndic = _resolution(ag, "Syndic")
    repli = _resolution(ag, "Repli", si_rejet_de=syndic)
    for resolution, sens in ((repli, -1), (syndic, 1)):
        with pytest.raises(ValidationError, match="repli"):
            deplacer(resolution, sens)
    assert _titres(ag) == [(1, "Syndic"), (2, "Repli")]


def test_supprimer_la_resolution_visee_est_refuse(ag, president):
    syndic = _resolution(ag, "Syndic")
    _resolution(ag, "Repli", si_rejet_de=syndic)
    with pytest.raises(ProtectedError):
        syndic.delete()
    page = president.post(reverse("ag:supprimer_resolution", args=[syndic.pk]), follow=True).content.decode()
    assert "dépend de celle-ci (repli ou suite)" in page
    assert ag.resolutions.count() == 2


def test_repli_refuse_sur_une_autre_assemblee_un_point_sans_vote_ou_plus_bas(ag):
    ailleurs = _resolution(AssembleeGenerale.objects.create(titre="Autre"), "Ailleurs")
    info = _resolution(ag, "Info", majorite=Majorite.SANS_VOTE)
    for visee in (ailleurs, info):
        with pytest.raises(ValidationError):
            _resolution(ag, "Repli", si_rejet_de=visee)
    haut, bas = _resolution(ag, "Haut"), _resolution(ag, "Bas")
    haut.si_rejet_de = bas
    with pytest.raises(ValidationError, match="après"):
        haut.full_clean()


def test_une_resolution_visee_par_un_repli_reste_votee(ag):
    syndic = _resolution(ag, "Syndic")
    _resolution(ag, "Repli", si_rejet_de=syndic)
    syndic.majorite = Majorite.SANS_VOTE
    with pytest.raises(ValidationError, match="dépend"):
        syndic.full_clean()


def test_une_suite_suit_les_memes_regles_qu_un_repli(ag, president):
    syndic = _resolution(ag, "Syndic")
    suite = _resolution(ag, "Suite", si_adoption_de=syndic)
    assert ag.ordre_du_jour()[1].condition.numero == 1
    with pytest.raises(ValidationError, match="après"):
        deplacer(suite, -1)
    syndic.majorite = Majorite.SANS_VOTE
    with pytest.raises(ValidationError, match="dépend"):
        syndic.full_clean()
    supprimer = reverse("ag:supprimer_resolution", args=[syndic.pk])
    assert "dépend de celle-ci" in president.post(supprimer, follow=True).content.decode()
    assert ag.resolutions.count() == 2


def test_une_suite_ne_peut_pas_etre_aussi_un_repli(ag):
    a, b = _resolution(ag, "A"), _resolution(ag, "B")
    with pytest.raises(ValidationError, match="une seule condition"):
        _resolution(ag, "C", si_rejet_de=a, si_adoption_de=b)


def test_suite_refusee_sur_une_autre_assemblee_un_point_sans_vote_ou_plus_bas(ag):
    ailleurs = _resolution(AssembleeGenerale.objects.create(titre="Autre"), "Ailleurs")
    info = _resolution(ag, "Info", majorite=Majorite.SANS_VOTE)
    for visee in (ailleurs, info):
        with pytest.raises(ValidationError):
            _resolution(ag, "Suite", si_adoption_de=visee)
    haut, bas = _resolution(ag, "Haut"), _resolution(ag, "Bas")
    haut.si_adoption_de = bas
    with pytest.raises(ValidationError, match="après"):
        haut.full_clean()


def test_pages_disent_qu_une_suite_attend_l_adoption(ag, president):
    syndic = _resolution(ag, "Syndic")
    _resolution(ag, "Suite", si_adoption_de=syndic)
    for nom, attendu in (
        ("detail", "Votée seulement si la résolution n° 1 est adoptée."),
        ("demande", "seulement si la question n° 1 est adoptée."),
        ("convocation", "seulement si la question n° 1 est adoptée."),
        ("formulaire_vote", "seulement si la question n° 1 est adoptée"),
    ):
        page = president.get(reverse(f"ag:{nom}", args=[ag.pk])).content.decode()
        assert attendu in page and "n'est pas adoptée" not in page, nom


# Résolutions types


def test_chaque_majorite_a_son_explication():
    assert set(EXPLICATIONS_MAJORITE) == set(Majorite)


@pytest.mark.parametrize("type_", RESOLUTIONS_TYPES, ids=lambda t: t.code)
def test_resolution_type_sourcee_et_valide(ag, type_):
    assert "Loi du 10 juillet 1965, art. " in type_.fondement
    assert type_.code.isascii()
    resolution = ajouter(Resolution(assemblee=ag, **type_.initial()))
    # Une trame porte des « … » ; seule la dispense se vote telle quelle.
    assert resolution.a_completer == (type_.code != "dispense-concurrence")


# Majorités lues sur Légifrance le 2026-12-23 : une faute ici fausse un vote.
@pytest.mark.parametrize(
    "code, majorite",
    [
        ("designation-syndic", "25"),  # art. 25 c
        ("conseil-syndical", "25"),  # art. 25 c
        ("dispense-concurrence", "25"),  # art. 21
        ("budget", "24"),  # art. 24 I
        ("approbation-comptes", "24"),  # art. 24 I
        ("travaux-entretien", "24"),  # art. 24 II a
        ("travaux-amelioration", "25"),  # art. 25 n
        ("delegation-cs", "25"),  # art. 25 a
        ("reglement", "26"),  # art. 26 b
        ("fonds-travaux", "24"),  # art. 14-2-1 I et 24 I
        ("fonds-travaux-superieur", "25"),  # art. 14-2-1 I, dernier alinéa
        ("assurance-rc", "24"),  # art. 18 I
        ("assurance-rc-cs", "24"),  # art. 21-4 et 24 I
        ("convention-syndic", "24"),  # art. 18-1 A II
    ],
)
def test_majorite_des_resolutions_types(code, majorite):
    assert {t.code: t.majorite for t in RESOLUTIONS_TYPES}[code] == majorite


# Parcours


def test_parcours_creer_ajouter_puis_modifier(president):
    reponse = president.post(reverse("ag:creer"), {"titre": "AG 2027"}, follow=True)
    ag = AssembleeGenerale.objects.get()
    assert "À fixer" in reponse.content.decode()

    ajout = reverse("ag:ajouter_resolution", args=[ag.pk])
    formulaire = president.get(ajout, {"modele": "designation-syndic"}).context["form"]
    donnees = {k: v for k, v in formulaire.initial.items() if v is not None}
    assert donnees["majorite"] == Majorite.ARTICLE_25
    page = president.post(ajout, donnees, follow=True).content.decode()
    assert "Texte à compléter" in page

    resolution = ag.resolutions.get()
    donnees["texte"] = "L'assemblée désigne Copropriétaire 03 Exemple."
    page = president.post(
        reverse("ag:modifier_resolution", args=[resolution.pk]), donnees, follow=True
    ).content.decode()
    assert "Copropriétaire 03 Exemple" in page and "Texte à compléter" not in page


def test_formulaire_ne_propose_en_repli_que_les_resolutions_du_dessus(ag, president):
    a, b, c = (_resolution(ag, t) for t in "ABC")
    page = president.get(reverse("ag:modifier_resolution", args=[b.pk]))
    assert list(page.context["form"].fields["si_rejet_de"].queryset) == [a]
    page = president.get(reverse("ag:ajouter_resolution", args=[ag.pk]))
    assert list(page.context["form"].fields["si_rejet_de"].queryset) == [a, b, c]


def test_formulaire_refuse_un_repli_d_une_autre_assemblee(ag, president):
    ailleurs = _resolution(AssembleeGenerale.objects.create(titre="Autre"), "Ailleurs")
    reponse = president.post(
        reverse("ag:ajouter_resolution", args=[ag.pk]),
        {"titre": "X", "texte": "X", "majorite": "25", "si_rejet_de": ailleurs.pk},
    )
    assert reponse.status_code == 400
    assert not ag.resolutions.exists()


def test_modele_ou_sens_inconnu_404(ag, president):
    resolution = _resolution(ag, "A")
    assert president.get(reverse("ag:ajouter_resolution", args=[ag.pk]), {"modele": "x"}).status_code == 404
    deplacer_url = reverse("ag:deplacer_resolution", args=[resolution.pk])
    assert president.post(deplacer_url, {"sens": "x"}).status_code == 404
    assert president.get(deplacer_url).status_code == 405


# Demande d'inscription à l'ordre du jour


def test_demande_reprend_l_ordre_les_pieces_et_le_repli(ag, president):
    syndic = _resolution(ag, "Syndic", pieces="Projet de contrat\n\nFiche d'information")
    _resolution(ag, "Repli", si_rejet_de=syndic)
    page = president.get(reverse("ag:demande", args=[ag.pk])).content.decode()
    assert "article 10 du décret n° 67-223 du 17 mars 1967" in page
    assert page.index("Question n° 1 : Syndic") < page.index("Question n° 2 : Repli")
    assert "seulement si la question n° 1 n'est pas adoptée" in page
    assert "<li>Projet de contrat</li><li>Fiche d&#x27;information</li>" in page
    assert "note interne" not in page
    assert "Pas encore prête" not in page


def test_demande_signale_les_textes_a_completer(ag, president):
    _resolution(ag, "Syndic …")
    page = president.get(reverse("ag:demande", args=[ag.pk])).content.decode()
    assert "Pas encore prête" in page and "la résolution n° 1" in page


def test_demande_au_nom_du_cs_ou_de_coproprietaires(ag, president):
    _resolution(ag, "Syndic")
    url = reverse("ag:demande", args=[ag.pk])
    assert "Pour le conseil syndical, son président" in president.get(url).content.decode()
    page = president.get(url, {"demandeur": "coproprietaires"}).content.decode()
    assert "nous vous notifions" in page and "Pour le conseil syndical" not in page
    assert president.get(url, {"demandeur": "x"}).status_code == 404


# Droits

ATTENDU = {  # (lecture, écriture)
    Role.ADMIN: (200, 403),
    Role.PRESIDENT: (200, 302),
    Role.AGENT: (200, 302),
    Role.MEMBRE_CS: (200, 302),
    Role.CONTROLEUR: (200, 403),
    Role.SYNDIC_NON_PRO: (200, 302),
    Role.SYNDIC: (403, 403),
    Role.COPROPRIETAIRE: (403, 403),
}


@pytest.mark.parametrize("role", list(Role))
def test_matrice_role_ag(client, ag, role):
    resolution = _resolution(ag, "A")
    client.force_login(_compte(f"{role}@example.org", role))
    lecture, ecriture = ATTENDU[role]
    for nom, args in (("liste", []), ("detail", [ag.pk]), ("demande", [ag.pk])):
        assert client.get(reverse(f"ag:{nom}", args=args)).status_code == lecture, nom
    deplacement = client.post(reverse("ag:deplacer_resolution", args=[resolution.pk]), {"sens": "monter"})
    assert deplacement.status_code == ecriture
    assert client.post(reverse("ag:creer"), {"titre": "X"}).status_code == ecriture
    if lecture == 200:
        page = client.get(reverse("ag:detail", args=[ag.pk])).content.decode()
        assert ("Ajouter une résolution" in page) == (ecriture == 302)


def test_compte_limite_a_un_batiment_n_accede_pas_aux_assemblees(client, ag):
    call_command("charger_demo")
    batiment = Batiment.objects.first()
    client.force_login(_compte("bat@example.org", Role.PRESIDENT, batiment=batiment))
    assert client.get(reverse("ag:liste")).status_code == 403
    assert client.get(reverse("ag:detail", args=[ag.pk])).status_code == 403


def test_demo_porte_une_assemblee_prete_a_envoyer(president):
    call_command("charger_demo", "--activite")
    ag = AssembleeGenerale.objects.get()
    ordre = ag.ordre_du_jour()
    assert [r.a_completer for r in ordre] == [False] * 3
    assert ordre[2].condition == ordre[1]
