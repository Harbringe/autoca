"""Trial Balance, Profit & Loss, Balance Sheet.

Straightforward aggregations over ``JournalLine`` -- at pilot volume there is
nothing clever to do here and nothing clever should be done. What matters is
not the arithmetic but two things around it.

**Every report states what it was built from.** A report generated while forty
transactions still sit in the review queue is not wrong, but it is incomplete,
and a firm that hands it to a client without knowing that has been let down by
the software. So every report carries its financial year, the entries behind it,
and the count still awaiting approval -- and says so where a reader will see it,
not in a log.

**Only approved entries count.** A suggestion is not a book entry. This is the
same boundary the exporter draws, for the same reason.

A superseded entry is *included*, deliberately. Its correction carries a
reversal of it, so the two net to the corrected position; dropping the original
would double-count the reversal and put the trial balance out by exactly the
amount that was corrected. The chain nets correctly at every point, which is why
corrections are recorded that way.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass

from django.db.models import Q, Sum
from django.utils import timezone

from classify.models import LedgerAccount, LedgerGroup
from core.fy import fy_bounds, fy_label
from core.money import format_inr
from ledger.models import JournalLine, LedgerOpening
from ledger.tally_parse import normal_name

#: Groups whose balances belong to the Profit & Loss statement. Everything else
#: is a balance-sheet item.
PROFIT_AND_LOSS_GROUPS = frozenset(
    {
        LedgerGroup.DIRECT_INCOME,
        LedgerGroup.INDIRECT_INCOME,
        LedgerGroup.SALES,
        LedgerGroup.DIRECT_EXPENSE,
        LedgerGroup.INDIRECT_EXPENSE,
        LedgerGroup.PURCHASE,
    }
)

#: Balance-sheet groups that normally carry a debit balance.
ASSET_GROUPS = frozenset(
    {
        LedgerGroup.BANK,
        LedgerGroup.CASH,
        LedgerGroup.DEBTOR,
        LedgerGroup.INVESTMENT,
        LedgerGroup.FIXED_ASSET,
        LedgerGroup.STOCK,
        LedgerGroup.CURRENT_ASSET,
        LedgerGroup.LOAN_ADVANCE,
        LedgerGroup.DEPOSIT,
        LedgerGroup.MISC_EXPENDITURE,
    }
)

#: Balance-sheet groups that normally carry a credit balance.
LIABILITY_GROUPS = frozenset(
    {
        LedgerGroup.CREDITOR,
        LedgerGroup.DUTIES_AND_TAXES,
        LedgerGroup.LOAN,
        LedgerGroup.CAPITAL,
        LedgerGroup.BANK_OD,
        LedgerGroup.CURRENT_LIABILITY,
        LedgerGroup.PROVISION,
        LedgerGroup.RESERVES,
    }
)

INCOME_GROUPS = frozenset(
    {LedgerGroup.DIRECT_INCOME, LedgerGroup.INDIRECT_INCOME, LedgerGroup.SALES}
)


@dataclass(frozen=True)
class ReportFooter:
    """What a reader needs in order to trust, or distrust, the figures above."""

    client_name: str
    financial_year: int
    period_start: datetime.date
    period_end: datetime.date
    entry_count: int
    #: Transactions classified but not yet approved. Anything above zero means
    #: the report is a snapshot of incomplete books.
    pending_review: int
    generated_at: datetime.datetime

    @property
    def fy_label(self) -> str:
        return fy_label(self.period_start)

    @property
    def is_complete(self) -> bool:
        return self.pending_review == 0

    def caption(self) -> str:
        line = (
            f"{self.client_name} · FY {self.fy_label} · {self.entry_count} entries · "
            f"generated {timezone.localtime(self.generated_at):%d-%m-%Y %H:%M}"
        )
        if self.is_complete:
            return line
        return (
            f"{line}\nINCOMPLETE: {self.pending_review} transaction(s) are classified "
            f"but not approved and are not included in these figures."
        )


@dataclass(frozen=True)
class LedgerBalance:
    """One ledger account's opening, movement and closing position for the period.

    ``debit_paise`` and ``credit_paise`` are the year's movement only -- what
    Tally prints as a ledger's totals. ``opening_paise`` is everything before the
    year: a balance-sheet ledger's history and a confirmed bank opening balance.
    Income and expense ledgers start every year at zero.
    """

    name: str
    group: str
    debit_paise: int
    credit_paise: int
    #: Debits positive, like ``net_paise``.
    opening_paise: int = 0
    #: The ledger this row is, so a screen can open it. None for a line that is not one ledger (the opening difference).
    ledger_id: object = None

    @property
    def net_paise(self) -> int:
        """The closing position. Debits positive: a bank in funds is positive, income negative."""
        return self.opening_paise + self.debit_paise - self.credit_paise

    @property
    def closing_debit_paise(self) -> int:
        return max(self.net_paise, 0)

    @property
    def closing_credit_paise(self) -> int:
        return max(-self.net_paise, 0)

    @property
    def is_profit_and_loss(self) -> bool:
        return self.group in PROFIT_AND_LOSS_GROUPS


@dataclass(frozen=True)
class TrialBalance:
    rows: tuple[LedgerBalance, ...]
    footer: ReportFooter

    @property
    def total_debit_paise(self) -> int:
        return sum(row.closing_debit_paise for row in self.rows)

    @property
    def total_credit_paise(self) -> int:
        return sum(row.closing_credit_paise for row in self.rows)

    @property
    def balances(self) -> bool:
        """It always should. If it does not, something bypassed the journal."""
        return self.total_debit_paise == self.total_credit_paise


@dataclass(frozen=True)
class ProfitAndLoss:
    income: tuple[LedgerBalance, ...]
    expenses: tuple[LedgerBalance, ...]
    footer: ReportFooter

    @property
    def total_income_paise(self) -> int:
        return sum(-row.net_paise for row in self.income)

    @property
    def total_expenses_paise(self) -> int:
        return sum(row.net_paise for row in self.expenses)

    @property
    def net_profit_paise(self) -> int:
        """Positive is a profit, negative a loss."""
        return self.total_income_paise - self.total_expenses_paise


@dataclass(frozen=True)
class BalanceSheet:
    assets: tuple[LedgerBalance, ...]
    liabilities: tuple[LedgerBalance, ...]
    net_profit_paise: int
    footer: ReportFooter
    #: Anything sitting in Suspense. Not an error, but a balance sheet with a
    #: suspense figure on it is a balance sheet with a question on it.
    suspense_paise: int = 0
    #: Ledgers whose group is on no side of the sheet -- a group this code does not know.
    #: They are in neither total, so ``balances`` is False until somebody places them.
    unclassified: tuple[LedgerBalance, ...] = ()

    @property
    def unclassified_paise(self) -> int:
        return sum(row.net_paise for row in self.unclassified)

    @property
    def total_assets_paise(self) -> int:
        return sum(row.net_paise for row in self.assets)

    @property
    def total_liabilities_paise(self) -> int:
        return sum(-row.net_paise for row in self.liabilities)

    @property
    def total_liabilities_and_profit_paise(self) -> int:
        """The figure that must equal total assets: liabilities plus the year's result."""
        return self.total_liabilities_paise + self.net_profit_paise

    @property
    def balances(self) -> bool:
        return (
            self.total_assets_paise == self.total_liabilities_and_profit_paise
            and not self.unclassified_paise
        )


# ---------------------------------------------------------------------------
# Building them
# ---------------------------------------------------------------------------


def trial_balance(client, financial_year: int) -> TrialBalance:
    rows, footer = _balances(client, financial_year)
    return TrialBalance(rows=rows, footer=footer)


STOCK_VALUATION = "Closing stock as valued at the year end"
STOCK_BROUGHT_FORWARD = "Stock valuation brought forward"
STOCK_CHANGE = "Increase/(decrease) in stock"


def _stock_valuation(client, financial_year: int, rows) -> tuple[int, int]:
    """Closing stock the person entered for the year, less what the stock ledgers carry, and the same for the year before.

    Nothing entered, nothing added: the reports read the ledgers as they always did. Where a figure is entered it is the
    stock the year closes with, so the sheet shows it, the year's result moves by the change from last year's, and what
    earlier years' changes came to sits in reserves -- the same treatment the ICAI statements give it (``ledger.nce``).
    """
    from ledger import nce

    settings = nce.read_settings(client)
    entered = settings["years"].get(str(financial_year), {}).get("closing_stock_paise")
    entered_before = settings["years"].get(str(financial_year - 1), {}).get("closing_stock_paise")
    if entered is None and entered_before is None:
        return 0, 0
    now = nce._stock_gap(rows, settings, financial_year)
    before = nce._stock_gap(_balances(client, financial_year - 1)[0], settings, financial_year - 1) if entered_before is not None else 0
    return now, before


def _stock_rows(now: int, before: int) -> tuple[tuple[LedgerBalance, ...], tuple[LedgerBalance, ...]]:
    """``(profit and loss rows, balance sheet rows)`` for the valuation; both empty when there is none."""
    change = now - before
    pl = ()
    if change:
        pl = (
            LedgerBalance(STOCK_CHANGE, LedgerGroup.DIRECT_INCOME, 0, change)
            if change > 0
            else LedgerBalance(STOCK_CHANGE, LedgerGroup.DIRECT_EXPENSE, -change, 0),
        )
    bs = []
    if now:
        bs.append(LedgerBalance(STOCK_VALUATION, LedgerGroup.STOCK, now if now > 0 else 0, -now if now < 0 else 0))
    if before:
        bs.append(LedgerBalance(STOCK_BROUGHT_FORWARD, LedgerGroup.RESERVES, -before if before < 0 else 0, before if before > 0 else 0))
    return pl, tuple(bs)


def profit_and_loss(client, financial_year: int) -> ProfitAndLoss:
    rows, footer = _balances(client, financial_year)
    pl_stock, _ = _stock_rows(*_stock_valuation(client, financial_year, rows))
    return ProfitAndLoss(
        income=tuple(r for r in rows if r.group in INCOME_GROUPS) + tuple(r for r in pl_stock if r.group in INCOME_GROUPS),
        expenses=tuple(r for r in rows if r.is_profit_and_loss and r.group not in INCOME_GROUPS)
        + tuple(r for r in pl_stock if r.group not in INCOME_GROUPS),
        footer=footer,
    )


def balance_sheet(client, financial_year: int) -> BalanceSheet:
    rows, footer = _balances(client, financial_year)
    pl_stock, bs_stock = _stock_rows(*_stock_valuation(client, financial_year, rows))
    trading = ProfitAndLoss(
        income=tuple(r for r in rows if r.group in INCOME_GROUPS) + tuple(r for r in pl_stock if r.group in INCOME_GROUPS),
        expenses=tuple(r for r in rows if r.is_profit_and_loss and r.group not in INCOME_GROUPS)
        + tuple(r for r in pl_stock if r.group not in INCOME_GROUPS),
        footer=footer,
    )
    standing = [r for r in rows if not r.is_profit_and_loss] + list(bs_stock)

    return BalanceSheet(
        assets=tuple(r for r in standing if r.group in ASSET_GROUPS),
        liabilities=tuple(r for r in standing if r.group in LIABILITY_GROUPS),
        unclassified=tuple(
            r
            for r in standing
            if r.group not in ASSET_GROUPS
            and r.group not in LIABILITY_GROUPS
            and r.group != LedgerGroup.SUSPENSE
        ),
        net_profit_paise=trading.net_profit_paise,
        suspense_paise=sum(
            r.net_paise for r in standing if r.group == LedgerGroup.SUSPENSE
        ),
        footer=footer,
    )


#: Tally's own names for the two balancing lines, so a CA reads them as familiar.
PROFIT_BROUGHT_FORWARD = "Profit & Loss A/c"
OPENING_DIFFERENCE = "Difference in opening balances"


def _balances(client, financial_year: int) -> tuple[tuple[LedgerBalance, ...], ReportFooter]:
    """Every ledger's position at the end of ``financial_year``.

    Balance-sheet ledgers carry their whole history into the year; income and
    expense ledgers do not, and their earlier years' results arrive as a single
    Profit & Loss A/c balance instead. Opening balances -- a confirmed bank
    opening, and the openings imported from Tally -- are added to their ledgers,
    and since the rest of the books' history is not known, their counterpart is
    shown, as Tally shows it, as a difference in opening balances for a CA to
    allocate, usually to capital. Every line posted up to the year end nets to
    zero, so the trial balance still balances; if the imported openings do not
    balance themselves, the difference line is exactly what is left over.
    """
    start, end = fy_bounds(financial_year)
    in_year = Q(entry__entry_date__gte=start)

    aggregated = (
        JournalLine.objects.filter(
            firm_id=client.firm_id,
            entry__client=client,
            entry__entry_date__lte=end,
        )
        .values("ledger_account__name", "ledger_account__group")
        .annotate(
            debit=Sum("amount_paise", filter=Q(direction="DR") & in_year),
            credit=Sum("amount_paise", filter=Q(direction="CR") & in_year),
            before=Sum("signed_paise", filter=Q(entry__entry_date__lt=start)),
        )
    )

    bank_accounts = list(client.bank_accounts.filter(opening_balance_paise__isnull=False))
    imported = _imported_openings(client, financial_year, {normal_name(a.ledger_name) for a in bank_accounts})
    superseded = _history_before_openings(client, imported)
    for account in bank_accounts:
        if account.opening_as_of <= end:
            superseded[account.ledger_name] = _balance_before(client, account.ledger_name, account.opening_as_of)

    balances: dict[str, dict] = {}
    earlier_results = 0
    for row in aggregated:
        name = row["ledger_account__name"]
        group = row["ledger_account__group"]
        before = (row["before"] or 0) - superseded.get(name, 0)
        if group in PROFIT_AND_LOSS_GROUPS:
            earlier_results += before
            before = 0
        balances[name] = {
            "group": group,
            "debit": row["debit"] or 0,
            "credit": row["credit"] or 0,
            "opening": before,
        }

    # What the openings add to the books, less the history they replace. Its negative
    # is the one balancing line; see the docstring.
    confirmed_openings = -sum(superseded.values())
    for account in bank_accounts:
        if account.opening_as_of and account.opening_as_of > end:
            continue
        name = account.ledger_name
        entry = balances.setdefault(name, {"group": LedgerGroup.BANK, "debit": 0, "credit": 0, "opening": 0})
        entry["opening"] += account.opening_balance_paise
        confirmed_openings += account.opening_balance_paise

    for name, group, paise, _year in imported:
        confirmed_openings += paise
        if group in PROFIT_AND_LOSS_GROUPS:
            earlier_results += paise
            continue
        entry = balances.setdefault(name, {"group": group, "debit": 0, "credit": 0, "opening": 0})
        entry["opening"] += paise

    for name, opening in ((PROFIT_BROUGHT_FORWARD, earlier_results), (OPENING_DIFFERENCE, -confirmed_openings)):
        if opening:
            entry = balances.setdefault(name, {"group": LedgerGroup.CAPITAL, "debit": 0, "credit": 0, "opening": 0})
            entry["opening"] += opening

    ledger_ids = dict(LedgerAccount.objects.filter(firm_id=client.firm_id, client=client).values_list("name", "pk"))
    rows = tuple(
        sorted(
            (
                LedgerBalance(
                    name=name,
                    group=values["group"],
                    debit_paise=values["debit"],
                    credit_paise=values["credit"],
                    opening_paise=values["opening"],
                    ledger_id=ledger_ids.get(name),
                )
                for name, values in balances.items()
                if values["debit"] or values["credit"] or values["opening"]
            ),
            key=lambda r: (r.group, r.name),
        )
    )
    return rows, _footer(client, financial_year, start, end)


def _imported_openings(client, financial_year: int, bank_sourced: set[str]) -> list[tuple[str, str, int, int]]:
    """``(ledger name, group, paise, opening's year)`` for the openings that count this year.

    One opening per ledger: the latest imported at or before the year being
    reported, because a later import is Tally's own closing figure for the
    earlier year and replaces it. A ledger whose bank account already supplies
    its opening is left out -- one source for one number.
    """
    chosen: dict = {}
    for opening in (
        LedgerOpening.objects.filter(
            firm_id=client.firm_id, client=client, financial_year__lte=financial_year
        )
        .select_related("ledger")
        .order_by("ledger_id", "-financial_year")
    ):
        chosen.setdefault(opening.ledger_id, opening)
    return [
        (o.ledger.name, o.ledger.group, o.signed_paise, o.financial_year)
        for o in chosen.values()
        if normal_name(o.ledger.name) not in bank_sourced
    ]


def _history_before_openings(client, imported) -> dict[str, int]:
    """The journal's own balance, per ledger, from before the year its opening was set.

    Tally's opening balance is the whole of the ledger's history up to that date, so
    the lines this system holds from before it would count twice.
    """
    out: dict[str, int] = {}
    for year in {year for *_, year in imported}:
        names = [name for name, _, _, y in imported if y == year]
        rows = (
            JournalLine.objects.filter(
                firm_id=client.firm_id,
                entry__client=client,
                entry__entry_date__lt=fy_bounds(year)[0],
                ledger_account__name__in=names,
            )
            .values("ledger_account__name")
            .annotate(total=Sum("signed_paise"))
        )
        for row in rows:
            out[row["ledger_account__name"]] = row["total"] or 0
    return out


def _balance_before(client, name: str, day) -> int:
    """What the journal holds on one ledger from before ``day``, which that ledger's opening balance already includes."""
    lines = JournalLine.objects.filter(
        firm_id=client.firm_id, entry__client=client, entry__entry_date__lt=day, ledger_account__name=name
    )
    return lines.aggregate(total=Sum("signed_paise"))["total"] or 0


def _footer(client, financial_year: int, start, end) -> ReportFooter:
    from classify.engine import review_queue
    from ledger.models import JournalEntry

    entry_count = JournalEntry.objects.filter(
        firm_id=client.firm_id, client=client, entry_date__gte=start, entry_date__lte=end
    ).count()

    pending = review_queue(client).filter(
        transaction__value_date__gte=start, transaction__value_date__lte=end
    ).count()

    return ReportFooter(
        client_name=client.name,
        financial_year=financial_year,
        period_start=start,
        period_end=end,
        entry_count=entry_count,
        pending_review=pending,
        generated_at=timezone.now(),
    )


def render_trial_balance(report: TrialBalance) -> str:
    """A plain-text trial balance, in the shape a firm already reads."""
    width = max((len(row.name) for row in report.rows), default=20)
    lines = [
        f"{'Particulars'.ljust(width)}  {'Debit':>16}  {'Credit':>16}",
        "-" * (width + 36),
    ]
    for row in report.rows:
        lines.append(
            f"{row.name.ljust(width)}  "
            f"{format_inr(row.closing_debit_paise) if row.closing_debit_paise else '':>16}  "
            f"{format_inr(row.closing_credit_paise) if row.closing_credit_paise else '':>16}"
        )
    lines.append("-" * (width + 36))
    lines.append(
        f"{'Total'.ljust(width)}  {format_inr(report.total_debit_paise):>16}  "
        f"{format_inr(report.total_credit_paise):>16}"
    )
    lines.append("")
    lines.append(report.footer.caption())
    return "\n".join(lines)
