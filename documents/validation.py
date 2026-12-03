"""Liste blanche des fichiers acceptés, vérifiée sur le CONTENU (ADR, modèle
de menace : fichier piégé). Le nom et le type annoncés par le navigateur sont
ignorés : l'extension enregistrée vient du type détecté ici.

Refusés par construction : HTML, SVG, exécutables, scripts, archives, et les
documents à macros (VBA, feuilles de macros, ActiveX, Basic ou scripts
OpenDocument), cherchées par chemin et dans les descripteurs d'Office.
"""

import zipfile

from django.core.exceptions import ValidationError

# type MIME -> extension enregistrée
TYPES = {
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.oasis.opendocument.text": ".odt",
    "application/vnd.oasis.opendocument.spreadsheet": ".ods",
}

# Fichier principal attendu dans l'archive d'un document Office Open XML.
_OOXML = {
    "word/document.xml": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xl/workbook.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
_ODF = {
    "application/vnd.oasis.opendocument.text",
    "application/vnd.oasis.opendocument.spreadsheet",
}

_COMPRESSIONS = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
# Macros : parties Office (VBA, feuilles de macros Excel 4.0, ActiveX), dossiers
# OpenDocument (Basic, scripts), et marques dans les descripteurs principaux.
_MACRO_PARTIES = ("vbaproject", "macrosheets/", "activex/")
_MACRO_ODF = ("basic/", "scripts/")
_MACRO_DESCRIPTEURS = ("[Content_Types].xml", "word/_rels/document.xml.rels", "xl/_rels/workbook.xml.rels")
_MACRO_MARQUES = (b"vbaproject", b"macroenabled", b"macrosheet", b"activex")
_DESCRIPTEUR_MAX = 1_000_000
_MIMETYPE_MAX = 100  # « application/vnd.oasis.opendocument.spreadsheet » : 46 octets

REFUS = "Type de fichier non accepté (PDF, PNG, JPEG, Word, Excel ou OpenDocument)."


def _porte_des_macros(archive, noms):
    """Macros cherchées par chemin de partie ET dans les descripteurs qu'Office
    lit pour les trouver : le nom de la partie VBA est libre, seule la relation
    ou le type de contenu la désigne. Lectures bornées, sur les seuls
    descripteurs principaux (lire chaque `.rels` rouvrirait un déni de service
    par le nombre d'entrées)."""
    for nom in noms:
        bas = nom.lower()
        if any(motif in bas for motif in _MACRO_PARTIES) or bas.startswith(_MACRO_ODF):
            return True
    for descripteur in _MACRO_DESCRIPTEURS:
        if descripteur not in noms:
            continue
        with archive.open(descripteur) as entree:
            contenu = entree.read(_DESCRIPTEUR_MAX + 1)
        if len(contenu) > _DESCRIPTEUR_MAX:  # illisible en entier : refusé par prudence
            return True
        if any(marque in contenu.lower() for marque in _MACRO_MARQUES):
            return True
    return False


def _type_archive(fichier):
    try:
        with zipfile.ZipFile(fichier) as archive:
            noms = archive.namelist()
            # Bombe de décompression : la taille déclarée est écrite par l'auteur
            # du fichier, indépendamment du flux compressé, et bzip2/lzma
            # décompressent sans borne. Seules les méthodes des formats acceptés
            # passent (Office et OpenDocument : stockée ou deflate).
            if any(info.compress_type not in _COMPRESSIONS for info in archive.infolist()):
                return None
            if _porte_des_macros(archive, noms):
                raise ValidationError("Document à macros refusé.")
            # ODF : l'entrée `mimetype` vient en premier et porte le type. Lecture
            # bornée en octets décompressés, quelle que soit la taille déclarée.
            if noms and noms[0] == "mimetype":
                with archive.open("mimetype") as entree:
                    brut = entree.read(_MIMETYPE_MAX + 1)
                if len(brut) <= _MIMETYPE_MAX:
                    type_odf = brut.decode("ascii", "replace").strip()
                    if type_odf in _ODF:
                        return type_odf
            if "[Content_Types].xml" in noms:
                for principal, type_ooxml in _OOXML.items():
                    if principal in noms:
                        return type_ooxml
    except zipfile.BadZipFile:
        pass
    return None


def detecter_type(fichier):
    """Renvoie le type MIME détecté, ou lève ValidationError."""
    fichier.seek(0)
    tete = fichier.read(8)
    fichier.seek(0)
    if tete.startswith(b"%PDF-"):
        type_mime = "application/pdf"
    elif tete.startswith(b"\x89PNG\r\n\x1a\n"):
        type_mime = "image/png"
    elif tete.startswith(b"\xff\xd8\xff"):
        type_mime = "image/jpeg"
    elif tete.startswith(b"PK\x03\x04"):
        type_mime = _type_archive(fichier)
        fichier.seek(0)
    else:
        type_mime = None
    if type_mime is None:
        raise ValidationError(REFUS)
    return type_mime
