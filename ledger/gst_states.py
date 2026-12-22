"""The GST state codes: the first two digits of a GSTIN, and what a place of supply is written as on a return."""

from __future__ import annotations

import re

STATES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand", "06": "Haryana",
    "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh", "13": "Nagaland",
    "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal", "20": "Jharkhand",
    "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat", "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra", "29": "Karnataka", "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory",
}


def _plain(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower().replace("&", "and"))


_BY_NAME = {_plain(name): code for code, name in STATES.items()} | {"orissa": "21", "pondicherry": "34", "uttaranchal": "05", "newdelhi": "07"}


def state_code(text: str) -> str:
    """The code for what a document prints as a state ("29", "29-Karnataka", "Karnataka"), or "" when it is none of them."""
    text = str(text or "").strip()
    number = re.match(r"^(\d{2})\b", text)
    if number:
        return number.group(1) if number.group(1) in STATES else ""
    return _BY_NAME.get(_plain(re.sub(r"\(.*?\)", "", text)), "")
