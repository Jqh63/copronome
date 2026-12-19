"""Mails du suivi des problèmes (panel du 2026-12-19) : nouveau problème
signalé aux comptes qui le voient, récap hebdomadaire du lundi."""

import datetime
from unittest import mock

import pytest
from django.core import mail
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from acces.models import Role
from copro.models import Batiment, Lot
from incidents.models import Incident, RecapHebdo, Statut
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db

LUNDI = datetime.date(2026, 12, 21)
MARDI = datetime.date(2026, 12, 22)


@pytest.fixture
def equipe():
    call_command("charger_demo")
    bat_a = Batiment.objects.get(nom="Bâtiment A")
    return {
        "auteur": _compte("auteur@example.org", Role.MEMBRE_CS),
        "president": _compte("president@example.org", Role.PRESIDENT),
        "membre_a": _compte("membre-a@example.org", Role.MEMBRE_CS, batiment=bat_a),
        "copro": _compte("copro@example.org", Role.COPROPRIETAIRE),
    }


def _signaler(client, auteur, lot, priorite="normale", capture=None):
    client.force_login(auteur)
    donnees = {"titre": "Fuite escalier", "description": "Ça coule", "priorite": priorite, "lot": lot.pk}
    with capture(execute=True):
        return client.post(reverse("incidents:creer"), donnees)


def test_nouveau_probleme_prevenu_a_qui_le_voit_sauf_l_auteur(
    client, equipe, django_capture_on_commit_callbacks
):
    _signaler(
        client, equipe["auteur"], Lot.objects.get(numero="B01"), capture=django_capture_on_commit_callbacks
    )
    destinataires = sorted(m.to[0] for m in mail.outbox)
    # Le membre du bâtiment A ne voit pas un problème du B ; le copropriétaire n'a pas accès.
    assert destinataires == ["president@example.org"]
    assert all(len(m.to) == 1 for m in mail.outbox)
    assert "Fuite escalier" in mail.outbox[0].subject and "URGENT" not in mail.outbox[0].subject


def test_nouveau_probleme_du_batiment_a_prevenu_au_membre_du_a(
    client, equipe, django_capture_on_commit_callbacks
):
    _signaler(
        client,
        equipe["auteur"],
        Lot.objects.get(numero="A02"),
        "urgente",
        capture=django_capture_on_commit_callbacks,
    )
    assert sorted(m.to[0] for m in mail.outbox) == ["membre-a@example.org", "president@example.org"]
    assert all(m.subject.split(" : ", 1)[1].startswith("URGENT") for m in mail.outbox)


def test_relais_en_panne_n_empeche_pas_le_signalement(client, equipe, django_capture_on_commit_callbacks):
    with mock.patch("incidents.notifications.send_mail", side_effect=OSError("relais injoignable")):
        reponse = _signaler(
            client,
            equipe["auteur"],
            Lot.objects.get(numero="B01"),
            capture=django_capture_on_commit_callbacks,
        )
    assert reponse.status_code == 302 and Incident.objects.count() == 1


def _recap(jour, *args):
    with mock.patch("django.utils.timezone.localdate", return_value=jour):
        call_command("envoyer_recap", *args)


def test_recap_le_lundi_une_seule_fois_et_seulement_a_qui_a_quelque_chose(equipe):
    lot_b = Lot.objects.get(numero="B01")
    bat_b = lot_b.batiment
    Incident.objects.create(
        titre="Porte du hall", description="x", priorite="urgente", lot=lot_b, batiment=bat_b
    )
    Incident.objects.create(
        titre="Ascenseur",
        description="x",
        lot=lot_b,
        batiment=bat_b,
        relance_prevue_le=LUNDI - datetime.timedelta(days=1),
    )
    Incident.objects.create(titre="Ancien", description="x", lot=lot_b, batiment=bat_b)
    Incident.objects.filter(titre="Ancien").update(statut=Statut.CLOS)
    _recap(MARDI)
    assert mail.outbox == []
    _recap(LUNDI)
    _recap(LUNDI)  # boucle redémarrée le même jour
    assert RecapHebdo.objects.count() == 1
    destinataires = sorted(m.to[0] for m in mail.outbox)
    # Le membre du A ne voit aucun problème du B ; le copropriétaire n'a accès à rien.
    assert destinataires == ["auteur@example.org", "president@example.org"]
    corps = mail.outbox[0].body
    assert "Problèmes en cours : 2, dont 1 urgent(s)." in corps
    assert "URGENT — Porte du hall" in corps
    assert "Relances du syndic à faire :" in corps and "Ascenseur" in corps
    assert "Ancien" not in corps


def test_recap_rendez_vous_des_7_jours(equipe):
    from agenda.models import Evenement

    maintenant = timezone.now()
    Evenement.objects.create(titre="Visite chaudière", debut=maintenant + datetime.timedelta(days=2))
    Evenement.objects.create(titre="Trop loin", debut=maintenant + datetime.timedelta(days=20))
    call_command("envoyer_recap", "--forcer")
    corps = next(m.body for m in mail.outbox if m.to == ["president@example.org"])
    assert "Visite chaudière" in corps and "Trop loin" not in corps
