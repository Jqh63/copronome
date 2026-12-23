"""Liste blanche des fichiers acceptés, vérifiée sur le CONTENU (ADR, modèle
de menace : fichier piégé). Le nom et le type annoncés par le navigateur sont
ignorés : l'extension enregistrée vient du type détecté ici.

Refusés par construction : HTML, SVG, exécutables, scripts, archives, et les
documents à macros (VBA, feuilles de macros, ActiveX, Basic ou scripts
OpenDocument), cherchées par chemin et dans les descripteurs d'Office.
"""

import re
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

# Un nom en double ferait relire la même entrée autant de fois ; sans doublon,
# zipfile refuse les entrées qui se chevauchent, chaque octet est lu une fois.
_ENTREES_MAX = 5_000
_COMPRESSIONS = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
# Macros : parties Office (VBA, feuilles de macros Excel 4.0, ActiveX), dossiers
# OpenDocument (Basic, scripts), et marques dans les descripteurs principaux.
_MACRO_PARTIES = ("vbaproject", "macrosheets/", "activex/")
_MACRO_ODF = ("basic/", "scripts/")
# Comparés en minuscules : Office ignore la casse des noms de parties.
_MACRO_DESCRIPTEURS = ("[content_types].xml", "word/_rels/document.xml.rels", "xl/_rels/workbook.xml.rels")
_MACRO_MARQUES = (b"vbaproject", b"macroenabled", b"macrosheet", b"activex")
_DESCRIPTEUR_MAX = 1_000_000
# ODF : un événement (`event-listener`, avec ou sans préfixe) ou un lien
# `vnd.sun.star.script:` appelle un script déjà installé chez le lecteur, sans
# macro embarquée. Cherchés dans tout `.xml` de l'archive, objets embarqués
# compris, en flux et sous un budget global de décompression. Un document
# chiffré (`encryption-data` du manifeste) ne peut pas être vérifié : refusé.
_ODF_MARQUES = (
    b":event-listener",
    b"<event-listener",
    b"vnd.sun.star.script:",
    b'"macro:',
    b"'macro:",
    b":encryption-data",
    b"<encryption-data",
)
_ODF_XML_BUDGET = 64 * 1024 * 1024
_ODF_BLOC = 64 * 1024
_MIMETYPE_MAX = 100  # « application/vnd.oasis.opendocument.spreadsheet » : 46 octets

# Une recherche d'octets ne vaut que sur un XML lu tel qu'il est écrit : encodage
# compatible ASCII, références de caractères décodées, aucune entité déclarée.
_XML_ENCODAGE = re.compile(rb"""^(?:\xef\xbb\xbf)?\s*<\?xml[^>]*?\sencoding\s*=\s*["']([^"']*)""")
_XML_ENCODAGES = {b"utf-8", b"utf8", b"us-ascii", b"ascii", b"iso-8859-1", b"windows-1252"}
_XML_AUTRES_DEBUTS = (b"\xff\xfe", b"\xfe\xff", b"\x4c\x6f\xa7\x94")  # UTF-16, UTF-32, EBCDIC
_XML_REFERENCE = re.compile(rb"&#(?:x([0-9a-f]{1,8})|([0-9]{1,8}));")
_XML_REFERENCE_LONGUE = re.compile(rb"&#x?[0-9a-f]{9}")
_XML_REFERENCE_MAX = len(b"&#x00000000;")
# Par morceau lu : chaque référence coûte un appel Python au décodage, et un
# logiciel de bureautique n'en écrit que pour quelques caractères de contrôle.
_XML_REFERENCES_MAX = 4_000

REFUS = "Type de fichier non accepté (PDF, PNG, JPEG, Word, Excel ou OpenDocument)."


def _encodage_illisible(debut):
    """Vrai si ce début de XML n'est pas dans un encodage compatible ASCII."""
    if debut.startswith(_XML_AUTRES_DEBUTS) or b"\x00" in debut[:4]:
        return True
    declare = _XML_ENCODAGE.match(debut.lower())
    return bool(declare) and declare.group(1) not in _XML_ENCODAGES


def _decoder_reference(trouvee):
    hexa, decimal = trouvee.groups()
    code = int(hexa, 16) if hexa else int(decimal)
    return bytes([code]).lower() if code < 128 else trouvee.group()


def _porte_une_marque(xml, marques):
    """Cherche les marques dans un morceau de XML en minuscules, références de
    caractères décodées. Entité déclarée, référence démesurée ou références en
    nombre : refusé par prudence, aucun logiciel de bureautique n'en écrit."""
    if b"<!entity" in xml or _XML_REFERENCE_LONGUE.search(xml):
        return True
    if xml.count(b"&#") > _XML_REFERENCES_MAX:
        return True
    decode = _XML_REFERENCE.sub(_decoder_reference, xml)
    return any(marque in decode for marque in marques)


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
    for descripteur in noms:
        if descripteur.lower() not in _MACRO_DESCRIPTEURS:
            continue
        with archive.open(descripteur) as entree:
            contenu = entree.read(_DESCRIPTEUR_MAX + 1)
        if len(contenu) > _DESCRIPTEUR_MAX:  # illisible en entier : refusé par prudence
            return True
        if _encodage_illisible(contenu) or _porte_une_marque(contenu.lower(), _MACRO_MARQUES):
            return True
    return False


def _odf_appelle_un_script(archive, noms):
    """Vrai si un XML de l'archive porte un appel de script, n'est pas
    dans un encodage compatible ASCII ou dépasse le budget."""
    reste = _ODF_XML_BUDGET
    # Une marque peut être écrite entièrement en références de caractères.
    recouvrement = max(len(m) for m in _ODF_MARQUES) * _XML_REFERENCE_MAX - 1
    for nom in noms:
        if not nom.lower().endswith(".xml"):
            continue
        with archive.open(nom) as entree:
            precedent = b""
            debut = True
            while bloc := entree.read(_ODF_BLOC):
                reste -= len(bloc)
                if reste < 0:  # illisible en entier : refusé par prudence
                    return True
                if debut and _encodage_illisible(bloc):
                    return True
                debut = False
                fenetre = (precedent + bloc).lower()
                if _porte_une_marque(fenetre, _ODF_MARQUES):
                    return True
                precedent = fenetre[-recouvrement:]
    return False


def _type_archive(fichier):
    try:
        with zipfile.ZipFile(fichier) as archive:
            noms = archive.namelist()
            if len(noms) > _ENTREES_MAX or len({nom.lower() for nom in noms}) != len(noms):
                return None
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
                        if _odf_appelle_un_script(archive, noms):
                            raise ValidationError("Document à macros ou protégé par mot de passe refusé.")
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
