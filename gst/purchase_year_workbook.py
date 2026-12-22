"""The year's purchases against GSTR-2B as the auditor's Excel: month by month, what makes up the difference, and what is still open.
Laid out from ``gst.purchase_year``'s own data. Totals are formulas over the rows above them."""

from __future__ import annotations

import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment

from gst import purchase_year as Y
from gst.report import _safe_cell as _safe
from gst.sales_workbook import _bytes, _months
from gst.workbook import _BOLD, _TITLE, _head, _put, _rupees, _widths


def _month(value: str | None) -> str | None:
    return value and f"{datetime.date.fromisoformat(value + '-01'):%b %Y}"


def workbook(client_name: str, data: dict) -> bytes:
    start = data["start"]
    who = _safe(f"{client_name} | GSTIN {data['registration']['gstin']}")
    warning = f"INCOMPLETE. GSTR-2B not fetched for: {Y._names(data['missing'])}." if data["missing"] else ""
    book = Workbook()
    sheet = book.active
    sheet.title = "Month by month"
    sheet["A1"] = f"Purchases: books and GSTR-2B, FY {start}-{(start + 1) % 100:02d}"
    sheet["A1"].font = _TITLE
    sheet["A2"], sheet["A3"] = who, warning
    sheet["A3"].font = _BOLD
    _head(sheet, 5, ["Return period", "GSTR-2B", "Taxable, books", "GST, books", "Taxable, GSTR-2B", "GST, GSTR-2B", "GST, books less GSTR-2B", "Of which in another month", "Left to explain", "Open"])
    row = 6
    for p in data["periods"]:
        state = "Not fetched" if not p["fetched"] else "Signed off" if p["signed_off"] else "Fetched"
        name = _months(p["covers"]) + (" (this year's bills only)" if p["after_year"] else " (uploaded register)" if p["source"] == "file" else "")
        figures = [_rupees(side and side[key]) for side in (p["books"], p["portal"]) for key in ("taxable", "tax")]
        _put(sheet, row, [name, state, *figures, *([f"=N(D{row})-N(F{row})", _rupees(p["timing"]), f"=G{row}-H{row}"] if p["fetched"] else [None] * 3), p["open"]], money=range(3, 10))
        row += 1
    last = row - 1
    # With a month missing the year has no difference yet, only the fetched months do.
    summed = "CDEFJ" if data["missing"] else "CDEFGHIJ"
    _put(sheet, row, ["Total", None, *[f"=SUM({c}6:{c}{last})" if c in summed and last >= 6 else None for c in "CDEFGHIJ"]], money=range(3, 10), bold=True)
    row += 3
    sheet.cell(row - 1, 1, "What the difference is made of").font = _BOLD
    _head(sheet, row, ["", "Documents", "", "GST, books", "", "GST, GSTR-2B", "GST, books less GSTR-2B"])
    top = row + 1
    for row, t in enumerate(data["totals"], start=top):
        _put(sheet, row, [t["label"] + (" (open)" if t["open"] else ""), t["count"], None, _rupees(t["books_tax"]), None, _rupees(t["portal_tax"]), f"=D{row}-F{row}"], money=(4, 6, 7))
    if data["totals"]:
        _put(sheet, row + 1, ["Total", *[f"=SUM({c}{top}:{c}{row})" if c else None for c in ("B", "", "D", "", "F", "G")]], money=(4, 6, 7), bold=True)
        row += 1
    notes = [f"GSTR-2Bs up to {_month(data['last_month'])} are read, for bills of this year the suppliers reported late. Its credit can be claimed until 30 November after the year, or until the annual return is filed if that is earlier.", "Credit notes are negative. Amounts within Re 1 are taken as equal."]
    if data["unassigned"]:
        notes.append(f"{data['unassigned']} purchase(s) name none of the client's GSTINs and are left out.")
    for i, text in enumerate(notes, start=row + 2):
        sheet.cell(i, 1, text)
    sheet.freeze_panes = "C6"
    _widths(sheet, [44, 14, *[17] * 7, 9])

    sheet = book.create_sheet("Open differences")
    sheet["A1"], sheet["A2"], sheet["A3"] = "Differences still open", who, warning
    sheet["A1"].font, sheet["A3"].font = _TITLE, _BOLD
    _head(sheet, 5, ["What", "Supplier", "GSTIN", "Document", "Date, books", "Date, GSTR-2B", "GSTR-2B of", "Taxable, books", "GST, books", "Taxable, GSTR-2B", "GST, GSTR-2B", "GST, books less GSTR-2B", "Remarks"])
    row = 6
    for x in (x for x in data["lines"] if x["open"]):
        figures = [_rupees(x[k]) for k in ("books_taxable", "books_tax", "portal_taxable", "portal_tax")]
        document = f"{x['number']} (credit note)" if x["note"] else x["number"]
        _put(
            sheet, row,
            [Y.LABELS[x["status"]], _safe(x["supplier"]), _safe(x["gstin"]), _safe(document), x["books_date"], x["portal_date"], _month(x["portal_month"]), *figures, f"=N(I{row})-N(K{row})", _safe(x["remark"])],
            money=range(8, 13), dates=(5, 6),
        )
        sheet.cell(row, 13).alignment = Alignment(wrap_text=True, vertical="top")
        row += 1
    if row > 6:
        _put(sheet, row, ["Total", *[None] * 6, *[f"=SUM({c}6:{c}{row - 1})" for c in "HIJKL"]], money=range(8, 13), bold=True)
    else:
        sheet.cell(6, 1, "Nothing is open.")
    sheet.freeze_panes = "E6"
    _widths(sheet, [28, 32, 18, 20, 13, 13, 12, *[16] * 5, 70])
    return _bytes(book)
