"""A file whose balances do not follow says what is wrong with it: days printed twice, dates left out, a download the bank cut short."""

from __future__ import annotations

import datetime

import pytest

from banking.parsers import parse_statement
from banking.parsers.base import StatementGapsError, StatementParseError
from banking.parsers.explain import cut_short
from core.jobs import describe_failure, failure_result
from integrations.pdf.base import PdfDocument, PdfPage

HEADER = ["Date", "Narration", "Debit", "Credit", "Balance"]


def statement(start: datetime.date, days: int, opening: int) -> list[list[str]]:
    """One deposit a day, each of a different amount."""
    rows, balance = [], opening
    for n in range(days):
        day = start + datetime.timedelta(days=n)
        amount = 100 + day.toordinal() % 97
        balance += amount
        rows.append([f"{day:%d-%m-%Y}", f"DEPOSIT {n}", "", f"{amount}.00", f"{balance}.00"])
    return rows


def document(rows, text="SAMPLE BANK") -> PdfDocument:
    return PdfDocument(engine="t", page_count=1, pages=(PdfPage(page_number=1, text=text, tables=((tuple(HEADER), *map(tuple, rows)),)),))


APRIL = statement(datetime.date(2026, 4, 1), 30, 1000)


def refused(rows, text="SAMPLE BANK") -> StatementGapsError:
    with pytest.raises(StatementGapsError) as caught:
        parse_statement(document(rows, text))
    return caught.value


def test_a_day_two_joined_statements_share_is_named():
    exc = refused(APRIL[:20] + APRIL[17:])
    (problem,) = exc.problems
    assert problem["kind"] == "repeated"
    assert "3 transactions from 18-04-2026 to 20-04-2026 are in the file twice" in problem["message"]


def test_dates_left_out_are_named_with_the_balance_on_each_side():
    (problem,) = refused(APRIL[:10] + APRIL[20:]).problems
    assert problem["kind"] == "gap"
    assert "between 10-04-2026 and 21-04-2026" in problem["message"]


def test_every_place_is_listed_however_far_down_the_file():
    """The search for the columns stops at row 300; what it reports must not."""
    rows = statement(datetime.date(2025, 1, 1), 500, 1000)
    exc = refused(rows[:100] + rows[99:400] + rows[420:])
    assert [p["kind"] for p in exc.problems] == ["repeated", "gap"]


def test_the_failed_job_carries_the_list_and_its_own_code():
    exc = refused(APRIL[:20] + APRIL[17:])
    assert describe_failure(exc, "j", expected=True)[1] == "statement_rows_repeated_or_missing"
    assert failure_result(exc) == {"problems": exc.problems}
    assert failure_result(ValueError("x")) == {}


def test_a_lost_row_is_not_called_a_joined_file():
    rows = [["01-04-2026", *r[1:]] for r in APRIL]
    with pytest.raises(StatementParseError, match="closest reading breaks at transaction 11 .*1 of 28 steps do not follow") as caught:
        parse_statement(document(rows[:10] + rows[11:]))
    assert not isinstance(caught.value, StatementGapsError)


NOTE = "The number of transactions in this statement exceeds 150 entries. You can view the\nremaining transactions"


def test_a_statement_the_bank_cut_short_is_noticed():
    assert cut_short(f"Account Statement from 1 Nov 2026 to 30 Nov 2026\n{NOTE}") == [{"limit": 150, "from": "2026-11-01", "to": "2026-11-30"}]
    assert cut_short("Account Statement from 1 Nov 2026 to 30 Nov 2026") == []


def test_one_carried_on_by_the_next_statement_in_the_file_is_not():
    text = f"Statement from 1 Jul 2026 to 31 Jul 2026 {NOTE} Statement from 28 Jul 2026 to 31 Aug 2026"
    assert cut_short(text) == []


def test_the_cut_is_listed_with_the_other_problems():
    exc = refused(APRIL[:10] + APRIL[20:], f"Statement from 1 Apr 2026 to 30 Apr 2026 {NOTE}")
    assert [p["kind"] for p in exc.problems] == ["gap", "cut_short"]
