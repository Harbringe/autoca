"""Sales reconciled with the GST portal: one GSTIN's books for a period against its GSTR-1, and that against the GSTR-3B filed after it.

``fetch`` reads both returns from the portal, filed or not and however they were filed, and keeps a copy. It only reads, so it does not
depend on ``settings.GST_FILING_ENABLED``. ``report`` sets that copy against the books as they are now (or against the Tally return file,
when one is attached to the period: ``gst.filing``) and says of each difference what it is and what can be done. A person decides on each,
and a senior signs the period off, which keeps both sides as they were.

Invoices and notes are compared one by one; sales to unregistered buyers by state and rate, as the return holds them. The less
common tables (advances, amendments, e-commerce) are shown by their totals, not judged. Amounts are in paise; a credit note is negative.
"""

from __future__ import annotations

import datetime
import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from classify.models import CRYPTO_PURPOSE, Party
from core.access import require_sign_off
from core.crypto import blind_index, decrypt_text_for_firm, encrypt_for_firm
from core.money import format_inr
from gst import filing, gstr1_return, return_file
from gst.models import (
    FilingFrequency,
    GstRegistration,
    GstSalesDecision,
    GstSalesRecon,
    RunStatus,
    SalesDecisionKind,
    add_months,
)
from gst.services import GstError
from integrations.gstportal.base import PortalError, PortalSessionExpired
from integrations.gstportal.stub import StubGstPortal
from integrations.registry import get_gstportal
from ledger import gst_advances, gstr1, gstr1_file, gstr3b
from ledger import gst_supply_types as supply
from ledger.gst_scope import scope_for
from ledger.gst_states import STATES
from ledger.models import Bill, BillKind

PURPOSE = "gst-sales-recon"
HEADS = ("igst", "cgst", "sgst", "cess")
AMOUNTS = ("taxable", *HEADS)
_JSON = dict(zip(AMOUNTS, ("txval", "iamt", "camt", "samt", "csamt"), strict=True))
#: Rounding allowed on each amount, as for GSTR-2B.
TOLERANCE = 100
#: Read for every period: the tables the books fill, and the two others the books can be asked about.
_ALWAYS = ("b2b", "b2cl", "b2cs", "cdnr", "cdnur", "hsn", "doc_issue", "nil", "exp")
#: What a quarterly filer can send in the first two months of a quarter (IFF). The quarter's return does not repeat it.
_IFF = ("b2b", "cdnr", "b2ba", "cdnra")
#: The amendment tables: what holds the documents, the number, the number first reported, and what they are.
_AMENDMENTS = {
    "b2ba": ("inv", "inum", "oinum", "Invoice"), "b2cla": ("inv", "inum", "oinum", "Invoice"),
    "cdnra": ("nt", "nt_num", "ont_num", "Note"), "cdnura": ("", "nt_num", "ont_num", "Note"),
}

MATCHED, DIFFERS, BUYER, NUMBER, BOOKS_ONLY, PORTAL_ONLY, OTHER_PERIOD, AMENDED = (
    "matched", "differs", "buyer_differs", "number_differs", "books_only", "portal_only", "other_period", "amended_later",
)
STATUSES = (MATCHED, DIFFERS, BUYER, NUMBER, BOOKS_ONLY, PORTAL_ONLY, OTHER_PERIOD, AMENDED)
_K = SalesDecisionKind
_CHOICES = {
    DIFFERS: (_K.AMEND, _K.FIX_BOOKS, _K.ACCEPT), BUYER: (_K.AMEND, _K.FIX_BOOKS, _K.ACCEPT), NUMBER: (_K.AMEND, _K.FIX_BOOKS, _K.ACCEPT),
    BOOKS_ONLY: (_K.ADD_LATER, _K.FIX_BOOKS, _K.ACCEPT), PORTAL_ONLY: (_K.FIX_BOOKS, _K.AMEND, _K.ACCEPT),
    OTHER_PERIOD: (_K.FIX_BOOKS, _K.AMEND, _K.ACCEPT),
}


# -- fetching


def fetch(reg: GstRegistration, month: str, user) -> dict:
    """Read the period's GSTR-1 and GSTR-3B from the portal and keep them."""
    period = filing._return_period(reg, month)
    if isinstance(get_gstportal(), StubGstPortal) and not settings.GST_FILING_ALLOW_STUB:
        raise GstError("No GST provider is set up on this server, so nothing can be read from the portal.")
    _open(reg, period)  # an early refusal, before the portal is asked
    held = filing._portal(reg, _read, period, reg.filing_frequency == FilingFrequency.QUARTERLY)
    with transaction.atomic():
        _open(reg, period, lock=True)
        GstSalesRecon.objects.update_or_create(
            registration=reg, period_start=period,
            defaults={
                "firm_id": reg.firm_id, "client": reg.client, "portal_enc": encrypt_for_firm(json.dumps(held), reg.firm_id, PURPOSE),
                "fetched_at": timezone.now(), "fetched_by": user, "gstr1_filed": bool(held["filed"]), "gstr3b_filed": bool(held["filed_3b"]),
            },
        )
    return report(reg, month)


def _open(reg: GstRegistration, period: datetime.date, *, lock: bool = False) -> GstSalesRecon | None:
    rows = GstSalesRecon.objects.filter(registration=reg, period_start=period)
    row = (rows.select_for_update() if lock else rows).first()
    if row and row.status == RunStatus.SIGNED_OFF:
        raise GstError("This period has been signed off and can no longer be changed.")
    return row


def _read(token: str, period: datetime.date, quarterly: bool) -> dict:
    """Everything the comparison needs, a few calls at a time: one after another they could take the better part of a minute.

    The GSTR-1 must be read in full, or what is missing would look like a difference. The GSTR-3B need not be: what could not be read of it
    is kept in ``failed`` and said."""
    portal, at, failed = get_gstportal(), (period.year, period.month), {}

    def may_fail(what: str, got):
        try:
            return got.result() if got else None
        except PortalSessionExpired:
            raise
        except PortalError as exc:
            failed[what] = str(exc)
            return None

    with ThreadPoolExecutor(max_workers=3) as pool:
        tables = {name: pool.submit(portal.gstr1_table, token, *at, name) for name in _ALWAYS}
        filed, filed_3b = pool.submit(portal.filed_gstr1, token, *at), pool.submit(portal.filed_gstr3b, token, *at)
        summary = pool.submit(portal.gstr1_summary, token, *at)
        earlier = {}
        for back in (-2, -1) if quarterly else ():
            first = add_months(period, back)
            earlier[first] = pool.submit(portal.filed_gstr1, token, first.year, first.month)
        named = {str(row.get("sec_nm")).lower() for row in filing._with_records(summary.result())}
        tables |= {name: pool.submit(portal.gstr1_table, token, *at, name) for name in return_file.EXTRA if name in named and name not in tables}
        iff = {
            first: {name: pool.submit(portal.gstr1_table, token, first.year, first.month, name) for name in _IFF}
            for first, sent in earlier.items() if sent.result()
        }
        # GSTR-1A, for periods from July 2024: what was added or put right after the GSTR-1 was filed, before the GSTR-3B.
        put_right = {}
        if filed.result() and (period.year, period.month) >= (2024, 7):
            shown = may_fail("gstr1a", pool.submit(portal.gstr1_summary, token, *at, "gstr-1a")) or {}
            wanted = {str(row.get("sec_nm")).lower() for row in filing._with_records(shown)}
            put_right = {
                name: pool.submit(portal.gstr1_table, token, *at, name, "gstr-1a")
                for name in (*filing.SECTIONS, "hsn", "doc_issue", *return_file.EXTRA) if name in wanted
            }
        worked_out = pool.submit(portal.gstr3b_from_gstr1, token, *at) if filed.result() else None
        sent_3b = may_fail("gstr3b", filed_3b)
        three_b = may_fail("gstr3b", pool.submit(portal.gstr3b, token, *at) if sent_3b else None)
        held = {name: got.result() for name, got in tables.items()}
        for part in iff.values():
            for name, got in part.items():
                held[name] = [*(held.get(name) or []), *got.result()]
        return {
            "tables": {name: table for name, table in held.items() if table},
            "gstr1a": {name: table for name, got in put_right.items() if (table := may_fail("gstr1a", got))},
            "iff": [f"{first:%Y-%m}" for first in iff],
            "filed": _said(filed.result()), "filed_3b": _said(sent_3b),
            "worked_out": may_fail("worked_out", worked_out) or {},
            "gstr3b": (three_b or {}).get("sup_details") or {},
            "failed": failed,
        }


def _with_1a(kept: dict) -> dict:
    """The GSTR-1 as it stands after its GSTR-1A: what that added, and what it put right in place of what was first filed."""
    added = kept.get("gstr1a") or {}
    if not added:
        return kept["tables"]
    tables = json.loads(json.dumps(kept["tables"]))
    for name, key, doc in gstr1_return._amended(added):
        *_, number, _, first_number, _ = gstr1_return._SHAPE[name]
        _drop(tables, name, doc.get(first_number))
        gstr1_return._put(tables, name, key, {k: v for k, v in doc.items() if k != first_number})
    for name, key, doc in gstr1_return._each(added):
        gstr1_return._put(tables, name, key, doc)
    for row in added.get("b2csa") or []:
        rates = {float(i.get("rt") or 0) for i in row.get("itms") or []}
        tables["b2cs"] = [r for r in tables.get("b2cs") or [] if r.get("pos") != row.get("pos") or float(r.get("rt") or 0) not in rates]
        tables["b2cs"] += [{"pos": row.get("pos"), "sply_ty": row.get("sply_ty"), "typ": "OE", **i} for i in row.get("itms") or []]
    tables["b2cs"] = [*(tables.get("b2cs") or []), *(added.get("b2cs") or [])]
    return {name: table for name, table in tables.items() if table}


def _drop(tables: dict, name: str, number) -> None:
    _, inner, which, *_ = gstr1_return._SHAPE[name]
    if not inner:
        tables[name] = [d for d in tables.get(name) or [] if _exact(d.get(which)) != _exact(number)]
        return
    for outer in tables.get(name) or []:
        outer[inner] = [d for d in outer.get(inner) or [] if _exact(d.get(which)) != _exact(number)]


def _said(filed: dict | None) -> dict | None:
    return {"ack_num": filed["ack_num"], "filed_on": filed["filed_on"].isoformat() if filed["filed_on"] else None} if filed else None


def _kept(row: GstSalesRecon) -> dict:
    return json.loads(decrypt_text_for_firm(bytes(row.portal_enc), row.firm_id, PURPOSE))


# -- a return, in the portal's shape, as documents and totals


def _paise(value) -> int:
    return round(float(value or 0) * 100)


def _nothing() -> dict:
    return dict.fromkeys(AMOUNTS, 0)


def _amounts(items, sign: int = 1) -> dict:
    details = [item.get("itm_det", item) for item in items or []]
    return {name: sign * sum(_paise(d.get(key)) for d in details) for name, key in _JSON.items()}


def _date(text) -> str | None:
    try:
        return datetime.datetime.strptime(str(text), "%d-%m-%Y").date().isoformat()
    except ValueError:
        return None


def _document(kind: str, number, date, gstin, pos, items, supply: str = "", reverse=None) -> dict:
    return {
        "kind": kind, "number": str(number or "").strip(), "date": _date(date), "gstin": str(gstin or "").strip().upper(), "pos": str(pos or ""),
        "supply": supply, "reverse": str(reverse or "").upper() == "Y", **_amounts(items, -1 if kind == "Credit note" else 1),
    }


def _note_kind(note: dict) -> str:
    return "Debit note" if str(note.get("ntty") or "C").upper() == "D" else "Credit note"


def documents(tables: dict) -> list[dict]:
    """Every invoice and note in a return. ``supply`` is the portal's type: R regular, SEWP/SEWOP to an SEZ, EXP an export."""
    out = []
    for party in tables.get("b2b") or []:
        for i in party.get("inv") or []:
            out.append(_document("Invoice", i.get("inum"), i.get("idt"), party.get("ctin"), i.get("pos"), i.get("itms"), str(i.get("inv_typ") or "R"), i.get("rchrg")))
    for group in tables.get("b2cl") or []:
        for i in group.get("inv") or []:
            out.append(_document("Invoice", i.get("inum"), i.get("idt"), "", group.get("pos"), i.get("itms")))
    for group in tables.get("exp") or []:
        for i in group.get("inv") or []:
            out.append(_document("Invoice", i.get("inum"), i.get("idt"), "", "", i.get("itms"), "EXP"))
    for party in tables.get("cdnr") or []:
        for n in party.get("nt") or []:
            out.append(_document(_note_kind(n), n.get("nt_num"), n.get("nt_dt"), party.get("ctin"), n.get("pos"), n.get("itms"), str(n.get("inv_typ") or "R"), n.get("rchrg")))
    for n in tables.get("cdnur") or []:
        supply = "EXP" if str(n.get("typ") or "").startswith("EXP") else ""
        out.append(_document(_note_kind(n), n.get("nt_num"), n.get("nt_dt"), "", n.get("pos"), n.get("itms"), supply))
    return out


def _rates(tables: dict) -> dict[tuple[str, str], dict]:
    """Sales to unregistered buyers by state and rate."""
    out: dict = defaultdict(_nothing)
    for row in tables.get("b2cs") or []:
        for name, amount in _amounts([row]).items():
            out[(str(row.get("pos") or ""), f"{float(row.get('rt') or 0):g}")][name] += amount
    return dict(out)


def _untaxed(tables: dict) -> int:
    return sum(_paise(row.get(key)) for row in (tables.get("nil") or {}).get("inv") or [] for key in ("nil_amt", "expt_amt", "ngsup_amt"))


def _amendments(tables: dict) -> dict[tuple[str, str], dict]:
    """``{(Invoice | Note, the number first reported): the document as amended}``."""
    out = {}
    for table, (inner, number, original, what) in _AMENDMENTS.items():
        for group in tables.get(table) or []:
            for row in (group.get(inner) or []) if inner else [group]:
                kind = _note_kind(row) if what == "Note" else "Invoice"
                out[(what, _plain(row.get(original)))] = _document(kind, row.get(number), None, group.get("ctin"), row.get("pos") or group.get("pos"), row.get("itms"))
    return out


def _value(table) -> int:
    """The taxable value or advance in a table, whatever its shape."""
    if isinstance(table, list):
        return sum(_value(row) for row in table)
    if isinstance(table, dict):
        return _paise(table.get("txval")) + _paise(table.get("ad_amt")) + _paise(table.get("suppval")) + sum(_value(v) for v in table.values() if isinstance(v, dict | list))
    return 0


# -- our side


def _ours(reg: GstRegistration, month: str, extras: bool = True) -> dict:
    """What the return should hold: the attached Tally file's return, or the books'. ``extras`` adds the amendments of earlier periods
    and the advances it carries."""
    work = gstr1.build(reg.client, month, str(reg.pk))
    held = filing._file(reg, filing._period(month))
    if held:
        payload = json.loads(decrypt_text_for_firm(bytes(held.payload_enc), reg.firm_id, filing.FILE_PURPOSE))
        return {"source": "file", "tables": payload, "untaxed": _untaxed(payload), "loose": [], "work": work}
    entered, tables = work["exempt_nil_non_gst"], (
        gstr1_return.build(reg, month, whole=True)["payload"] if extras else gstr1_file.build(reg.client, month, str(reg.pk), work=work)["json"]
    )
    # Sales with no tax, and no word on why, are one total in the return unless they are exports or to an SEZ: those are listed, so they
    # are looked up by number.
    start, end = _bounds(work)
    untold = {row["number"] for row in work["sales"] if not row["told"]}
    loose = [doc for doc in _bills(reg, bill_date__range=(start, end), reference__in=untold) if not any(doc[h] for h in HEADS)] if untold else []
    return {
        "source": "books", "tables": tables, "loose": loose, "work": work,
        # What the sales say they are and what a person entered for the month; with neither, the sales booked without tax.
        "untaxed": entered["exempt_paise"] + entered["non_gst_paise"] + _untaxed(tables), "untaxed_sales": entered["untaxed_sales_paise"],
    }


def _bounds(work: dict) -> tuple[datetime.date, datetime.date]:
    return gstr3b._bounds(work["covers"][0])[0], gstr3b._bounds(work["covers"][-1])[1]


def _bills(reg: GstRegistration, **where) -> list[dict]:
    found = Bill.objects.filter(firm_id=reg.firm_id, client=reg.client, kind__in=(BillKind.SALES, BillKind.CREDIT_NOTE), **where)
    out = []
    bills = list(scope_for(reg.client, str(reg.pk)).bills(found).select_related("party"))
    said = supply.details_for(reg.client, bills)
    for bill in bills:
        credit = bill.kind == BillKind.CREDIT_NOTE
        out.append({
            "kind": {"C": "Credit note", "D": "Debit note", "": "Invoice"}[supply.note_of(bill, said.get(bill.pk))], "number": bill.reference, "date": bill.bill_date.isoformat(), "gstin": bill.party.gstin,
            "pos": "", "supply": "", "reverse": False, **{name: (-1 if credit else 1) * getattr(bill, f"{name}_paise") for name in AMOUNTS},
        })
    return out


# -- one against the other


def _exact(number) -> str:
    return str(number or "").strip().upper()


def _plain(number) -> str:
    """A number without what people type differently: INV/007, inv-7 and INV 007 are one."""
    parts = re.findall(r"[A-Z]+|\d+", _exact(number))
    return "-".join(p.lstrip("0") or "0" if p.isdigit() else p for p in parts) or _exact(number)


def _family(doc: dict) -> str:
    return "Invoice" if doc["kind"] == "Invoice" else "Note"


def _numbered(doc: dict) -> tuple[str, str]:
    return _family(doc), _exact(doc["number"])


def _near(a: dict, b: dict) -> bool:
    return all(abs(a[name] - b[name]) <= TOLERANCE for name in AMOUNTS)


def _pairs(ours: list[dict], theirs: list[dict]) -> list[tuple[dict | None, dict | None]]:
    """Each of ours with the portal's entry for it: the same number; else the same number typed differently; else the same buyer, day
    and amounts. The last two only when one entry on each side fits."""
    pairs, left, right = [], list(ours), list(theirs)

    def take(key, *, only_one: bool) -> None:
        nonlocal left, right
        mine, held, done = defaultdict(list), defaultdict(list), set()
        for docs, by in ((left, mine), (right, held)):
            for doc in docs:
                if (which := key(doc)) is not None:
                    by[which].append(doc)
        for which, docs in mine.items():
            there = held.get(which, [])
            if only_one and (len(docs) > 1 or len(there) > 1):
                continue
            # A number used twice: the one for the same buyer first.
            for doc in sorted(docs, key=lambda d: all(t["gstin"] != d["gstin"] for t in there)):
                free = [t for t in there if id(t) not in done]
                best = next((t for t in free if t["gstin"] == doc["gstin"]), free[0] if free else None)
                if best is not None:
                    pairs.append((doc, best))
                    done |= {id(doc), id(best)}
        left, right = [d for d in left if id(d) not in done], [d for d in right if id(d) not in done]

    take(_numbered, only_one=False)
    take(lambda d: (_family(d), _plain(d["number"])), only_one=True)
    take(lambda d: (_family(d), d["gstin"], d["date"], *(d[name] for name in AMOUNTS)) if d["gstin"] and d["date"] else None, only_one=True)
    return [*pairs, *((doc, None) for doc in left), *((None, doc) for doc in right)]


def _differences(ours: dict, theirs: dict, name: str) -> tuple[str, list[str]]:
    said = [f"{_head(h)}: {_rs(theirs[h])} on the portal, {_rs(ours[h])} in {name}." for h in AMOUNTS if abs(ours[h] - theirs[h]) > TOLERANCE]
    status = DIFFERS if said else MATCHED
    export = theirs["supply"] == "EXP"  # the return names no buyer or state for these
    if not export and ours["gstin"] != theirs["gstin"]:
        said.append(f"Buyer's GSTIN: {theirs['gstin'] or 'none'} on the portal, {ours['gstin'] or 'none'} in {name}.")
        status = BUYER
    elif not export and ours["pos"] and theirs["pos"] and ours["pos"] != theirs["pos"]:
        said.append(f"State of supply: {_state(theirs['pos'])} on the portal, {_state(ours['pos'])} in {name}.")
        status = DIFFERS
    if ours["date"] and theirs["date"] and ours["date"] != theirs["date"]:
        said.append(f"Date: {_day(theirs['date'])} on the portal, {_day(ours['date'])} in {name}.")
        status = DIFFERS if status == MATCHED else status
    if _exact(ours["number"]) != _exact(theirs["number"]):
        said.append(f"Number: {theirs['number']} on the portal, {ours['number']} in {name}.")
        status = NUMBER if status == MATCHED else status
    return status, said


def _head(name: str) -> str:
    return {"taxable": "Taxable value", "cess": "Cess"}.get(name, name.upper())


def _rs(paise: int) -> str:
    return format_inr(paise, symbol=False)


def _day(iso: str) -> str:
    return datetime.date.fromisoformat(iso).strftime("%d-%m-%Y")


def _state(code: str) -> str:
    return STATES.get(code, code) or "no state"


def _month_name(month: str) -> str:
    return filing._period(month).strftime("%B %Y")


def _fy(month: str) -> int:
    year, mon = (int(part) for part in month.split("-"))
    return year if mon >= 4 else year - 1


class _Periods:
    """The returns kept for every period of one GSTIN, opened once for a whole year's view."""

    def __init__(self, reg: GstRegistration):
        self.rows = {f"{row.period_start:%Y-%m}": row for row in GstSalesRecon.objects.filter(registration=reg)}
        self.kept = {month: _kept(row) for month, row in self.rows.items()}
        self._numbers: dict[str, dict] = {}

    def _by_number(self, month: str) -> dict:
        if month not in self._numbers:
            self._numbers[month] = {_numbered(d): d for d in documents(self.kept[month]["tables"])}
        return self._numbers[month]

    def elsewhere(self, doc: dict, month: str) -> tuple[str, dict] | None:
        """The other period of the same year whose return has this document."""
        others = (m for m in sorted(self.kept) if m != month and _fy(m) == _fy(month))
        return next(((m, found) for m in others if (found := self._by_number(m).get(_numbered(doc)))), None)

    def amended(self, doc: dict, month: str) -> tuple[str, dict] | None:
        """The last amendment of this document in a later return."""
        key = (_family(doc), _plain(doc["number"]))
        # A quarter's own return amends what its IFFs sent.
        later = [(m, found) for m in sorted(self.kept) if (m > month or (m == month and self.kept[m]["iff"])) and (found := _amendments(self.kept[m]["tables"]).get(key))]
        return later[-1] if later else None


# -- the report


def _live(reg: GstRegistration, month: str, periods: _Periods, extras: bool = True) -> dict:
    kept, ours = periods.kept[month], _ours(reg, month, extras)
    name = "the Tally file" if ours["source"] == "file" else "the books"
    tables, stage = _with_1a(kept), _Stage(month, bool(kept["filed"]), bool(kept["filed_3b"]) or "gstr3b" in kept["failed"])
    theirs = documents(tables)
    listed = {_numbered(d) for d in theirs}
    exports = [d for d in ours["loose"] if _numbered(d) in listed]
    pairs = _pairs([*documents(ours["tables"]), *exports], theirs)
    booked = _booked_elsewhere(reg, ours["work"], [t for o, t in pairs if o is None])
    lines = [_document_line(o, t, name, stage, periods, booked) for o, t in pairs]
    with_irn = _registered(reg, lines)
    for line in lines:
        line["einvoice"] = bool(line["ours"]) and _exact(line["ours"]["number"]) in with_irn
        if line["einvoice"] and line["status"] == BOOKS_ONLY:
            line["cause"] += " It is registered as an e-invoice, so the portal should bring it into the GSTR-1 by itself within a few days."
    lines += _total_lines(ours, exports, tables, stage)
    three_b = _three_b(reg, ours["work"], kept, theirs, stage)
    lines += three_b["lines"]
    if stage.over:  # no later return can take it any more
        for line in lines:
            line["kinds"] = [kind for kind in line["kinds"] if kind not in (_K.AMEND, _K.ADD_LATER, _K.CORRECT_3B)]

    names = _names(reg, {g for line in lines for side in (line["ours"], line["portal"]) if side and (g := side.get("gstin"))})
    order = {"document": 0, "total": 1, "gstr3b": 2, "info": 3}
    lines.sort(key=lambda x: (order[x["group"]], x["status"] == MATCHED, x["what"], json.dumps([x["ours"], x["portal"]], sort_keys=True)))
    seen: dict[str, int] = defaultdict(int)
    for line in lines:
        line["party"] = next((names[side["gstin"]] for side in (line["ours"], line["portal"]) if side and side.get("gstin") in names), "")
        seen[line["what"]] += 1
        line["id"] = _key(reg, line["group"], line["what"], str(seen[line["what"]]))
        line["figures_key"] = _key(reg, "figures", line["status"], json.dumps([line["ours"], line["portal"]], sort_keys=True))
    return {
        "source": ours["source"], "covers": ours["work"]["covers"], "filed": kept["filed"], "filed_3b": kept["filed_3b"], "iff": kept["iff"],
        "gstr3b_unread": "gstr3b" in kept["failed"], "lines": lines, "gstr3b": three_b["table"], "gstr3b_basis": three_b["basis"], "remarks": _remarks(kept, ours, name),
        "totals": _totals(lines, three_b["table"]),
    }


def _key(reg: GstRegistration, *parts: str) -> str:
    return blind_index("|".join(parts), reg.firm_id, PURPOSE)[:64]


def _names(reg: GstRegistration, gstins: set[str]) -> dict[str, str]:
    by_hash = {blind_index(g, reg.firm_id, CRYPTO_PURPOSE): g for g in gstins}
    found = Party.objects.filter(client=reg.client, gstin_hash__in=list(by_hash)).values_list("gstin_hash", "canonical_name")
    return {by_hash[which]: name for which, name in found}


def _booked_elsewhere(reg: GstRegistration, work: dict, missing: list[dict]) -> dict[tuple[str, str], dict]:
    """The invoices only the portal has for this period that the books hold in another one of the same year."""
    if not missing:
        return {}
    start, end = _bounds(work)
    year = _fy(work["month"])
    wanted = {n for doc in missing for n in (doc["number"], _exact(doc["number"]))}
    found = _bills(reg, bill_date__range=(datetime.date(year, 4, 1), datetime.date(year + 1, 3, 31)), reference__in=wanted)
    return {_numbered(d): d for d in found if not start.isoformat() <= d["date"] <= end.isoformat()}


def _line(group: str, what: str, status: str, ours: dict | None, portal: dict | None, **more) -> dict:
    settled = status in (MATCHED, AMENDED) or group == "info"
    return {
        "group": group, "what": what, "status": status, "ours": ours, "portal": portal, "differences": [], "cause": "", "action": "",
        "needs": not settled, "kinds": [] if settled else list(_CHOICES[status]), **more,
    }


def _registered(reg: GstRegistration, lines: list[dict]) -> set[str]:
    """The numbers, of the sales on ``lines``, whose e-invoice stands."""
    from gst.models import GstEDocument

    numbers = {line["ours"]["number"] for line in lines if line["ours"]}
    made = GstEDocument.objects.filter(registration=reg, bill__reference__in=numbers, irn_cancelled_at=None).exclude(irn="")
    return {_exact(n) for n in made.values_list("bill__reference", flat=True)}


def _document_line(ours: dict | None, theirs: dict | None, name: str, stage: _Stage, periods: _Periods, booked: dict) -> dict:
    doc = ours or theirs
    what = f"{doc['kind']} {doc['number']}"
    if ours and theirs:
        status, said = _differences(ours, theirs, name)
        line = _line("document", what, status, ours, theirs, differences=said)
        if status == BUYER:
            line["cause"] = "The return names another buyer, or none, so the right buyer does not get the credit."
        elif status == NUMBER:
            line["cause"] = "It looks like the same document under another number."
        if line["needs"] and (later := periods.amended(theirs, stage.month)):
            where, now = later
            right = _near(ours, now) and _exact(ours["number"]) == _exact(now["number"]) and (ours["gstin"] == now["gstin"] or theirs["supply"] == "EXP")
            if right:
                return _line("document", what, AMENDED, ours, theirs, differences=said, cause=f"Amended in the GSTR-1 for {_month_name(where)}, which agrees with {name}.")
            line["cause"] = f"It was amended in the GSTR-1 for {_month_name(where)}, but that still does not agree with {name}."
    else:
        if ours:
            cause, found = "It is not in this period's GSTR-1.", periods.elsewhere(ours, stage.month)
            where, there = found or ("", None)
            other = f"It is in the GSTR-1 for {_month_name(where)}." if there else ""
        else:
            cause, there = f"It is not in {name} for this period.", booked.get(_numbered(theirs))
            other = f"The books have it dated {_day(there['date'])}." if there else ""
        line = _line("document", what, OTHER_PERIOD if there else BOOKS_ONLY if ours else PORTAL_ONLY, ours, theirs, cause=other or cause)
        if there:
            # In full in the other return, so nothing is missing: only said, not asked about.
            line["needs"] = not (_near(doc, there) and doc["gstin"] == there["gstin"])
            if line["needs"]:
                mine, held = (ours, there) if ours else (there, theirs)
                line["differences"] = _differences(mine, held, name if ours else "the books")[1]
            else:
                line["kinds"] = []
    if line["needs"]:
        line["action"] = stage.advice(line["status"], "9A" if doc["kind"] == "Invoice" else "9C")
    return line


def _today() -> datetime.date:
    return timezone.localdate()


class _Stage:
    """How far the period's returns have got, and so what can still be done about a difference."""

    def __init__(self, month: str, filed: bool, filed_3b: bool):
        self.month, self.filed, self.filed_3b = month, filed, filed_3b
        #: The last day its sales can be reported or amended: 30 November after its year, or the day the annual return is filed if that is
        #: sooner (CGST Act, section 37(3)). When the annual return was filed is not known here, so it is said.
        self.last_day = datetime.date(_fy(month) + 1, 11, 30)

    @property
    def over(self) -> bool:
        return _today() > self.last_day

    def advice(self, status: str, table: str) -> str:
        if not self.filed:
            return "The return is not filed yet: correct it on the portal, or upload it again from the GSTR-1 working, then fetch again."
        if status == OTHER_PERIOD:
            return "Check which period it belongs to, and put right the side that is wrong."
        if self.over:
            return f"The last day to report or amend this period's sales in a GSTR-1 was {self.last_day:%d-%m-%Y}."
        later = f"a later GSTR-1, by {self.last_day:%d-%m-%Y} or before the annual return is filed, whichever is first."
        # GSTR-1A came in for periods from July 2024.
        sooner = " Until this period's GSTR-3B is filed, GSTR-1A can do it too." if self.month >= "2024-07" and not self.filed_3b else ""
        if status == BOOKS_ONLY:
            return f"Add it, with its own date, to {later}{sooner}"
        if status == PORTAL_ONLY:
            return f"Book it if the sale is real. If it is not, amend it in table {table} of {later}{sooner}"
        return f"If the books are right, amend it in table {table} of {later}{sooner} If the return is right, correct the books."


def _total_lines(ours: dict, exports: list[dict], tables: dict, stage: _Stage) -> list[dict]:
    lines = []
    mine, held = _rates(ours["tables"]), _rates(tables)
    for place, rate in sorted(set(mine) | set(held), key=lambda k: (k[0], float(k[1]))):
        a, b = mine.get((place, rate)), held.get((place, rate))
        same = _near(a or _nothing(), b or _nothing())
        line = _line("total", f"Sales to unregistered buyers, {_state(place)} at {rate}%", MATCHED if same else DIFFERS, a, b, key=f"{place}|{rate}")
        if line["needs"]:
            line["cause"] = "The return holds one total for the state and rate, so look for a sale booked to another state, rate or period."
            line["action"] = stage.advice(DIFFERS, "10")
        lines.append(line)
    untaxed = ours["untaxed"] or (ours.get("untaxed_sales", 0) - sum(d["taxable"] for d in exports))
    there = _untaxed(tables)
    if untaxed or there:
        same = abs(untaxed - there) <= TOLERANCE
        line = _line("total", "Nil-rated, exempt and non-GST sales", MATCHED if same else DIFFERS, {**_nothing(), "taxable": untaxed}, {**_nothing(), "taxable": there})
        if not same and stage.filed:
            line["kinds"] = [_K.FIX_BOOKS, _K.ACCEPT]
            line["action"] = "The portal has no table to amend these in a later GSTR-1. Show the right figure in the annual return, or correct the books."
        elif not same:
            line["action"] = stage.advice(DIFFERS, "8")
        lines.append(line)
    for key, label in return_file.EXTRA.items():
        if key in ("nil", "exp") or not (tables.get(key) or ours["tables"].get(key)):
            continue
        a, b = ({**_nothing(), "taxable": _value(side[key])} if side.get(key) else None for side in (ours["tables"], tables))
        status = PORTAL_ONLY if a is None else BOOKS_ONLY if b is None else MATCHED if _near(a, b) else DIFFERS
        lines.append(_line("info", label, status, a, b, cause="Only the portal has this, so it is shown and not judged." if a is None else ""))
    a, b = filing._tables_12_13(ours["tables"]), filing._tables_12_13(tables)
    for key in sorted(set(a) | set(b)):
        x, y = a.get(key, 0), b.get(key, 0)
        if key.startswith("HSN"):
            sides, same = [{**_nothing(), "taxable": _paise(v)} for v in (x, y)], abs(x - y) <= 1
        else:
            sides, same = [{**_nothing(), "count": v} for v in (x, y)], x == y
        lines.append(_line("info", key, MATCHED if same else DIFFERS, *sides))
    return lines


# -- the GSTR-3B


#: Table 3.1's rows: its key when filed, its key in the portal's own working, and the amounts it has.
_ROWS = (
    ("a", "3.1(a) Taxable supplies", "osup_det", "osup_3_1a", AMOUNTS),
    ("b", "3.1(b) Zero-rated supplies", "osup_zero", "osup_3_1b", ("taxable", "igst", "cess")),
    ("c", "3.1(c) Nil-rated and exempt", "osup_nil_exmp", "osup_3_1c", ("taxable",)),
    ("e", "3.1(e) Non-GST supplies", "osup_nongst", "osup_3_1e", ("taxable",)),
)


def _three_b(reg: GstRegistration, work: dict, kept: dict, theirs: list[dict], stage: _Stage) -> dict:
    """GSTR-3B table 3.1 three ways: the books' working, what the GSTR-1 comes to, and what was filed."""
    scope = scope_for(reg.client, str(reg.pk))
    books = {row[0]: _nothing() for row in _ROWS}
    for each in work["covers"]:
        figures, entered = gstr3b._figures(reg.client, each, scope), gstr3b.read_entries(reg.client, each, scope)
        for name in AMOUNTS:
            for row, part in (("a", "outward"), ("b", supply.ZERO_RATED), ("c", supply.NIL_EXEMPT), ("e", supply.NON_GST)):
                books[row][name] += figures[part][f"{name}_paise"]
        advances = gst_advances.effect(reg, each)
        changed = gstr1_return.effect_on_3b(reg, each, live=each == work["month"])
        for name in AMOUNTS:
            books["a"][name] += advances[f"{name}_paise"]
            for row, amounts in changed.items():
                books[row][name] += amounts[f"{name}_paise"]
        for row, key in (("b", "zero_rated_paise"), ("c", "exempt_paise"), ("e", "non_gst_paise")):
            books[row]["taxable"] += entered[key]
    worked = kept["worked_out"]
    returns = _from_tables(theirs, kept["tables"]) if not worked else {
        code: _amounts([(worked.get(key) or {}).get("subtotal") or {}]) for code, _, _, key, _ in _ROWS
    }
    table, lines = [], []
    for code, label, key, _, counted in _ROWS:
        gstr1_says, filed = returns[code], _amounts([kept["gstr3b"].get(key) or {}]) if kept["filed_3b"] and "gstr3b" not in kept["failed"] else None
        table.append({"code": code, "label": label, "books": books[code], "gstr1": gstr1_says, "filed": filed})
        if filed is None or not (any(filed.values()) or any(gstr1_says.values())):
            continue
        said = [f"{_head(h)}: {_rs(filed[h])} in the GSTR-3B, {_rs(gstr1_says[h])} by the GSTR-1." for h in counted if abs(filed[h] - gstr1_says[h]) > TOLERANCE]
        line = _line("gstr3b", f"GSTR-3B {label}", DIFFERS if said else MATCHED, gstr1_says, filed, differences=said)
        if said:
            line["kinds"] = [_K.CORRECT_3B, _K.AMEND, _K.ACCEPT]
            short = sum(gstr1_says[h] - filed[h] for h in HEADS)
            line["cause"] = (
                f"Tax of {_rs(short)} reported in the GSTR-1 is not in the GSTR-3B. The department can ask for it (form DRC-01B)." if short > TOLERANCE
                else f"The GSTR-3B shows {_rs(-short)} more tax than the GSTR-1 reports." if short < -TOLERANCE
                else "The tax comes to the same, but the two returns do not show the same figures."
            )
            line["action"] = (
                f"The last day to put it right in a later return was {stage.last_day:%d-%m-%Y}. Tax that was short can still be paid with form DRC-03." if stage.over
                else "A filed GSTR-3B cannot be changed: put the difference in the next one, with interest if tax was short. If the GSTR-1 is what is wrong, amend that."
            )
        lines.append(line)
    return {"table": table, "lines": lines, "basis": "portal" if worked else "tables"}


def _from_tables(docs: list[dict], tables: dict) -> dict:
    """Table 3.1 added up from the GSTR-1's own tables, when the portal gives no working. Amendments and advances are not in it."""
    out = {row[0]: _nothing() for row in _ROWS}
    for doc in docs:
        if not doc["reverse"]:  # where the buyer pays the tax it is not in 3.1(a)
            zero_rated = doc["supply"] == "EXP" or doc["supply"].startswith("SE")
            for name in AMOUNTS:
                out["b" if zero_rated else "a"][name] += doc[name]
    for amounts in _rates(tables).values():
        for name in AMOUNTS:
            out["a"][name] += amounts[name]
    for row in (tables.get("nil") or {}).get("inv") or []:
        out["c"]["taxable"] += _paise(row.get("nil_amt")) + _paise(row.get("expt_amt"))
        out["e"]["taxable"] += _paise(row.get("ngsup_amt"))
    return out


def _remarks(kept: dict, ours: dict, name: str) -> list[str]:
    said = []
    if not kept["filed"]:
        said.append("The portal does not list this GSTR-1 as filed. This is the copy saved there, and it can still change.")
    if kept["iff"]:
        said.append(f"Includes what was sent by IFF for {' and '.join(_month_name(m) for m in kept['iff'])}.")
    if kept.get("gstr1a"):
        said.append("The portal's figures include what was put right in GSTR-1A.")
    if why := kept["failed"].get("gstr1a"):
        said.append(f"GSTR-1A could not be read, so anything put right there is not shown. The portal said: {why}")
    if why := kept["failed"].get("gstr3b"):
        said.append(f"The GSTR-3B could not be read, so it is not compared. The portal said: {why}")
    elif kept["filed"] and not kept["filed_3b"]:
        said.append("The GSTR-3B was not filed when this was fetched.")
    if why := kept["failed"].get("worked_out"):
        said.append(f"The portal's own working for the GSTR-3B could not be read, so the GSTR-1's tables are added up instead. The portal said: {why}")
    left_out = [key for key in return_file.EXTRA if key not in ("nil", "exp") and kept["tables"].get(key)]
    if left_out and not kept["worked_out"]:
        said.append("The return has amendments or advances and the portal gave no GSTR-3B working of its own, so the GSTR-3B comparison leaves them out.")
    if ours["source"] == "books" and ours["work"]["unassigned"]:
        said.append(f"{ours['work']['unassigned']} sale(s) name none of the client's GSTINs, so they are in no return.")
    return said


def _totals(lines: list[dict], table: list[dict]) -> dict:
    def add(side: str) -> dict:
        rows = [line[side] for line in lines if line["group"] in ("document", "total") and line[side]]
        return {"taxable": sum(r["taxable"] for r in rows), "tax": sum(r[h] for r in rows for h in HEADS)}

    def of(column: str) -> dict | None:
        rows = [row[column] for row in table]
        return None if None in rows or not rows else {"taxable": sum(r["taxable"] for r in rows), "tax": sum(r[h] for r in rows for h in HEADS)}

    return {"ours": add("ours"), "gstr1": add("portal"), "gstr1_for_3b": of("gstr1"), "gstr3b": of("filed")}


# -- decisions


def _decided(row: GstSalesRecon, lines: list[dict]) -> None:
    """Put each line's latest decision and note on it. A decision covers only the figures it was made on."""
    latest, remark = {}, {}
    for d in row.decisions.exclude(line_key="").order_by("created_at", "id"):
        (remark if d.kind == _K.NOTE else latest)[d.line_key] = d
    for line in lines:
        d, n = latest.get(line["id"]), remark.get(line["id"])
        stale = bool(d) and d.figures_key != line["figures_key"]
        line["decision"] = {"kind": d.kind, "note": d.note, "at": d.created_at.isoformat()} if d and not stale else None
        line["decision_stale"] = stale and line["needs"]
        line["remark"] = n.note if n else ""
        # "Correct the books" is settled by correcting them, which changes the line.
        line["needs_decision"] = line["needs"] and (line["decision"] is None or line["decision"]["kind"] == _K.FIX_BOOKS)


def report(reg: GstRegistration, month: str, periods: _Periods | None = None) -> dict:
    """The period as data, for the screen and the Excel alike. Only ``fetched`` is there before the first fetch."""
    period, periods = filing._return_period(reg, month), periods or _Periods(reg)
    row = periods.rows.get(f"{period:%Y-%m}")
    head = {"month": month, "registration": {"id": str(reg.pk), "gstin": reg.gstin}, "fetched": row is not None}
    if row is None:
        return head
    signed = row.status == RunStatus.SIGNED_OFF
    live = _live(reg, month, periods)
    body = json.loads(decrypt_text_for_firm(bytes(row.signed_enc), reg.firm_id, PURPOSE)) if signed else live
    if not signed:
        _decided(row, body["lines"])
    _ways(reg, body["lines"], live["source"], signed)
    counts: dict[str, int] = defaultdict(int)
    for line in body["lines"]:
        if line["group"] != "info":
            counts[line["status"]] += 1
    return {
        **head, **body, "lines": [{k: v for k, v in line.items() if k not in ("figures_key", "needs")} for line in body["lines"]],
        "fetched_at": row.fetched_at, "status": row.status, "signed_off_at": row.signed_off_at, "counts": dict(counts),
        "undecided": sum(1 for line in body["lines"] if line["needs_decision"]),
        # After sign-off: whether our side is still what was signed.
        "changed_since_sign_off": signed and _our_side(live["lines"]) != _our_side(body["lines"]),
    }


def _ways(reg: GstRegistration, lines: list[dict], source: str, signed: bool) -> None:
    """Put on each line how our side of it is corrected: the sale's own bill, a new bill for one the books do not have, or None."""
    from gst.corrections import BILL, NEW_BILL

    for line in lines:
        line["edit"] = None
    if signed or source != "books":
        return
    open_lines = [x for x in lines if x["group"] == "document" and x["status"] not in (MATCHED, AMENDED)]
    kinds = {"Invoice": BillKind.SALES, "Debit note": BillKind.SALES, "Credit note": BillKind.CREDIT_NOTE}
    numbers = {(x["ours"] or x["portal"])["number"] for x in open_lines}
    found = defaultdict(list)
    for pk, kind, number, date in Bill.objects.filter(
        firm_id=reg.firm_id, client=reg.client, reference__in=numbers, kind__in=set(kinds.values())
    ).values_list("pk", "kind", "reference", "bill_date"):
        found[(kind, number)].append((pk, date.isoformat()))
    for line in open_lines:
        doc = line["ours"] or line["portal"]
        fits = found.get((kinds.get(doc["kind"]), doc["number"]), [])
        if len(fits) > 1:
            fits = [f for f in fits if f[1] == doc["date"]]
        if len(fits) == 1:
            line["edit"] = {"how": BILL, "id": str(fits[0][0]), "run": None}
        elif not fits and line["status"] == PORTAL_ONLY and _ordinary(doc):
            line["edit"] = {"how": NEW_BILL, "id": None, "run": None}


def _ordinary(doc: dict) -> bool:
    """A sale the bill form can take as the portal has it. An export, a supply to an SEZ, one to another state than the buyer's, reverse
    charge or a debit note needs more said about it than the return's line carries over, so it is booked by hand."""
    return doc["kind"] != "Debit note" and doc["supply"] in ("", "R") and not doc["reverse"] and bool(doc["gstin"]) and doc["pos"] == doc["gstin"][:2]


def _our_side(lines: list[dict]) -> list[str]:
    return sorted(json.dumps([line["what"], line["ours"]], sort_keys=True) for line in lines if line["ours"] and line["group"] in ("document", "total"))


@transaction.atomic
def decide(reg: GstRegistration, month: str, line_id: str, kind: str, note: str, user) -> dict:
    row = _open(reg, filing._return_period(reg, month), lock=True)
    if row is None:
        raise GstError("Fetch the return from the portal first.")
    line = next((x for x in _live(reg, month, _Periods(reg))["lines"] if x["id"] == line_id), None)
    if line is None:
        raise GstError("That line is no longer in this reconciliation. Open it again.")
    if kind == _K.NOTE and not note.strip():
        raise GstError("Write the note.")
    if kind != _K.NOTE and kind not in line["kinds"]:
        raise GstError("That does not apply to this line.")
    GstSalesDecision.objects.create(
        firm_id=reg.firm_id, recon=row, line_key=line["id"], figures_key=line["figures_key"], kind=kind, note=note.strip()[:2000], decided_by=user,
    )
    return report(reg, month)


@transaction.atomic
def sign_off(reg: GstRegistration, month: str, user, membership) -> dict:
    require_sign_off(membership, reg.client)
    row = _open(reg, filing._return_period(reg, month), lock=True)
    if row is None:
        raise GstError("Fetch the return from the portal first.")
    if not row.gstr1_filed:
        raise GstError("The GSTR-1 was not filed when it was fetched, so it can still change. Fetch it again once it is filed.")
    body = _live(reg, month, _Periods(reg))
    _decided(row, body["lines"])
    if still := [line for line in body["lines"] if line["needs_decision"]]:
        waiting = sum(1 for line in still if line["decision"])
        raise GstError(f"{len(still)} difference(s) are still open.{f' {waiting} of them wait for the books to be corrected.' if waiting else ''}")
    GstSalesDecision.objects.create(firm_id=reg.firm_id, recon=row, kind=_K.SIGN_OFF, decided_by=user)
    row.signed_enc = encrypt_for_firm(json.dumps(body), reg.firm_id, PURPOSE)
    row.status, row.signed_off_by, row.signed_off_at = RunStatus.SIGNED_OFF, user, timezone.now()
    row.save(update_fields=["signed_enc", "status", "signed_off_by", "signed_off_at"])
    return report(reg, month)


# -- the year


def year_view(reg: GstRegistration, start: int) -> dict:
    """Every return period that is over in the financial year beginning in April ``start``: ours, the GSTR-1 and the GSTR-3B."""
    ends = (6, 9, 12, 3) if reg.filing_frequency == FilingFrequency.QUARTERLY else (4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3)
    periods, rows = _Periods(reg), []
    for mon in ends:
        period = datetime.date(start if mon >= 4 else start + 1, mon, 1)
        if add_months(period, 1) > timezone.localdate():
            break
        month = f"{period:%Y-%m}"
        if month in periods.rows:
            got = report(reg, month, periods)
            rows.append({
                "month": month, "covers": got["covers"], "fetched": True, "source": got["source"], "status": got["status"], "undecided": got["undecided"],
                "gstr1_filed": bool(got["filed"]), "gstr3b_filed": bool(got["filed_3b"]), "gstr3b_unread": got["gstr3b_unread"], "fetched_at": got["fetched_at"],
                "changed_since_sign_off": got["changed_since_sign_off"], **got["totals"],
            })
            continue
        ours = _ours(reg, month)
        lines = [_line("document", "", BOOKS_ONLY, doc, None) for doc in documents(ours["tables"])] + _total_lines(ours, [], {}, _Stage(month, False, False))
        rows.append({
            "month": month, "covers": ours["work"]["covers"], "fetched": False, "source": ours["source"], "status": "", "undecided": 0,
            "gstr1_filed": False, "gstr3b_filed": False, "gstr3b_unread": False, "fetched_at": None, "changed_since_sign_off": False,
            "ours": _totals(lines, [])["ours"], "gstr1": None, "gstr1_for_3b": None, "gstr3b": None,
        })
    return {"start": start, "registration": {"id": str(reg.pk), "gstin": reg.gstin}, "periods": rows}
