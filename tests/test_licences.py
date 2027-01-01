"""L'inventaire des licences (LICENCES-DEPENDANCES.md) suit requirements.txt :
mêmes paquets, et la licence que chaque paquet installé déclare. La version n'y
figure pas : une montée ordinaire passe, un changement de licence bloque."""

import re
from importlib.metadata import metadata
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent


def _epingles(texte):
    return {m.lower() for m in re.findall(r"^([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?==", texte, re.M)}


def _inventaire(texte):
    """{paquet: licence déclarée}, lu dans la seule table des paquets Python."""
    section = texte.split("## Paquets Python", 1)[1].split("\n## ", 1)[0]
    lignes = [ligne.split("|") for ligne in section.splitlines() if ligne.startswith("|")]
    return {cases[1].strip().lower(): cases[2].strip() for cases in lignes[2:]}


def _declaree(meta):
    """License-Expression, sinon les classificateurs, sinon le champ License."""
    classificateurs = sorted(
        c.removeprefix("License :: ") for c in meta.get_all("Classifier") or [] if c.startswith("License :: ")
    )
    libre = (meta.get("License") or "").strip().splitlines()
    return meta.get("License-Expression") or " ; ".join(classificateurs) or (libre[0] if libre else "aucune")


def _ecarts(epingles, inventaire, declaree):
    ecarts = [f"{p} : absent de LICENCES-DEPENDANCES.md" for p in sorted(epingles - set(inventaire))]
    ecarts += [f"{p} : inventorié, mais plus dans requirements" for p in sorted(set(inventaire) - epingles)]
    for paquet in sorted(epingles & set(inventaire)):
        if (licence := declaree(paquet)) != inventaire[paquet]:
            ecarts.append(f"{paquet} : déclare « {licence} », inventaire « {inventaire[paquet]} », à relire")
    return ecarts


def _lire():
    return (
        (RACINE / "requirements.txt").read_text(),
        _inventaire((RACINE / "LICENCES-DEPENDANCES.md").read_text()),
    )


def test_inventaire_conforme_aux_paquets_installes():
    texte, inventaire = _lire()
    epingles = _epingles(texte)
    assert epingles, "contrôle positif : requirements.txt lu"
    assert _ecarts(epingles, inventaire, lambda p: _declaree(metadata(p))) == []


def test_montee_de_version_acceptee():
    texte, inventaire = _lire()
    monte = re.sub(r"==\S+", "==99.0", texte)
    assert monte != texte
    assert _ecarts(_epingles(monte), inventaire, inventaire.get) == []


def test_licence_changee_paquet_ajoute_ou_retire_refuses():
    inventaire = {"a": "MIT", "retire": "MIT"}
    ecarts = _ecarts({"a", "ajoute"}, inventaire, {"a": "GPL-3.0-only"}.get)
    assert [e.split(" : ")[0] for e in ecarts] == ["ajoute", "retire", "a"]
