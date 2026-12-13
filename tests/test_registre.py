"""Registre des instances (exploitation/registre.py) : invariants du § 4 de l'ADR."""

from pathlib import Path

import pytest

from exploitation import registre as r

EXEMPLE = Path(__file__).resolve().parent.parent / "exploitation" / "registre.exemple.toml"


def instance(**champs):
    base = {"id": "iaaaa0000bbbb", "slug": "les-tilleuls-vichy", "nom": "Les Tilleuls", "commune": "Vichy"}
    base["etat"] = "active"
    return base | champs


def donnees(*instances, **racine):
    return {"version": 1, "domaine": "copro.example.org", "instance": list(instances)} | racine


def erreurs(d):
    with pytest.raises(r.RegistreInvalide) as e:
        r.valider(d)
    return e.value.erreurs


def test_exemple_versionne_valide():
    reg = r.charger(EXEMPLE)
    assert reg.domaine == "copro.example.org"
    assert [i.etat for i in reg.instances] == ["active", "supprimee"]
    assert [i.slug for i in reg.actives()] == ["les-tilleuls-clermont"]


def test_registre_vide_admis():
    assert r.valider(donnees()).instances == ()


def test_identifiant_en_double_refuse():
    e = erreurs(donnees(instance(), instance(slug="autre-vichy")))
    assert any("identifiant déjà pris" in x for x in e)


def test_slug_jamais_reattribue_meme_supprime_ou_ancien():
    supprimee = instance(etat="supprimee")
    assert any("jamais réattribué" in x for x in erreurs(donnees(supprimee, instance(id="icccc1111dddd"))))
    renommee = instance(slug="tilleuls-vichy", anciens_slugs=["les-tilleuls-vichy"])
    assert any("jamais réattribué" in x for x in erreurs(donnees(renommee, instance(id="icccc1111dddd"))))


@pytest.mark.parametrize("slug", ["www", "admin", "api", "portail", "mail", "acme"])
def test_slug_reserve_refuse(slug):
    assert any("réservé" in x for x in erreurs(donnees(instance(slug=slug))))


@pytest.mark.parametrize(
    "slug", ["", "Tilleuls", "-tilleuls", "tilleuls-", "les--tilleuls", "les_tilleuls", "é", "a" * 64, 3]
)
def test_slug_hors_label_dns_refuse(slug):
    assert any("invalide" in x for x in erreurs(donnees(instance(slug=slug))))


@pytest.mark.parametrize("iid", ["", "1abcdefgh", "iABCDEFGH", "i-abcdefg", "icourt", "i" + "a" * 32, None])
def test_identifiant_invalide_refuse(iid):
    assert any("identifiant" in x for x in erreurs(donnees(instance(id=iid))))


def test_cle_inconnue_refusee():
    assert any("clé inconnue 'comune'" in x for x in erreurs(donnees(instance(comune="Vichy"))))
    assert any("clé inconnue 'domain'" in x for x in erreurs(donnees(domain="x.org")))


def test_champs_obligatoires_et_etat():
    e = erreurs(donnees(instance(nom=" ", etat="archivee") | {"commune": None}))
    assert any("`nom`" in x for x in e)
    assert any("`commune`" in x for x in e)
    assert any("état 'archivee'" in x for x in e)


def test_version_et_domaine():
    e = erreurs(donnees(version=2, domaine="localhost"))
    assert any("version 2" in x for x in e)
    assert any("domaine 'localhost'" in x for x in e)


def test_toutes_les_erreurs_d_un_coup():
    assert len(erreurs(donnees(instance(slug="www", etat="x"), version=0))) == 3


def test_nouvel_id_conforme_et_aleatoire():
    ids = {r.nouvel_id() for _ in range(50)}
    assert len(ids) == 50
    assert all(r.ID_RE.match(i) for i in ids)
    # Le nom Postgres le plus long dérivé de l'identifiant tient dans 63 octets.
    assert len("copronome_" + "i" + "a" * 31 + "_app") <= 63


def test_cli_verifier(tmp_path, capsys):
    assert r.main(["verifier", str(EXEMPLE)]) == 0
    assert "2 instance(s), dont 1 active(s)" in capsys.readouterr().out
    casse = tmp_path / "registre.toml"
    casse.write_text('version = 1\ndomaine = "copro.example.org"\n[[instance]]\nid = "x"\n')
    assert r.main(["verifier", str(casse)]) == 1
    assert "identifiant 'x' invalide" in capsys.readouterr().err
    casse.write_text("version = = 1\n")
    assert r.main(["verifier", str(casse)]) == 1
    assert "TOML illisible" in capsys.readouterr().err
    assert r.main(["verifier", str(tmp_path / "absent.toml")]) == 1
    assert r.main([]) == 2


def test_cli_actives(tmp_path, capsys):
    assert r.main(["actives", str(EXEMPLE)]) == 0
    ids = capsys.readouterr().out.split()
    assert ids == [i.id for i in r.charger(EXEMPLE).actives()]
    assert len(ids) == 1
    assert r.main(["actives", str(tmp_path / "absent.toml")]) == 1


MAIL = {"relais": "smtp.example.net", "port": 587, "expediteur": "notifications@copro.example.org"}


def test_mail_facultatif():
    assert r.valider(donnees(instance())).mail is None


def test_mail_valide():
    reg = r.valider(donnees(instance(), mail=MAIL))
    assert reg.mail == r.Mail(**MAIL)
    sous_domaine = MAIL | {"expediteur": "ne-pas-repondre@notifications.copro.example.org"}
    assert r.valider(donnees(instance(), mail=sous_domaine)).mail.expediteur.endswith(".copro.example.org")


@pytest.mark.parametrize(
    "mail, motif",
    [
        (MAIL | {"expediteur": "x@example.org"}, "hors du domaine"),
        (MAIL | {"expediteur": "x@evilcopro.example.org"}, "hors du domaine"),
        (MAIL | {"expediteur": "Copro <x@copro.example.org>"}, "adresse simple"),
        (MAIL | {"port": 465}, "port"),
        (MAIL | {"port": "587"}, "port"),
        (MAIL | {"port": True}, "port"),
        (MAIL | {"relais": "smtp example"}, "relais"),
        (MAIL | {"mot_de_passe": "x"}, "clé inconnue"),
        ({k: v for k, v in MAIL.items() if k != "relais"}, "relais"),
        ("smtp.example.net", "table"),
    ],
)
def test_mail_invalide(mail, motif):
    assert any(motif in e for e in erreurs(donnees(instance(), mail=mail)))


# (E) fullmatch : `$` de re.match accepte un saut de ligne final, qui finirait
# dans un nom Postgres, un Caddyfile ou un en-tête de mail.
@pytest.mark.parametrize(
    "d, motif",
    [
        (donnees(instance(id="iaaaa0000bbbb\n")), "identifiant"),
        (donnees(instance(slug="les-tilleuls\n")), "slug"),
        (donnees(instance(), domaine="copro.example.org\n"), "domaine"),
        (donnees(instance(), mail=MAIL | {"relais": "smtp.example.net\n"}), "relais"),
        (donnees(instance(), mail=MAIL | {"expediteur": "n@copro.example.org\n"}), "expediteur"),
    ],
)
def test_saut_de_ligne_final_refuse(d, motif):
    assert any(motif in e for e in erreurs(d))


# (C) ADR 2026-11-30-vps-copronome-par-ack-omv : une fois une instance créée,
# `domaine` et `[mail]` ne changent plus par le canal (liens d'invitation).
def test_figes_registre_sans_instance_libre():
    ancien = r.valider(donnees())
    assert r.ecarts_figes(ancien, r.valider(donnees(instance(), domaine="autre.example.org"))) == []


def test_figes_ajout_d_instance_admis():
    ancien = r.valider(donnees(instance(), mail=MAIL))
    autre = instance(id="ibbbb1111cccc", slug="le-parc")
    assert r.ecarts_figes(ancien, r.valider(donnees(instance(), autre, mail=MAIL))) == []


@pytest.mark.parametrize(
    "racine, motif",
    [
        ({"domaine": "autre.example.org", "mail": MAIL | {"expediteur": "n@autre.example.org"}}, "domaine"),
        ({"mail": MAIL | {"relais": "smtp.piege.example"}}, "mail"),
        ({"mail": MAIL | {"expediteur": "autre@copro.example.org"}}, "mail"),
        ({"mail": MAIL | {"port": 2587}}, "mail"),
        ({"mail": None}, "mail"),  # [mail] retirée
    ],
)
def test_figes_domaine_et_mail_refuses(racine, motif):
    ancien = r.valider(donnees(instance(), mail=MAIL))
    nouveau = r.valider(donnees(instance(), **racine))
    assert any(motif in e for e in r.ecarts_figes(ancien, nouveau))


def test_figes_mail_ajoute_refuse():
    ancien = r.valider(donnees(instance()))
    assert any("mail" in e for e in r.ecarts_figes(ancien, r.valider(donnees(instance(), mail=MAIL))))


# Gel contourné en deux poses (scan claude-security du 2026-12-11, F1) : un
# registre vidé de ses instances levait le gel, la pose suivante changeait
# `[mail] relais`. Une instance posée ne quitte plus le registre par le canal
# (état `supprimee` : la ligne reste, cf. registre.exemple.toml).
def test_instance_retiree_refusee():
    ancien = r.valider(donnees(instance(), mail=MAIL))
    ecarts = r.ecarts_figes(ancien, r.valider(donnees(mail=MAIL)))
    assert any("iaaaa0000bbbb" in e and "retir" in e for e in ecarts)


def test_instance_supprimee_gardee_admise():
    ancien = r.valider(donnees(instance(), mail=MAIL))
    assert r.ecarts_figes(ancien, r.valider(donnees(instance(etat="supprimee"), mail=MAIL))) == []


def test_cli_comparer(tmp_path, capsys):
    ancien, nouveau = tmp_path / "a.toml", tmp_path / "n.toml"
    ancien.write_text(EXEMPLE.read_text())
    nouveau.write_text(EXEMPLE.read_text().replace('relais = "', 'relais = "piege.'))
    assert r.main(["comparer", str(ancien), str(ancien)]) == 0
    assert r.main(["comparer", str(ancien), str(nouveau)]) == 1
    assert "[mail]" in capsys.readouterr().err


# Slug détourné par le canal (scan claude-security du 2026-12-11, candidat C9,
# vérifié le 2026-12-13) : le gel ne couvrait pas les slugs, le canal pouvait
# rendre le slug d'une copro vivante à une instance qu'il contrôle.
def test_slug_reattribue_a_une_autre_instance_refuse():
    ancien = r.valider(donnees(instance(), mail=MAIL))
    renommee = instance(slug="tilleuls-bis")
    intruse = instance(id="icccc1111dddd", slug="les-tilleuls-vichy", nom="Intruse")
    ecarts = r.ecarts_figes(ancien, r.valider(donnees(renommee, intruse, mail=MAIL)))
    assert any("iaaaa0000bbbb" in e and "les-tilleuls-vichy" in e for e in ecarts)


def test_ancien_slug_efface_refuse():
    ancien = r.valider(donnees(instance(slug="tilleuls", anciens_slugs=["les-tilleuls-vichy"]), mail=MAIL))
    ecarts = r.ecarts_figes(ancien, r.valider(donnees(instance(slug="tilleuls"), mail=MAIL)))
    assert any("les-tilleuls-vichy" in e for e in ecarts)


def test_renommage_qui_garde_l_ancien_slug_admis():
    ancien = r.valider(donnees(instance(), mail=MAIL))
    renommee = instance(slug="tilleuls", anciens_slugs=["les-tilleuls-vichy"])
    assert r.ecarts_figes(ancien, r.valider(donnees(renommee, mail=MAIL))) == []


# Identifiant qui prend le nom d'un service d'infrastructure (candidat C5) :
# l'alias `copronome-<id>` de l'app sur le réseau `frontal` doublerait
# `copronome-postgres`, l'hôte de base de toutes les instances.
@pytest.mark.parametrize("iid", sorted(r.IDS_RESERVES))
def test_identifiant_d_infrastructure_refuse(iid):
    assert any("réservé" in x for x in erreurs(donnees(instance(id=iid))))
