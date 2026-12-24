"""Several statements joined into one file, read one by one.

People join a year of downloads into a single PDF, and the parts overlap, or leave a month out. Read as one table that is refused, as it
should be: its balances do not follow. But each part is a statement in its own right and carries its own proof. So when the whole will
not read, the file is cut where a new statement begins and every part goes through the same readers and the same arithmetic. Nothing is
accepted here that would not have been accepted as a file of its own.

Parts that carry on from one another, or print the same days, are put together into one stretch and proved again as a whole. Parts that
do not are left as separate stretches, and what lies between them is a gap (``banking.coverage``). A cut is made only where the file itself
starts a new statement: a balance that breaks inside one means a row was misread, and that part is left out and named.
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass

from integrations.pdf.base import PdfDocument

from .base import ParsedStatement, StatementParseError
from .explain import is_cut_short, printed_period

#: More parts than this is not a year of statements.
MAX_SECTIONS = 60


@dataclass(frozen=True)
class JoinedRead:
    """What a joined file gave: the stretches that prove out, and the parts that could not be read."""

    parts: tuple[ParsedStatement, ...]
    unread: tuple[dict, ...] = ()
    #: Rows printed in more than one part, counted once.
    repeated: int = 0


def split(document: PdfDocument) -> list[PdfDocument]:
    """The file cut where each statement begins. One item when it is a single statement.

    A page begins a statement when it prints a period other than the current one, or prints one again after pages that did not (a bank
    that heads every page prints the same period on each, and that is one statement). Sheets of a workbook that print none are taken one
    by one.
    """
    starts: list[int] = []
    current, last_printed = None, False
    for index, page in enumerate(document.pages):
        period = printed_period(page.text)
        if period and (period != current or not last_printed):
            starts.append(index)
            current = period
        last_printed = period is not None
    if not starts and document.engine in ("xlsx", "xls"):
        starts = list(range(len(document.pages)))
    if len(starts) < 2 or len(starts) > MAX_SECTIONS:
        return [document]
    starts[0] = 0  # a cover page belongs to the first
    return [
        PdfDocument(engine=document.engine, page_count=end - start, pages=document.pages[start:end])
        for start, end in zip(starts, [*starts[1:], len(document.pages)], strict=True)
    ]


def read_joined(document: PdfDocument, parse) -> JoinedRead | None:
    """Read each statement in the file with ``parse``. ``None`` when it is not a joined file or no part of it can be read."""
    sections = split(document)
    if len(sections) < 2:
        return None

    read: list[ParsedStatement] = []
    unread: list[dict] = []
    first_page = 1
    number = ""
    for section in sections:
        pages = (first_page, first_page + section.page_count - 1)
        first_page = pages[1] + 1
        try:
            parsed = end_where_cut(parse(section), section.text)
        except StatementParseError as exc:
            unread.append({"pages": list(pages), "period": _iso(printed_period(section.text)), "message": str(exc)})
            continue
        if not parsed.transactions:
            continue
        # A part that does not print its account number belongs with the one before it.
        number = parsed.account_number or number
        read.append(dataclasses.replace(parsed, account_number=number))
    if not read:
        return None

    accounts: dict[tuple, list[ParsedStatement]] = {}
    for parsed in read:
        accounts.setdefault((re.sub(r"\W", "", parsed.account_number), parsed.kind), []).append(parsed)
    parts: list[ParsedStatement] = []
    repeated = 0
    for statements in accounts.values():
        stretches, twice = stitch(statements)
        parts += stretches
        repeated += twice
    return JoinedRead(tuple(parts), tuple(unread), repeated)


def _iso(period) -> list[str] | None:
    return [d.isoformat() for d in period] if period else None


def end_where_cut(parsed: ParsedStatement, text: str) -> ParsedStatement:
    """A statement the bank stopped at its entry limit covers the days to its last row, whatever period it prints at the top."""
    if parsed.transactions and is_cut_short(text) and parsed.transactions[-1].date < parsed.period_end:
        return dataclasses.replace(parsed, period_end=parsed.transactions[-1].date)
    return parsed


def row_key(row) -> tuple:
    """What makes two printed rows the same transaction. Not the narration: banks word it differently in a PDF and a sheet."""
    return row.date, row.debit_paise, row.credit_paise, row.balance_paise


def stitch(statements: list[ParsedStatement]) -> tuple[list[ParsedStatement], int]:
    """One account's statements put together wherever they meet to the paisa. Returns the stretches and how many rows were repeats."""
    ordered = sorted(statements, key=lambda s: (s.transactions[0].date, s.period_start, s.period_end))
    stretches = [ordered[0]]
    repeated = 0
    for following in ordered[1:]:
        shared = _shared_rows(stretches[-1], following)
        if shared is None:
            stretches.append(following)
            continue
        repeated += shared
        stretches[-1] = _joined(stretches[-1], following, following.transactions[shared:])
    return stretches, repeated


def _shared_rows(before: ParsedStatement, after: ParsedStatement) -> int | None:
    """How many of ``after``'s first rows are ``before``'s last (or all of them), or ``None`` when the two do not meet."""
    ours, theirs = [row_key(r) for r in before.transactions], [row_key(r) for r in after.transactions]
    if theirs[0] in ours:
        for at, key in enumerate(ours):
            if key != theirs[0]:
                continue
            tail = ours[at:]
            length = min(len(tail), len(theirs))
            if tail[:length] == theirs[:length]:
                return length
    if after.opening_balance_paise == before.closing_balance_paise and after.transactions[0].date >= before.transactions[-1].date:
        return 0
    return None


def _joined(before: ParsedStatement, after: ParsedStatement, more) -> ParsedStatement:
    rows = [*before.transactions, *more]
    return dataclasses.replace(
        before,
        transactions=tuple(dataclasses.replace(row, row_number=n) for n, row in enumerate(rows, start=1)),
        period_end=max(before.period_end, after.period_end),
        closing_balance_paise=rows[-1].balance_paise,
        account_number=before.account_number or after.account_number,
        ifsc=before.ifsc or after.ifsc,
        account_holder=before.account_holder or after.account_holder,
        # Each part's own footer totals were checked when it was read; they say nothing about the whole.
        stated_total_debit_paise=None,
        stated_total_credit_paise=None,
    )
