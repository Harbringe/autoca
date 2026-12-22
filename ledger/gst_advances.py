"""Tax on advances, as a person entered it (``gst.models.GstAdvance``): tables 11A and 11B of the GSTR-1, their amendments, and what they
add to the GSTR-3B's 3.1(a). An advance received adds; one set against an invoice, which carries the whole tax itself, takes away.
"""

from __future__ import annotations

import datetime

from gst.models import AdvanceKind, GstAdvance, GstRegistration

HEADS = ("igst", "cgst", "sgst", "cess")
_TABLE = {(AdvanceKind.RECEIVED, False): "at", (AdvanceKind.ADJUSTED, False): "txpd", (AdvanceKind.RECEIVED, True): "ata", (AdvanceKind.ADJUSTED, True): "txpda"}


def _first(month: str) -> datetime.date:
    return datetime.date(int(month[:4]), int(month[5:7]), 1)


def amounts(advance: GstAdvance, seller_state: str) -> dict:
    """``{taxable_paise, igst_paise, …}`` of one entry."""
    tax = round(advance.amount_paise * advance.rate / 100)
    inter = advance.place_of_supply != seller_state
    return {
        "taxable_paise": advance.amount_paise, "igst_paise": tax if inter else 0, "cgst_paise": 0 if inter else tax // 2,
        "sgst_paise": 0 if inter else tax - tax // 2, "cess_paise": advance.cess_paise,
    }


def listed(reg: GstRegistration, months: list[str]) -> list[GstAdvance]:
    return list(GstAdvance.objects.filter(registration=reg, month__in=[_first(m) for m in months]).order_by("month", "created_at"))


def tables(reg: GstRegistration, months: list[str]) -> dict[str, list]:
    """The four tables, in the portal's shape, for a return that covers ``months``."""
    grouped: dict[str, dict[tuple, dict]] = {}
    for a in listed(reg, months):
        key = (f"{a.corrects:%m%Y}" if a.corrects else "", a.place_of_supply)
        rates = grouped.setdefault(_TABLE[(a.kind, bool(a.corrects))], {}).setdefault(key, {})
        row, rate = amounts(a, reg.state_code), float(a.rate)
        # The last correction of a state and rate is the one that stands; ordinary entries add up.
        if a.corrects or rate not in rates:
            rates[rate] = row
        else:
            rates[rate] = {k: rates[rate][k] + v for k, v in row.items()}
    out = {}
    for name, places in grouped.items():
        out[name] = []
        for (omon, place), rates in sorted(places.items()):
            inter = place != reg.state_code
            heads = (("iamt", "igst"),) if inter else (("camt", "cgst"), ("samt", "sgst"))
            items = [
                {"rt": rate, "ad_amt": r["taxable_paise"] / 100, **{k: r[f"{h}_paise"] / 100 for k, h in heads}, "csamt": r["cess_paise"] / 100}
                for rate, r in sorted(rates.items())
            ]
            out[name].append({**({"omon": omon} if omon else {}), "pos": place, "sply_ty": "INTER" if inter else "INTRA", "itms": items})
    return out


def effect(reg: GstRegistration, month: str) -> dict:
    """What the month's entries change in 3.1(a): what is received, less what is set against invoices, less what a correction replaces."""
    total = dict.fromkeys(("taxable_paise", *(f"{h}_paise" for h in HEADS)), 0)
    for a in listed(reg, [month]):
        sign = 1 if a.kind == AdvanceKind.RECEIVED else -1
        now, before = amounts(a, reg.state_code), _replaced(a, reg) if a.corrects else {}
        for key in total:
            total[key] += sign * (now[key] - before.get(key, 0))
    return total


def _replaced(a: GstAdvance, reg: GstRegistration) -> dict:
    """What the return being corrected said for this state and rate, with any correction made since."""
    same = GstAdvance.objects.filter(registration=reg, kind=a.kind, place_of_supply=a.place_of_supply, rate=a.rate).exclude(pk=a.pk)
    earlier = same.filter(corrects=a.corrects, created_at__lt=a.created_at).order_by("-created_at").first()
    if earlier:
        return amounts(earlier, reg.state_code)
    from gst.models import FilingFrequency, add_months

    months = [add_months(a.corrects, back) for back in (0, -1, -2)] if reg.filing_frequency == FilingFrequency.QUARTERLY else [a.corrects]
    rows = [amounts(x, reg.state_code) for x in same.filter(corrects__isnull=True, month__in=months)]
    return {key: sum(r[key] for r in rows) for key in rows[0]} if rows else {}
