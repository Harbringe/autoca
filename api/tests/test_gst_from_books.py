"""The purchase register can be the books' own bills, matched against GSTR-2B."""

from __future__ import annotations

import json

import pytest

from api.tests.test_bills import make_ledger, make_party, post_bill, voucher
from api.tests.test_gst_api import ACME, ME, PORTAL, _file, _g, _start

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

OTHER_ME = _g("29AAAPL1234C1Z")


def book(api, client_record, party, purchases, reference, on, taxable, tax, own=ME, **extra):
    body = voucher(
        party, purchases, reference=reference, bill_date=on, own_gstin=own, cgst_paise=tax, sgst_paise=tax,
        heads=[{"ledger": purchases["id"], "amount_paise": taxable}], **extra,
    )
    response = post_bill(api, client_record, body)
    assert response.status_code == 201, response.content
    return response.json()


@pytest.fixture
def books(api, client_record):
    party = make_party(api, client_record, "Acme Supplies", gstin=ACME)
    purchases = make_ledger(api, client_record)
    book(api, client_record, party, purchases, "INV-1", "2026-08-12", 10_000_00, 900_00)
    book(api, client_record, party, purchases, "INV-3", "2026-08-25", 2_000_00, 180_00)
    book(api, client_record, party, purchases, "INV-0", "2026-07-30", 1_000_00, 90_00)  # another month
    return party, purchases


def test_the_register_is_the_months_bills_and_matches_against_2b(api, client_record, books):
    base, run = _start(api, client_record)

    loaded = api.post(f"{base}/runs/{run}/register-from-books/")

    assert loaded.status_code == 200, loaded.content
    body = loaded.json()
    assert body["rows"] == 2 and body["unassigned"] == 0
    assert body["run"]["has_register"] is True and body["run"]["register_from_books"] is True

    assert api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart").status_code == 200
    reconciled = api.post(f"{base}/runs/{run}/reconcile/").json()
    assert reconciled["summary"]["eligible_paise"] == 1800_00
    assert [g["kind"] for g in reconciled["groups"]] == ["missing_in_2b", "matched"]


def test_an_uploaded_register_takes_over_again(api, client_record, books):
    base, run = _start(api, client_record)
    api.post(f"{base}/runs/{run}/register-from-books/")
    register = f"GSTIN,Invoice No,Date,Taxable Value,CGST,SGST\n{ACME},INV-9,12-08-2026,100,9,9\n".encode()

    api.post(f"{base}/runs/{run}/register/", _file("r.csv", register), format="multipart")

    shown = api.get(f"{base}/runs/{run}/").json()
    assert shown["register_from_books"] is False and shown["has_register"] is True


def test_with_two_registrations_a_bill_with_no_gstin_is_counted_not_guessed(api, client_record, books):
    party, purchases = books
    book(api, client_record, party, purchases, "INV-4", "2026-08-28", 500_00, 45_00, own="")
    base, run = _start(api, client_record)
    api.post(f"{base}/registrations/", {"gstin": OTHER_ME}, format="json")

    body = api.post(f"{base}/runs/{run}/register-from-books/").json()

    assert body["rows"] == 2 and body["unassigned"] == 1


def test_a_signed_off_run_cannot_have_its_register_replaced(api, client_record, books):
    base, run = _start(api, client_record)
    api.post(f"{base}/runs/{run}/register-from-books/")
    api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart")
    api.post(f"{base}/runs/{run}/reconcile/")
    api.post(f"{base}/runs/{run}/sign-off/")

    again = api.post(f"{base}/runs/{run}/register-from-books/")

    assert again.status_code == 409 and again.json()["code"] == "gst_rule"



def test_books_with_no_bills_for_the_month_still_match_and_show_every_2b_invoice_as_missing(api, client_record):
    # Seen live 2026-12-01: a GSTR-2B with 34 suppliers, and no purchase bills booked for the month. The match was refused with
    # "Upload the purchase register first" although the register had just been taken from the books.
    base, run = _start(api, client_record)
    loaded = api.post(f"{base}/runs/{run}/register-from-books/")
    assert loaded.status_code == 200 and loaded.json()["rows"] == 0
    assert api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart").status_code == 200

    reconciled = api.post(f"{base}/runs/{run}/reconcile/")

    assert reconciled.status_code == 200, reconciled.content
    kinds = {g["kind"] for g in reconciled.json()["groups"]}
    assert kinds and "matched" not in kinds and "missing_in_2b" not in kinds


def test_without_loading_a_register_the_match_is_still_refused(api, client_record):
    base, run = _start(api, client_record)
    assert api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart").status_code == 200
    refused = api.post(f"{base}/runs/{run}/reconcile/")
    assert refused.status_code == 409 and "register" in refused.json()["detail"].lower()


def _quarterly(api, client_record, period):
    from api.tests.test_gst_api import V1

    base = f"{V1}/clients/{client_record.pk}/gst"
    reg = api.post(f"{base}/registrations/", {"gstin": ME, "filing_frequency": "quarterly"}, format="json")
    assert reg.status_code == 201 and reg.json()["filing_frequency"] == "quarterly", reg.content
    run = api.post(f"{base}/runs/", {"registration": reg.json()["id"], "period": period}, format="json")
    return base, reg.json()["id"], run


def test_a_quarterly_filers_quarter_end_return_reads_the_whole_quarter_from_the_books(api, client_record, books):
    # Seen live 2026-12-01: a QRMP shop's September GSTR-2B carried July and August invoices, but the books were read for
    # September alone, so those showed as "in GSTR-2B, not in books".
    base, _reg, run = _quarterly(api, client_record, "2026-09")
    assert run.status_code == 201, run.content
    assert (run.json()["covers_from"], run.json()["covers_to"]) == ("2026-07-01", "2026-09-30")
    run = run.json()["id"]

    loaded = api.post(f"{base}/runs/{run}/register-from-books/").json()

    assert loaded["rows"] == 3  # 30 July, 12 and 25 August
    listed = api.get(f"{base}/runs/").json()
    assert [(r["covers_from"], r["covers_to"]) for r in listed] == [("2026-07-01", "2026-09-30")]


def test_a_quarterly_filers_earlier_months_in_the_quarter_are_judged_recent_not_overdue(api, client_record, books):
    base, _reg, run = _quarterly(api, client_record, "2026-09")
    run = run.json()["id"]
    api.post(f"{base}/runs/{run}/register-from-books/")
    empty_2b = json.dumps({"data": {"gstin": ME, "rtnprd": "092026"}}).encode()
    assert api.post(f"{base}/runs/{run}/portal/", _file("2b.json", empty_2b), format="multipart").status_code == 200

    groups = api.post(f"{base}/runs/{run}/reconcile/").json()["groups"]

    causes = [row["cause"] for g in groups for row in g["rows"]]
    assert len(causes) == 3 and all("may not have filed" in c for c in causes), causes


def test_a_quarterly_filer_cannot_start_a_mid_quarter_run_and_is_told_which_month(api, client_record):
    base, reg, run = _quarterly(api, client_record, "2026-10")
    assert run.status_code == 409
    assert "December 2026" in run.json()["detail"] and "October to December 2026" in run.json()["detail"]
    # Monthly again, the same month starts.
    changed = api.patch(f"{base}/registrations/{reg}/", {"filing_frequency": "monthly"}, format="json")
    assert changed.status_code == 200 and changed.json()["filing_frequency"] == "monthly"
    assert api.post(f"{base}/runs/", {"registration": reg, "period": "2026-10"}, format="json").status_code == 201


def test_a_run_started_while_monthly_still_opens_after_the_gstin_turns_quarterly(api, client_record):
    base, run = _start(api, client_record)  # August, monthly
    reg = api.get(f"{base}/registrations/").json()["results"][0]["id"]
    assert api.patch(f"{base}/registrations/{reg}/", {"filing_frequency": "quarterly"}, format="json").status_code == 200

    again = api.post(f"{base}/runs/", {"registration": reg, "period": "2026-08"}, format="json")

    assert again.status_code == 201 and again.json()["id"] == run
    assert (again.json()["covers_from"], again.json()["covers_to"]) == ("2026-08-01", "2026-08-31")


def test_changing_how_often_a_gstin_files_needs_the_permission_to_prepare(firm, client_record, api):
    from api.tests.conftest import member, sign_in
    from core.models import Role

    base, _run = _start(api, client_record)
    reg = api.get(f"{base}/registrations/").json()["results"][0]["id"]
    reader = sign_in(member(firm, Role.READ_ONLY, email="viewer4@example.com").user)
    assert reader.patch(f"{base}/registrations/{reg}/", {"filing_frequency": "quarterly"}, format="json").status_code == 403
    assert api.patch(f"{base}/registrations/{reg}/", {"filing_frequency": "yearly"}, format="json").status_code == 400


def test_tallys_gstr2b_report_uploads_as_the_register_with_gstins_from_the_parties(api, client_record, books):
    # Seen 2026-12-01: a shop's quarter exported from Tally as its "GSTR-2B Reconciliation" report (XML, UTF-16, no GSTINs).
    from gst.tests.test_parsers import tally_report

    base, run = _start(api, client_record)
    row = ("12-Aug-26", "Acme Supplies", "Purchase", "9", "INV-1", "12-Aug-26", "-10000.00", "", "-900.00", "-900.00", "", "-1800.00", "11800.00", "Yes", "")
    unknown = ("13-Aug-26", "Somebody Else", "Purchase", "10", "X-9", "13-Aug-26", "-100.00", "", "-9.00", "-9.00", "", "-18.00", "118.00", "Yes", "")

    loaded = api.post(f"{base}/runs/{run}/register/", _file("GSTR-2B Reconciliation.xml", tally_report(row, unknown)), format="multipart")
    assert loaded.status_code == 200, loaded.content
    assert api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart").status_code == 200

    kinds = {g["kind"]: g["count"] for g in api.post(f"{base}/runs/{run}/reconcile/").json()["groups"]}
    assert kinds == {"matched": 1, "invalid_gstin": 1}  # Acme's GSTIN came from its party; the other has none to find


def test_a_register_from_an_earlier_period_loads_with_a_warning_and_a_later_one_is_refused(api, client_record, books):
    # Seen 2026-12-01: Tally's report for October-December 2025 went into a November 2026 run without a word. Earlier invoices
    # can be claimed late, so that loads with a warning naming the run that fits; invoices after the period never belong.
    from gst.tests.test_parsers import tally_report

    base, _reg, run = _quarterly(api, client_record, "2026-09")
    run = run.json()["id"]
    row = lambda day: (day, "Acme Supplies", "Purchase", "9", "INV-9", day, "-100.00", "", "-9.00", "-9.00", "", "-18.00", "118.00", "Yes", "")  # noqa: E731

    earlier = api.post(f"{base}/runs/{run}/register/", _file("report.xml", tally_report(row("2-Dec-25"))), format="multipart")
    assert earlier.status_code == 200, earlier.content
    note = earlier.json()["run"]["register_note"]
    assert "02 Dec 2025" in note and "July 2026 to September 2026" in note and "October-December 2025" in note

    later = api.post(f"{base}/runs/{run}/register/", _file("late.xml", tally_report(row("2-Nov-26"))), format="multipart")
    assert later.status_code == 409 and "October-December 2026" in later.json()["detail"]

    in_period = api.post(f"{base}/runs/{run}/register/", _file("ok.xml", tally_report(row("2-Aug-26"))), format="multipart")
    assert in_period.json()["run"]["register_note"] == ""


def test_a_register_row_without_a_gstin_takes_it_from_the_2b_invoice_it_plainly_is(api, client_record):
    # Seen 2026-12-01: Tally's report (no GSTINs) and the quarter's GSTR-2B held the same invoices, but all 60 rows fell out
    # as "invalid GSTIN" and all 52 2B invoices as "not in books", because the client's parties had no GSTINs on file.
    from gst.tests.test_parsers import tally_report

    base, run = _start(api, client_record)
    same = ("12-Aug-26", "Acme (as Tally names it)", "Purchase", "9", "INV-1", "12-Aug-26", "-10000.00", "", "-900.00", "-900.00", "", "-1800.00", "11800.00", "Yes", "")
    other_amount = ("13-Aug-26", "Acme", "Purchase", "10", "INV-1", "13-Aug-26", "-5000.00", "", "-450.00", "-450.00", "", "-900.00", "5900.00", "Yes", "")
    api.post(f"{base}/runs/{run}/register/", _file("r.xml", tally_report(same)), format="multipart")
    api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart")

    kinds = {g["kind"]: g["count"] for g in api.post(f"{base}/runs/{run}/reconcile/").json()["groups"]}
    assert kinds == {"matched": 1}

    # The same number with other amounts is not taken to be that invoice.
    api.post(f"{base}/runs/{run}/register/", _file("r2.xml", tally_report(other_amount)), format="multipart")
    kinds = {g["kind"]: g["count"] for g in api.post(f"{base}/runs/{run}/reconcile/").json()["groups"]}
    assert kinds == {"invalid_gstin": 1, "missing_in_books": 1}


def test_a_row_without_a_gstin_takes_its_suppliers_gstin_from_2b_by_name_and_is_then_judged(api, client_record):
    # Seen 2026-12-01: one supplier's invoice 51 in the books is 135 on the portal (same date and amounts), and
    # another supplier's invoices missing from the quarter's 2B were called "invalid GSTIN" instead of "not in 2B".
    from gst.tests.test_parsers import tally_report

    base, run = _start(api, client_record)
    portal = json.dumps({"data": {"gstin": ME, "rtnprd": "082026", "docdata": {"b2b": [{"ctin": ACME, "trdnm": "ACME SUPPLIES", "inv": [
        {"inum": "135", "dt": "12-08-2026", "txval": 10000, "cgst": 900, "sgst": 900}]}]}}}).encode()
    misnumbered = ("12-Aug-26", "Acme Supplies", "Purchase", "9", "51", "12-Aug-26", "-10000.00", "", "-900.00", "-900.00", "", "-1800.00", "11800.00", "Yes", "")
    unreported = ("14-Aug-26", "Acme Supplies", "Purchase", "10", "77", "14-Aug-26", "-500.00", "", "-45.00", "-45.00", "", "-90.00", "590.00", "Yes", "")
    stranger = ("15-Aug-26", "Stranger Traders", "Purchase", "11", "G/1", "15-Aug-26", "-100.00", "", "-9.00", "-9.00", "", "-18.00", "118.00", "Yes", "")
    api.post(f"{base}/runs/{run}/register/", _file("r.xml", tally_report(misnumbered, unreported, stranger)), format="multipart")
    api.post(f"{base}/runs/{run}/portal/", _file("2b.json", portal), format="multipart")

    kinds = {g["kind"]: g["count"] for g in api.post(f"{base}/runs/{run}/reconcile/").json()["groups"]}

    assert kinds == {"possible_match": 1, "missing_in_2b": 1, "invalid_gstin": 1}
