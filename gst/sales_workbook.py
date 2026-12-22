"""The sales reconciliation as Excel working papers: one period, and the year. Laid out from ``gst.sales_recon``'s own data, so the paper and
the screen cannot disagree. Totals are formulas over the rows above them."""

from __future__ import annotations

import datetime
import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, PatternFill

from gst import sales_recon as R
from gst.models import SalesDecisionKind
from gst.report import _safe_cell as _safe
from gst.workbook import _BOLD, _TITLE, _head, _put, _rupees, _widths

STATUS = {
    R.MATCHED: "Matched", R.DIFFERS: "Different", R.BUYER: "Buyer's GSTIN differs", R.NUMBER: "Number differs", R.BOOKS_ONLY: "Not in the GSTR-1",
    R.PORTAL_ONLY: "Only on the portal", R.OTHER_PERIOD: "In another period", R.AMENDED: "Amended since",
}
_FILL = {R.DIFFERS: "F8CBAD", R.BUYER: "F8CBAD", R.NUMBER: "FFF2CC", R.BOOKS_ONLY: "FCE4D6", R.PORTAL_ONLY: "F4B183", R.OTHER_PERIOD: "DDEBF7", R.AMENDED: "DDEBF7"}


def _bytes(book: Workbook) -> bytes:
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _tax(side: dict | None) -> int | None:
    return None if side is None else sum(side[h] for h in R.HEADS)


def _when(side: dict | None) -> datetime.date | None:
    return datetime.date.fromisoformat(side["date"]) if side and side.get("date") else None


def _months(covers: list[str]) -> str:
    names = [R._month_name(m) for m in covers]
    return names[0] if len(names) == 1 else f"{names[0]} to {names[-1]}"


def _remark(line: dict) -> str:
    decision = line["decision"]
    decided = f"Decided: {SalesDecisionKind(decision['kind']).label}. {decision['note']}".strip() if decision else "To decide." if line["needs_decision"] else ""
    return " ".join(part for part in (*line["differences"], line["cause"], decided, line["remark"]) if part)


def _lines_sheet(sheet, title: str, rows: list[dict], *, documents: bool, ours: str) -> None:
    sheet["A1"] = title
    sheet["A1"].font = _TITLE
    first = ["Status", "Document", "Buyer", "Buyer's GSTIN", "Date on the portal", f"Date in {ours}"] if documents else ["Status", "What"]
    money = ["Taxable, portal", "GST, portal", f"Taxable, {ours}", f"GST, {ours}", "Taxable difference", "GST difference"]
    _head(sheet, 3, [*first, *money, "Remarks"])
    at, row = len(first), 4
    col = [chr(ord("A") + at + i) for i in range(6)]
    for line in rows:
        theirs, mine = line["portal"], line["ours"]
        lead = [STATUS[line["status"]], _safe(line["what"])]
        if documents:
            lead += [_safe(line["party"]), _safe((theirs or mine)["gstin"]), _when(theirs), _when(mine)]
        figures = [_rupees(v) for v in (theirs and theirs["taxable"], _tax(theirs), mine and mine["taxable"], _tax(mine))]
        _put(
            sheet, row, [*lead, *figures, f"=N({col[0]}{row})-N({col[2]}{row})", f"=N({col[1]}{row})-N({col[3]}{row})", _safe(_remark(line))],
            money=range(at + 1, at + 7), dates=(5, 6) if documents else (),
        )
        if line["status"] in _FILL:
            sheet.cell(row, 1).fill = PatternFill("solid", fgColor=_FILL[line["status"]])
        sheet.cell(row, at + 7).alignment = Alignment(wrap_text=True, vertical="top")
        row += 1
    if row > 4:
        _put(sheet, row, ["Total", *[None] * (at - 1), *[f"=SUM({c}4:{c}{row - 1})" for c in col]], money=range(at + 1, at + 7), bold=True)
    sheet.freeze_panes = "C4"
    _widths(sheet, [22, 24, 32, 18, 13, 13, *[15] * 6, 70] if documents else [22, 52, *[15] * 6, 70])


def period(client_name: str, data: dict) -> bytes:
    ours = "Tally file" if data["source"] == "file" else "books"
    book = Workbook()
    sheet = book.active
    sheet.title = "Summary"
    sheet["A1"], sheet["A2"] = "Sales reconciliation: GSTR-1", _safe(f"{client_name} | GSTIN {data['registration']['gstin']} | {_months(data['covers'])}")
    sheet["A1"].font = _TITLE
    filed = data["filed"]
    state = f"GSTR-1 filed{' on ' + R._day(filed['filed_on']) if filed['filed_on'] else ''}, acknowledgement {filed['ack_num']}." if filed else "GSTR-1 not filed."
    signed = f" Signed off {data['signed_off_at']:%d-%m-%Y}." if data["signed_off_at"] else f" Draft: {data['undecided']} to decide."
    sheet["A3"] = _safe(f"{state} Fetched {data['fetched_at']:%d-%m-%Y}.{signed}")
    _head(sheet, 5, ["Status", "Count", "Taxable, portal", "GST, portal", f"Taxable, {ours}", f"GST, {ours}"])
    judged = [line for line in data["lines"] if line["group"] in ("document", "total")]
    row = 6
    for status in R.STATUSES:
        mine = [line for line in judged if line["status"] == status]
        if not mine:
            continue
        sums = [sum(v or 0 for v in values) for values in zip(*[(line["portal"] and line["portal"]["taxable"], _tax(line["portal"]), line["ours"] and line["ours"]["taxable"], _tax(line["ours"])) for line in mine], strict=True)]
        _put(sheet, row, [STATUS[status], len(mine), *[_rupees(v) for v in sums]], money=(3, 4, 5, 6))
        row += 1
    if row > 6:
        _put(sheet, row, ["Total", *[f"=SUM({c}6:{c}{row - 1})" for c in "BCDEF"]], money=(3, 4, 5, 6), bold=True)
        row += 1
    row += 1
    for text in [*data["remarks"], "Amounts within Re 1 are taken as equal. Credit notes are negative."]:
        sheet.cell(row, 1, _safe(text))
        row += 1
    _widths(sheet, [30, 10, 17, 15, 17, 15])

    _lines_sheet(book.create_sheet("Invoices and notes"), "Invoices and notes", [x for x in data["lines"] if x["group"] == "document"], documents=True, ours=ours)
    _lines_sheet(book.create_sheet("Totals"), "Sales reported as totals", [x for x in data["lines"] if x["group"] == "total"], documents=False, ours=ours)

    three = book.create_sheet("GSTR-3B")
    three["A1"] = "Table 3.1 of the GSTR-3B"
    three["A1"].font = _TITLE
    _head(three, 3, ["Row", "Amount", "Books' working", "By the GSTR-1", "GSTR-3B filed", "GSTR-1 less GSTR-3B"])
    row = 4
    for line in data["gstr3b"]:
        for name in R.AMOUNTS:
            values = [line["books"][name], line["gstr1"][name], line["filed"][name] if line["filed"] else None]
            if any(values):
                _put(three, row, [line["label"], R._head(name), *[_rupees(v) for v in values], f"=D{row}-E{row}" if line["filed"] else None], money=(3, 4, 5, 6))
                row += 1
    row += 1
    for line in data["lines"]:
        if line["group"] == "gstr3b" and line["status"] != R.MATCHED:
            three.cell(row, 1, _safe(f"{line['what']}: {_remark(line)}"))
            row += 1
    basis = "the portal's own working from the GSTR-1" if data["gstr3b_basis"] == "portal" else "the tables of the GSTR-1 added up"
    three.cell(row, 1, f"'By the GSTR-1' is {basis}.")
    _widths(three, [32, 16, 17, 17, 17, 20])

    info = book.create_sheet("For information")
    info["A1"] = "HSN summary, documents issued and tables the books do not record"
    info["A1"].font = _TITLE
    _head(info, 3, ["Status", "What", "Portal", ours.capitalize()])
    for row, line in enumerate((x for x in data["lines"] if x["group"] == "info"), start=4):
        counted = any("count" in (side or {}) for side in (line["portal"], line["ours"]))
        values = [None if side is None else side.get("count", 0) if counted else _rupees(side["taxable"]) for side in (line["portal"], line["ours"])]
        _put(info, row, [STATUS[line["status"]], _safe(line["what"]), *values], money=() if counted else (3, 4))
    _widths(info, [22, 48, 17, 17])
    return _bytes(book)


def year(client_name: str, data: dict) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Year"
    sheet["A1"] = f"Sales: books, GSTR-1 and GSTR-3B, FY {data['start']}-{(data['start'] + 1) % 100:02d}"
    sheet["A1"].font = _TITLE
    sheet["A2"] = _safe(f"{client_name} | GSTIN {data['registration']['gstin']}")
    _head(sheet, 4, [
        "Period", "Status", "Taxable, books", "GST, books", "Taxable, GSTR-1", "GST, GSTR-1", "GST, GSTR-1 less books", "GST by the GSTR-1 for the GSTR-3B", "GST, GSTR-3B", "GST, GSTR-1 less GSTR-3B",
    ])
    row = 5
    for p in data["periods"]:
        state = "Not fetched" if not p["fetched"] else "Signed off" if p["status"] == "signed_off" else f"{p['undecided']} to decide" if p["undecided"] else "Nothing to decide" if p["gstr1_filed"] else "GSTR-1 not filed"
        money = [p[key] and p[key][name] for key, name in (("ours", "taxable"), ("ours", "tax"), ("gstr1", "taxable"), ("gstr1", "tax"), ("gstr1_for_3b", "tax"), ("gstr3b", "tax"))]
        a, b, c, d, e, f = (_rupees(v) for v in money)
        _put(
            sheet, row,
            [_months(p["covers"]) + (" (Tally file)" if p["source"] == "file" else ""), state, a, b, c, d, f"=F{row}-D{row}" if p["gstr1"] else None, e, f, f"=H{row}-I{row}" if p["gstr3b"] else None],
            money=range(3, 11),
        )
        row += 1
    if row > 5:
        _put(sheet, row, ["Total", None, *[f"=SUM({c}5:{c}{row - 1})" for c in "CDEFGHIJ"]], money=range(3, 11), bold=True)
    sheet.cell(row + 2, 1, "The difference columns add up only the periods that were fetched and filed.").font = _BOLD
    sheet.freeze_panes = "C5"
    _widths(sheet, [34, 20, *[17] * 8])
    return _bytes(book)
