"""Résolutions types : majorité et pièces à joindre, chacune avec sa source.

Textes lus sur Légifrance (API) le 2026-12-23, versions en vigueur à cette
date : loi n° 65-557 du 10 juillet 1965 (« loi ») et décret n° 67-223 du
17 mars 1967 (« décret »). Rien n'est repris d'un modèle commercial : le
projet de résolution proposé est une trame à compléter (« … »), le règlement
de copropriété peut ajouter ses propres exigences.

Fonds de travaux et assurances : loi, art. 9-1, 14-2-1, 18 I et 21-4, lus le
2026-12-25. Conventions avec le syndic : loi, art. 18-1 A, et décret, art. 39, lus
le 2026-12-24 et le 2026-12-26.

- majorité de principe : loi, art. 24 I (voix exprimées) ;
- majorité de tous les copropriétaires : loi, art. 25 ;
- deux tiers des voix et majorité des membres : loi, art. 26 ;
- pièces notifiées au plus tard avec l'ordre du jour, à peine d'invalidité
  de la décision : décret, art. 11 I.
"""

from dataclasses import dataclass

from ag.models import Majorite


@dataclass(frozen=True)
class ResolutionType:
    code: str
    titre: str
    majorite: str
    fondement: str
    texte: str
    pieces: str = ""

    def initial(self):
        return {
            "titre": self.titre,
            "majorite": self.majorite,
            "fondement": self.fondement,
            "texte": self.texte,
            "pieces": self.pieces,
        }


RESOLUTIONS_TYPES = (
    ResolutionType(
        "bureau",
        "Désignation du président de séance, du secrétaire ou d'un scrutateur",
        Majorite.ARTICLE_24,
        "Loi du 10 juillet 1965, art. 24 I et 22 ; décret du 17 mars 1967, art. 15 "
        "(le syndic, ses proches et ses employés ne peuvent pas présider)",
        "L'assemblée générale désigne … en qualité de … de séance.",
    ),
    ResolutionType(
        "designation-syndic",
        "Désignation du syndic et approbation de son contrat",
        Majorite.ARTICLE_25,
        # Art. 28 du décret : trois ans au plus. Art. 18 VI de la loi : durée
        # déterminée, contrat approuvé par une décision expresse.
        "Loi du 10 juillet 1965, art. 25 c et 18 VI ; décret du 17 mars 1967, art. 28",
        "L'assemblée générale désigne … en qualité de syndic, pour une durée de … "
        "à compter du …, et approuve le contrat de syndic joint à la convocation.",
        "Projet de contrat de syndic et sa fiche d'information (décret, art. 11 I 4°)",
    ),
    ResolutionType(
        "fin-contrat-syndic",
        "Date de fin anticipée du contrat du syndic en cours",
        # Art. 18 VII : aucune majorité propre n'y est écrite pour la date. Elle
        # est votée avec la désignation du successeur (art. 25 c) : on retient
        # la plus exigeante des deux lectures.
        Majorite.ARTICLE_25,
        "Loi du 10 juillet 1965, art. 18 VII (assemblée tenue dans les trois mois précédant le terme "
        "du contrat ; fin et prise d'effet au plus tôt un jour franc après l'assemblée)",
        "L'assemblée générale fixe au … la fin du contrat du syndic en cours et au … "
        "la prise d'effet du contrat du syndic désigné.",
    ),
    ResolutionType(
        "conseil-syndical",
        "Désignation des membres du conseil syndical",
        Majorite.ARTICLE_25,
        "Loi du 10 juillet 1965, art. 25 c et 21",
        "L'assemblée générale désigne … membre du conseil syndical, pour une durée de ….",
    ),
    ResolutionType(
        "dispense-concurrence",
        "Dispense de mise en concurrence des contrats de syndic",
        Majorite.ARTICLE_25,
        "Loi du 10 juillet 1965, art. 21 (majorité des voix de tous les copropriétaires, à l'assemblée "
        "qui précède celle de la désignation)",
        "L'assemblée générale dispense le conseil syndical de mettre en concurrence plusieurs projets "
        "de contrat de syndic en vue de la prochaine désignation.",
    ),
    ResolutionType(
        "approbation-comptes",
        "Approbation des comptes de l'exercice",
        Majorite.ARTICLE_24,
        "Loi du 10 juillet 1965, art. 24 I",
        "L'assemblée générale approuve les comptes de l'exercice du … au ….",
        "État financier, compte de gestion général et comparatif de l'exercice précédent "
        "(décret, art. 11 I 1°)",
    ),
    ResolutionType(
        "budget",
        "Vote du budget prévisionnel",
        Majorite.ARTICLE_24,
        "Loi du 10 juillet 1965, art. 14-1 I et 24 I",
        "L'assemblée générale vote le budget prévisionnel de l'exercice du … au …, d'un montant de … €.",
        "Projet de budget et comparatif du dernier budget voté (décret, art. 11 I 2°)",
    ),
    ResolutionType(
        "fonds-travaux",
        "Cotisation annuelle au fonds de travaux, au minimum légal",
        # Art. 14-2-1 I : la cotisation est obligatoire et aucune majorité propre
        # n'y est écrite pour le minimum, donc celle de l'art. 24 I.
        Majorite.ARTICLE_24,
        "Loi du 10 juillet 1965, art. 14-2-1 I et 24 I (obligatoire dix ans après la réception des travaux "
        "de construction ; au moins 5 % du budget prévisionnel et, si un plan pluriannuel de travaux est "
        "adopté, au moins 2,5 % du montant de ses travaux)",
        "L'assemblée générale fixe la cotisation annuelle au fonds de travaux de l'exercice du … au … "
        "à … €, soit … % du budget prévisionnel, versée selon les mêmes modalités que les provisions "
        "de ce budget.",
    ),
    ResolutionType(
        "fonds-travaux-superieur",
        "Cotisation annuelle au fonds de travaux, au-dessus du minimum légal",
        Majorite.ARTICLE_25,
        "Loi du 10 juillet 1965, art. 14-2-1 I, dernier alinéa (majorité des voix de tous les "
        "copropriétaires pour un montant supérieur au minimum)",
        "L'assemblée générale décide de porter la cotisation annuelle au fonds de travaux de l'exercice "
        "du … au … à … €, montant supérieur au minimum légal de … €, versée selon les mêmes modalités "
        "que les provisions du budget prévisionnel.",
    ),
    ResolutionType(
        "assurance-rc",
        "Assurance de responsabilité civile du syndicat",
        Majorite.ARTICLE_24,
        "Loi du 10 juillet 1965, art. 18 I et 9-1 (assurance obligatoire ; si l'assemblée refuse, le syndic "
        "peut la souscrire pour le compte du syndicat)",
        "L'assemblée générale décide de souscrire auprès de … un contrat d'assurance contre les risques de "
        "responsabilité civile dont le syndicat doit répondre, à compter du …, pour une prime annuelle "
        "de … €.",
        "Conditions essentielles du contrat ou de chacun des contrats en concurrence (décret, art. 11 I 3°)",
    ),
    ResolutionType(
        "assurance-rc-cs",
        "Assurance de responsabilité civile des membres du conseil syndical",
        # Art. 21-4 : souscription obligatoire, sans majorité propre ; c'est
        # l'approbation d'un contrat, donc l'art. 24 I.
        Majorite.ARTICLE_24,
        "Loi du 10 juillet 1965, art. 21-4 (assurance obligatoire pour chacun des membres) et 24 I",
        "L'assemblée générale approuve la souscription auprès de … d'une assurance de responsabilité civile "
        "pour chacun des membres du conseil syndical, à compter du …, pour une prime annuelle de … €.",
        "Conditions essentielles du contrat ou de chacun des contrats en concurrence (décret, art. 11 I 3°)",
    ),
    ResolutionType(
        "contrat",
        "Approbation d'un contrat ou d'un devis",
        Majorite.ARTICLE_24,
        "Loi du 10 juillet 1965, art. 24 I",
        "L'assemblée générale approuve le contrat proposé par …, d'un montant de … €.",
        "Conditions essentielles du contrat ou de chacun des contrats en concurrence (décret, art. 11 I 3°)",
    ),
    ResolutionType(
        "convention-syndic",
        "Convention entre la copropriété et le syndic, un proche ou une entreprise liée",
        # Décret, art. 39 : aucune majorité écrite ; loi, art. 18-1 A II : voix
        # exprimées, donc la même que l'art. 24 I.
        Majorite.ARTICLE_24,
        "Loi du 10 juillet 1965, art. 18-1 A II et 24 I ; décret du 17 mars 1967, art. 39 "
        "(autorisation spéciale ; le syndic précise la nature des liens)",
        "L'assemblée générale autorise la convention jointe à la convocation entre le syndicat des "
        "copropriétaires et …, dont l'objet est … et le prix … €. Lien avec le syndic : ….",
        "Projet de convention (décret, art. 11 I 5°)",
    ),
    ResolutionType(
        "travaux-entretien",
        "Travaux de conservation de l'immeuble",
        Majorite.ARTICLE_24,
        "Loi du 10 juillet 1965, art. 24 II a",
        "L'assemblée générale décide de réaliser les travaux suivants : …, confiés à …, "
        "pour un montant de … €, appelé selon les modalités suivantes : ….",
        "Conditions essentielles des devis (décret, art. 11 I 3°) ; projet de résolution (art. 11 I 7°)",
    ),
    ResolutionType(
        "travaux-amelioration",
        "Travaux d'amélioration, de transformation ou d'addition",
        Majorite.ARTICLE_25,
        "Loi du 10 juillet 1965, art. 25 n",
        "L'assemblée générale décide de réaliser les travaux suivants : …, confiés à …, "
        "pour un montant de … €, appelé selon les modalités suivantes : ….",
        "Conditions essentielles des devis (décret, art. 11 I 3°) ; projet de résolution (art. 11 I 7°)",
    ),
    ResolutionType(
        "travaux-coproprietaire",
        "Autorisation de travaux d'un copropriétaire sur les parties communes",
        Majorite.ARTICLE_25,
        "Loi du 10 juillet 1965, art. 25 b",
        "L'assemblée générale autorise … à effectuer à ses frais les travaux suivants : ….",
        "Document précisant l'implantation et la consistance des travaux (décret, art. 10)",
    ),
    ResolutionType(
        "delegation-cs",
        "Délégation de pouvoir au conseil syndical",
        Majorite.ARTICLE_25,
        "Loi du 10 juillet 1965, art. 25 a (l'assemblée fixe le montant maximum des dépenses)",
        "L'assemblée générale délègue au conseil syndical le pouvoir de décider …, "
        "dans la limite de … € au total.",
        "Projet de résolution (décret, art. 11 I 7°)",
    ),
    ResolutionType(
        "seuil-consultation",
        "Montants imposant l'avis du conseil syndical et la mise en concurrence",
        Majorite.ARTICLE_25,
        "Loi du 10 juillet 1965, art. 21",
        "L'assemblée générale fixe à … € le montant des marchés et contrats à partir duquel le conseil "
        "syndical est consulté, et à … € celui à partir duquel une mise en concurrence est obligatoire.",
    ),
    ResolutionType(
        "reglement",
        "Modification du règlement de copropriété (parties communes)",
        Majorite.ARTICLE_26,
        "Loi du 10 juillet 1965, art. 26 b",
        "L'assemblée générale décide de modifier l'article … du règlement de copropriété, "
        "dont la nouvelle rédaction est : ….",
        "Projet de modification du règlement (décret, art. 11 I 6°)",
    ),
    ResolutionType(
        "libre",
        "Autre résolution",
        Majorite.ARTICLE_24,
        "Loi du 10 juillet 1965, art. 24 I (majorité par défaut, sauf texte contraire)",
        "L'assemblée générale décide ….",
    ),
)

PAR_CODE = {type_.code: type_ for type_ in RESOLUTIONS_TYPES}
