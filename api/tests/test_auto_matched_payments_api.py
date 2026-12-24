"""Payments AutoCA matched to bills by itself: a person can change, edit or delete around them, over HTTP, without being stopped by a guess."""

import pytest

from api.tests.test_tally_vouchers_api import post_run, upload
from classify.models import LedgerAccount, Party, PartyRole
from classify.models import LedgerGroup as G
from core.db.session import firm_context
from ledger.models import Bill, BillAllocation, JournalEntry
from ledger.tests.support import make_ledger
from ledger.tests.tally_voucher_xml import line, voucher

pytestmark = pytest.mark.django_db
V1 = "/api/v1"


def buy(n, day, rupees):
    return voucher(guid=f"b{n}", vtype="Purchase", number=f"B{n}", date=day, party="Sample Mills",
                   lines=[line("Sample Mills", -rupees, party=True), line("Purchases", rupees)])


def bill_body(firm, party, paise):
    with firm_context(firm.pk):
        head = LedgerAccount.objects.get(name="Purchases").pk
    return {"kind": "PURCHASE", "party": str(party), "reference": "B1", "bill_date": "2025-04-01", "heads": [{"ledger": str(head), "amount_paise": paise}]}


@pytest.fixture
def matched(api, firm, client_record):
    """Two bills of 100, the first entered by hand, and one Tally payment of 150 naming neither: 100 on the first, 50 on the second."""
    with firm_context(firm.pk):
        for name, group in (("Sample Mills", G.CREDITOR), ("Purchases", G.PURCHASE), ("Cash", G.CASH)):
            make_ledger(client_record, name, group)
        party = Party.objects.create(firm=firm, client=client_record, canonical_name="Sample Mills", role=PartyRole.VENDOR,
                                     ledger=LedgerAccount.objects.get(name="Sample Mills"))
    made = api.post(f"{V1}/clients/{client_record.pk}/bills/", bill_body(firm, party.pk, 100_00), format="json")
    assert made.status_code == 201, made.content
    paid = voucher(guid="p1", vtype="Payment", number="1", date="20250410", lines=[line("Sample Mills", 150.0), line("Cash", -150.0)])
    run = upload(api, client_record, [buy(2, "20250402", 100.0), paid]).json()
    _, done = post_run(api, client_record, run["runs"][0]["id"] if "runs" in run else run["id"])
    with firm_context(firm.pk):
        assert allocations() == {"B1": (100_00, True), "B2": (50_00, True)}
        return {b.reference: b for b in Bill.objects.all()}, JournalEntry.objects.get(tally_voucher__guid="p1")


def allocations():
    return {a.bill.reference: (a.amount_paise, a.auto) for a in BillAllocation.objects.select_related("bill")}


def test_changing_one_starts_from_how_it_is_matched_and_updates_both_bills(api, firm, client_record, matched):
    bills, payment = matched
    url = f"{V1}/journal-entries/{payment.pk}/settlement/"
    asked = api.get(url)
    assert asked.status_code == 200, asked.content
    proposal = asked.json()["proposal"]
    assert proposal["basis"] == "current"
    assert [(a["bill"], a["amount_paise"]) for a in proposal["allocations"]] == [(str(bills["B1"].pk), 100_00), (str(bills["B2"].pk), 50_00)]

    answer = {"allocations": [{"bill": str(bills["B1"].pk), "amount_paise": 50_00}, {"bill": str(bills["B2"].pk), "amount_paise": 100_00}]}
    done = api.post(f"{V1}/journal-entries/{payment.pk}/settle/", answer, format="json")
    assert done.status_code == 200, done.content
    with firm_context(firm.pk):
        assert allocations() == {"B1": (50_00, False), "B2": (100_00, False)}


def test_deleting_a_bill_is_not_refused_over_a_guess_and_the_payment_moves_on(api, firm, client_record, matched):
    bills, _ = matched
    gone = api.post(f"{V1}/clients/{client_record.pk}/bills/{bills['B1'].pk}/remove/", {}, format="json")
    assert gone.status_code in (200, 204), gone.content
    with firm_context(firm.pk):
        assert allocations() == {"B2": (100_00, True)}


def test_lowering_a_bill_matches_the_payment_again_as_autocas_own(api, firm, client_record, matched):
    bills, _ = matched
    bill = bills["B1"]
    body = bill_body(firm, bill.party_id, 80_00)
    changed = api.post(f"{V1}/clients/{client_record.pk}/bills/{bill.pk}/revise/", body, format="json")
    assert changed.status_code == 200, changed.content
    with firm_context(firm.pk):
        assert allocations() == {"B1": (80_00, True), "B2": (70_00, True)}
