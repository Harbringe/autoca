"""Which credit pays which tax: section 49A and rule 88A of the CGST rules.

IGST credit is used up first: on IGST, then on CGST and SGST in any share. Only then CGST credit, on CGST and then IGST; then SGST credit, on
SGST and then IGST. CGST and SGST never pay each other, and cess credit pays only cess.
"""

from __future__ import annotations

HEADS = ("igst", "cgst", "sgst", "cess")


def use(liability: dict[str, int], credit: dict[str, int]) -> dict[tuple[str, str], int]:
    """``{(tax paid, credit it is paid from): amount}``, the split that leaves the least to pay in cash."""
    due, left = dict(liability), dict(credit)
    used: dict[tuple[str, str], int] = {}

    def pay(head: str, source: str, most: int | None = None) -> None:
        amount = min(due[head], left[source], due[head] if most is None else most)
        if amount > 0:
            due[head] -= amount
            left[source] -= amount
            used[(head, source)] = used.get((head, source), 0) + amount

    pay("igst", "igst")
    for head in ("cgst", "sgst"):  # first where that head's own credit will not reach
        pay(head, "igst", max(due[head] - left[head], 0))
    for head, source in (("cgst", "igst"), ("sgst", "igst"), ("cgst", "cgst"), ("igst", "cgst"), ("sgst", "sgst"), ("igst", "sgst"), ("cess", "cess")):
        pay(head, source)
    return used
