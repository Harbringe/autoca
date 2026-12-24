"""Payments Tally tied to no bill, matched to the oldest bills: across months, around people's decisions, and back out again."""

import datetime

import pytest

from classify.models import LedgerGroup as G
from classify.models import Party
from core.models import Client
from ledger import oldest_first, settlement
from ledger.billing import BillingError, open_amount, party_position
from ledger.models import Bill, BillAllocation, JournalEntry, LedgerOpening
from ledger.tally_import import TallyImportError
from ledger.tally_voucher_import import confirm_vouchers, undo_run
from ledger.tests.support import make_ledger
from ledger.tests.tally_voucher_xml import line, voucher
from ledger.tests.test_tally_voucher_import import (  # noqa: F401  (fixtures)
    chart,
    client,
    firm,
    sale,
    senior,
    stage,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def supplier(client, chart):  # noqa: F811
    for name, group in (("Sample Mills", G.CREDITOR), ("Purchases", G.PURCHASE), ("Discount", G.INDIRECT_INCOME)):
        make_ledger(client, name, group)


def buy(n, day, rupees):
    return voucher(guid=f"b{n}", vtype="Purchase", number=str(n), date=day, party="Sample Mills",
                   lines=[line("Sample Mills", -rupees, party=True), line("Purchases", rupees)])


def note(n, day, rupees):
    return voucher(guid=f"n{n}", vtype="Debit Note", number=str(n), date=day, party="Sample Mills",
                   lines=[line("Sample Mills", rupees, party=True), line("Purchases", -rupees)])


def pay(n, day, rupees, bills=()):
    return voucher(guid=f"p{n}", vtype="Payment", number=str(n), date=day,
                   lines=[line("Sample Mills", rupees, bills=list(bills)), line("Cash", -rupees)])


@pytest.fixture
def post(client, senior, supplier):  # noqa: F811
    def go(*vouchers):
        run, _ = stage(client, senior, list(vouchers))
        done = confirm_vouchers(run, senior, senior.user, allow_overlap=True)
        assert not done.result["failed"]
        # An opening not broken into bills is a difference of exactly itself, which is an open item of its own.
        opening = LedgerOpening.objects.filter(client=client).values_list("signed_paise", flat=True).first() or 0
        assert party_position(Party.objects.get(canonical_name="Sample Mills")).difference_paise == opening
        return done

    return go


def still_open(client):
    return {b.reference: open_amount(b) for b in Bill.objects.filter(client=client, kind="PURCHASE")}


def test_a_payment_naming_no_bill_pays_the_oldest_first_and_part_pays_the_last(client, post):  # noqa: F811
    done = post(buy(1, "20250401", 100), buy(2, "20250402", 200), buy(3, "20250403", 300), pay(1, "20250410", 150))
    assert still_open(client) == {"1": 0, "2": 150_00, "3": 300_00}
    assert done.result["matched_oldest_first"] == 1
    assert set(BillAllocation.objects.values_list("auto", flat=True)) == {True}


def test_the_order_months_are_imported_in_makes_no_difference(client, post):  # noqa: F811
    post(buy(2, "20250501", 200), pay(1, "20250510", 150))
    assert still_open(client) == {"2": 50_00}
    post(buy(1, "20250401", 100))
    assert still_open(client) == {"1": 0, "2": 150_00}


def test_more_paid_than_billed_is_left_unallocated_and_used_by_a_later_bill(client, post):  # noqa: F811
    post(buy(1, "20250401", 100), pay(1, "20250410", 250))
    assert sum(BillAllocation.objects.values_list("amount_paise", flat=True)) == 100_00
    post(buy(2, "20250501", 200))
    assert still_open(client) == {"1": 0, "2": 50_00}


def test_what_tally_says_a_payment_is_for_comes_first(client, post):  # noqa: F811
    post(buy(1, "20250401", 100), buy(2, "20250402", 100), pay(1, "20250410", 100))
    assert still_open(client) == {"1": 0, "2": 100_00}
    post(pay(2, "20250510", 100, bills=[("1", "Agst Ref", 100.0)]))
    assert still_open(client) == {"1": 0, "2": 0}
    assert BillAllocation.objects.get(bill__reference="1").auto is False


def test_a_payment_tally_holds_as_an_advance_is_not_matched(client, post):  # noqa: F811
    post(buy(1, "20250401", 100), pay(1, "20250410", 100, bills=[("ADV-1", "New Ref", 100.0)]))
    assert still_open(client) == {"1": 100_00}
    assert BillAllocation.objects.get().kind == "ADVANCE"


def test_an_opening_balance_is_older_than_any_bill(client, post):  # noqa: F811
    ledger = make_ledger(client, "Sample Mills", G.CREDITOR)
    LedgerOpening.objects.create(firm_id=client.firm_id, client=client, ledger=ledger, financial_year=2025, signed_paise=-120_00)
    post(buy(1, "20250401", 100), pay(1, "20250410", 150))
    assert still_open(client) == {"1": 70_00}


def test_a_debit_note_does_not_pay_a_bill_by_itself(client, post):  # noqa: F811
    post(buy(1, "20250401", 100), note(1, "20250405", 30), pay(1, "20250410", 50))
    assert still_open(client) == {"1": 50_00}


def test_a_receipt_pays_the_oldest_sale(client, senior, chart):  # noqa: F811
    receipt = voucher(guid="r1", vtype="Receipt", number="1", date="20250420", lines=[line("Cash", 1500.0), line("Acme Traders", -1500.0)])
    run, _ = stage(client, senior, [sale(), sale("g2", "2", "20250402"), receipt])
    confirm_vouchers(run, senior, senior.user)
    assert [open_amount(b) for b in Bill.objects.order_by("bill_date")] == [0, 860_00]


def test_a_person_can_say_otherwise_and_the_rest_is_matched_around_it(client, senior, post):  # noqa: F811
    post(buy(1, "20250401", 100), buy(2, "20250402", 100), pay(1, "20250410", 100), pay(2, "20250411", 60))
    assert still_open(client) == {"1": 0, "2": 40_00}
    entry = JournalEntry.objects.get(tally_voucher__guid="p1")
    line_, left = settlement.party_line_of(entry)
    assert left == 100_00
    bills, _proposal = settlement.propose_for(line_.party, line_.direction, left, over_auto=True)
    assert [b.open_paise for b in bills] == [100_00, 100_00]
    second = Bill.objects.get(reference="2")
    # Changing a payment starts from where it is now, not from a fresh guess.
    later, _ = settlement.party_line_of(JournalEntry.objects.get(tally_voucher__guid="p2"))
    assert settlement.as_matched(later) == settlement.Proposal(((second.pk, 60_00),), 0, "current")
    settlement.settle_entry(entry, settlement.Settlement(allocations=((second, 100_00),)), membership=senior)
    assert still_open(client) == {"1": 40_00, "2": 0}
    assert BillAllocation.objects.get(bill=second).auto is False
    assert settlement.as_matched(line_) is None
    # Another import never undoes it.
    post(buy(3, "20250501", 10))
    assert still_open(client) == {"1": 40_00, "2": 0, "3": 10_00}
    with pytest.raises(BillingError):
        settlement.settle_entry(entry, settlement.Settlement(allocations=((second, 1),)), membership=senior)


def test_a_refused_decision_leaves_the_matches_as_they_were(client, senior, post):  # noqa: F811
    post(buy(1, "20250401", 100), pay(1, "20250410", 100))
    entry = JournalEntry.objects.get(tally_voucher__guid="p1")
    with pytest.raises(BillingError):
        settlement.settle_entry(entry, settlement.Settlement(allocations=((Bill.objects.get(), 100_01),)), membership=senior)
    assert still_open(client) == {"1": 0}


def test_a_month_can_be_undone_after_a_later_months_payment_was_matched_to_it(client, senior, post):  # noqa: F811
    april = post(buy(1, "20250401", 100))
    post(buy(2, "20250501", 100), pay(1, "20250510", 100))
    assert still_open(client) == {"1": 0, "2": 100_00}
    undo_run(april, senior, senior.user)
    assert still_open(client) == {"2": 0}


def test_undo_is_still_refused_once_a_person_settled_a_bill(client, senior, post):  # noqa: F811
    april = post(buy(1, "20250401", 100))
    post(pay(1, "20250510", 100))
    entry = JournalEntry.objects.get(tally_voucher__guid="p1")
    settlement.settle_entry(entry, settlement.Settlement(allocations=((Bill.objects.get(), 100_00),)), membership=senior)
    with pytest.raises(TallyImportError):
        undo_run(april, senior, senior.user)


def test_nothing_in_signed_off_books_is_matched_or_released(client, post):  # noqa: F811
    post(buy(1, "20250401", 100), pay(1, "20250410", 60))
    Client.objects.filter(pk=client.pk).update(signed_off_through=datetime.date(2025, 4, 30))
    post(buy(2, "20250501", 100), pay(2, "20250510", 100))
    assert still_open(client) == {"1": 0, "2": 40_00}
    assert oldest_first.rebuild(client) == 1
    assert still_open(client) == {"1": 0, "2": 40_00}


def test_a_cash_sale_is_listed_apart_as_paid_and_a_billed_one_is_not(client, senior, chart):  # noqa: F811
    from ledger.unbilled import unbilled_vouchers

    cash = voucher(guid="c1", vtype="Sales", number="77", date="20250402", party="Cash", lines=[line("Cash", 50.0, party=True), line("Sales", -50.0)])
    odd = voucher(guid="c2", vtype="Sales", number="78", date="20250403", party="Rent", lines=[line("Rent", 60.0, party=True), line("Sales", -60.0)])
    run, _ = stage(client, senior, [sale(), cash, odd])
    confirm_vouchers(run, senior, senior.user)
    rows = unbilled_vouchers(client, 2025)
    assert [(r["reference"], r["account"], r["paid"], r["amount_paise"], r["kind"]) for r in rows] == [
        ("78", "Rent", False, 60_00, "SALES"), ("77", "Cash", True, 50_00, "SALES"),
    ]
    assert unbilled_vouchers(client, 2024) == []
