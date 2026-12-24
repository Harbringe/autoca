"""Which days of a bank account are on file, and what is missing between them.

Nothing is stored: the answer is worked out from the statements each time, so a gap closes by itself when the statement that fills it is
uploaded, and opens again if that statement is removed. Two statements meet when they share days or when one opens at the balance the
other closed at. Where they do not, something is missing, and the two balances say how much it must come to.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass, field

from django.db.models import Sum

from banking.models import BankAccount, Statement, StatementTransaction
from documents.models import DocumentKind


@dataclass
class Span:
    """Days with no gap in them."""

    start: datetime.date
    end: datetime.date
    opening_paise: int
    closing_paise: int
    statements: list = field(default_factory=list)
    #: What the rows on file for these statements add up to, as a change in the printed balance.
    movement: int = 0

    @property
    def complete(self) -> bool:
        """The rows on file take the opening to the closing. They stop doing so when a statement that held rows another one also
        printed is removed: those rows were kept once, and went with it."""
        return self.opening_paise + self.movement == self.closing_paise


@dataclass(frozen=True)
class Gap:
    after: datetime.date
    before: datetime.date
    from_paise: int
    to_paise: int

    @property
    def movement_paise(self) -> int:
        return self.to_paise - self.from_paise


@dataclass
class Coverage:
    spans: list[Span] = field(default_factory=list)
    gaps: list[Gap] = field(default_factory=list)

    def span_on(self, day: datetime.date) -> Span | None:
        return next((s for s in reversed(self.spans) if s.start <= day <= s.end), None)


def coverage_of(accounts) -> dict:
    """``{account id: Coverage}``. Two queries, however many accounts. A Tally import's own rows are not a bank statement and are left out."""
    accounts = list(accounts)
    out = {a.pk: Coverage() for a in accounts}
    if not accounts:
        return out
    firm_id = accounts[0].firm_id
    statements = list(
        Statement.objects.filter(firm_id=firm_id, bank_account__in=[a.pk for a in accounts])
        .exclude(document__kind=DocumentKind.TALLY_EXPORT)
        .order_by("period_start", "-period_end", "created_at")
    )
    moved = {
        row["statement"]: (row["credit"] or 0) - (row["debit"] or 0)
        for row in StatementTransaction.objects.filter(firm_id=firm_id, bank_account__in=[a.pk for a in accounts])
        .order_by()
        .values("statement")
        .annotate(credit=Sum("credit_paise"), debit=Sum("debit_paise"))
    }
    by_account = defaultdict(list)
    for s in statements:
        by_account[s.bank_account_id].append(s)
    for account in accounts:
        sign = -1 if account.is_liability else 1
        out[account.pk] = _cover([(s, sign * moved.get(s.pk, 0)) for s in by_account[account.pk]])
    return out


def coverage(account: BankAccount) -> Coverage:
    return coverage_of([account])[account.pk]


def _cover(statements) -> Coverage:
    found = Coverage()
    for s, movement in statements:
        alone = Span(s.period_start, s.period_end, s.opening_balance_paise, s.closing_balance_paise, [s.pk], movement)
        if not found.spans:
            found.spans.append(alone)
            continue
        span = found.spans[-1]
        together = _merge(span, alone)
        if s.period_start < span.end or s.opening_balance_paise == span.closing_paise or (s.period_start == span.end and together.complete):
            found.spans[-1] = together
            continue
        found.gaps.append(Gap(span.end, s.period_start, span.closing_paise, s.opening_balance_paise))
        found.spans.append(alone)
    return found


def _merge(a: Span, b: Span) -> Span:
    """``b`` starts on or after ``a`` does. Where both start or end on the same day, one may hold only part of that day: the balance
    the rows bear out is the one that is right."""
    merged = Span(a.start, max(a.end, b.end), a.opening_paise, b.closing_paise if b.end > a.end else a.closing_paise,
                  [*a.statements, *b.statements], a.movement + b.movement)
    openings = [a.opening_paise, b.opening_paise] if a.start == b.start else [a.opening_paise]
    closings = [a.closing_paise, b.closing_paise] if a.end == b.end else [merged.closing_paise]
    for opening in openings:
        for closing in closings:
            if opening + merged.movement == closing:
                merged.opening_paise, merged.closing_paise = opening, closing
                return merged
    return merged


def balance_on(span: Span, account: BankAccount, day: datetime.date) -> int:
    """The bank's balance at the end of ``day``, from every row of the span up to it, whichever statement each row was kept with."""
    totals = StatementTransaction.objects.filter(
        firm_id=account.firm_id, statement__in=span.statements, value_date__lte=day
    ).aggregate(credit=Sum("credit_paise"), debit=Sum("debit_paise"))
    moved = (totals["credit"] or 0) - (totals["debit"] or 0)
    return span.opening_paise + (-moved if account.is_liability else moved)
