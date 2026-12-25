"""Les mots de la copropriété : source unique du lexique (`mots.html`) et des
bulles « ? » posées à côté des termes dans les pages (`{% bulle "ancre" %}`).
Français courant, sans règle juridique chiffrée (une règle chiffrée exige sa
source, cf. CLAUDE.md)."""

from typing import NamedTuple


class Mot(NamedTuple):
    ancre: str
    terme: str  # titre dans le lexique
    definition: str
    court: str = ""  # texte de la bulle, si plus court que le terme

    @property
    def etiquette(self):
        return self.court or self.terme


MOTS = (
    Mot(
        "lot",
        "Lot",
        "Ce que possède un copropriétaire : un appartement, une cave, un parking… "
        "avec sa part des parties communes.",
    ),
    Mot(
        "partie-commune",
        "Partie commune",
        "Ce qui appartient à tous les copropriétaires ensemble : hall, escaliers, caves communes, "
        "parking, espaces verts, toiture…",
    ),
    Mot(
        "tantiemes",
        "Tantièmes (part des charges)",
        "La part de chaque lot dans les dépenses communes, exprimée sur un total "
        "(par exemple 120 sur 10 000). Elle figure dans le règlement de copropriété.",
        "Tantièmes",
    ),
    Mot(
        "cle",
        "Clé de répartition",
        "Une règle de partage d'une dépense : charges générales, ascenseur, bâtiment, eau… "
        "Chaque clé a ses propres tantièmes.",
    ),
    Mot(
        "syndic",
        "Syndic",
        "Celui qui gère la copropriété au quotidien et la représente : un professionnel, "
        "ou un copropriétaire (syndic non professionnel).",
    ),
    Mot(
        "cs", "Conseil syndical", "Des copropriétaires élus qui assistent le syndic et contrôlent sa gestion."
    ),
    Mot(
        "controleur",
        "Contrôleur des comptes",
        "La personne désignée pour vérifier les comptes de la copropriété.",
    ),
    Mot(
        "ag",
        "Assemblée générale",
        "La réunion de tous les copropriétaires, au moins une fois par an : on y vote le budget, "
        "les travaux et le choix du syndic.",
    ),
    Mot(
        "ordre-du-jour",
        "Ordre du jour",
        "La liste des questions examinées pendant l'assemblée générale, envoyée avec la convocation. "
        "L'assemblée ne peut rien décider sur une question qui n'y figure pas.",
    ),
    Mot(
        "resolution",
        "Résolution",
        "Le texte exact d'une décision soumise au vote de l'assemblée générale. "
        "Selon le sujet, la loi demande une majorité plus ou moins forte.",
    ),
    Mot(
        "transmis",
        "Transmis",
        "Le problème a été confié à qui doit agir : le syndic, ou l'entreprise qui interviendra. "
        "Le suivi du problème garde la date de transmission et les relances.",
    ),
    Mot(
        "prestataire",
        "Prestataire",
        "L'entreprise qui intervient pour la copropriété : plombier, ascensoriste, nettoyage…",
    ),
    Mot(
        "echeance",
        "Échéance",
        "Une date à ne pas manquer : contrôle, fin de contrat, assurance, assemblée générale. "
        "Copronome envoie un mail de rappel quelques jours avant.",
    ),
    Mot(
        "carnet",
        "Carnet d'entretien",
        "La mémoire de l'immeuble : travaux importants et entreprises, contrats, assurances. "
        "La loi demande au syndic de le tenir à la disposition des copropriétaires.",
    ),
    Mot(
        "controle",
        "Contrôle réglementaire",
        "Une vérification qu'un texte officiel impose à intervalles réguliers (celle de l'ascenseur, "
        "par exemple). Le texte est cité dans la référence de l'échéance.",
    ),
    Mot(
        "visibilite",
        "Visible par",
        "Qui peut lire le document. Les autres ne le voient pas dans la liste.",
    ),
    Mot(
        "conservation",
        "Durée de conservation",
        "Combien de temps la copropriété doit garder un document. Avant la fin de cette durée, "
        "il ne peut pas être retiré, sauf erreur de dépôt ou effacement imposé.",
        "Conservation",
    ),
    Mot(
        "index",
        "Index d'un compteur",
        "Le chiffre affiché par le compteur d'eau ; la consommation est la différence entre deux relevés.",
        "Index",
    ),
    Mot(
        "tournee",
        "Tournée de relevés",
        "Le passage où l'on note, le même jour, les chiffres de tous les compteurs d'un bâtiment.",
        "Tournée",
    ),
    Mot(
        "journal",
        "Journal d'audit",
        "La liste de qui a fait quoi, et quand, dans Copronome. Elle ne se modifie pas et ne s'efface pas.",
    ),
    Mot(
        "second-facteur",
        "Second facteur",
        "Une deuxième preuve d'identité, demandée en plus du mot de passe : une clé d'accès, ou un code "
        "affiché par une application du téléphone. Même si quelqu'un devine votre mot de passe, "
        "il ne peut pas entrer.",
    ),
    Mot(
        "cle-acces",
        "Clé d'accès (passkey)",
        "Votre téléphone ou votre ordinateur sert de clé : vous vous connectez avec votre empreinte, "
        "votre visage ou le code de l'appareil, sans taper de mot de passe.",
        "Clé d'accès",
    ),
    Mot(
        "authentificateur",
        "Application d'authentification",
        "Une application du téléphone (Google Authenticator, Microsoft Authenticator…) qui affiche "
        "un code à 6 chiffres, renouvelé toutes les 30 secondes.",
    ),
)

PAR_ANCRE = {mot.ancre: mot for mot in MOTS}
