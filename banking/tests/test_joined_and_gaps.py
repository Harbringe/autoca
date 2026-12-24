"""Files holding several statements, and the periods missing between them. All figures and names are invented."""

from __future__ import annotations

import datetime
import types

import pytest

from banking.coverage import coverage
from banking.ingest import (
    FileRead,
    StatementConflictError,
    confirm_opening_balance,
    ingest_statement,
    opening_to_confirm,
)
from banking.models import Statement, StatementTransaction
from banking.parsers.base import ParsedStatement, ParsedTransaction, StatementParseError
from banking.parsers.sections import read_joined, split, stitch
from banking.removal import remove_statement
from classify.engine import classify_statement, review
from classify.models import LedgerAccount, TransactionClassification
from classify.seeds import contra_ledger_for, seed_client
from core.db.session import firm_context
from core.models import Role
from core.provisioning import add_member, create_client, create_firm, create_user
from documents.models import Document, PipelineTier
from integrations.pdf.base import PdfDocument, PdfPage
from ledger.approval import NotApprovableError, approve
from ledger.books import StatementMissingError, _require_ready
from ledger.close import close_report
from ledger.reconciliation import check_balance
from ledger.reports import trial_balance


def d(day, month, year=2026):
    return datetime.date(year, month, day)


def made(start, end, opening, moves, number="900000000000001", word="PAYMENT", **more):
    """A statement whose rows are ``(date, paise in or out)``."""
    rows, running = [], opening
    for n, (day, paise) in enumerate(moves, start=1):
        running += paise
        rows.append(
            ParsedTransaction(row_number=n, date=day, narration=f"{word} {day:%d%m} {abs(paise)}", debit_paise=max(0, -paise), credit_paise=max(0, paise), balance_paise=running)
        )
    return ParsedStatement(
        bank_code="AXIS", account_number=number, period_start=start, period_end=end, opening_balance_paise=opening,
        closing_balance_paise=running, transactions=tuple(rows), **more,
    )


APRIL = made(d(1, 4), d(30, 4), 1000, [(d(2, 4), 500), (d(20, 4), -200), (d(30, 4), -100), (d(30, 4), 40)])  # closes at 1240
MAY = made(d(30, 4), d(31, 5), 1300, [(d(30, 4), -100), (d(30, 4), 40), (d(9, 5), 260)])  # repeats 30 April, closes at 1500
JULY = made(d(1, 7), d(31, 7), 1900, [(d(3, 7), 100), (d(30, 7), -50)])  # June is missing, closes at 1950
JUNE = made(d(1, 6), d(30, 6), 1500, [(d(5, 6), 700), (d(25, 6), -300)])  # closes at 1900
MAY_TO_JULY = made(d(1, 5), d(31, 7), 1240, [(d(9, 5), 260), (d(5, 6), 700), (d(25, 6), -300), (d(3, 7), 100), (d(30, 7), -50)], word="NEFT")
LAST_YEAR = made(d(1, 4, 2025), d(31, 3), 100, [(d(5, 5, 2025), 1000), (d(3, 3), -100)])  # closes at 1000


# -- cutting and joining -------------------------------------------------------


def doc(*texts):
    return PdfDocument(engine="t", page_count=len(texts), pages=tuple(PdfPage(page_number=n, text=t, tables=()) for n, t in enumerate(texts, 1)))


def test_a_file_is_cut_where_a_new_period_begins():
    joined = doc("Statement from 01/04/2026 to 30/04/2026", "more", "Statement from 01/05/2026 to 31/05/2026", "more", "more")
    assert [s.page_count for s in split(joined)] == [2, 3]


def test_a_statement_that_prints_its_period_on_every_page_is_one():
    assert len(split(doc(*["Statement from 01/04/2026 to 30/04/2026"] * 4))) == 1


def test_overlaps_are_counted_once_and_a_gap_is_left_open():
    parts, repeated = stitch([JULY, MAY, APRIL])  # out of order in the file
    assert [(p.period_start, p.period_end, len(p.transactions)) for p in parts] == [(d(1, 4), d(31, 5), 5), (d(1, 7), d(31, 7), 2)]
    assert repeated == 2 and parts[0].closing_balance_paise == 1500


def test_the_same_statement_twice_is_one():
    parts, repeated = stitch([APRIL, APRIL])
    assert len(parts) == 1 and len(parts[0].transactions) == 4 and repeated == 4


def test_an_unreadable_part_is_named_and_the_rest_is_kept():
    joined = doc("from 01/04/2026 to 30/04/2026", "from 01/05/2026 to 31/05/2026", "from 01/07/2026 to 31/07/2026")

    def parse(section):
        if "05/2026" in section.text:
            raise StatementParseError("Row 3 does not add up.")
        return APRIL if "04/2026" in section.text else JULY

    read = read_joined(joined, parse)
    assert len(read.parts) == 2
    assert read.unread == ({"pages": [2, 2], "period": ["2026-05-01", "2026-05-31"], "message": "Row 3 does not add up."},)


def test_two_accounts_in_one_file_stay_apart():
    other = made(d(1, 5), d(31, 5), 1240, [(d(9, 5), 10)], number="900000000000002")
    joined = doc("from 01/04/2026 to 30/04/2026", "from 01/05/2026 to 31/05/2026")
    read = read_joined(joined, lambda s: APRIL if "04/2026" in s.text else other)
    assert {p.account_number for p in read.parts} == {"900000000000001", "900000000000002"}


# -- on file ---------------------------------------------------------------------


@pytest.fixture
def client(db, fixture_adapters):
    firm = create_firm("Joined Files Firm")
    made_client = create_client(firm, "Test Client", d(1, 4))
    with firm_context(firm.pk):
        seed_client(made_client)
        yield made_client


def load(client, *parts, name="a.pdf"):
    read = FileRead(
        loaded=types.SimpleNamespace(extension="pdf", content_type="application/pdf"), document=doc("x"), parsed=parts[0],
        parser=types.SimpleNamespace(version=1), tier=PipelineTier.TEXT_LAYER, parts=parts if len(parts) > 1 else (),
    )
    return ingest_statement(client=client, data=name.encode(), filename=name, read=read)


def rows_on_file():
    return StatementTransaction.objects.count()


def test_a_joined_file_is_loaded_with_its_gap_and_a_later_upload_fills_it(client):
    first = stitch([APRIL, MAY, JULY])[0]
    result = load(client, *first)
    account = result.bank_account
    assert len(result.statements) == 2 and result.rows_created == 7
    (gap,) = coverage(account).gaps
    assert (gap.after, gap.before, gap.from_paise, gap.to_paise) == (d(31, 5), d(1, 7), 1500, 1900)

    # The fill covers May to July and words its rows differently, as a bank's Excel sheet does.
    filled = load(client, MAY_TO_JULY, name="b.pdf")
    assert (filled.rows_created, filled.rows_already_present) == (2, 3)
    cover = coverage(account)
    assert not cover.gaps and len(cover.spans) == 1 and cover.spans[0].complete
    assert rows_on_file() == 9


def test_the_same_file_again_changes_nothing(client):
    parts = stitch([APRIL, JULY])[0]
    load(client, *parts)
    again = load(client, *parts)
    assert not again.is_new and again.rows_already_present == 6 and rows_on_file() == 6


def test_removing_one_part_leaves_the_other_and_sending_the_file_again_puts_it_back(client):
    parts = stitch([APRIL, JULY])[0]
    first, second = load(client, *parts).statements
    remove_statement(first, actor=None)
    assert Statement.objects.get() == second and Document.objects.count() == 1 and rows_on_file() == 2
    back = load(client, *parts)
    assert back.is_new and back.rows_created == 4 and rows_on_file() == 6 and Statement.objects.count() == 2
    for statement in Statement.objects.all():
        remove_statement(statement, actor=None)
    assert Document.objects.count() == 0


def test_removing_a_statement_leaves_the_rows_another_one_prints(client):
    held = load(client, APRIL).statement
    later = load(client, MAY, name="b.pdf").statement  # shares 30 April
    remove_statement(held, actor=None)
    assert rows_on_file() == 3 and set(StatementTransaction.objects.values_list("statement", flat=True)) == {later.pk}
    assert coverage(later.bank_account).spans[0].complete


def test_days_that_disagree_are_refused(client):
    load(client, MAY_TO_JULY)
    other = made(d(1, 6), d(30, 6), 1500, [(d(5, 6), 650), (d(25, 6), -250)])
    with pytest.raises(StatementConflictError, match="05-06-2026"):
        load(client, other, name="b.pdf")
    assert rows_on_file() == 5


def test_two_real_payments_alike_on_one_day_are_both_kept(client):
    twice = made(d(1, 4), d(30, 4), 1000, [(d(2, 4), -100), (d(2, 4), 100), (d(2, 4), -100)])
    assert load(client, twice).rows_created == 3
    reworded = made(d(1, 4), d(30, 4), 1000, [(d(2, 4), -100), (d(2, 4), 100), (d(2, 4), -100)], word="UPI")
    assert load(client, reworded, name="b.pdf").rows_created == 0


def test_an_earlier_year_asks_for_the_opening_to_move(client):
    account = load(client, APRIL).bank_account
    confirm_opening_balance(account, balance_paise=1000, as_of=d(1, 4))
    assert opening_to_confirm(account) is None

    result = load(client, LAST_YEAR, name="last-year.pdf")
    account.refresh_from_db()
    assert result.needs_opening_confirmation
    assert opening_to_confirm(account) == {"as_of": d(1, 4, 2025), "balance_paise": 100}
    assert len(coverage(account).spans) == 1
    confirm_opening_balance(account, balance_paise=100, as_of=d(1, 4, 2025))
    assert opening_to_confirm(account) is None


def test_an_opening_nobody_confirmed_moves_back_by_itself_and_the_earlier_rows_can_be_posted(client):
    account = load(client, APRIL).bank_account
    assert (account.opening_as_of, account.opening_balance_paise) == (d(1, 4), 1000) and opening_to_confirm(account) is None

    result = load(client, LAST_YEAR, name="last-year.pdf")
    account.refresh_from_db()
    assert (account.opening_as_of, account.opening_balance_paise) == (d(1, 4, 2025), 100) and opening_to_confirm(account) is None
    earliest = result.statement.transactions.order_by("value_date").first()
    assert earliest.value_date >= account.opening_as_of  # ledger.approval holds back only rows dated before the opening


def test_an_earlier_year_that_does_not_meet_leaves_the_opening_alone(client):
    account = load(client, APRIL).bank_account
    confirm_opening_balance(account, balance_paise=1000, as_of=d(1, 4))
    load(client, made(d(1, 4, 2025), d(28, 2), 100, [(d(5, 5, 2025), 1000)]), name="to-february.pdf")
    account.refresh_from_db()
    assert opening_to_confirm(account) is None and len(coverage(account).gaps) == 1


# -- in the books ----------------------------------------------------------------


def post_everything(client, membership):
    ledger = LedgerAccount.objects.get(client=client, name="Bank Charges")
    for row in TransactionClassification.objects.filter(transaction__journal_entries__isnull=True):
        approve(review(row, ledger, learn=False)[0], membership=membership)


@pytest.fixture
def senior(client):
    return add_member(client.firm, create_user("senior@example.com", "correct-horse-battery"), Role.SENIOR_CA)


def test_the_books_follow_the_bank_across_a_fill_and_an_earlier_year(client, senior):
    result = load(client, *stitch([APRIL, MAY, JULY])[0])
    account = result.bank_account
    for s in result.statements:
        classify_statement(s)
    confirm_opening_balance(account, balance_paise=1000, as_of=d(1, 4))
    post_everything(client, senior)

    # Before the gap it agrees and can be closed; after it, it cannot, and the reason is the missing month.
    assert check_balance(account, d(31, 5)).matches
    assert "for 01-06-2026 to 30-06-2026" in check_balance(account, d(31, 7)).explain()
    _require_ready(client, d(31, 5), None)
    for through in (d(15, 6), d(31, 7)):
        with pytest.raises(StatementMissingError, match="01-06-2026"):
            _require_ready(client, through, None)
    assert any(c.name.startswith("gap_") and not c.ok for c in close_report(client, through=d(15, 6)).checks)

    classify_statement(load(client, MAY_TO_JULY, name="b.pdf").statement)
    post_everything(client, senior)
    for day, paise in ((d(20, 4), 1300), (d(31, 5), 1500), (d(5, 6), 2200), (d(30, 6), 1900), (d(4, 7), 2000), (d(31, 7), 1950)):
        check = check_balance(account, day)
        assert (check.statement_balance_paise, check.ledger_balance_paise) == (paise, paise), day
    _require_ready(client, d(31, 7), None)

    # Last year arrives: its rows wait until the opening moves, then everything agrees from the start.
    classify_statement(load(client, LAST_YEAR, name="last-year.pdf").statement)
    with pytest.raises(NotApprovableError, match="opening balance"):
        post_everything(client, senior)
    account.refresh_from_db()
    confirm_opening_balance(account, balance_paise=100, as_of=d(1, 4, 2025))
    post_everything(client, senior)
    account.refresh_from_db()
    for day, paise in ((d(5, 5, 2025), 1100), (d(31, 3), 1000), (d(31, 7), 1950)):
        assert check_balance(account, day).matches and check_balance(account, day).statement_balance_paise == paise


def test_a_transfer_from_before_the_other_accounts_opening_is_not_counted_on_top_of_it(client, senior):
    """Last year arrives for one account only. A transfer in it to the client's other account is already inside that one's opening."""
    second = made(d(1, 4), d(30, 4), 7000, [(d(4, 4), 10), (d(5, 4), 10), (d(6, 4), 10)], number="900000000000002")
    first, other = load(client, APRIL).bank_account, load(client, second, name="b.pdf").bank_account
    confirm_opening_balance(first, balance_paise=1000, as_of=d(1, 4))
    confirm_opening_balance(other, balance_paise=7000, as_of=d(1, 4))
    result = load(client, LAST_YEAR, name="last-year.pdf")
    first.refresh_from_db()
    confirm_opening_balance(first, balance_paise=100, as_of=d(1, 4, 2025))
    classify_statement(result.statement)
    transfer = TransactionClassification.objects.get(transaction__statement=result.statement, transaction__debit_paise=100)
    approve(review(transfer, contra_ledger_for(other), learn=False)[0], membership=senior)

    check = check_balance(other, d(3, 4))
    assert (check.ledger_balance_paise, check.statement_balance_paise) == (7000, 7000)
    books = trial_balance(client, 2026)
    shown = {row.name: row.opening_paise + row.debit_paise - row.credit_paise for row in books.rows}
    assert shown[other.ledger_name] == 7000 and books.balances
    # The year the transfer was made in still shows it.
    assert {row.name: row.debit_paise for row in trial_balance(client, 2025).rows}[other.ledger_name] == 100
