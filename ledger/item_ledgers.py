"""Invoice items as stock items with their own purchase and sales ledgers.

A bill's heads are normally one general ledger ("Purchases"). With item-wise booking each line of the invoice is posted to a
ledger of its own ("Purchases - Portland Cement"), so the profit and loss reads item by item, and each product is kept as a
stock item the register can be read against.

Only done when it is exact: every line must carry an amount and the lines must add up to the taxable value, or the request is
refused and nothing is booked. Taxes, TDS and the party's account are untouched; only how the taxable value is spread changes.
"""

from __future__ import annotations

import re

from classify.models import LedgerAccount, LedgerGroup, LedgerStatus
from core.names import normalise
from ledger.billing import BillingError, standard_ledger
from ledger.item_memory import similar
from ledger.item_names import tidy
from ledger.models import BillKind, StockItem

#: Printed lines are each rounded, so they can miss the invoice's taxable value by a paisa or two. A miss of up to this many paise is
#: put on the largest line; a bigger one is a misread line, and the request is refused as before.
LINE_ROUNDING_PAISE = 5
#: Long enough that two products whose names differ only late do not land on one ledger (a ledger's name is at most 255).
LEDGER_NAME_LIMIT = 120

#: A line that is a charge on the bill, not a product: booked to the general ledger, never made a stock item.
CHARGE_LINE = re.compile(
    r"^(freight|cartage|transport(ation)?|hamali|loading|unloading|packing|forwarding|insurance|delivery|other charges?)\b"
    r"( (and|&|/) \w+)?( charges?)?$",
    re.IGNORECASE,
)


def is_charge_line(line: dict) -> bool:
    return not str(line.get("quantity") or "").strip() and bool(CHARGE_LINE.match(" ".join(str(line.get("description") or "").split())))


PREFIX = {BillKind.PURCHASE: "Purchases", BillKind.SALES: "Sales", BillKind.DEBIT_NOTE: "Purchases", BillKind.CREDIT_NOTE: "Sales"}
GROUP = {BillKind.PURCHASE: LedgerGroup.PURCHASE, BillKind.SALES: LedgerGroup.SALES}


class Finder:
    """Which of the client's products a line's description names. Reads the list once, so a bill of many lines asks once."""

    def __init__(self, client):
        self.items = list(StockItem.objects.filter(firm_id=client.firm_id, client=client))

    def __call__(self, description: str) -> StockItem | None:
        if not str(description or "").strip():
            return None
        # As written first (a name brought from Tally keeps its own spelling), then both sides tidied.
        for spell in (lambda text: normalise(text)[:150].lower(), lambda text: tidy(text).name.lower()):
            name = spell(description)
            found = next((i for i in self.items if spell(i.name) == name), None) or next(
                (i for i in self.items if name in [spell(str(a)) for a in (i.aliases or [])]), None
            )
            if found is not None:
                return found
        return next((i for i in self.items if similar(i.name, description)), None)


def item_for(client, description: str, unit: str = "", hsn_sac: str = "", gst_rate=None, per_box="") -> StockItem:
    """The client's product for a line, made from the line when there is none. A product already there only has its blanks filled."""
    found = Finder(client)(description)
    holds = int(per_box) if str(per_box or "").isdigit() and 1 < int(per_box) < 10_000 else None
    if found is not None:
        # Never over something a person or Tally put there, and not its GST rate: a blank one is a choice.
        blanks = {"unit": unit[:16], "hsn_sac": hsn_sac[:8], "packs_per_unit": holds}
        filled = [field for field, value in blanks.items() if value and not getattr(found, field)]
        for field in filled:
            setattr(found, field, blanks[field])
        if filled:
            found.save(update_fields=filled)
        return found
    name = tidy(description)
    return StockItem.objects.create(
        firm_id=client.firm_id, client=client, name=name.name[:150] or "Item", unit=unit[:16], hsn_sac=hsn_sac[:8],
        gst_rate=gst_rate, size=name.size[:24], packs_per_unit=name.packs or holds,
    )


def ledger_for(client, item: StockItem, kind: str) -> LedgerAccount:
    side = "sales_ledger" if kind in (BillKind.SALES, BillKind.CREDIT_NOTE) else "purchase_ledger"
    existing = getattr(item, side)
    if existing is not None and existing.status == LedgerStatus.ACTIVE:
        return existing
    group = GROUP.get(BillKind.SALES if side == "sales_ledger" else BillKind.PURCHASE)
    name = f"{PREFIX[kind]} - {item.name}"[:LEDGER_NAME_LIMIT]
    ledger, _ = LedgerAccount.objects.get_or_create(
        firm_id=client.firm_id, client=client, name=name,
        defaults={"group": group, "status": LedgerStatus.ACTIVE, "proposal_reason": "Opened for an invoice item."},
    )
    setattr(item, side, ledger)
    item.save(update_fields=[side])
    return ledger


def heads_from_items(client, kind: str, items: list[dict], taxable_paise: int) -> list[tuple]:
    """One head per product (lines of the same product are added together). Refuses unless the lines add up exactly."""
    if kind not in PREFIX:
        raise BillingError("Item-wise booking applies to purchases, sales and their notes.")
    lines = [i for i in items if (i.get("description") or "").strip()]
    if not lines:
        raise BillingError("Item-wise booking needs the invoice's lines.")
    if any(not i.get("amount_paise") or i["amount_paise"] <= 0 for i in lines):
        raise BillingError("Every line needs an amount for item-wise booking.")
    amounts = [i["amount_paise"] for i in lines]
    gap = taxable_paise - sum(amounts)
    if abs(gap) > LINE_ROUNDING_PAISE:
        raise BillingError("The lines do not add up to the taxable value, so they cannot be posted item by item.")
    if gap:
        # The invoice's own rounding: the largest line takes it, so the heads add to the taxable value exactly.
        amounts[amounts.index(max(amounts))] += gap
    by_ledger: dict = {}
    for line, amount in zip(lines, amounts, strict=True):
        if is_charge_line(line):
            general = standard_ledger(client, PREFIX[kind])
            by_ledger[general] = by_ledger.get(general, 0) + amount
            continue
        item = item_for(client, line["description"], line.get("unit", ""), line.get("hsn_sac", ""), line.get("gst_rate"), line.get("per_box", ""))
        ledger = ledger_for(client, item, kind)
        by_ledger[ledger] = by_ledger.get(ledger, 0) + amount
    return list(by_ledger.items())
