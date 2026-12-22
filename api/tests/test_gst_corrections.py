"""Correcting a purchase difference where it is found: the uploaded register's row, or the bill in the books."""

from __future__ import annotations

import pytest

from api.tests.conftest import member, sign_in
from api.tests.test_bills import make_ledger, make_party
from api.tests.test_gst_api import ACME, ME, _file, _g, _start
from api.tests.test_gst_from_books import book
from api.tests.test_gst_purchase_year import inv, two_b
from core.models import Role
from core.provisioning import create_firm
from gst.models import ReconDecision, RegisterInvoice
from ledger.models import BillSupplyDetail

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

HEAD = "Supplier Name,GSTIN,Invoice No,Date,Taxable Value,CGST,SGST\n"


def register(*rows):
    return _file("r.csv", (HEAD + "\n".join(rows) + "\n").encode())


@pytest.fixture
def run(api, client_record):
    """One bill out by Rs 100, and one the register left out."""
    base, pk = _start(api, client_record)
    at = f"{base}/runs/{pk}"
    api.post(f"{at}/register/", register(f"Acme Ltd,{ACME},A-1,04-08-2026,1100,99,99"), format="multipart")
    api.post(f"{at}/portal/", _file("2b.json", two_b("2026-08", inv("A-1", "2026-08-04", 1000), inv("A-2", "2026-08-05", 500))), format="multipart")
    return at, _reconcile(api, at)


def _reconcile(api, at):
    got = api.post(f"{at}/reconcile/")
    assert got.status_code == 200, got.content
    return got.json()


def line(report, number):
    return next(x for x in report["lines"] if x["number"] == number)


def row(report, number):
    return next(r for g in report["groups"] for r in g["rows"] if (r["book"] or r["portal"])["invoice_no"] == number)


def _registration(api, base):
    got = api.get(f"{base}/registrations/").json()
    return (got["results"] if isinstance(got, dict) else got)[0]["id"]


def values(**changed):
    return {
        "supplier_name": "Acme Ltd", "gstin": ACME, "invoice_no": "A-1", "invoice_date": "2026-08-04", "taxable_paise": 100000, "igst_paise": 0,
        "cgst_paise": 9000, "sgst_paise": 9000, "cess_paise": 0, **changed,
    }


def test_correcting_an_uploaded_bill_settles_its_difference_and_says_what_changed(api, run):
    at, report = run
    edit = line(report, "A-1")["edit"]
    assert edit["how"] == "row" and line(report, "A-1")["status"] == "Mismatch - Tax"
    got = api.put(f"{at}/register-rows/{edit['id']}/", values(), format="json")
    assert got.status_code == 200, got.content
    assert line(got.json(), "A-1")["status"] == "Matched"
    assert row(got.json(), "A-1")["edits"][0]["note"] == "Taxable value 1,100.00 to 1,000.00; CGST 99.00 to 90.00; SGST 99.00 to 90.00"
    assert "corrected in AutoCA" in line(got.json(), "A-1")["remarks"]


def test_a_decision_on_the_old_figures_does_not_stand_on_the_new_ones(api, run):
    at, report = run
    api.post(f"{at}/decisions/", {"match": row(report, "A-1")["id"], "kind": "accept_match"}, format="json")
    got = api.put(f"{at}/register-rows/{line(report, 'A-1')['edit']['id']}/", values(taxable_paise=200000, cgst_paise=18000, sgst_paise=18000), format="json").json()
    assert row(got, "A-1")["decision"] is None and line(got, "A-1")["needs_decision"] and got["summary"]["unresolved"] == 1


def test_loading_the_register_again_with_other_figures_ends_a_decision_too(api, run):
    at, report = run
    api.post(f"{at}/decisions/", {"match": row(report, "A-1")["id"], "kind": "accept_match"}, format="json")
    api.post(f"{at}/register/", register(f"Acme Ltd,{ACME},A-1,04-08-2026,1100,99,99"), format="multipart")
    assert row(_reconcile(api, at), "A-1")["decision"]["kind"] == "accept_match"
    api.post(f"{at}/register/", register(f"Acme Ltd,{ACME},A-1,04-08-2026,3000,270,270"), format="multipart")
    assert row(_reconcile(api, at), "A-1")["decision"] is None


def test_a_bill_left_out_of_the_register_is_added_once(api, run):
    at, report = run
    assert line(report, "A-2")["edit"]["how"] == "add_row"
    body = values(invoice_no="A-2", invoice_date="2026-08-05", taxable_paise=50000, cgst_paise=4500, sgst_paise=4500)
    got = api.post(f"{at}/register-rows/", body, format="json")
    assert got.status_code == 200 and line(got.json(), "A-2")["status"] == "Matched"
    assert api.post(f"{at}/register-rows/", body, format="json").status_code == 409


@pytest.mark.parametrize("typed", ["", "27ACMEWRONG"])
def test_a_bill_kept_apart_by_its_gstin_is_edited_from_either_line_and_not_added_twice(api, run, typed):
    at, _ = run
    api.post(f"{at}/register/", register(f"Zenith Trading Regular,{typed},A-2,05-08-2026,502,45.18,45.18"), format="multipart")
    report = _reconcile(api, at)
    both = [x for x in report["lines"] if x["number"] == "A-2"]
    assert len(both) == 2 and [x["edit"]["how"] for x in both] == ["row", "row"] and both[0]["edit"]["id"] == both[1]["edit"]["id"]
    assert [x["edit"]["twin"] for x in both] == [both[1]["match"], both[0]["match"]]
    body = values(invoice_no="A-2", invoice_date="2026-08-05", taxable_paise=50000, cgst_paise=4500, sgst_paise=4500)
    refused = api.post(f"{at}/register-rows/", body, format="json")
    assert refused.status_code == 409 and "another GSTIN or none" in refused.json()["detail"]
    fixed = api.put(f"{at}/register-rows/{both[0]['edit']['id']}/", body, format="json").json()
    assert [x["status"] for x in fixed["lines"] if x["number"] == "A-2"] == ["Matched"]


def test_the_same_number_alone_does_not_make_two_bills_one(api, run):
    at, _ = run
    api.post(f"{at}/register/", register("Zenith Trading,,A-2,28-08-2026,9000,810,810"), format="multipart")
    ways = {x["status"]: x["edit"] for x in _reconcile(api, at)["lines"] if x["number"] == "A-2"}
    assert {w["how"] for w in ways.values()} == {"row", "add_row"} and all(w["twin"] is None for w in ways.values())


def test_a_bill_booked_under_a_supplier_with_no_gstin_is_not_offered_to_be_booked_again(api, client_record):
    base, pk = _start(api, client_record)
    at = f"{base}/runs/{pk}"
    party, purchases = make_party(api, client_record, "Zenith Trading"), make_ledger(api, client_record)
    book(api, client_record, party, purchases, "A-2", "2026-08-05", 50200, 4518)
    api.post(f"{at}/register-from-books/")
    api.post(f"{at}/portal/", _file("2b.json", two_b("2026-08", inv("A-2", "2026-08-05", 500))), format="multipart")
    lines = _reconcile(api, at)["lines"]
    assert len(lines) == 2 and [x["edit"]["how"] for x in lines] == ["bill", "bill"] and lines[0]["edit"]["id"] == lines[1]["edit"]["id"]
    year = api.get(f"{base}/registrations/{_registration(api, base)}/purchase-year/?fy=2026").json()
    mine = [x["edit"] for x in year["lines"] if x["number"] == "A-2"]
    assert [e["how"] for e in mine] == ["bill", "bill"] and all(e["book"] and e["portal"] for e in mine)


def test_a_reverse_charge_bill_is_added_as_one(api, run):
    at, _ = run
    who, doc = inv("A-2", "2026-08-05", 500)
    api.post(f"{at}/portal/", _file("2b.json", two_b("2026-08", (who, {**doc, "rev": "Y"}))), format="multipart")
    assert row(_reconcile(api, at), "A-2")["portal"]["rcm"] is True
    body = values(invoice_no="A-2", invoice_date="2026-08-05", taxable_paise=50000, cgst_paise=4500, sgst_paise=4500, rcm=True)
    got = api.post(f"{at}/register-rows/", body, format="json").json()
    assert row(got, "A-2")["book"]["rcm"] is True and got["summary"]["rcm_liability_paise"] == 9000


@pytest.mark.parametrize("changed", [{"gstin": "27AAAAA0000A1Z9"}, {"gstin": ME}, {"invoice_date": "2026-09-01"}, {"invoice_no": "A-9", "taxable_paise": -1}])
def test_a_correction_that_cannot_be_right_is_refused(api, run, changed):
    at, report = run
    assert api.put(f"{at}/register-rows/{line(report, 'A-1')['edit']['id']}/", values(**changed), format="json").status_code in (400, 409)
    assert RegisterInvoice.objects.get(invoice_no="A-1").taxable_paise == 110000


def test_the_supplier_gstin_is_not_written_in_the_record(api, run):
    at, report = run
    other = _g("27ABCPE1234F1Z")
    api.put(f"{at}/register-rows/{line(report, 'A-1')['edit']['id']}/", values(gstin=other), format="json")
    notes = " ".join(ReconDecision.objects.values_list("note", flat=True))
    assert "GSTIN corrected" in notes and other not in notes and ACME not in notes


def test_a_signed_off_run_offers_and_takes_no_correction(api, run):
    at, report = run
    edit = line(report, "A-1")["edit"]
    api.post(f"{at}/decisions/", {"match": row(report, "A-1")["id"], "kind": "accept_match"}, format="json")
    assert api.post(f"{at}/sign-off/").status_code == 200
    assert line(api.get(f"{at}/").json(), "A-1")["edit"] is None
    assert api.put(f"{at}/register-rows/{edit['id']}/", values(), format="json").status_code == 409


@pytest.fixture
def outsiders(firm, client_record):
    reader = sign_in(member(firm, Role.READ_ONLY, email="reader@corrections.example").user)
    return reader, sign_in(member(create_firm("Other Firm"), Role.FIRM_ADMIN, email="x@other.example").user)


def test_only_a_person_who_may_prepare_gst_and_only_in_their_own_firm(api, outsiders, run):
    at, report = run
    reader, stranger = outsiders
    url = f"{at}/register-rows/{line(report, 'A-1')['edit']['id']}/"
    assert stranger.put(url, values(), format="json").status_code == 404
    assert reader.put(url, values(), format="json").status_code in (403, 404)


def test_a_register_from_the_books_points_at_the_bill_and_changing_it_clears_the_difference(api, client_record):
    base, pk = _start(api, client_record)
    at = f"{base}/runs/{pk}"
    party, purchases = make_party(api, client_record, "Acme Supplies", gstin=ACME), make_ledger(api, client_record)
    book(api, client_record, party, purchases, "A-1", "2026-08-04", 110000, 9900)
    api.post(f"{at}/register-from-books/")
    api.post(f"{at}/portal/", _file("2b.json", two_b("2026-08", inv("A-1", "2026-08-04", 1000), inv("A-2", "2026-08-05", 500))), format="multipart")
    report = _reconcile(api, at)
    edit = line(report, "A-1")["edit"]
    assert edit["how"] == "bill" and line(report, "A-2")["edit"]["how"] == "new_bill"
    assert api.post(f"{at}/register-rows/", values(invoice_no="A-3"), format="json").status_code == 409

    bills = f"/api/v1/clients/{client_record.pk}/bills"
    held = api.get(f"{bills}/{edit['id']}/").json()
    from ledger.models import Bill

    BillSupplyDetail.objects.create(firm_id=client_record.firm_id, client=client_record, bill=Bill.objects.get(pk=held["id"]), place_of_supply="27")
    body = {
        "kind": "PURCHASE", "party": held["party"], "reference": "A-1", "bill_date": "2026-08-04", "heads": [{"ledger": purchases["id"], "amount_paise": 100000}],
        "cgst_paise": 9000, "sgst_paise": 9000,
    }
    changed = api.post(f"{bills}/{edit['id']}/revise/", body, format="json")
    assert changed.status_code == 200, changed.content
    # What was said about the bill for the GST return is said about the one in its place.
    assert str(BillSupplyDetail.objects.get().bill_id) == changed.json()["id"]
    assert line(api.get(f"{at}/").json(), "A-1")["edit"]["how"] == "bill"
    api.post(f"{at}/register-from-books/")
    assert line(_reconcile(api, at), "A-1")["status"] == "Matched"


def test_the_year_view_says_how_each_open_difference_is_corrected(api, run, monkeypatch):
    at, report = run
    reg = report["registration"]["id"]
    year = api.get(f"{at.split('/runs/')[0]}/registrations/{reg}/purchase-year/?fy=2026")
    assert year.status_code == 200, year.content
    by = {x["number"]: x for x in year.json()["lines"]}
    assert by["A-1"]["edit"]["how"] == "row" and by["A-1"]["edit"]["id"] == line(report, "A-1")["edit"]["id"] and by["A-1"]["edit"]["portal"]["cgst_paise"] == 9000
    assert by["A-2"]["edit"]["how"] == "add_row" and by["A-2"]["edit"]["run"] == report["id"]
