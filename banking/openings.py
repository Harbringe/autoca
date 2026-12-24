"""Where an account's books start: filled in from what is already known, and checked against what the books say.

An opening is an *anchor*: the balance just before the first entry of its date. Everything else is worked out from it. Movement the
books hold from before that date (last year's vouchers imported from Tally, say) is already inside the figure, so it is never added on
top; and the balance the earlier year must have begun with is the anchor less that movement. Only the anchor is stored, so posting more
of the earlier year, or taking an import back, can never leave a stale figure behind.

``opening_basis`` says who gave the anchor. Blank means a person (or Tally's own ledger list) did. Anything else means it was filled in
here, may be filled in again when better evidence arrives, and gives way to a real one.

Signs: ``opening_balance_paise`` is as a statement prints it, so on a loan or a card it is what is *owed*. The ledger is debit-positive.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass

from django.db.models import Min, Q, Sum

from banking.models import BankAccount, OpeningBasis, Statement
from core.fy import financial_year, fy_bounds
from core.money import format_inr
from documents.models import DocumentKind


def ledger_sign(account: BankAccount) -> int:
    """Turns a balance as printed into the ledger's debit-positive one, and back."""
    return -1 if account.is_liability else 1


def _lines(account: BankAccount):
    from ledger.models import JournalLine

    return JournalLine.objects.filter(
        firm_id=account.firm_id, entry__client_id=account.client_id, ledger_account__name=account.ledger_name
    )


def carried_openings(client, accounts) -> dict:
    """``{account pk: paise}``, ledger-signed: each opening less the movement the books hold from before its date. One query."""
    from ledger.models import JournalLine

    accounts = [a for a in accounts if a.has_opening_balance]
    if not accounts:
        return {}
    before = JournalLine.objects.filter(
        firm_id=client.firm_id, entry__client=client, ledger_account__name__in={a.ledger_name for a in accounts}
    ).aggregate(
        **{
            f"a{i}": Sum("signed_paise", filter=Q(ledger_account__name=a.ledger_name, entry__entry_date__lt=a.opening_as_of))
            for i, a in enumerate(accounts)
        }
    )
    return {a.pk: ledger_sign(a) * a.opening_balance_paise - (before[f"a{i}"] or 0) for i, a in enumerate(accounts)}


# ---------------------------------------------------------------------------
# Filling it in
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Suggestion:
    balance_paise: int
    as_of: datetime.date
    basis: str


def first_statement(account: BankAccount) -> Statement | None:
    return (
        Statement.objects.filter(firm_id=account.firm_id, bank_account=account)
        .exclude(document__kind=DocumentKind.TALLY_EXPORT)
        .order_by("period_start", "created_at")
        .first()
    )


def suggest(account: BankAccount) -> Suggestion | None:
    """The best evidence for this account's opening: Tally's own figure for its ledger, else what the first statement opens at."""
    from ledger.models import LedgerOpening

    imported = (
        LedgerOpening.objects.filter(firm_id=account.firm_id, client_id=account.client_id, ledger__name=account.ledger_name)
        .order_by("financial_year")
        .first()
    )
    if imported is not None:
        return Suggestion(ledger_sign(account) * imported.signed_paise, fy_bounds(imported.financial_year)[0], OpeningBasis.TALLY)
    statement = first_statement(account)
    if statement is not None:
        return Suggestion(statement.opening_balance_paise, statement.period_start, OpeningBasis.STATEMENT)
    return None


def reaches_back(account: BankAccount) -> bool:
    """Whether the opening may also say what earlier years began with: not when a signed-off period would change under its signature."""
    from ledger import editing

    through = editing.locked_through(account.client_id)
    return through is None or not _lines(account).filter(entry__entry_date__lte=through).exists()


def refresh(account: BankAccount) -> bool:
    """Fill the opening in, or fill it again, from the best evidence there is. Never touches one a person confirmed, never fails.

    Dates inside a signed-off period are left as they are: only a person who may reopen the books changes those.
    """
    from ledger import editing

    if account.has_opening_balance and not account.opening_basis:
        return False
    found = suggest(account)
    new = (found.balance_paise, found.as_of, found.basis) if found else (None, None, "")
    if new == (account.opening_balance_paise, account.opening_as_of, account.opening_basis):
        return False
    through = editing.locked_through(account.client_id)
    if through is not None and any(d <= through for d in (new[1], account.opening_as_of) if d is not None):
        return False
    account.opening_balance_paise, account.opening_as_of, account.opening_basis = new
    account.opening_reaches_back = found is not None and reaches_back(account)
    account.save(update_fields=["opening_balance_paise", "opening_as_of", "opening_basis", "opening_reaches_back"])
    return True


# ---------------------------------------------------------------------------
# Checking it
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OpeningCheck:
    """A statement's opening beside what the books held at the close of the day before, in the statement's own signs."""

    #: MATCHES or DIFFERS when the books know the figure for themselves; CALCULATED when it came from this very statement, so agreeing
    #: proves nothing; WAITING while earlier rows are not posted; UNKNOWN with no opening at all.
    status: str
    closing_on: datetime.date
    books_paise: int | None
    statement_paise: int
    #: What the books must have begun with, worked back through the earlier entries. Only when there are some.
    worked_back_paise: int | None = None
    worked_back_as_of: datetime.date | None = None

    @property
    def message(self) -> str:
        opens = format_inr(self.statement_paise)
        if self.status == "MATCHES":
            return f"The books closed at {format_inr(self.books_paise)} on {self.closing_on:%d-%m-%Y}, and the statement opens at the same figure."
        if self.status == "DIFFERS":
            return (
                f"The books closed at {format_inr(self.books_paise)} on {self.closing_on:%d-%m-%Y}, but the statement opens at {opens}: a "
                f"difference of {format_inr(abs(self.books_paise - self.statement_paise))}."
            )
        if self.status == "WAITING":
            return f"Entries up to {self.closing_on:%d-%m-%Y} are still waiting to be posted, so the books cannot be compared yet."
        if self.status == "UNKNOWN":
            return "This account has no opening balance yet."
        if self.worked_back_paise is None:
            return f"Filled in from the statement, which opens at {opens}."
        return (
            f"Filled in from the statement, which opens at {opens}. Going back through the entries already in the books, the account must "
            f"have begun with {format_inr(self.worked_back_paise)} on {self.worked_back_as_of:%d-%m-%Y}. This is calculated, so it always "
            f"agrees: compare it with the earlier year's own statement or Tally to be sure no entry is missing."
        )


def check(account: BankAccount, statement: Statement) -> OpeningCheck:
    from ledger.reconciliation import _unapproved_up_to, ledger_balance

    day_before = statement.period_start - datetime.timedelta(days=1)
    printed = statement.opening_balance_paise
    if not account.has_opening_balance:
        return OpeningCheck("UNKNOWN", day_before, None, printed)
    if account.opening_basis == OpeningBasis.STATEMENT and account.opening_as_of == statement.period_start:
        first = _lines(account).filter(entry__entry_date__lt=statement.period_start).aggregate(d=Min("entry__entry_date"))["d"]
        if first is None:
            return OpeningCheck("CALCULATED", day_before, None, printed)
        carried = ledger_sign(account) * carried_openings(account.client, [account])[account.pk]
        return OpeningCheck("CALCULATED", day_before, None, printed, carried, fy_bounds(financial_year(first))[0])
    if _unapproved_up_to(account, day_before):
        return OpeningCheck("WAITING", day_before, None, printed)
    books = ledger_balance(account, day_before)
    return OpeningCheck("MATCHES" if books == printed else "DIFFERS", day_before, books, printed)
