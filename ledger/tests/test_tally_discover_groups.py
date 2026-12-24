"""Which group a ledger is proposed for when it plays more than one part, or carries a tax's name without being the tax."""

import pytest

from classify.models import LedgerGroup as G
from ledger import tally_plan as tp
from ledger.tally_discover import discover
from ledger.tally_parse import normal_name
from ledger.tally_vouchers import parse_vouchers
from ledger.tests.tally_voucher_xml import line, voucher, vouchers_xml


def vouchers(*items):
    return parse_vouchers(vouchers_xml(list(items)), "v.xml", max_bytes=10 * 1024 * 1024).vouchers


def groups(*items):
    return {p.name: p for p in discover(vouchers(*items), [], set()).ledgers}


def buy(n, party, head="Purchase Account", tax="Input IGST", net=1000.0):
    return voucher(guid=f"p{n}", vtype="Purchase", number=str(n), date="20250401", party=party,
                   lines=[line(party, -net * 1.05, party=True), line(head, net), line(tax, net * 0.05)])


def sell(n, party):
    return voucher(guid=f"s{n}", vtype="Sales", number=str(n), date="20250401", party=party,
                   lines=[line(party, 1000.0, party=True), line("Goods Sold", -1000.0)])


def pay(n, party):
    return voucher(guid=f"y{n}", vtype="Payment", number=str(n), date="20250402", lines=[line(party, 100.0), line("Cash", -100.0)])


def receive(n, party):
    return voucher(guid=f"r{n}", vtype="Receipt", number=str(n), date="20250402", lines=[line("Cash", 100.0), line(party, -100.0)])


def test_a_supplier_paid_more_often_than_billed_is_still_a_supplier():
    found = groups(buy(1, "Sample Mills"), *[pay(i, "Sample Mills") for i in range(2, 6)])
    assert found["Sample Mills"].group == G.CREDITOR and not found["Sample Mills"].unsure


def test_a_customer_who_paid_more_often_than_was_billed_is_still_a_customer():
    found = groups(sell(1, "Sample Stores"), *[receive(i, "Sample Stores") for i in range(2, 6)])
    assert found["Sample Stores"].group == G.DEBTOR and not found["Sample Stores"].unsure


def test_a_party_on_both_sides_takes_the_commoner_and_says_so():
    found = groups(buy(1, "Both Ways"), buy(2, "Both Ways"), sell(3, "Both Ways"))
    assert found["Both Ways"].group == G.CREDITOR and found["Both Ways"].unsure


def test_a_cash_sale_does_not_make_cash_a_customer():
    assert groups(sell(1, "Cash"))["Cash"].group == G.CASH


def test_a_purchase_head_named_after_its_tax_is_a_purchase_head():
    found = groups(buy(1, "Sample Mills", head="Purchase IGST", tax="IGST"))
    assert found["Purchase IGST"].group == G.PURCHASE and found["IGST"].group == G.DUTIES_AND_TAXES


@pytest.mark.parametrize("tax", ["Input IGST on Purchase", "IGST on Purchase", "IGST Payable on Sales"])
def test_a_tax_ledger_that_names_what_it_is_charged_on_is_still_the_tax(tax):
    assert groups(buy(1, "Sample Mills", tax=tax))[tax].group == G.DUTIES_AND_TAXES


def test_an_expense_named_after_its_tax_is_an_expense():
    freight = voucher(guid="j1", vtype="Journal", number="1", date="20250403",
                      lines=[line("Transport Expenses 5% IGST", 1000.0), line("IGST", 50.0), line("Sample Roadlines", -1050.0)])
    found = groups(freight)
    assert found["Transport Expenses 5% IGST"].group == G.INDIRECT_EXPENSE and found["IGST"].group == G.DUTIES_AND_TAXES


def test_the_bill_is_made_with_the_right_taxable_value_and_tax():
    items = vouchers(buy(1, "Sample Mills", head="Purchase IGST", tax="IGST"), *[pay(i, "Sample Mills") for i in range(2, 6)])
    chart = {normal_name(p.name): p.group for p in discover(items, [], set()).ledgers}
    plan = tp.plan_voucher(items[0], tp.Facts(groups=chart, bank_ledgers=frozenset()))
    assert (plan.bill.kind, plan.bill.taxable_paise, plan.bill.igst_paise) == ("PURCHASE", 100000, 5000)
