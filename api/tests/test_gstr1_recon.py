"""Sales reconciled with the portal: the books against a GSTR-1 filed anywhere, and that against the GSTR-3B.

Through the real Sandbox adapter, against the stand-in that answers as Sandbox's published reference does. Filing is switched off: reading is
not filing.
"""

from __future__ import annotations

import datetime
import io
import json

import pytest
from openpyxl import load_workbook

from api.tests.test_bills import base, make_ledger, make_party, post_bill, valid_gstin
from api.tests.test_gstr1 import sale
from api.tests.test_gstr1_by_gstin import register
from api.tests.test_gstr1_filing import GSTIN, connect
from api.tests.test_gstr1_sandbox import portal  # noqa: F401 -- the fixture
from core.db.session import firm_context
from gst.models import GstReturnFiling, GstSalesRecon
from integrations.tests.fake_sandbox import no

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

BUYER, OTHER = valid_gstin("24AAACS1234A1Z"), valid_gstin("29AAACS1234A1Z")
OCT = "102025"


@pytest.fixture(autouse=True)
def filing_is_off(portal, settings, monkeypatch):  # noqa: F811
    settings.GST_FILING_ENABLED = False
    monkeypatch.setattr("gst.sales_recon._today", lambda: datetime.date(2026, 1, 15))  # while the year's sales can still be amended


@pytest.fixture
def books(api, client_record, portal):  # noqa: F811
    reg = register(api, client_record, GSTIN)
    buyer = make_party(api, client_record, "Mehta Stores", role="CUSTOMER", gstin=BUYER)
    sales = make_ledger(api, client_record, "Sales", "SALES")
    connect(api, client_record, reg)
    return reg, buyer, sales


def book(api, client, buyer, sales, number, taxable=10_000_00, tax=1_800_00, day="2025-10-05", **more):
    done = post_bill(api, client, {**sale(buyer, sales, number, taxable, igst=tax, **more), "bill_date": day})
    assert done.status_code == 201, done.content


def inv(number, taxable=10_000, tax=1_800, day="05-10-2025", pos="24", **more):
    return {"inum": number, "idt": day, "val": taxable + tax, "pos": pos, "rchrg": "N", "inv_typ": "R", "itms": [{"num": 1, "itm_det": {"rt": 18, "txval": taxable, "iamt": tax, "csamt": 0}}], **more}


def on_portal(portal, period=OCT, filed=True, **tables):  # noqa: F811
    portal._save(period, {}, {"gstin": GSTIN, "fp": period, **tables})
    if filed:
        portal.filed[period] = {"arn": f"AA{period}", "ret_prd": period, "dof": "11-11-2025", "rtntype": "GSTR1", "status": "Filed", "valid": "Y"}


def b2b(*invoices, to=BUYER):
    return [{"ctin": to, "inv": list(invoices)}]


def at(client, reg, month="2025-10", step=""):
    return f"{base(client)}/gst/registrations/{reg['id']}/sales-recon/{month + '/' if month else ''}{step + '/' if step else ''}"


def fetch(api, client, reg, month="2025-10", expect=200):
    done = api.post(at(client, reg, month, "fetch"), {}, format="json")
    assert done.status_code == expect, done.content
    return done.json()


def decide(api, client, reg, line, kind, note="", expect=200, month="2025-10"):
    done = api.post(at(client, reg, month, "decisions"), {"line": line["id"], "kind": kind, "note": note}, format="json")
    assert done.status_code == expect, done.content
    return done.json()


def line(report, what):
    return next(x for x in report["lines"] if x["what"] == what)


def statuses(report, group="document"):
    return {x["what"]: x["status"] for x in report["lines"] if x["group"] == group}


def test_a_return_filed_elsewhere_is_compared_invoice_by_invoice(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    for number in ("S-1", "S-2", "S-3", "S-4", "INV/007"):
        book(api, client_record, buyer, sales, number)
    book(api, client_record, buyer, sales, "S-9", 4_000_00, 720_00)
    on_portal(portal, b2b=[*b2b(inv("S-1"), inv("S-2", 9_000, 1_620), inv("INV-7"), inv("X-1", 7_000, 1_260), inv("S/2025/9", 4_000, 720)), *b2b(inv("S-3", pos="29"), to=OTHER)])
    assert api.get(at(client_record, reg)).json() == {"month": "2025-10", "registration": {"id": reg["id"], "gstin": GSTIN}, "fetched": False}

    got = fetch(api, client_record, reg)

    assert got["filed"] == {"ack_num": f"AA{OCT}", "filed_on": "2025-11-11"} and got["source"] == "books"
    assert statuses(got) == {
        "Invoice S-1": "matched", "Invoice S-2": "differs", "Invoice S-3": "buyer_differs", "Invoice S-4": "books_only", "Invoice INV/007": "number_differs",
        "Invoice S-9": "number_differs", "Invoice X-1": "portal_only",
    }
    assert line(got, "Invoice S-2")["differences"] == ["Taxable value: 9,000.00 on the portal, 10,000.00 in the books.", "IGST: 1,620.00 on the portal, 1,800.00 in the books."]
    assert "table 9A of a later GSTR-1, by 30-11-2026" in line(got, "Invoice S-2")["action"]
    assert line(got, "Invoice S-4")["action"].startswith("Add it, with its own date, to a later GSTR-1")
    assert line(got, "Invoice S-1")["party"] == "Mehta Stores" and got["undecided"] == 6
    # Each difference says how the books are corrected: the sale's own bill, or a new one for a sale they do not have.
    ways = {x["what"]: x["edit"] and x["edit"]["how"] for x in got["lines"] if x["group"] == "document"}
    assert ways == {
        "Invoice S-1": None, "Invoice S-2": "bill", "Invoice S-3": "bill", "Invoice S-4": "bill", "Invoice INV/007": "bill", "Invoice S-9": "bill", "Invoice X-1": "new_bill",
    }
    assert api.get(f"{base(client_record)}/bills/{line(got, 'Invoice S-2')['edit']['id']}/").json()["reference"] == "S-2"
    assert got["totals"]["ours"] == {"taxable": 54_000_00, "tax": 9_720_00} and got["totals"]["gstr1"] == {"taxable": 50_000_00, "tax": 9_000_00}
    with firm_context(client_record.firm_id):
        assert not GstReturnFiling.objects.exists()  # reading records no filing
        kept = bytes(GstSalesRecon.objects.get().portal_enc)
    assert BUYER.encode() not in kept and b"S-1" not in kept
    assert {step for step, *_ in portal.calls} <= {"section", "summary", "summary_1a", "track", "worked_out", "three_b"}


def test_a_rupee_is_not_a_difference_but_two_are(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "S-1")
    book(api, client_record, buyer, sales, "S-2")
    on_portal(portal, b2b=b2b(inv("S-1", 10_001), inv("S-2", 10_002)))
    assert statuses(fetch(api, client_record, reg)) == {"Invoice S-1": "matched", "Invoice S-2": "differs"}


def test_after_the_last_day_nothing_is_offered_that_can_no_longer_be_done(api, client_record, books, portal, monkeypatch):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "S-1")
    on_portal(portal, b2b=b2b(inv("S-1", 9_000, 1_620)))
    portal.three_b[OCT] = {"osup_det": {"txval": 8_000, "iamt": 1_440}}
    monkeypatch.setattr("gst.sales_recon._today", lambda: datetime.date(2026, 12, 1))
    got = fetch(api, client_record, reg)
    assert line(got, "Invoice S-1")["kinds"] == ["fix_books", "accept"] and "was 30-11-2026" in line(got, "Invoice S-1")["action"]
    assert line(got, "GSTR-3B 3.1(a) Taxable supplies")["kinds"] == ["accept"] and "DRC-03" in line(got, "GSTR-3B 3.1(a) Taxable supplies")["action"]


def test_unregistered_sales_credit_notes_exports_and_untaxed_sales(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    walk_in = make_party(api, client_record, "Walk In", role="CUSTOMER", gstin="")
    assert post_bill(api, client_record, sale(walk_in, sales, "C-1", 1_000_00, cgst=90_00, sgst=90_00)).status_code == 201
    assert post_bill(api, client_record, sale(walk_in, sales, "E-1", 50_000_00)).status_code == 201  # an export: no tax, so a total in the books
    assert post_bill(api, client_record, sale(walk_in, sales, "N-1", 700_00)).status_code == 201  # a sale of exempt goods
    book(api, client_record, buyer, sales, "CN-1", 500_00, 90_00, kind="CREDIT_NOTE")
    on_portal(
        portal, b2cs=[{"sply_ty": "INTRA", "rt": 18, "typ": "OE", "pos": "27", "txval": 1_500, "camt": 135, "samt": 135, "csamt": 0}],
        cdnr=[{"ctin": BUYER, "nt": [{"ntty": "C", "nt_num": "CN-1", "nt_dt": "05-10-2025", "val": 590, "pos": "24", "itms": [{"num": 1, "itm_det": {"rt": 18, "txval": 500, "iamt": 90}}]}]}],
        exp=[{"exp_typ": "WOPAY", "inv": [{"inum": "E-1", "idt": "05-10-2025", "val": 50_000, "itms": [{"txval": 50_000, "rt": 0, "iamt": 0}]}]}],
        nil={"inv": [{"sply_ty": "INTRAB2C", "nil_amt": 700, "expt_amt": 0, "ngsup_amt": 0}]},
    )
    got = fetch(api, client_record, reg)
    assert statuses(got) == {"Credit note CN-1": "matched", "Invoice E-1": "matched"}
    assert line(got, "Credit note CN-1")["ours"]["taxable"] == -500_00
    assert statuses(got, "total") == {"Sales to unregistered buyers, Maharashtra at 18%": "differs", "Nil-rated, exempt and non-GST sales": "matched"}
    assert "table 10" in line(got, "Sales to unregistered buyers, Maharashtra at 18%")["action"]


def test_a_sale_reported_in_another_month_is_found_there(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "S-1")
    book(api, client_record, buyer, sales, "S-2", day="2025-11-03")
    on_portal(portal, b2b=b2b(inv("S-2", day="03-11-2025")))
    on_portal(portal, "112025", b2b=b2b(inv("S-1")))
    fetch(api, client_record, reg, "2025-11")
    got = fetch(api, client_record, reg)
    assert statuses(got) == {"Invoice S-1": "other_period", "Invoice S-2": "other_period"}
    assert line(got, "Invoice S-1")["cause"] == "It is in the GSTR-1 for November 2025."
    assert line(got, "Invoice S-2")["cause"] == "The books have it dated 03-11-2025."
    assert got["undecided"] == 0  # both are whole, only elsewhere


def test_an_amendment_in_a_later_return_settles_the_difference(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "S-1")
    book(api, client_record, buyer, sales, "S-2")
    on_portal(portal, b2b=b2b(inv("S-1", 9_000, 1_620), inv("S-2", 9_000, 1_620)))
    on_portal(portal, "112025", b2ba=b2b(inv("S-1", oinum="S-1", oidt="05-10-2025"), inv("S-2", 9_500, 1_710, oinum="S-2", oidt="05-10-2025")))
    fetch(api, client_record, reg, "2025-11")
    got = fetch(api, client_record, reg)
    assert statuses(got) == {"Invoice S-1": "amended_later", "Invoice S-2": "differs"} and got["undecided"] == 1
    assert "still does not agree" in line(got, "Invoice S-2")["cause"]
    november = api.get(at(client_record, reg, "2025-11")).json()
    assert line(november, "Amended B2B invoices")["portal"]["taxable"] == 19_500_00 and november["undecided"] == 0


def test_a_quarterly_filers_iff_invoices_are_part_of_the_quarter(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    api.patch(f"{base(client_record)}/gst/registrations/{reg['id']}/", {"filing_frequency": "quarterly"}, format="json")
    book(api, client_record, buyer, sales, "S-7", day="2025-07-10")
    book(api, client_record, buyer, sales, "S-8", day="2025-08-10")
    book(api, client_record, buyer, sales, "S-9", day="2025-09-10")
    on_portal(portal, "072025", b2b=b2b(inv("S-7", day="10-07-2025")))
    portal.filed["072025"]["rtntype"] = "IFF"
    on_portal(portal, "082025", filed=False, b2b=b2b(inv("S-8", day="10-08-2025")))  # saved in August's IFF and never sent
    on_portal(portal, "092025", b2b=b2b(inv("S-9", day="10-09-2025")))
    got = fetch(api, client_record, reg, "2025-09")
    assert statuses(got) == {"Invoice S-7": "matched", "Invoice S-8": "books_only", "Invoice S-9": "matched"}
    assert got["covers"] == ["2025-07", "2025-08", "2025-09"] and got["iff"] == ["2025-07"]
    assert "Includes what was sent by IFF for July 2025." in got["remarks"]
    assert fetch(api, client_record, reg, "2025-08", expect=409)["detail"].startswith("This GSTIN files by the quarter")
    year = api.get(at(client_record, reg, "") + "?fy=2025").json()
    assert [p["month"] for p in year["periods"]][:2] == ["2025-06", "2025-09"]


def test_the_gstr3b_is_compared_with_what_the_gstr1_comes_to(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "S-1")
    on_portal(portal, b2b=b2b(inv("S-1")))
    waiting = fetch(api, client_record, reg)
    assert waiting["filed_3b"] is None and waiting["totals"]["gstr3b"] is None and not statuses(waiting, "gstr3b")
    assert "The GSTR-3B was not filed when this was fetched." in waiting["remarks"]

    portal.three_b[OCT] = {"osup_det": {"txval": 8_000, "iamt": 1_440, "camt": 0, "samt": 0, "csamt": 0}}
    short = fetch(api, client_record, reg)
    assert short["gstr3b_basis"] == "tables"
    row = line(short, "GSTR-3B 3.1(a) Taxable supplies")
    assert row["status"] == "differs" and "Tax of 360.00 reported in the GSTR-1 is not in the GSTR-3B" in row["cause"] and row["needs_decision"]
    assert row["kinds"] == ["correct_3b", "amend", "accept"]

    portal.worked_out[OCT] = {"osup_3_1a": {"txval": 8_000, "iamt": 1_440, "camt": 0, "samt": 0, "csamt": 0}}  # the portal counts an amendment the tables do not show
    agreed = fetch(api, client_record, reg)
    assert agreed["gstr3b_basis"] == "portal" and statuses(agreed, "gstr3b") == {"GSTR-3B 3.1(a) Taxable supplies": "matched"}
    assert agreed["gstr3b"][0]["books"]["taxable"] == 10_000_00 and agreed["totals"]["gstr3b"] == {"taxable": 8_000_00, "tax": 1_440_00}


def test_reverse_charge_and_sez_sales_go_to_their_own_gstr3b_rows(api, client_record, books, portal):  # noqa: F811
    reg, *_ = books
    on_portal(portal, b2b=b2b(inv("S-1"), inv("R-1", tax=0, rchrg="Y"), inv("Z-1", 20_000, 0, inv_typ="SEWOP")))
    portal.three_b[OCT] = {"osup_det": {"txval": 10_000, "iamt": 1_800}, "osup_zero": {"txval": 20_000, "iamt": 0}}
    assert statuses(fetch(api, client_record, reg), "gstr3b") == {"GSTR-3B 3.1(a) Taxable supplies": "matched", "GSTR-3B 3.1(b) Zero-rated supplies": "matched"}


def test_a_decision_covers_only_the_figures_it_was_made_on(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "S-1")
    on_portal(portal, b2b=b2b(inv("S-1", 9_000, 1_620)))
    got = fetch(api, client_record, reg)
    row = line(got, "Invoice S-1")
    assert decide(api, client_record, reg, row, "add_later", expect=409)["detail"] == "That does not apply to this line."
    assert decide(api, client_record, reg, row, "note", " ", expect=409)["detail"] == "Write the note."
    noted = decide(api, client_record, reg, row, "note", "Asked the client")
    assert line(noted, "Invoice S-1")["remark"] == "Asked the client" and noted["undecided"] == 1
    done = decide(api, client_record, reg, row, "amend", "In November")
    assert done["undecided"] == 0 and line(done, "Invoice S-1")["decision"]["note"] == "In November"

    portal.saved[OCT]["b2b"]["S-1"] = (BUYER, inv("S-1", 8_000, 1_440))
    again = fetch(api, client_record, reg)
    assert again["undecided"] == 1 and line(again, "Invoice S-1")["decision"] is None and line(again, "Invoice S-1")["decision_stale"] is True


def test_correcting_the_books_stays_open_until_they_are(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    on_portal(portal, b2b=b2b(inv("S-1")))
    got = decide(api, client_record, reg, line(fetch(api, client_record, reg), "Invoice S-1"), "fix_books")
    assert got["undecided"] == 1
    refused = api.post(at(client_record, reg, step="sign-off"), {}, format="json")
    assert refused.status_code == 409 and "1 of them wait for the books" in refused.json()["detail"]
    book(api, client_record, buyer, sales, "S-1")
    assert api.get(at(client_record, reg)).json()["undecided"] == 0


def test_sign_off_is_a_seniors_act_and_keeps_both_sides(api, staff_api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "S-1")
    on_portal(portal, filed=False, b2b=b2b(inv("S-1")))
    unfiled = fetch(api, client_record, reg)
    assert unfiled["filed"] is None and "can still change" in unfiled["remarks"][0]
    sign = at(client_record, reg, step="sign-off")
    assert "was not filed" in api.post(sign, {}, format="json").json()["detail"]
    on_portal(portal, b2b=b2b(inv("S-1")))
    fetch(api, client_record, reg)
    assert staff_api.post(sign, {}, format="json").status_code in (403, 404)
    signed = api.post(sign, {}, format="json")
    assert signed.status_code == 200 and signed.json()["status"] == "signed_off" and signed.json()["changed_since_sign_off"] is False

    assert "signed off" in fetch(api, client_record, reg, expect=409)["detail"]
    decide(api, client_record, reg, line(signed.json(), "Invoice S-1"), "note", "late", expect=409)
    book(api, client_record, buyer, sales, "S-2")
    after = api.get(at(client_record, reg)).json()
    assert statuses(after) == {"Invoice S-1": "matched"} and after["changed_since_sign_off"] is True


def test_the_year_shows_every_period_that_is_over(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "S-1")
    book(api, client_record, buyer, sales, "S-2", day="2025-11-03")
    on_portal(portal, b2b=b2b(inv("S-1")))
    portal.three_b[OCT] = {"osup_det": {"txval": 10_000, "iamt": 1_800}}
    fetch(api, client_record, reg)
    assert api.get(at(client_record, reg, "")).status_code == 400
    year = api.get(at(client_record, reg, "") + "?fy=2025").json()
    assert len(year["periods"]) == 12 and year["periods"][0]["month"] == "2025-04"
    october, november = year["periods"][6], year["periods"][7]
    full = {"taxable": 10_000_00, "tax": 1_800_00}
    assert october["fetched"] and october["ours"] == october["gstr1"] == october["gstr3b"] == full and october["undecided"] == 0
    assert not november["fetched"] and november["ours"] == full and november["gstr1"] is None


def test_the_excel_holds_text_as_text(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "S-1")
    book(api, client_record, buyer, sales, "=1+1")
    on_portal(portal, b2b=b2b(inv("S-1", 9_000, 1_620)), hsn={"hsn_b2b": [{"num": 1, "hsn_sc": "1508", "uqc": "LTR", "qty": 1, "rt": 18, "txval": 9_000}]})
    portal.three_b[OCT] = {"osup_det": {"txval": 8_000, "iamt": 1_440}}
    export = at(client_record, reg, step="export")
    assert api.get(export).status_code == 409
    fetch(api, client_record, reg)
    done = api.get(export)
    assert done.status_code == 200 and done["Content-Disposition"] == 'attachment; filename="gstr1-reconciliation-2025-10.xlsx"'
    workbook = load_workbook(io.BytesIO(done.content))
    assert workbook.sheetnames == ["Summary", "Invoices and notes", "Totals", "GSTR-3B", "For information"]
    rows = {row[1].value: row for row in workbook["Invoices and notes"].iter_rows(min_row=4)}
    assert rows["Invoice S-1"][0].value == "Different" and rows["Invoice S-1"][6].value == 9_000 and rows["Invoice S-1"][8].value == 10_000
    assert rows["Invoice =1+1"][1].data_type == "s"
    year = api.get(at(client_record, reg, "", "export") + "?fy=2025")
    assert year.status_code == 200 and load_workbook(io.BytesIO(year.content))["Year"]["C11"].value == 20_000


def test_a_tally_file_is_compared_when_one_is_attached(api, client_record, books, portal):  # noqa: F811
    reg, *_ = books
    upload = io.BytesIO(json.dumps({"gstin": GSTIN, "fp": OCT, "b2b": b2b(inv("T-1"))}).encode())
    upload.name = "tally.json"
    assert api.post(f"{base(client_record)}/gst/registrations/{reg['id']}/gstr1/2025-10/source/", {"file": upload}, format="multipart").status_code == 200
    on_portal(portal, b2b=b2b(inv("T-1"), inv("T-2")))
    got = fetch(api, client_record, reg)
    assert got["source"] == "file" and statuses(got) == {"Invoice T-1": "matched", "Invoice T-2": "portal_only"}
    assert line(got, "Invoice T-2")["cause"] == "It is not in the Tally file for this period."


def test_a_number_used_twice_gives_two_lines(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "S-1")
    on_portal(portal, b2b=[*b2b(inv("S-1")), *b2b(inv("S-1B"), to=OTHER)])
    portal.saved[OCT]["b2b"]["S-1B"][1]["inum"] = "S-1"
    got = fetch(api, client_record, reg)
    assert sorted(x["status"] for x in got["lines"] if x["what"] == "Invoice S-1") == ["matched", "portal_only"]
    assert len({x["id"] for x in got["lines"]}) == len(got["lines"])


def test_what_goes_wrong_at_the_portal_keeps_the_last_copy(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "S-1")
    on_portal(portal, b2b=b2b(inv("S-1")))
    fetch(api, client_record, reg)
    portal.fail["summary"] = no("RET99", "The portal is busy")
    assert fetch(api, client_record, reg, expect=409)["detail"] == "The portal is busy"
    portal.fail["section"] = {"code": 200, "data": {"status_cd": "2", "data": {"est": 30}}}
    assert "too large" in fetch(api, client_record, reg, expect=409)["detail"]
    assert statuses(api.get(at(client_record, reg)).json()) == {"Invoice S-1": "matched"}
    assert "not over yet" in fetch(api, client_record, reg, "2099-01", expect=409)["detail"]


def test_a_gstr3b_that_cannot_be_read_does_not_stop_the_gstr1(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "S-1")
    on_portal(portal, b2b=b2b(inv("S-1")))
    portal.three_b[OCT] = {"osup_det": {"txval": 10_000, "iamt": 1_800}}
    portal.fail["worked_out"] = no("RET99", "Not available for this period")
    got = fetch(api, client_record, reg)
    assert got["gstr3b_basis"] == "tables" and statuses(got, "gstr3b") == {"GSTR-3B 3.1(a) Taxable supplies": "matched"}
    assert any("added up instead. The portal said: Not available" in r for r in got["remarks"])

    portal.fail["three_b"] = no("RET99", "Try later")
    got = fetch(api, client_record, reg)
    assert statuses(got) == {"Invoice S-1": "matched"} and got["gstr3b_unread"] is True
    assert got["gstr3b"][0]["filed"] is None and got["totals"]["gstr3b"] is None and not statuses(got, "gstr3b")
    assert "The GSTR-3B could not be read, so it is not compared. The portal said: Try later" in got["remarks"]
    assert not any("was not filed" in r for r in got["remarks"])
    portal.calls.clear()
    assert fetch(api, client_record, reg)["gstr3b_unread"] is False
    assert len(portal.calls) <= 15, len(portal.calls)


def test_a_server_with_no_provider_says_so(api, client_record, books, monkeypatch):
    from integrations.gstportal.stub import StubGstPortal

    reg, *_ = books
    monkeypatch.setattr("gst.sales_recon.get_gstportal", lambda: StubGstPortal())
    assert "No GST provider" in fetch(api, client_record, reg, expect=409)["detail"]
