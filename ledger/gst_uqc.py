"""The GST portal's unit codes (UQC) for the HSN summary, and how the units bills print map to them.

The portal refuses a code that is not on its list (RET191353) and a quantity against a service (RET191355), whose code is NA.
"""

from __future__ import annotations

import re

CODES = frozenset(
    "BAG BAL BDL BKL BOU BOX BTL BUN CAN CBM CCM CMS CTN DOZ DRM GGK GMS GRS GYD KGS KLR KME LTR MLT MTR MTS NOS OTH PAC PCS PRS QTL "
    "ROL SET SQF SQM SQY TBS TGM THD TON TUB UGS UNT YDS".split()
)
_AS_PRINTED = {
    "KGS": "kg kilo kilos kilogram kilograms kgm", "GMS": "g gm gms gram grams grm", "LTR": "l lt ltr ltrs lit litre litres liter liters",
    "MLT": "ml mls millilitre millilitres", "NOS": "no nos number numbers ea each", "PCS": "pc pcs piece pieces", "BOX": "bx box boxes",
    "BAG": "bag bags", "BTL": "btl bottle bottles", "CAN": "can cans", "TBS": "tab tabs tablet tablets", "CTN": "ctn ctns carton cartons cs case cases",
    "DOZ": "dz doz dozen dozens", "QTL": "q qtl qtls quintal quintals", "TON": "t ton tons tonne tonnes", "MTS": "mt mts",
    "MTR": "m mtr mtrs meter meters metre metres", "CMS": "cm cms", "PAC": "pkt pkts pac pack packs packet packets pouch pouches",
    "PRS": "pr prs pair pairs", "ROL": "rol roll rolls", "SET": "set sets", "SQF": "sqft sft", "SQM": "sqm sqmt sqmtr", "UNT": "unit units",
    "BDL": "bdl bundle bundles", "DRM": "drum drums", "YDS": "yd yds yard yards", "TUB": "tube tubes", "BUN": "bunch bunches",
    "GRS": "gross", "THD": "thousand thousands",
}
_BY_NAME = {name: code for code, names in _AS_PRINTED.items() for name in names.split()}
HSN = re.compile(r"^\d{4}(\d{2}(\d{2})?)?$")


def is_service(hsn: str) -> bool:
    return hsn.startswith("99")


def uqc(unit: str, hsn: str = "") -> str:
    """The portal's code for a unit as a bill prints it; OTH ("others") for one it has no code for, NA for a service."""
    if is_service(hsn):
        return "NA"
    plain = re.sub(r"[^a-z]", "", (unit or "").lower())
    if plain in _BY_NAME:
        return _BY_NAME[plain]
    return plain.upper() if plain.upper() in CODES else "OTH"
