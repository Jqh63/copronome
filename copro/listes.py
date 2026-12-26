"""Présentation des lots en sections par bâtiment, repliables sans script."""

from itertools import groupby

from copro.models import Lot

_RANG = {type_: rang for rang, type_ in enumerate(Lot.Type.values)}


def par_batiment(lots):
    """[(bâtiment, lots)] : logements d'abord, puis parkings et caves. `lots`
    arrive dans l'ordre du modèle (bâtiment, numéro), que le tri conserve."""
    return [
        (batiment, sorted(groupe, key=lambda lot: _RANG.get(lot.type, len(_RANG))))
        for batiment, groupe in groupby(lots, key=lambda lot: lot.batiment)
    ]
