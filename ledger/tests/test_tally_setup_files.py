"""What the first Tally step learns from the files themselves: when the vouchers begin, the firm's own voucher types, overdraft accounts."""

import pytest

from banking.models import BankAccount
from ledger.tally_import import TallyImportError
from ledger.tally_setup import apply_setup, discover_files
from ledger.tally_vtypes import guess_voucher_type
from ledger.tests.tally_voucher_xml import vouchers_xml
from ledger.tests.test_tally_read import own
from ledger.tests.test_tally_voucher_import import (  # noqa: F401  (fixtures and helpers)
    client,
    firm,
    in_context,
    member,
    sale,
    senior,
)

pytestmark = pytest.mark.django_db


def test_each_vouchers_file_says_when_it_begins_and_what_its_own_types_are(firm, client, senior, in_context):
    data = vouchers_xml([sale("g1", "1", "20250502"), own("g2", "2", "20250415"), own("g3", "3", "20250601", "Adjustment Entry")])
    (entry,) = discover_files(client, senior, [("v.xml", data)])["files"]
    assert entry["date_from"] == "2025-04-15"
    assert entry["voucher_types"] == {"GST SALE": "sales", "Adjustment Entry": ""}


def test_ledgers_on_a_type_that_is_plainly_sales_are_grouped_as_a_sale_groups_them(firm, client, senior, in_context):
    found = discover_files(client, senior, [("v.xml", vouchers_xml([own("g1", "1", "20250401")]))])
    groups = {p["name"]: p["group"] for p in found["ledgers"]}
    assert (groups["Acme Traders"], groups["Sales"]) == ("DEBTOR", "SALES")


@pytest.mark.parametrize(
    "name, counts_as",
    [
        ("GST SALE", "sales"), ("Sales Return", "credit note"), ("Purchase Return", "debit note"), ("D/Note", "debit note"),
        ("Cash Payment", "payment"), ("Adjustment Entry", ""), ("Return Inward", ""),
        ("GST Sales Order", ""), ("Purchase Quotation", ""), ("Proforma Sales", ""),  # these leave nothing in the books, so a person says
    ],
)
def test_a_type_is_read_by_its_name_only_when_the_name_is_plain(name, counts_as):
    assert guess_voucher_type(name) == counts_as


OVERDRAFT = {"ledger": "Test Bank OD A/c 12345678", "bank_code": "TEST", "account_number": "12345678"}


@pytest.mark.parametrize("kind", ["LOAN", "BANK"])
def test_an_overdraft_in_tallys_own_group_opens_an_account(firm, client, senior, in_context, kind):
    done = apply_setup(client, senior, senior.user, ledgers=[{"name": OVERDRAFT["ledger"], "group": "BANK_OD"}], accounts=[{**OVERDRAFT, "kind": kind}])
    account = BankAccount.objects.get(client=client)
    assert done["accounts"] == 1 and account.ledger_name == OVERDRAFT["ledger"] and account.kind == kind


def test_an_account_on_a_ledger_that_is_no_bank_or_loan_is_still_refused(firm, client, senior, in_context):
    with pytest.raises(TallyImportError, match="does not fit"):
        apply_setup(client, senior, senior.user, ledgers=[{"name": OVERDRAFT["ledger"], "group": "SALES"}], accounts=[{**OVERDRAFT, "kind": "LOAN"}])
