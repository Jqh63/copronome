"""Historique tenu par la base : complet, hors de portée de l'app, et annulable."""

import json
from datetime import date

import pytest
from django.apps import apps
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import DatabaseError, connection
from django.utils import timezone

from acces.models import Affectation, Role
from ag.models import AssembleeGenerale
from audit.management.commands.appliquer_droits_base import JOURNAUX
from audit.models import Action, JournalAudit
from copro.models import Batiment, Lot, Personne
from copro.purge import effacer
from documents.models import Document, volume_occupe
from eau.models import Compteur, Releve
from historique import annulation
from historique.annulation import Refus, annuler, gestes_annules
from historique.contexte import geste
from historique.gestes import changements
from historique.models import Ligne
from historique.suivi import METIER, SANS_HISTORIQUE, poser, tables_suivies
from incidents.models import Evenement, Incident, journaliser
from tests.test_acces import _compte
from tests.test_droits_base import ROLE, _en_tant_que_app, droits  # noqa: F401 — fixture

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(connection.vendor != "postgresql", reason="historique tenu par Postgres"),
]


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def president():
    return _compte("president@example.org", Role.PRESIDENT)


def _etat():
    """Tout le contenu métier, tel que la base le rend."""
    etat = {}
    with connection.cursor() as c:
        for table, (_, annulable) in tables_suivies().items():
            if annulable:
                c.execute(f"SELECT coalesce(json_agg(t ORDER BY id), '[]')::text FROM {table} t")  # noqa: S608
                etat[table] = json.loads(c.fetchone()[0])
    return etat


def _faire(acteur, action, origine="essai"):
    """Joue `action` dans un geste ; rend (son numéro, son résultat)."""
    with geste(acteur, origine) as identifiant:
        resultat = action()
    return Ligne.objects.filter(geste=identifiant).first().pk, resultat


def _annuler(numero, acteur, **options):
    with geste(acteur, "annulation") as identifiant:
        annuler(numero, acteur, appliquer=True, **options)
    return Ligne.objects.filter(geste=identifiant).first().pk


def _incident(auteur):
    incident = Incident.objects.create(titre="Fuite", description="Eau", signale_par=auteur)
    journaliser(incident, Evenement.Type.CREATION, auteur)
    return incident


# --- Ce qui est noté


def test_toute_table_est_suivie_ou_ecartee_avec_sa_raison():
    tables = {m._meta.db_table for m in apps.get_models(include_auto_created=True)}
    suivies = set(tables_suivies())
    assert not suivies & set(SANS_HISTORIQUE)
    assert tables == suivies | set(SANS_HISTORIQUE)
    with connection.cursor() as c:
        c.execute("SELECT tgrelid::regclass::text FROM pg_trigger WHERE tgname = 'historique'")
        assert {t for (t,) in c.fetchall()} == suivies


def test_chaque_app_maison_est_suivie():
    racine = apps.get_app_config("copro").path.rsplit("/", 1)[0]
    maison = {a.label for a in apps.get_app_configs() if a.path.rsplit("/", 1)[0] == racine}
    assert maison - {"acces", "audit", "agent", "historique"} == set(METIER)


def test_note_creation_modification_en_masse_et_suppression(president):
    _, batiment = _faire(president, lambda: Batiment.objects.create(nom="A"), "lots:creer")
    Batiment.objects.filter(pk=batiment.pk).update(nom="B")
    with connection.cursor() as c:
        c.execute("DELETE FROM copro_batiment")
    creation, modification, suppression = Ligne.objects.filter(table_nom="copro_batiment")
    assert (creation.avant, creation.apres["nom"]) == (None, "A")
    assert (creation.acteur_id, creation.origine) == (president.pk, "lots:creer")
    assert (modification.avant["nom"], modification.apres["nom"]) == ("A", "B")
    assert (suppression.avant["nom"], suppression.apres) == ("B", None)
    assert suppression.acteur_id is None and suppression.geste.startswith("tx-")


def test_enregistrer_sans_rien_changer_ne_note_rien():
    batiment = Batiment.objects.create(nom="A")
    nombre = Ligne.objects.count()
    batiment.save()
    assert Ligne.objects.count() == nombre


def test_aucun_secret_note(president):
    president.set_password("un-secret-bien-long")
    president.save()
    lignes = Ligne.objects.filter(table_nom="auth_user", objet_id=president.pk)
    assert lignes.count() == 1  # la création ; le mot de passe seul ne laisse rien
    assert not {"password", "last_login"} & lignes.get().apres.keys()


def test_une_page_signe_son_geste_et_n_en_laisse_rien(client, president):
    client.force_login(president)
    client.post("/agenda/nouveau/", {"titre": "Visite", "type": "autre", "debut": "2027-02-01T10:00"})
    ligne = Ligne.objects.get(table_nom="agenda_evenement")
    assert (ligne.acteur_id, ligne.origine) == (president.pk, "agenda:creer")
    Batiment.objects.create(nom="A")
    assert Ligne.objects.get(table_nom="copro_batiment").acteur_id is None


# --- Hors de portée de l'app


@pytest.mark.parametrize(
    "requete",
    [
        "UPDATE historique_ligne SET avant = NULL",
        "DELETE FROM historique_ligne",
        "TRUNCATE historique_ligne",
        "INSERT INTO historique_ligne (geste) VALUES ('x')",
        "DROP TRIGGER historique ON copro_batiment",
        "ALTER TABLE copro_batiment DISABLE TRIGGER historique",
        "CREATE OR REPLACE FUNCTION historique_noter() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN END'",
        "SELECT set_config('copronome.entretien', 'oui', true); DELETE FROM historique_ligne",
        "SELECT set_config('copronome.annulation', 'oui', true); DELETE FROM incidents_evenement",
        "SET session_replication_role = replica",
    ],
)
def test_l_app_ne_reecrit_pas_l_historique(droits, president, requete):  # noqa: F811
    _incident(president)
    Batiment.objects.create(nom="A")
    with pytest.raises(DatabaseError, match="permission denied|must be owner"):
        _en_tant_que_app(requete)


def test_l_app_ecrit_et_annule_sans_droit_sur_l_historique(droits, president):  # noqa: F811
    with geste(president, "essai"):
        _en_tant_que_app("INSERT INTO copro_batiment (nom, ordre) VALUES ('A', 1)")
    ligne = Ligne.objects.get(table_nom="copro_batiment")
    _en_tant_que_app(f"SELECT historique_annuler('{ligne.geste}')")
    assert not Batiment.objects.exists()
    numero, _ = _faire(president, lambda: _incident(president))
    _en_tant_que_app(f"SELECT historique_annuler('{Ligne.objects.get(pk=numero).geste}')")
    assert not Evenement.objects.exists()


def test_le_proprietaire_ne_le_reecrit_pas_par_erreur():
    Batiment.objects.create(nom="A")
    with pytest.raises(DatabaseError, match="historique : DELETE refusé"):
        with connection.cursor() as c:
            c.execute("DELETE FROM historique_ligne")


@pytest.mark.parametrize("table", JOURNAUX)
def test_les_journaux_restent_en_ajout_seul(table, president):
    _incident(president)
    with connection.cursor() as c:
        c.execute(
            "SELECT count(*) FROM pg_trigger WHERE tgname = 'ajout_seul' AND tgrelid = %s::regclass", [table]
        )
        assert c.fetchone()[0] == 1


def test_le_journal_d_audit_ne_s_annule_pas():
    JournalAudit.objects.create(action=Action.CONNEXION)
    with pytest.raises(DatabaseError, match="ajout seul"):
        with connection.cursor() as c:
            c.execute("SELECT set_config('copronome.annulation', 'oui', true)")
            c.execute("DELETE FROM audit_journalaudit")


# --- Annulation


def test_annule_puis_annule_l_annulation(president):
    lot = Lot.objects.create(numero="1", batiment=Batiment.objects.create(nom="A"), type="appartement")
    compteur = Compteur.objects.create(numero="E-1", lot=lot)
    avant = _etat()

    def melange():
        _incident(president)
        Releve.objects.create(compteur=compteur, releve_le=date(2026, 12, 1), index="12.50", source="cs")
        Lot.objects.filter(pk=lot.pk).update(numero="2")
        Lot.objects.filter(pk=lot.pk).update(numero="3")  # deux fois la même ligne

    numero, _ = _faire(president, melange)
    apres = _etat()
    assert apres != avant
    retour = _annuler(numero, president)
    assert _etat() == avant
    assert JournalAudit.objects.get(action=Action.GESTE_ANNULE).detail["geste"] == numero
    with pytest.raises(Refus, match="déjà annulé"):
        _annuler(numero, president)
    _annuler(retour, president)
    assert _etat() == apres
    assert Ligne.objects.get(pk=numero).geste not in gestes_annules()
    _annuler(numero, president)
    assert _etat() == avant


def test_annule_une_suppression(president):
    personne = Personne.objects.create(nom="Dupont", prenom="Fictif")
    avant = _etat()
    numero, _ = _faire(president, personne.delete)
    _annuler(numero, president)
    assert _etat() == avant


def test_le_controle_ne_change_rien(president):
    numero, _ = _faire(president, lambda: Batiment.objects.create(nom="A"))
    avant, lignes = _etat(), Ligne.objects.count()
    with geste(president, "controle"):
        annuler(numero, president)
    assert (_etat(), Ligne.objects.count()) == (avant, lignes)


def test_refuse_si_change_depuis(president):
    numero, batiment = _faire(president, lambda: Batiment.objects.create(nom="A"))
    Batiment.objects.update(nom="B")
    with pytest.raises(Refus, match="changé depuis"):
        _annuler(numero, president)
    assert Batiment.objects.get().nom == "B"


def test_refuse_si_quelqu_un_s_en_sert(president):
    numero, batiment = _faire(president, lambda: Batiment.objects.create(nom="A"))
    Lot.objects.create(numero="1", batiment=batiment, type="cave")
    with pytest.raises(Refus, match="s'en servent"):
        _annuler(numero, president)
    assert Batiment.objects.exists()


def test_refuse_a_travers_un_changement_de_schema(president):
    numero, _ = _faire(president, lambda: Batiment.objects.create(nom="A"))
    with connection.cursor() as c:
        c.execute("ALTER TABLE copro_batiment ADD COLUMN etages integer")
    with pytest.raises(Refus, match="changé de version"):
        _annuler(numero, president)


def test_refuse_un_acces_et_le_geste_d_un_autre(president):
    autre = _compte("cs@example.org", Role.MEMBRE_CS)
    acces = Affectation.objects.get(utilisateur=autre)
    numero, _ = _faire(president, acces.delete)
    with pytest.raises(Refus, match="Membres"):
        _annuler(numero, president)
    numero, _ = _faire(president, lambda: Batiment.objects.create(nom="A"))
    with pytest.raises(Refus, match="quelqu'un d'autre"):
        _annuler(numero, autre, les_siens=True)
    with pytest.raises(Refus, match="inconnu"):
        _annuler(10**9, president)


def test_refuse_une_assemblee_close(president):
    assemblee = AssembleeGenerale.objects.create(titre="AG", date=date(2027, 5, 1))
    numero, _ = _faire(
        president, lambda: AssembleeGenerale.objects.filter(pk=assemblee.pk).update(lieu="Salle")
    )
    cloture, _ = _faire(
        president, lambda: AssembleeGenerale.objects.filter(pk=assemblee.pk).update(close_le=timezone.now())
    )
    with pytest.raises(Refus, match="clôturée"):
        _annuler(numero, president)
    with pytest.raises(Refus, match="depuis sa page"):
        _annuler(cloture, president)


# --- Fichiers, effacement, durée


def _document(president):
    document = Document(titre="Devis", categorie="devis", type_mime="application/pdf", taille=3)
    document.fichier.save("x.pdf", ContentFile(b"pdf"), save=False)
    document.save()
    return document


def _retirer(document):
    return Document.objects.filter(pk=document.pk).update(retire_le=timezone.now())


def test_fichier_retire_garde_puis_efface(president, monkeypatch):
    document = _document(president)
    numero, _ = _faire(president, lambda: _retirer(document))
    assert annulation.purger() == (0, 0) and volume_occupe() == 3
    _annuler(numero, president)
    monkeypatch.setattr(annulation, "FICHIERS_JOURS", -1)
    assert annulation.purger() == (0, 0)  # contrôle : un fichier en service reste
    numero, _ = _faire(president, lambda: _retirer(document))
    assert annulation.purger() == (0, 1) and volume_occupe() == 0
    assert not default_storage.exists(document.fichier.name)
    with pytest.raises(Refus, match="effacé pour de bon"):
        _annuler(numero, president)


def test_depot_annule_compte_dans_le_quota_tant_que_le_fichier_reste(president, monkeypatch):
    numero, document = _faire(president, lambda: _document(president))
    assert volume_occupe() == 3  # contrôle : en service, compté une seule fois
    retour = _annuler(numero, president)
    assert not Document.objects.exists() and default_storage.exists(document.fichier.name)
    assert volume_occupe() == 3
    _annuler(retour, president)
    assert volume_occupe() == 3
    _annuler(Ligne.objects.latest("pk").pk, president)
    monkeypatch.setattr(annulation, "FICHIERS_JOURS", -1)
    assert annulation.purger() == (0, 1) and volume_occupe() == 0


def test_effacer_une_personne_vaut_pour_son_historique(president):
    numero, personne = _faire(
        president, lambda: Personne.objects.create(nom="Dupont", email="dupont@example.org")
    )
    with pytest.raises(DatabaseError, match="son historique reste"), connection.cursor() as c:
        c.execute("SAVEPOINT s")
        try:
            annulation.effacer("copro_personne", personne.pk)
        finally:
            c.execute("ROLLBACK TO s")
    effacer(personne, date(2020, 1, 1), date(2026, 1, 1))
    lignes = Ligne.objects.filter(table_nom="copro_personne")
    assert lignes.count() == 2 and all(li.effacee and li.avant is li.apres is None for li in lignes)
    with pytest.raises(Refus, match="effacées"):
        _annuler(numero, president)


def test_oublie_apres_douze_mois():
    Batiment.objects.create(nom="A")
    Batiment.objects.create(nom="B")
    with connection.cursor() as c:
        c.execute("SELECT set_config('copronome.entretien', 'oui', true)")
        c.execute(
            "UPDATE historique_ligne SET cree_le = now() - interval '13 months' WHERE apres ->> 'nom' = 'A'"
        )
        c.execute("SELECT set_config('copronome.entretien', '', true)")
    assert annulation.purger()[0] == 1
    assert Ligne.objects.get().apres["nom"] == "B"


def test_reposer_les_triggers_est_sans_effet():
    poser(connection)
    Batiment.objects.create(nom="A")
    assert Ligne.objects.count() == 1


# --- Page


def test_page_montre_et_annule(client, president):
    numero, _ = _faire(president, lambda: Batiment.objects.create(nom="Tilleuls"))
    client.force_login(president)
    assert "Tilleuls" in client.get("/historique/").content.decode()
    assert "Annuler ce geste" in client.get(f"/historique/{numero}/").content.decode()
    assert Batiment.objects.exists()
    assert client.get(f"/historique/{numero}/annuler/").status_code == 405
    assert client.post(f"/historique/{numero}/annuler/").status_code == 302
    assert not Batiment.objects.exists()
    page = client.get(f"/historique/{numero}/").content.decode()
    assert "déjà annulé" in page and "Annuler ce geste" not in page
    assert client.get("/historique/999999999/").status_code == 404


ATTENDU = {  # (lire, annuler)
    Role.ADMIN: (200, 403),
    Role.PRESIDENT: (200, 302),
    Role.MEMBRE_CS: (403, 403),
    Role.CONTROLEUR: (403, 403),
    Role.SYNDIC_NON_PRO: (403, 403),
    Role.SYNDIC: (403, 403),
    Role.COPROPRIETAIRE: (403, 403),
    Role.AGENT: (200, 403),
}


@pytest.mark.parametrize("role", list(Role))
def test_matrice_role_historique(client, role):
    numero, _ = _faire(None, lambda: Batiment.objects.create(nom="A"))
    client.force_login(_compte(f"{role}@example.org", role))
    lu = client.get("/historique/").status_code
    assert (lu, client.post(f"/historique/{numero}/annuler/").status_code) == ATTENDU[role]


# --- L'app ne fabrique ni n'efface d'historique (panel du 2026-12-26)


@pytest.mark.parametrize("table", ["TEMP TABLE copro_personne", "TABLE public.fausse"])
def test_l_app_ne_fabrique_pas_de_fausses_lignes(droits, table):  # noqa: F811
    """Le trigger tourne sous le propriétaire : posé par l'app sur une table à
    elle, il noterait des états inventés, qu'une annulation remettrait en place."""
    avant = Ligne.objects.count()
    with pytest.raises(DatabaseError, match="(?i)permission denied"):
        _en_tant_que_app(f"CREATE {table} (id bigint, nom text)")
    assert Ligne.objects.count() == avant


def test_l_app_ne_pose_pas_le_trigger_meme_sur_une_table_a_elle(droits):  # noqa: F811
    with connection.cursor() as c:
        c.execute("CREATE TEMP TABLE copro_personne (id bigint, nom text)")
        c.execute(f"ALTER TABLE pg_temp.copro_personne OWNER TO {ROLE}")
    with pytest.raises(DatabaseError, match="permission denied for function"):
        _en_tant_que_app(
            "CREATE TRIGGER faux AFTER INSERT ON pg_temp.copro_personne"
            " FOR EACH ROW EXECUTE FUNCTION historique_noter('{}', 'true')"
        )


def test_dater_un_effacement_ne_suffit_pas_a_vider_l_historique(droits):  # noqa: F811
    personne = Personne.objects.create(nom="Vivante")
    with pytest.raises(DatabaseError, match="son historique reste"):
        _en_tant_que_app(
            f"UPDATE copro_personne SET efface_le = now() WHERE id = {personne.pk};"  # noqa: S608
            f" SELECT historique_effacer('copro_personne', {personne.pk})"
        )
    assert not Ligne.objects.filter(table_nom="copro_personne", effacee=True).exists()


def test_page_dit_l_operation_en_clair_et_tait_les_champs_restes_vides(client, president):
    numero, _ = _faire(president, lambda: Personne.objects.create(nom="Dupont", email="d@example.org"))
    client.force_login(president)
    page = client.get(f"/historique/{numero}/").content.decode()
    assert "Personne « Dupont » : création" in page
    assert "(vide) → d@example.org" in page
    assert "(vide) → (vide)" not in page
    assert "personne « Dupont » : création" in client.get("/historique/").content.decode()


def test_zero_et_non_ne_se_lisent_pas_vide():
    ligne = Ligne(table_nom="x", avant={"n": 0, "ok": False, "t": None}, apres={"n": 2, "ok": True, "t": ""})
    assert changements(ligne) == [("n", "0", "2"), ("ok", "non", "oui")]
