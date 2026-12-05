"""The Excel working paper, laid out as accountants keep it.

Summary, Recon Detail, Supplier-wise, Credit Notes and GSTR-3B Table 4. The totals are formulas over the detail sheets, so
a figure corrected on a row carries through. Everything typed by somebody else (names, numbers, remarks) goes through
``_safe`` (``report._safe_cell``) and is only ever text.
"""

from __future__ import annotations

import datetime
import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from gst import lines as L
from gst.matching import TAX_HEADS
from gst.models import ReconRun
from gst.report import _safe_cell as _safe

_MONEY = '#,##0.00;(#,##0.00);"-"'
_DATE = "dd-mmm-yy"
_HEAD_FILL = PatternFill("solid", fgColor="1F3864")
_HEAD_FONT = Font(bold=True, color="FFFFFF")
_BOLD = Font(bold=True)
_TITLE = Font(bold=True, size=13)
_THIN = Side(style="thin", color="D9D9D9")
_GRID = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_FILLS = {
    L.MISMATCH_TAX: "F8CBAD",
    L.MISMATCH_TAXABLE: "FFE699",
    L.TO_CONFIRM: "FFF2CC",
    L.PORTAL_ONLY: "F4B183",
    L.PORTAL_PRIOR: "DDEBF7",
    L.PORTAL_LATE: "DDEBF7",
    L.BOOKS_ONLY: "FCE4D6",
}

_DETAIL, _NOTES = "Recon Detail", "Credit Notes"
_FIRST = 5  # first data row of the two detail sheets


def _rupees(paise):
    return None if paise is None else paise / 100


def _head(sheet, row: int, titles: list[str]) -> None:
    for col, title in enumerate(titles, start=1):
        cell = sheet.cell(row, col, title)
        cell.fill, cell.font, cell.border = _HEAD_FILL, _HEAD_FONT, _GRID
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _put(sheet, row: int, values: list, *, money=(), dates=(), bold=False) -> None:
    """``values`` are written as given: pass other people's text through ``_safe`` first."""
    for col, value in enumerate(values, start=1):
        cell = sheet.cell(row, col, value)
        cell.border = _GRID
        if col in money:
            cell.number_format = _MONEY
        if col in dates:
            cell.number_format = _DATE
        if bold:
            cell.font = _BOLD


def _widths(sheet, widths: list[int]) -> None:
    for index, width in enumerate(widths):
        sheet.column_dimensions[chr(ord("A") + index)].width = width


def _span(sheet: str, column: str, last: int) -> str:
    return f"'{sheet}'!${column}${_FIRST}:${column}${last}"


def _detail_sheet(sheet, title: str, subtitle: str, rows: list[L.Line], *, notes: bool) -> int:
    """One line per document. Returns the last data row the other sheets add up."""
    sheet["A1"], sheet["A2"] = title, _safe(subtitle)
    sheet["A1"].font = _TITLE
    heads = [
        "Status", "Supplier", "Supplier GSTIN", "Note No." if notes else "Invoice No.",
        "Portal Note Date" if notes else "Portal Date", "Books Date", "Portal Taxable", "Portal GST", "Books Taxable",
        "Books GST", "Taxable Diff (Portal-Books)", "GST Diff (Portal-Books)", "Remarks", "Books Source", "Portal RCM?",
        "Supplier Key",
    ]
    _head(sheet, 4, heads)
    for offset, x in enumerate(rows):
        r = _FIRST + offset
        _put(
            sheet, r,
            [
                x.status, _safe(x.supplier), _safe(x.gstin), _safe(x.number), x.portal_date, x.books_date,
                _rupees(x.portal_taxable), _rupees(x.portal_tax), _rupees(x.books_taxable), _rupees(x.books_tax),
                f"=N(G{r})-N(I{r})", f"=N(H{r})-N(J{r})", _safe(x.remarks), _safe(x.source),
                None if x.portal_rcm is None else ("Yes" if x.portal_rcm else "No"), _safe(x.supplier_key),
            ],
            money=range(7, 13), dates=(5, 6),
        )
        if x.status in _FILLS:
            sheet.cell(r, 1).fill = PatternFill("solid", fgColor=_FILLS[x.status])
        sheet.cell(r, 13).alignment = Alignment(wrap_text=True, vertical="top")
    last = _FIRST + max(len(rows), 1) - 1
    total = last + 1
    _put(
        sheet, total,
        ["Total", None, None, None, None, None, *[f"=SUM({c}{_FIRST}:{c}{last})" for c in "GHIJKL"]],
        money=range(7, 13), bold=True,
    )
    sheet.freeze_panes = "C5"
    sheet.auto_filter.ref = f"A4:P{last}"
    _widths(sheet, [30, 34, 18, 18, 13, 12, 14, 13, 14, 13, 14, 14, 70, 26, 10, 34])
    return last


#: Summary columns B..F and the detail column each adds up.
_SUMS = [("C", "G"), ("D", "H"), ("E", "I"), ("F", "J")]
_SUMMARY_MONEY = range(3, 8)


def _by_status(sheet, row: int, first_head: str, count_head: str, labels: list[tuple[str, list[str]]], source: str, last: int) -> int:
    """A block with one line per status (or group of statuses), counted and added from ``source``. Returns the next free row."""
    _head(sheet, row, [first_head, count_head, "Portal Taxable", "Portal GST", "Books Taxable", "Books GST", "GST Difference (Portal-Books)"])
    status = _span(source, "A", last)
    start = row = row + 1
    for label, patterns in labels:
        wanted = [f"$A{row}"] if patterns == [label] else [f'"{p}"' for p in patterns]
        count = "+".join(f"COUNTIF({status},{w})" for w in wanted)
        sums = ["+".join(f"SUMIFS({_span(source, col, last)},{status},{w})" for w in wanted) for _, col in _SUMS]
        _put(sheet, row, [label, f"={count}", *[f"={s}" for s in sums], f"=D{row}-F{row}"], money=_SUMMARY_MONEY)
        if label in _FILLS:
            sheet.cell(row, 1).fill = PatternFill("solid", fgColor=_FILLS[label])
        row += 1
    _put(sheet, row, ["Total", *[f"=SUM({c}{start}:{c}{row - 1})" for c in "BCDEFG"]], money=_SUMMARY_MONEY, bold=True)
    return row + 1


def _summary_sheet(sheet, run: ReconRun, report: dict, invoices, notes, last_detail: int, last_note: int) -> None:
    first, after = run.covers
    sheet["A1"] = "GSTR-2B vs Books - Reconciliation Summary"
    sheet["A1"].font = _TITLE
    sheet["A2"] = _safe(
        f"{run.client.name} | GSTIN {report['registration']['gstin']} | {first:%d-%b-%y} to {after - datetime.timedelta(days=1):%d-%b-%y} | "
        + ("Signed off" if run.status == "signed_off" else "DRAFT - not signed off")
    )

    row = _by_status(sheet, 4, "Category", "No. of Invoices", [(s, [s]) for s in L.STATUSES], _DETAIL, last_detail)
    sheet.cell(row - 1, 1, "Total lines in Recon Detail")

    row += 1
    sheet.cell(row, 1, "Of which: by books source").font = _BOLD
    _head(sheet, row + 1, ["Books source", "No. of entries", "Portal Taxable", "Portal GST", "Books Taxable", "Books GST", "GST Difference (Portal-Books)"])
    row += 2
    source = _span(_DETAIL, "N", last_detail)
    for name in sorted({x.source for x in invoices if x.source}):
        # Looked up by the cell beside it, so the name is never part of a formula.
        _put(
            sheet, row,
            [
                _safe(name.translate({ord(c): None for c in "*?~"}).lstrip("<>=")), f"=COUNTIF({source},$A{row})",
                *[f"=SUMIFS({_span(_DETAIL, col, last_detail)},{source},$A{row})" for _, col in _SUMS],
                f"=D{row}-F{row}",
            ],
            money=_SUMMARY_MONEY,
        )
        row += 1

    row += 1
    sheet.cell(row, 1, "Control checks").font = _BOLD
    row += 1
    _head(sheet, row, ["Check", "In the files", "In this recon"])
    row += 1
    for label, held, column in [
        ("Portal invoices", run.portal_rows.exclude(section="CDN").count(), "H"),
        ("Books invoice entries", run.register_rows.exclude(section="CDN").count(), "J"),
    ]:
        _put(sheet, row, [label, held, f"=COUNT({_span(_DETAIL, column, last_detail)})"])
        row += 1

    row += 1
    sheet.cell(row, 1, "Credit notes (portal) vs Debit Note Register (books)").font = _BOLD
    row = _by_status(
        sheet, row + 1, "Category", "No. of Notes",
        [
            ("Matched", [L.MATCHED]),
            ("Mismatch", [L.MISMATCH_TAX, L.MISMATCH_TAXABLE]),
            ("To confirm", [L.TO_CONFIRM]),
            ("On portal only", [L.PORTAL_ONLY, L.PORTAL_PRIOR, L.PORTAL_LATE]),
            ("In books only", [L.BOOKS_ONLY]),
        ],
        _NOTES, last_note,
    )

    row += 1
    sheet.cell(row, 1, "Input tax credit, as at export").font = _BOLD
    row += 1
    s = report["summary"]
    for label, key in [
        ("Eligible ITC", "eligible_paise"),
        ("Blocked credit", "blocked_paise"),
        ("Ineligible / not yet claimable", "ineligible_paise"),
        ("Reverse-charge tax payable", "rcm_liability_paise"),
        ("In GSTR-2B but not booked", "unclaimed_in_2b_paise"),
    ]:
        _put(sheet, row, [label, _rupees(s[key])], money=(2,))
        row += 1

    row += 1
    sheet.cell(row, 1, "Notes").font = _BOLD
    for text in [
        "1. Matched on supplier GSTIN and invoice number, then confirmed on taxable value and tax (tolerance Rs 1).",
        "2. 'To confirm' rows look like the same invoice under another number or date; no credit is taken until accepted.",
        "3. Credit on reverse-charge invoices is available only after the tax is paid in cash.",
        "4. Credit notes are shown as negatives (a reduction of ITC).",
        "5. The ITC figures above are as at export; the tables above them recalculate if a detail row is corrected.",
    ]:
        row += 1
        sheet.cell(row, 1, text)
    _widths(sheet, [44, 16, 16, 15, 16, 15, 18])


def _supplier_sheet(sheet, invoices: list[L.Line], last: int) -> None:
    sheet["A1"] = "Supplier-wise GST difference (Portal GST - Books GST)"
    sheet["A1"].font = _TITLE
    _head(sheet, 3, ["Supplier", "Portal Invoices", "Books Invoices", "Portal GST", "Books GST", "Difference"])
    key = _span(_DETAIL, "P", last)
    portal, books = _span(_DETAIL, "H", last), _span(_DETAIL, "J", last)
    row = 4
    for name in sorted({x.supplier_key for x in invoices}):
        _put(
            sheet, row,
            [
                _safe(name), f"=SUMPRODUCT(({key}=$A{row})*ISNUMBER({portal}))", f"=SUMPRODUCT(({key}=$A{row})*ISNUMBER({books}))",
                f"=SUMIFS({portal},{key},$A{row})", f"=SUMIFS({books},{key},$A{row})", f"=D{row}-E{row}",
            ],
            money=(4, 5, 6),
        )
        row += 1
    if row > 4:
        _put(sheet, row, ["Total", *[f"=SUM({c}4:{c}{row - 1})" for c in "BCDEF"]], money=(4, 5, 6), bold=True)
        sheet.auto_filter.ref = f"A3:F{row - 1}"
    sheet.freeze_panes = "B4"
    _widths(sheet, [44, 16, 16, 15, 15, 15])


def _table4_sheet(sheet, report: dict) -> None:
    sheet["A1"] = "Indicative -- verify against your ledgers before filing."
    _head(sheet, 2, ["Table", "Description", "IGST", "CGST", "SGST", "Cess"])
    for row, line in enumerate(report["gstr3b"], start=3):
        _put(sheet, row, [line["code"], line["label"], *[_rupees(line[h]) for h in TAX_HEADS]], money=range(3, 7))
    _widths(sheet, [10, 66, 14, 14, 14, 12])


def build(run: ReconRun, report: dict) -> bytes:
    everything = L.run_lines(run)
    invoices = [x for x in everything if not x.note]
    notes = [x for x in everything if x.note]
    subtitle = f"{run.client.name} | GSTIN {report['registration']['gstin']} | Tolerance: Rs 1"

    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    last_detail = _detail_sheet(
        wb.create_sheet(_DETAIL), "GSTR-2B (Portal) vs Books - Invoice-level reconciliation", subtitle, invoices, notes=False
    )
    suppliers = wb.create_sheet("Supplier-wise")
    last_note = _detail_sheet(
        wb.create_sheet(_NOTES), "Credit notes (GSTR-2B) vs Debit Note Register (Books) - amounts shown as negatives",
        subtitle, notes, notes=True,
    )
    _summary_sheet(summary, run, report, invoices, notes, last_detail, last_note)
    _supplier_sheet(suppliers, invoices, last_detail)
    _table4_sheet(wb.create_sheet("GSTR-3B Table 4"), report)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
