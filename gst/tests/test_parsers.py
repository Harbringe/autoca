"""Reading GSTR-2B and the register. Refusals matter as much as reads."""

import datetime
import io
import json

import pytest

from gst.matching import Section
from gst.parsers import GstParseError, parse_gstr2b_json, parse_register

G = "27AAAPL1234C1Z5"


def portal(**over):
    doc = {
        "gstin": "29ABCDE1234F1Z5",
        "rtnprd": "082026",
        "docdata": {
            "b2b": [
                {
                    "ctin": G,
                    "trdnm": "Acme Traders",
                    "inv": [
                        {"inum": "INV-1", "dt": "12-08-2026", "txval": 10000.5, "igst": 0,
                         "cgst": 900.05, "sgst": 900.05, "cess": 0, "rev": "N"},
                        {"inum": "INV-2", "dt": "15-08-2026", "rev": "Y", "items": [
                            {"txval": 100, "igst": 18}, {"txval": 50, "igst": 9}]},
                    ],
                }
            ],
            "cdnr": [{"ctin": G, "nt": [{"ntnum": "CN-1", "dt": "20-08-2026",
                                         "txval": 100, "cgst": 9, "sgst": 9}]}],
        },
    }
    doc["docdata"].update(over)
    return json.dumps({"data": doc}).encode()


def test_portal_json_reads_amounts_exactly_and_the_period():
    p = parse_gstr2b_json(portal())
    assert p.period_start == datetime.date(2026, 8, 1)
    a, b, cn = p.invoices
    assert (a.taxable_paise, a.cgst_paise) == (1000050, 90005)  # no float drift
    assert b.igst_paise == 2700 and b.rcm  # itemised, summed
    assert cn.section is Section.CDN and a.gstin == G and a.supplier_name == "Acme Traders"


def test_portal_json_one_level_deeper_as_sandbox_returns_it_is_read():
    inner = json.loads(portal())["data"]
    wrapped = json.dumps({"data": {"data": inner, "chksum": "x"}}).encode()
    assert len(parse_gstr2b_json(wrapped).invoices) == 3


def test_a_gstr2b_with_no_documents_is_an_empty_month_not_a_refusal():
    empty = json.dumps({"data": {"gstin": "29ABCDE1234F1Z5", "rtnprd": "082026", "itcsumm": {}}}).encode()
    p = parse_gstr2b_json(empty)
    assert p.invoices == [] and p.period_start == datetime.date(2026, 8, 1)


def test_portal_json_refuses_other_json():
    with pytest.raises(GstParseError):
        parse_gstr2b_json(b'{"hello": 1}')
    with pytest.raises(GstParseError):
        parse_gstr2b_json(b"not json")


def csv_bytes(text):
    return text.encode()


def test_register_csv_with_title_rows_and_lakh_commas():
    text = (
        "Purchase Register,,,,,\n"
        "Acme Ltd,,,,,\n"
        "Supplier GSTIN,Bill No,Bill Date,Taxable Value,CGST,SGST,HSN,Ledger,RCM\n"
        f'{G},INV/0001,12-08-2026,"1,00,000.00","9,000.00","9,000.00",4820,Stationery,No\n'
        f",X9,13/08/2026,500,0,0,,Freight (GTA),Yes\n"
        ",,,,,,,,\n"
    )
    a, b = parse_register(csv_bytes(text), "reg.csv")
    assert a.taxable_paise == 10_000_000 and a.cgst_paise == 900_000
    assert a.invoice_date == datetime.date(2026, 8, 12) and a.hsn == "4820"
    assert not a.rcm and b.rcm and b.gstin == ""


def test_register_xlsx():
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["GSTIN", "Invoice Number", "Invoice Date", "Taxable Value", "IGST"])
    ws.append([G, "A-1", datetime.date(2026, 8, 3), 1234.5, 222.21])
    buf = io.BytesIO()
    wb.save(buf)
    (inv,) = parse_register(buf.getvalue(), "reg.xlsx")
    assert inv.taxable_paise == 123450 and inv.igst_paise == 22221


def test_register_refuses_unreadable_amount_with_the_row():
    text = "GSTIN,Invoice No,Taxable Value,CGST\n" + f"{G},1,abc,0\n"
    with pytest.raises(GstParseError, match="row 2"):
        parse_register(csv_bytes(text), "r.csv")


def test_register_refuses_without_headers_or_tax_columns():
    with pytest.raises(GstParseError):
        parse_register(b"a,b\n1,2\n", "r.csv")
    with pytest.raises(GstParseError, match="tax columns"):
        parse_register(b"GSTIN,Invoice No\nX,1\n", "r.csv")
    with pytest.raises(GstParseError):
        parse_register(b"x", "r.pdf")


def test_column_mapping_override():
    text = "Vendor GST,Ref,Amt,CGST\n" f"{G},9,100,9\n"
    (inv,) = parse_register(
        csv_bytes(text), "r.csv", mapping={"gstin": "Vendor GST", "invoice_no": "Ref", "taxable": "Amt"}
    )
    assert inv.invoice_no == "9" and inv.gstin == G and inv.taxable_paise == 10000


def test_a_register_with_too_many_rows_is_refused(monkeypatch):
    monkeypatch.setattr("gst.parsers.MAX_ROWS", 3)
    text = "Supplier GSTIN,Bill No,Bill Date,Taxable Value\n" + "\n".join(f"{G},I{i},12-08-2026,1" for i in range(10))

    with pytest.raises(GstParseError, match="more than"):
        parse_register(csv_bytes(text), "reg.csv")


def test_a_workbook_that_unpacks_to_far_too_much_is_refused(monkeypatch):
    import zipfile

    monkeypatch.setattr("gst.parsers.MAX_XLSX_UNPACKED_BYTES", 1000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", "A" * 100_000)

    with pytest.raises(GstParseError, match="too large"):
        parse_register(buffer.getvalue(), "reg.xlsx")


def test_something_that_is_not_a_workbook_is_refused():
    with pytest.raises(GstParseError, match="not a valid Excel"):
        parse_register(b"not a zip", "reg.xlsx")


def test_a_sheet_that_declares_thousands_of_columns_is_read_no_wider_than_the_cap(monkeypatch):
    from openpyxl import Workbook

    from gst.parsers import MAX_COLS, _read_table

    book = Workbook()
    sheet = book.active
    sheet["A1"] = "Supplier GSTIN"
    sheet.cell(row=1, column=MAX_COLS + 300, value="far away")
    buffer = io.BytesIO()
    book.save(buffer)

    rows = _read_table(buffer.getvalue(), "reg.xlsx")

    assert rows and all(len(row) <= MAX_COLS for row in rows)


def tally_report(*rows, utf16=True):
    """Tally's GSTR-2B Reconciliation report as it exports: flat fields under ENVELOPE, one run per voucher, UTF-16."""
    fields = ("GSTRDATE", "GSTRVCHPARTICULARS", "GSTRVCHTYPE", "GSTRVCHNUMBER", "GSTRDOCUMENTNO", "GSTRDOCUMENTDATE",
              "GSTRTAXABLEAMOUNT", "GSTRIGSTAMOUNT", "GSTRCGSTAMOUNT", "GSTRSGSTAMOUNT", "GSTRCESSAMOUNT", "GSTRTAXAMOUNT",
              "GSTRINVOICEAMOUNT", "GSTRITCAVAILABLE", "GSTRREASONFORITCUNAVAIL")
    body = "".join(f" <{f}>{v}</{f}>\r\n" for row in rows for f, v in zip(fields, row, strict=True))
    text = f"<ENVELOPE>\r\n{body}</ENVELOPE>\r\n"
    return text.encode("utf-16") if utf16 else text.encode()


PURCHASE = ("1-Oct-25", "Acme Textiles", "Purchase", "7", "AT/112", "28-Sep-25", "-10000.00", "", "-250.00", "-250.00", "", "-500.00", "10500.00", "Yes", "")
DEBIT_NOTE = ("2-Oct-25", "Acme Textiles", "Debit Note", "35", "35", "2-Oct-25", "800.00", "144.00", "", "", "", "144.00", "-944.00", "Yes", "")


def test_tallys_gstr2b_report_reads_as_register_rows():
    from gst.parsers import is_tally_gstr2b_report, parse_tally_gstr2b_report

    data = tally_report(PURCHASE, DEBIT_NOTE)
    assert is_tally_gstr2b_report(data) and is_tally_gstr2b_report(tally_report(PURCHASE, utf16=False))
    bill, note = parse_tally_gstr2b_report(data)
    # The supplier's own number and date, which GSTR-2B carries; amounts as magnitudes, the section saying which way.
    assert (bill.invoice_no, bill.invoice_date, bill.section) == ("AT/112", datetime.date(2025, 9, 28), Section.B2B)
    assert (bill.taxable_paise, bill.cgst_paise, bill.sgst_paise, bill.igst_paise) == (1000000, 25000, 25000, 0)
    assert bill.supplier_name == "Acme Textiles" and bill.gstin == ""
    assert note.section is Section.CDN and (note.taxable_paise, note.igst_paise) == (80000, 14400)


def test_a_tally_file_without_the_reports_rows_is_refused():
    from gst.parsers import parse_tally_gstr2b_report

    with pytest.raises(GstParseError):
        parse_tally_gstr2b_report("<ENVELOPE><LEDGER/></ENVELOPE>".encode("utf-16"))
    with pytest.raises(GstParseError):
        parse_tally_gstr2b_report(b'<!DOCTYPE x [<!ENTITY a "b">]><ENVELOPE>&a;</ENVELOPE>')
