"""The whole GSTR-1 of a period from the books: the period's own sales (``ledger.gstr1_file``) and what else belongs in its return.

* Advances a person entered (tables 11A and 11B).
* Amendments: where a person decided, in the sales reconciliation of an earlier period, to amend a sale or to add one left out, the next
  return carries it (tables 9A, 9C, 10 and 6A's amendments; a late sale goes in its ordinary table with its own date).
* For a quarterly filer, what an IFF already sent for the first two months is left out, and is amended if the books have moved since; and
  an IFF itself holds only sales to registered buyers.

The same decisions can go in the period's own GSTR-1A instead, while its GSTR-3B is not filed (``amended_now``). No provider can save or file a
GSTR-1A, so what goes in it is made ready here, done on the portal, and read back by fetching the period again; what it carried is then no longer
different, and no later return carries it a second time.

It writes nothing. Amounts in the tables are rupees, as the portal has them; an effect on the GSTR-3B is in paise.
"""

from __future__ import annotations

import copy
import datetime
import json

from core.crypto import decrypt_text_for_firm
from gst.models import (
    QUARTER_END_MONTHS,
    FilingFrequency,
    FilingStatus,
    GstRegistration,
    GstReturnFiling,
    GstSalesDecision,
    RunStatus,
    SalesDecisionKind,
    add_months,
)
from ledger import gst_advances, gstr1, gstr1_file

SENT_PURPOSE = "gst-return-sent"
#: What an IFF can hold.
IFF_TABLES = ("b2b", "b2ba", "cdnr", "cdnra")
#: Rule 59(2): the most that can be sent by IFF for a month.
IFF_LIMIT_PAISE = 50_00_000_00
#: The first period that can have a GSTR-1A.
GSTR1A_FROM = "2024-07"
#: Table -> (the group's key, where its documents are, number, date, and those of the original in its amendment table).
_SHAPE = {
    "b2b": ("ctin", "inv", "inum", "idt", "oinum", "oidt"), "b2cl": ("pos", "inv", "inum", "idt", "oinum", "oidt"),
    "exp": ("exp_typ", "inv", "inum", "idt", "oinum", "oidt"), "cdnr": ("ctin", "nt", "nt_num", "nt_dt", "ont_num", "ont_dt"),
    "cdnur": ("", "", "nt_num", "nt_dt", "ont_num", "ont_dt"),
}
_MONEY = ("txval", "iamt", "camt", "samt", "csamt")
_PAISE = dict(zip(("taxable_paise", "igst_paise", "cgst_paise", "sgst_paise", "cess_paise"), _MONEY, strict=True))


def is_iff(reg: GstRegistration, period: datetime.date) -> bool:
    return reg.filing_frequency == FilingFrequency.QUARTERLY and period.month not in QUARTER_END_MONTHS


def _number(text) -> str:
    return str(text or "").strip().upper()


def _each(tables: dict):
    """``(table, the group's key, the document)`` for every invoice and note."""
    for name, (group, inner, *_) in _SHAPE.items():
        for outer in tables.get(name) or []:
            for doc in outer.get(inner) or [] if inner else [outer]:
                yield name, outer.get(group, "") if group else "", doc


def _index(tables: dict) -> dict[tuple[str, str], tuple[str, str, dict]]:
    """``{(Invoice | Note, number): (table, group key, document)}``."""
    out = {}
    for name, key, doc in _each(tables):
        out[("Note" if name.startswith("cdn") else "Invoice", _number(doc.get(_SHAPE[name][2])))] = (name, key, doc)
    return out


def _put(tables: dict, name: str, key: str, doc: dict) -> None:
    """Add a document to a table, under its buyer, state or kind. An amendment table is grouped as the table it amends."""
    group, inner, *_ = _SHAPE[name.removesuffix("a") if name not in _SHAPE else name]
    rows = tables.setdefault(name, [])
    if not inner:
        rows.append(doc)
        return
    under = next((row for row in rows if row.get(group) == key), None)
    if under is None:
        rows.append(under := {group: key, inner: []})
    under[inner].append(doc)


def _sums(doc: dict | None) -> dict[str, int]:
    """A document's amounts in paise, a credit note's less than nothing."""
    if doc is None:
        return dict.fromkeys(_PAISE, 0)
    sign = -1 if str(doc.get("ntty") or "").upper() == "C" else 1
    details = [item.get("itm_det", item) for item in doc.get("itms") or []]
    return {key: sign * sum(round(float(d.get(name) or 0) * 100) for d in details) for key, name in _PAISE.items()}


def _row(name: str, doc: dict) -> str:
    """The GSTR-3B row a document is in: ``a`` taxable, ``b`` zero-rated, or none where the buyer pays the tax."""
    if str(doc.get("rchrg") or "").upper() == "Y":
        return ""
    return "b" if name == "exp" or str(doc.get("inv_typ") or "").startswith("SE") or str(doc.get("typ") or "").startswith("EXP") else "a"


class _Build:
    """The amendments going into one return: its extra tables, what they change in the GSTR-3B, and words about each."""

    def __init__(self):
        self.tables: dict[str, list] = {}
        self.effect: dict[str, dict[str, int]] = {}
        self.items: list[dict] = []
        self.problems: list[str] = []

    def change(self, row: str, new: dict[str, int], old: dict[str, int]) -> None:
        if row:
            held = self.effect.setdefault(row, dict.fromkeys(_PAISE, 0))
            for key in held:
                held[key] += new[key] - old[key]

    def amend(self, name: str, key: str, doc: dict, original: dict) -> None:
        *_, number, date, first_number, first_date = _SHAPE[name]
        _put(self.tables, f"{name}a", key, {**doc, first_number: original[number], first_date: original[date]})

    def said(self, what: str, month: str, how: str) -> None:
        self.items.append({"what": what, "month": month, "how": how})


def sent_tables(reg: GstRegistration, row: GstReturnFiling | None) -> dict | None:
    """What was uploaded for a period, or None where it was filed elsewhere and not read since."""
    return json.loads(decrypt_text_for_firm(bytes(row.sent_enc), reg.firm_id, SENT_PURPOSE)) if row and row.sent_enc else None


def _filed(reg: GstRegistration, after: datetime.date, before: datetime.date) -> list[GstReturnFiling]:
    return list(GstReturnFiling.objects.filter(registration=reg, period_start__gt=after, period_start__lt=before, status=FilingStatus.FILED).order_by("period_start"))


def amendments(reg: GstRegistration, month: str) -> _Build:
    """What earlier periods' reconciliations sent to a later return, and no return has carried yet. An IFF takes only what it can hold;
    the rest waits for the quarter's return."""
    from gst import sales_recon as recon

    out, K = _Build(), SalesDecisionKind
    wanted = set(GstSalesDecision.objects.filter(recon__registration=reg, kind__in=(K.AMEND, K.ADD_LATER)).values_list("recon_id", flat=True))
    if not wanted:
        return out
    this, periods = recon.filing._period(month), recon._Periods(reg)
    for earlier, row in sorted(periods.rows.items()):
        if row.pk not in wanted or row.period_start >= this or not row.gstr1_filed or recon._Stage(earlier, True, True).over:
            continue
        if row.status == RunStatus.SIGNED_OFF:
            lines = json.loads(decrypt_text_for_firm(bytes(row.signed_enc), reg.firm_id, recon.PURPOSE))["lines"]
        else:
            lines = recon._live(reg, earlier, periods, extras=False)["lines"]
            recon._decided(row, lines)
        lines = [line for line in lines if line["decision"] and line["decision"]["kind"] in (K.AMEND, K.ADD_LATER) and line["group"] in ("document", "total")]
        if not lines:
            continue
        before = len(out.items)
        ours = gstr1_file.build(reg.client, earlier, str(reg.pk))["json"]
        # Every return between the two that has already carried something, the newest last.
        since = [t for f in _filed(reg, row.period_start, this) if (t := sent_tables(reg, f) or (periods.kept.get(f"{f.period_start:%Y-%m}") or {}).get("tables"))]
        since += [periods.kept[m]["tables"] for m in sorted(periods.kept) if earlier < m < month and periods.rows[m].gstr1_filed]
        iff = is_iff(reg, this)
        theirs = recon._with_1a(periods.kept[earlier])
        _documents(out, lines, earlier, _index(ours), _index(theirs), since, IFF_TABLES if iff else tuple(_SHAPE))
        if not iff:
            _totals(out, lines, earlier, f"{row.period_start:%m%Y}", ours, theirs, since)
        if earlier >= GSTR1A_FROM and not row.gstr3b_filed and len(out.items) > before:
            out.problems.append(
                f"When the sales of {earlier} were last read its GSTR-3B was not filed. If a GSTR-1A has gone since, fetch that period again before uploading, so that nothing is carried twice."
            )
    return out


def amended_now(reg: GstRegistration, month: str) -> dict:
    """What the period's own GSTR-1A would carry: what was decided in its reconciliation and the portal does not have yet.
    ``{possible, why, items, problems, payload, on_portal}``."""
    from gst import sales_recon as recon
    from gst.filing import _return_period

    period, periods = _return_period(reg, month), recon._Periods(reg)
    key = f"{period:%Y-%m}"
    row = periods.rows.get(key)
    why = (
        "GSTR-1A is for periods from July 2024." if key < GSTR1A_FROM
        else "Fetch this period from the portal first." if row is None
        else "The GSTR-1 of this period is not filed. Correct it before filing instead." if not row.gstr1_filed
        else "The GSTR-3B of this period is filed, so the change goes in a later GSTR-1." if row.gstr3b_filed
        else "This period is signed off." if row.status == RunStatus.SIGNED_OFF
        else ""
    )
    out, on_portal = _Build(), []
    if not why:
        kept = periods.kept[key]
        on_portal = [{"table": name.upper(), "rows": sum(1 for _ in _each({name: rows})) if name in _SHAPE else len(rows)} for name, rows in (kept.get("gstr1a") or {}).items()]
        lines = recon._live(reg, key, periods, extras=False)["lines"]
        recon._decided(row, lines)
        lines = [line for line in lines if line["decision"] and line["decision"]["kind"] in (SalesDecisionKind.AMEND, SalesDecisionKind.ADD_LATER)]
        ours, theirs = gstr1_file.build(reg.client, key, str(reg.pk))["json"], recon._with_1a(kept)
        _documents(out, lines, key, _index(ours), _index(theirs), [], tuple(_SHAPE), sooner=True)
        _totals(out, lines, key, f"{period:%m%Y}", ours, theirs, [])
    payload = {"gstin": reg.gstin, "fp": f"{period:%m%Y}", **out.tables} if out.tables else None
    return {"possible": not why, "why": why, "items": [{**i, "month": key} for i in out.items], "problems": out.problems, "payload": payload, "on_portal": on_portal}


def _documents(out: _Build, lines: list[dict], month: str, ours: dict, theirs: dict, since: list[dict], tables: tuple[str, ...], *, sooner: bool = False) -> None:
    """``sooner`` for the period's own GSTR-1A."""
    for line in lines:
        if line["group"] != "document":
            continue
        mine, held = line["ours"], line["portal"]
        family = "Invoice" if (mine or held)["kind"] == "Invoice" else "Note"
        now = ours.get((family, _number(mine["number"]))) if mine else None
        was = theirs.get((family, _number(held["number"]))) if held else None
        if mine and now is None:
            out.problems.append(f"{line['what']} of {month}: it is no longer in the books, or has no supply type, so it is not in this return.")
            continue
        if sooner and mine and held and mine["gstin"] != held["gstin"]:
            out.problems.append(f"{line['what']} of {month}: a GSTR-1A cannot change the buyer's GSTIN. It goes in a later GSTR-1.")
            continue
        if (was or now)[0] not in tables:
            continue
        if line["portal"] is None and now and (found := theirs.get((family, _number(mine["number"])))) and _same(now[2], found[2]):
            continue  # a GSTR-1A has added it since
        if was and now and now[0] == was[0] and now[1] == was[1] and _number(mine["number"]) == _number(held["number"]) and _same(now[2], was[2]):
            continue  # a GSTR-1A has put it right since
        if was is None:  # left out of the earlier return: in its ordinary table, with its own date
            name, key, doc = now
            if any(_same(doc, found[2]) for t in since if (found := _index(t).get((family, _number(mine["number"]))))):
                continue
            _put(out.tables, name, key, doc)
            out.change(_row(name, doc), _sums(doc), _sums(None))
            out.said(line["what"], month, "added")
            continue
        name, key, original = was
        if now and now[0] != name:
            out.problems.append(
                f"{line['what']} of {month}: it was reported in table {name.upper()} and belongs in {now[0].upper()}, which an amendment cannot change. "
                "Decide again: take it out of the return by a credit note, and report it afresh."
            )
            continue
        # A sale that never was cannot be deleted from a filed return, only brought to nothing.
        doc = now[2] if now else _emptied(original)
        number, *_, first_number, _ = _SHAPE[name][2:]
        last = next((d for t in reversed(since) for n, _, d in _amended(t) if n == name and _number(d.get(first_number)) == _number(original[number])), None)
        if last is not None and _same(doc, last):
            continue
        out.amend(name, now[1] if now else key, doc, original)
        out.change(_row(name, doc), _sums(doc), _sums(last or original))
        out.said(line["what"], month, "amended" if now else "brought to nothing")


def _amended(tables: dict):
    """``(table amended, group key, document)`` for every row of the amendment tables."""
    for name, (group, inner, *_) in _SHAPE.items():
        for outer in tables.get(f"{name}a") or []:
            for doc in outer.get(inner) or [] if inner else [outer]:
                yield name, outer.get(group, "") if group else "", doc


def _same(a: dict, b: dict) -> bool:
    x, y = _sums(a), _sums(b)
    date = "nt_dt" if "nt_num" in a else "idt"
    return all(abs(x[k] - y[k]) <= 100 for k in x) and a.get(date) == b.get(date)


def _emptied(doc: dict) -> dict:
    out = copy.deepcopy({k: v for k, v in doc.items() if k not in ("flag", "chksum", "cflag", "updby")})
    out["val"] = 0
    for item in out.get("itms") or []:
        target = item.get("itm_det", item)
        target.update({k: 0 for k in _MONEY if k in target})
    return out


def _totals(out: _Build, lines: list[dict], month: str, omon: str, ours: dict, theirs: dict, since: list[dict]) -> None:
    """Sales to unregistered buyers (table 10). The portal replaces a state's whole row, so every rate of that state goes: ours where a
    person chose to amend, the portal's own for the rest."""
    decided = {line["key"] for line in lines if line["group"] == "total" and line.get("key")}
    if not decided:
        return
    mine = {(str(r["pos"]), f"{float(r['rt']):g}"): r for r in ours.get("b2cs") or []}
    held = {(str(r.get("pos")), f"{float(r.get('rt') or 0):g}"): r for r in theirs.get("b2cs") or []}
    for place in sorted({key.split("|")[0] for key in decided}):
        items, effect = [], []
        for rate in sorted({k[1] for k in (*mine, *held) if k[0] == place}, key=float):
            chosen = mine.get((place, rate)) if f"{place}|{rate}" in decided else held.get((place, rate))
            new = {name: float((chosen or {}).get(name) or 0) for name in _MONEY}
            items.append({"rt": float(rate), **new})
            effect.append(({"itms": [new]}, held.get((place, rate)) or {}))
        if all(new == old for new, old in ((_sums(a), _sums({"itms": [b]})) for a, b in effect)):
            continue  # a GSTR-1A has put it right since
        kind = next(r["sply_ty"] for k, r in {**held, **mine}.items() if k[0] == place)
        row = {"omon": omon, "sply_ty": kind, "typ": "OE", "pos": place, "itms": items}
        last = next((r for t in reversed(since) for r in t.get("b2csa") or [] if str(r.get("omon")) == omon and str(r.get("pos")) == place), None)
        if last and _same(row, last):
            continue
        out.tables.setdefault("b2csa", []).append(row)
        if last:
            out.change("a", _sums(row), _sums(last))
        else:
            for new, old in effect:
                out.change("a", _sums(new), _sums({"itms": [old]}))
        out.said(f"Sales to unregistered buyers, state {place}", month, "amended")


def _without_iff(out: _Build, reg: GstRegistration, period: datetime.date, payload: dict) -> None:
    """Take out of the quarter's return what its IFFs sent, amending what the books now have otherwise."""
    for back in (-2, -1):
        first = add_months(period, back)
        row = GstReturnFiling.objects.filter(registration=reg, period_start=first, status=FilingStatus.FILED).first()
        sent = sent_tables(reg, row)
        if row and sent is None:
            out.problems.append(f"The IFF for {first:%B %Y} was filed elsewhere. Upload reads it from the portal first, so nothing is sent twice.")
        for family, number in (index := _index(sent or {})):
            name, key, was = index[(family, number)]
            found = _take(payload, name, number) if name in ("b2b", "cdnr") else None
            if found is None:
                out.problems.append(f"{family} {number} was sent by IFF for {first:%B %Y} but is not in the books. If it should not stand, issue a credit note.")
            elif not _same(found[1], was) or found[0] != key:
                # Its tax is already in the quarter's own figures, from the books, so the GSTR-3B needs nothing more.
                out.amend(name, found[0], found[1], was)
                out.said(f"{family} {number}", f"{first:%Y-%m}", "amended (it was sent by IFF)")
    for name in ("b2b", "cdnr"):
        if name in payload and not payload[name]:
            del payload[name]


def _take(payload: dict, name: str, number: str) -> tuple[str, dict] | None:
    """Remove a document from a table and give it back with its buyer."""
    group, inner, which, *_ = _SHAPE[name]
    for outer in payload.get(name) or []:
        for doc in outer[inner]:
            if _number(doc[which]) == number:
                outer[inner].remove(doc)
                if not outer[inner]:
                    payload[name].remove(outer)
                return outer[group], doc
    return None


def build(reg: GstRegistration, month: str, *, whole: bool = False) -> dict:
    """``{work, payload, effect, items, problems}``. ``whole`` gives a quarter's return with what its IFFs sent still in it."""
    from gst.filing import _period

    period = _period(month)
    work = gstr1.build(reg.client, month, str(reg.pk))
    payload = gstr1_file.build(reg.client, month, str(reg.pk), work=work)["json"]
    payload |= gst_advances.tables(reg, work["covers"])
    extra = amendments(reg, month)
    if is_iff(reg, period):
        payload = {k: v for k, v in payload.items() if k in ("gstin", "fp", *IFF_TABLES)}
    elif work["quarterly"] and not whole:
        _without_iff(extra, reg, period, payload)
    for name, rows in extra.tables.items():
        if name in _SHAPE:
            for _, key, doc in _each({name: rows}):
                _put(payload, name, key, doc)
        else:
            payload[name] = rows
    return {"work": work, "payload": payload, "effect": extra.effect, "items": extra.items, "problems": extra.problems}


def effect_on_3b(reg: GstRegistration | None, month: str, *, live: bool) -> dict[str, dict[str, int]]:
    """What amendments in the month's GSTR-1 change in its GSTR-3B: as filed; or, when ``live``, as the return would be now."""
    if reg is None:
        return {}
    from gst.filing import _period

    row = GstReturnFiling.objects.filter(registration=reg, period_start=_period(month)).first()
    if row and row.status == FilingStatus.FILED:
        return row.effect or {}
    return amendments(reg, month).effect if live else {}
