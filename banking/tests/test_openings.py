"""Openings that fill themselves in, are never counted twice, and carry from one year into the next."""

import datetime

import pytest

from banking import openings
from banking.accounts import merge_account
from banking.ingest import _account_for, confirm_opening_balance
from banking.models import AccountKind, BankAccount
from banking.parsers.base import ParsedStatement, StatementParseError
from banking.removal import remove_statement
from banking.tests.support import ingest_fixture_statement
from classify.models import LedgerAccount
from classify.models import LedgerGroup as G
from classify.seeds import contra_ledger_for
from core.db.session import firm_context
from core.models import Client, User
from core.provisioning import create_client, create_firm
from ledger.models import LedgerOpening
from ledger.reconciliation import ledger_balance
from ledger.reports import trial_balance
from ledger.tests.support import make_ledger, post

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

OPENS = 1_24_189_43  # what the fixture statement (from 01-04-2025) opens at
START = datetime.date(2025, 4, 1)
LAST_YEAR = datetime.date(2024, 6, 10)


@pytest.fixture
def client():
    client = create_client(create_firm("Openings Test Firm"), "Openings Client", datetime.date(2024, 4, 1))
    with firm_context(client.firm_id):
        yield client


def earlier_entry(client, account_ledger, paise, date=LAST_YEAR):
    """Money received into the bank last year."""
    return post(client, date, account_ledger, make_ledger(client, "Goods Sold", G.SALES), paise)


def row(client, year, name):
    report = trial_balance(client, year)
    assert report.total_debit_paise == report.total_credit_paise
    return next((r for r in report.rows if r.name == name), None)


def account_with_history(client, paise):
    """An account the books already know from last year, before its first statement arrives."""
    account = BankAccount(firm_id=client.firm_id, client=client, bank_code="AXIS", ledger_name="Main Bank")
    account.set_account_number("900000000000001")
    account.save()
    earlier_entry(client, contra_ledger_for(account), paise)
    return account


def test_the_first_statement_fills_the_opening_in_and_asks_for_a_look(client):
    result = ingest_fixture_statement(client)
    account = BankAccount.objects.get()
    assert (account.opening_balance_paise, account.opening_as_of, account.opening_basis) == (OPENS, START, "STATEMENT")
    assert result.needs_opening_confirmation and result.opening.status == "CALCULATED" and result.opening.worked_back_paise is None


def test_an_opening_dated_after_last_years_entries_is_not_added_on_top_of_them(client):
    account = account_with_history(client, 1_00_000_00)
    confirm_opening_balance(account, balance_paise=OPENS, as_of=START)
    assert ledger_balance(account, START) == OPENS
    assert row(client, 2025, "Main Bank").opening_paise == OPENS
    assert row(client, 2025, "Main Bank").net_paise == OPENS


def test_last_years_opening_is_worked_back_from_the_statement(client):
    account = account_with_history(client, 1_00_000_00)
    result = ingest_fixture_statement(client)
    assert result.bank_account == account
    assert (result.opening.worked_back_paise, result.opening.worked_back_as_of) == (24_189_43, datetime.date(2024, 4, 1))
    assert "calculated" in result.opening.message
    account.refresh_from_db()
    last = row(client, 2024, "Main Bank")
    assert (last.opening_paise, last.net_paise) == (24_189_43, OPENS)
    assert ledger_balance(account, datetime.date(2025, 3, 31)) == OPENS
    # More of last year posted later moves what it began with, never what this year opens at.
    earlier_entry(client, contra_ledger_for(account), 4_000_00)
    assert row(client, 2024, "Main Bank").opening_paise == 20_189_43
    assert row(client, 2025, "Main Bank").opening_paise == OPENS


def test_last_years_closing_carries_into_the_new_year_and_is_compared(client):
    account = account_with_history(client, 1_00_000_00)
    confirm_opening_balance(account, balance_paise=24_189_43, as_of=datetime.date(2024, 4, 1))
    result = ingest_fixture_statement(client)
    account.refresh_from_db()
    assert (account.opening_balance_paise, account.opening_basis) == (24_189_43, "")
    assert (result.opening.status, result.opening.books_paise, result.opening.closing_on) == ("MATCHES", OPENS, datetime.date(2025, 3, 31))
    assert not result.needs_opening_confirmation


def test_a_closing_that_does_not_meet_the_statement_is_said(client):
    account = account_with_history(client, 1_00_000_00)
    confirm_opening_balance(account, balance_paise=20_000_00, as_of=datetime.date(2024, 4, 1))
    opening = ingest_fixture_statement(client).opening
    assert (opening.status, opening.books_paise) == ("DIFFERS", 1_20_000_00)
    assert "4,189.43" in opening.message


def test_tallys_own_opening_is_used_before_the_statements(client):
    account = account_with_history(client, 1_00_000_00)
    LedgerOpening.objects.create(firm_id=client.firm_id, client=client, ledger=contra_ledger_for(account), financial_year=2024, signed_paise=24_189_43)
    assert ingest_fixture_statement(client).opening.status == "MATCHES"
    account.refresh_from_db()
    assert (account.opening_balance_paise, account.opening_as_of, account.opening_basis) == (24_189_43, datetime.date(2024, 4, 1), "TALLY")
    assert row(client, 2024, "Main Bank").opening_paise == 24_189_43


def test_a_confirmed_opening_is_never_filled_over(client):
    account = account_with_history(client, 1_00_000_00)
    confirm_opening_balance(account, balance_paise=5_00, as_of=START)
    ingest_fixture_statement(client)
    account.refresh_from_db()
    assert (account.opening_balance_paise, account.opening_basis) == (5_00, "")


def test_removing_the_statement_takes_the_opening_it_filled_in_back(client):
    result = ingest_fixture_statement(client)
    user = User.objects.create_user(email="openings@example.test", password="correct-horse-battery")
    remove_statement(result.statement, actor=user)
    account = BankAccount.objects.get()
    assert not account.has_opening_balance and account.opening_basis == "" and account.opening_as_of is None


def test_signed_off_books_do_not_move_and_the_upload_still_succeeds(client):
    account = account_with_history(client, 1_00_000_00)
    Client.objects.filter(pk=client.pk).update(signed_off_through=datetime.date(2025, 3, 31))
    before = row(client, 2024, "Main Bank")
    ingest_fixture_statement(client)
    account.refresh_from_db()
    assert account.opening_balance_paise == OPENS and not account.opening_reaches_back
    assert row(client, 2024, "Main Bank") == before


def test_a_sign_off_covering_the_statement_leaves_the_opening_for_a_person(client):
    Client.objects.filter(pk=client.pk).update(signed_off_through=datetime.date(2025, 4, 30))
    result = ingest_fixture_statement(client)
    assert result.opening.status == "UNKNOWN" and not BankAccount.objects.get().has_opening_balance


def test_a_loans_opening_is_owed_in_the_trial_balance_too(client):
    loan = BankAccount(firm_id=client.firm_id, client=client, bank_code="KVB", kind=AccountKind.LOAN, ledger_name="Term Loan")
    loan.set_account_number("0601")
    loan.save()
    confirm_opening_balance(loan, balance_paise=5_000_00, as_of=START)
    contra_ledger_for(loan)
    assert ledger_balance(loan, START) == 5_000_00
    assert row(client, 2025, "Term Loan").opening_paise == -5_000_00


def parsed(kind="BANK", number="11112222333"):
    return ParsedStatement(
        bank_code="SBI", account_number=number, account_holder="", ifsc="", period_start=START, period_end=START,
        opening_balance_paise=-9_000_00, closing_balance_paise=-9_000_00, transactions=(), kind=kind,
    )


@pytest.mark.parametrize("name, joins", [("SBI CC A/c 11112222333", True), ("Home Loan 11112222333", False)])
def test_a_cash_credit_set_up_from_tally_joins_its_bank_statement(client, name, joins):
    LedgerAccount.objects.create(firm_id=client.firm_id, client=client, name=name, group=G.LOAN)
    loan = BankAccount(firm_id=client.firm_id, client=client, bank_code="SBI", kind=AccountKind.LOAN, ledger_name=name)
    loan.set_account_number("11112222333")
    loan.opening_balance_paise, loan.opening_as_of = 9_000_00, START
    loan.save()
    if not joins:
        with pytest.raises(StatementParseError):
            _account_for(client, parsed())
        return
    account = _account_for(client, parsed())
    assert (account.pk, account.kind, account.opening_balance_paise, account.ledger_name) == (loan.pk, "BANK", -9_000_00, name)


def test_merging_keeps_the_confirmed_opening_over_a_filled_in_one(client):
    target = ingest_fixture_statement(client).bank_account
    source = BankAccount(firm_id=client.firm_id, client=client, bank_code="AXIS", ledger_name="Duplicate")
    source.set_account_number("XXXX0001")
    source.opening_balance_paise, source.opening_as_of = 24_189_43, datetime.date(2024, 4, 1)
    source.save()
    merge_account(source, target, actor=User.objects.create_user(email="merge@example.test", password="correct-horse-battery"))
    target.refresh_from_db()
    assert (target.opening_balance_paise, target.opening_basis) == (24_189_43, "")
    assert openings.refresh(target) is False
