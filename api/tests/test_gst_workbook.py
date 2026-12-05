"""The Excel working paper, laid out as the accountants keep it: Summary, Recon Detail, Supplier-wise and Credit Notes."""

from __future__ import annotations

import io
import json

import pytest
from openpyxl import load_workbook

from api.tests.test_gst_api import ACME, ME, _file, _start

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

REGISTER = (
    "GSTIN,Invoice No,Date,Taxable Value,CGST,SGST,Supplier Name,Type\n"
    f"{ACME},INV-1,04-08-2026,10000,900,900,Acme Supplies,\n"  # matched, but dated a day apart
    f"{ACME},INV-2,14-08-2026,6110,550,550,Acme Supplies,\n"  # tax differs
    f"{ACME},INV-3,15-08-2026,1000,90,90,Acme Supplies,\n"  # taxable differs, tax agrees
    f"{ACME},INV-4,25-08-2026,2000,180,180,Acme Supplies,\n"  # not on 2B
    f"{ACME},CN-1,10-08-2026,500,45,45,Acme Supplies,Credit Note\n"
    f"{ACME},DN-7,11-08-2026,300,27,27,Acme Supplies,Debit Note\n"  # raised by us, no note on 2B
).encode()


def _inv(no, dt, taxable, tax, **extra):
    return {"inum": no, "dt": dt, "txval": taxable, "cgst": tax, "sgst": tax, **extra}


PORTAL = json.dumps(
    {"data": {"gstin": ME, "rtnprd": "082026", "docdata": {
        "b2b": [{"ctin": ACME, "trdnm": "ACME SUPPLIES PVT", "inv": [
            _inv("INV-1", "03-08-2026", 10000, 900),
            _inv("INV-2", "14-08-2026", 610, 55),
            _inv("INV-3", "15-08-2026", 1080, 90),
            _inv("INV-8", "20-07-2026", 700, 63),  # before the period
            _inv("INV-9", "21-08-2026", 800, 72),  # inside the books' dates, never booked
            _inv("INV-10", "29-08-2026", 900, 81),  # after the last purchase in the books
        ]}],
        "cdnr": [{"ctin": ACME, "trdnm": "ACME SUPPLIES PVT", "nt": [
            {"ntnum": "CN-1", "dt": "10-08-2026", "txval": 500, "cgst": 45, "sgst": 45, "typ": "C"},
        ]}],
    }}}
).encode()


def _export(api, base, run):
    out = api.get(f"{base}/runs/{run}/export/")
    assert out.status_code == 200, out.content
    return load_workbook(io.BytesIO(out.content))


@pytest.fixture
def reconciled(api, client_record):
    base, run = _start(api, client_record)
    assert api.post(f"{base}/runs/{run}/register/", _file("r.csv", REGISTER), format="multipart").status_code == 200
    assert api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart").status_code == 200
    assert api.post(f"{base}/runs/{run}/reconcile/").status_code == 200
    return base, run


def _table(sheet, header_row=4):
    heads = [c.value for c in sheet[header_row]]
    rows = []
    for values in sheet.iter_rows(min_row=header_row + 1, values_only=True):
        if values[0] in (None, "Total"):
            break
        rows.append(dict(zip(heads, values, strict=True)))
    return heads, rows


def test_the_sheets_and_columns_are_the_ones_accountants_use(api, reconciled):
    wb = _export(api, *reconciled)

    assert wb.sheetnames == ["Summary", "Recon Detail", "Supplier-wise", "Credit Notes", "GSTR-3B Table 4"]
    assert _table(wb["Recon Detail"])[0] == [
        "Status", "Supplier", "Supplier GSTIN", "Invoice No.", "Portal Date", "Books Date", "Portal Taxable", "Portal GST",
        "Books Taxable", "Books GST", "Taxable Diff (Portal-Books)", "GST Diff (Portal-Books)", "Remarks", "Books Source",
        "Portal RCM?", "Supplier Key",
    ]
    assert _table(wb["Credit Notes"])[0][:6] == ["Status", "Supplier", "Supplier GSTIN", "Note No.", "Portal Note Date", "Books Date"]


def test_every_invoice_has_one_line_with_its_status_and_remark(api, reconciled):
    _, rows = _table(_export(api, *reconciled)["Recon Detail"])
    by_number = {r["Invoice No."]: r for r in rows}

    assert {n: r["Status"] for n, r in by_number.items()} == {
        "INV-1": "Matched",
        "INV-2": "Mismatch - Tax",
        "INV-3": "Mismatch - Taxable (tax OK)",
        "INV-4": "In books only - not on portal",
        "INV-8": "On portal only - prior period",
        "INV-9": "On portal only - not in books",
        "INV-10": "On portal only - after books cut-off",
    }
    assert by_number["INV-1"]["Remarks"] == "Date differs: portal 03-Aug-26 vs books 04-Aug-26"
    assert "Not on GSTR-2B" in by_number["INV-4"]["Remarks"]
    assert "1,100.00" in by_number["INV-2"]["Remarks"] and "110.00" in by_number["INV-2"]["Remarks"]
    matched = by_number["INV-1"]
    assert (matched["Portal Taxable"], matched["Portal GST"], matched["Books Taxable"], matched["Books GST"]) == (10000, 1800, 10000, 1800)
    assert (matched["Books Source"], matched["Portal RCM?"]) == ("Uploaded register", "No")


def test_totals_are_formulas_over_the_detail_so_a_corrected_row_carries_through(api, reconciled):
    wb = _export(api, *reconciled)
    summary = wb["Summary"]
    categories = {summary.cell(r, 1).value: r for r in range(summary.max_row, 0, -1)}  # the first block wins

    matched = categories["Matched"]
    assert summary.cell(matched, 2).value == "=COUNTIF('Recon Detail'!$A$5:$A$11,$A5)"
    assert summary.cell(matched, 3).value == "=SUMIFS('Recon Detail'!$G$5:$G$11,'Recon Detail'!$A$5:$A$11,$A5)"
    assert wb["Recon Detail"]["K5"].value == "=N(G5)-N(I5)"
    assert wb["Supplier-wise"]["D4"].value.startswith("=SUMIFS('Recon Detail'!$H$5:$H$11,")
    for label in ["Mismatch - Tax", "In books only - not on portal", "On portal only - prior period", "Total lines in Recon Detail"]:
        assert label in categories
    assert "Control checks" in categories


def test_one_supplier_is_one_line_however_each_side_spells_the_name(api, reconciled):
    sheet = _export(api, *reconciled)["Supplier-wise"]
    names = [sheet.cell(r, 1).value for r in range(4, sheet.max_row + 1)]
    assert names == ["ACME SUPPLIES", "Total"]


def test_credit_notes_have_their_own_sheet_and_are_shown_as_reductions(api, reconciled):
    _, rows = _table(_export(api, *reconciled)["Credit Notes"])

    assert [(r["Note No."], r["Status"]) for r in rows] == [("CN-1", "Matched"), ("DN-7", "In books only - not on portal")]
    assert (rows[0]["Portal Taxable"], rows[0]["Books GST"]) == (-500, -90)
    assert "ask the supplier" in rows[1]["Remarks"]


def test_the_accountants_note_replaces_the_remark(api, reconciled):
    base, run = reconciled
    report = api.get(f"{base}/runs/{run}/").json()
    [missing] = [g for g in report["groups"] if g["kind"] == "missing_in_2b"]
    row = next(r for r in missing["rows"] if r["book"]["invoice_no"] == "INV-4")
    sent = api.post(f"{base}/runs/{run}/decisions/", {"match": row["id"], "kind": "note", "note": "Called them; filing on the 11th"}, format="json")
    assert sent.status_code in (200, 201), sent.content

    _, rows = _table(_export(api, base, run)["Recon Detail"])

    assert next(r for r in rows if r["Invoice No."] == "INV-4")["Remarks"] == "Called them; filing on the 11th"


def test_nothing_typed_by_someone_else_becomes_a_formula(api, client_record):
    base, run = _start(api, client_record)
    register = (
        "GSTIN,Invoice No,Date,Taxable Value,CGST,SGST,Supplier Name\n"
        f'{ACME},=1+1,12-08-2026,10000,900,900,"=HYPERLINK(""http://x.example"",""go"")"\n'
        f"{ACME},+SUM(A1),13-08-2026,100,9,9,<>*?\n"
    ).encode()
    api.post(f"{base}/runs/{run}/register/", _file("r.csv", register), format="multipart")
    api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart")
    api.post(f"{base}/runs/{run}/reconcile/")

    wb = _export(api, base, run)

    for sheet in wb:
        for row in sheet.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    assert "HYPERLINK" not in cell.value and "SUM(A1)" not in cell.value and "1+1" not in cell.value, cell.value
    detail = {c.value for row in wb["Recon Detail"].iter_rows() for c in row}
    assert "'=1+1" in detail and "'+SUM(A1)" in detail


def test_an_empty_reconciliation_still_opens(api, client_record):
    base, run = _start(api, client_record)
    empty = json.dumps({"data": {"gstin": ME, "rtnprd": "082026", "docdata": {}}}).encode()
    api.post(f"{base}/runs/{run}/register-from-books/")
    api.post(f"{base}/runs/{run}/portal/", _file("2b.json", empty), format="multipart")
    api.post(f"{base}/runs/{run}/reconcile/")

    wb = _export(api, base, run)

    assert wb["Summary"]["A1"].value.startswith("GSTR-2B vs Books")


def test_supplier_counts_are_of_the_rows_that_have_a_figure(api, reconciled):
    sheet = _export(api, *reconciled)["Supplier-wise"]

    assert sheet["B4"].value == "=SUMPRODUCT(('Recon Detail'!$P$5:$P$11=$A4)*ISNUMBER('Recon Detail'!$H$5:$H$11))"
    assert sheet["C4"].value == "=SUMPRODUCT(('Recon Detail'!$P$5:$P$11=$A4)*ISNUMBER('Recon Detail'!$J$5:$J$11))"
    assert _export(api, *reconciled)["Summary"]["A2"].value.count("-Aug-26") == 2


def test_an_accepted_mismatch_counts_as_matched_and_still_says_what_differed(api, reconciled):
    base, run = reconciled
    report = api.get(f"{base}/runs/{run}/").json()
    row = next(r for g in report["groups"] for r in g["rows"] if r["book"] and r["book"]["invoice_no"] == "INV-2")
    sent = api.post(f"{base}/runs/{run}/decisions/", {"match": row["id"], "kind": "accept_match"}, format="json")
    assert sent.status_code in (200, 201), sent.content

    _, rows = _table(_export(api, base, run)["Recon Detail"])

    accepted = next(r for r in rows if r["Invoice No."] == "INV-2")
    assert accepted["Status"] == "Matched"
    assert accepted["Remarks"].startswith("Accepted by the accountant; Tax differs: books 1,100.00 vs portal 110.00")


def test_the_screen_gets_the_same_lines_as_the_working_paper(api, reconciled):
    base, run = reconciled
    report = api.get(f"{base}/runs/{run}/").json()
    wb = _export(api, base, run)
    sheet_rows = _table(wb["Recon Detail"])[1] + _table(wb["Credit Notes"])[1]

    assert sorted((x["number"], x["status"], x["remarks"]) for x in report["lines"]) == sorted(
        (r.get("Invoice No.") or r.get("Note No."), r["Status"], r["Remarks"] or "") for r in sheet_rows
    )
    by_number = {x["number"]: x for x in report["lines"]}
    differs = by_number["INV-2"]
    assert (differs["needs_decision"], differs["decision"], differs["note"], differs["books_tax_paise"], differs["portal_tax_paise"]) == (
        True, None, False, 1100_00, 110_00,
    )
    assert by_number["INV-4"]["portal_tax_paise"] is None and by_number["CN-1"]["note"] is True
    ids = {r["id"] for g in report["groups"] for r in g["rows"]}
    assert {x["match"] for x in report["lines"]} <= ids


def test_a_typed_remark_comes_back_on_its_line_and_a_decision_ends_the_wait(api, reconciled):
    base, run = reconciled
    line = next(x for x in api.get(f"{base}/runs/{run}/").json()["lines"] if x["number"] == "INV-2")
    api.post(f"{base}/runs/{run}/decisions/", {"match": line["match"], "kind": "note", "note": "Asked for a copy"}, format="json")
    after = api.post(f"{base}/runs/{run}/decisions/", {"match": line["match"], "kind": "defer"}, format="json").json()

    line = next(x for x in after["lines"] if x["number"] == "INV-2")
    assert (line["remarks"], line["needs_decision"], line["decision"]) == ("Asked for a copy", False, "defer")
