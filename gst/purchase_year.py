"""A financial year's purchases against GSTR-2B: what is looked at when the accounts are audited.

Month by month the same invoice is often "missing" twice over: booked in March, and in the supplier's return for May. Over the
year it is one invoice found in another month, and only what is still unexplained is left. This reads the whole year's books
against every GSTR-2B that can carry its bills and matches them once, with the monthly rules (``gst.matching``).

Worked out each time it is asked for, and nothing is kept: the monthly reconciliations, signed off or not, are only read. What a
person decided there holds here too. Fetching fills a month's GSTR-2B exactly as fetching it from that month's run does.

Which GSTR-2Bs: the year's own, and those after it up to October's (September's quarter for a quarterly filer), because credit for
a year can be claimed until 30 November after it ends, or until its annual return is filed if that is earlier (section 16(4)), and
October's return is the last filed by then. From those
later months only the year's bills count. The other way round, a bill dated before the year that a supplier reported late is named as
the previous year's. A bill the two sides date a few days apart across 31 March goes with the books.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from gst import corrections, filing, matching, report, services
from gst.books import load_register_from_books, rows_from_books
from gst.matching import TAX_HEADS, TOLERANCE_PAISE, MatchKind, Section
from gst.models import (
    QUARTER_END_MONTHS,
    DecisionKind,
    FilingFrequency,
    Gstr2bInvoice,
    GstRegistration,
    ReconDecision,
    ReconRun,
    RegisterInvoice,
    RunStatus,
    add_months,
)
from gst.services import GstError

MATCHED = "matched"
OTHER_MONTH = "other_month"
REVERSE_CHARGE = "reverse_charge"
IMPORT = "import"
PREVIOUS_YEAR = "previous_year"
NO_GST = "no_gst"
WAITING = "waiting"
DECIDED = "decided"
DIFFERS = "differs"
TO_CONFIRM = "to_confirm"
NOT_IN_2B = "not_in_2b"
NOT_IN_BOOKS = "not_in_books"
DUPLICATE = "duplicate"
NO_GSTIN = "no_gstin"

#: The differences still open come last: they are what somebody has to do something about.
LABELS = {
    MATCHED: "Matched",
    OTHER_MONTH: "Found in another month",
    REVERSE_CHARGE: "Reverse charge",
    IMPORT: "Import or ISD credit, on the portal only",
    PREVIOUS_YEAR: "Previous year's bill",
    NO_GST: "No GST on the bill",
    WAITING: "Its month's GSTR-2B is not fetched",
    DECIDED: "Differs, already decided",
    DIFFERS: "Amounts differ",
    TO_CONFIRM: "Number differs",
    NOT_IN_2B: "Not in GSTR-2B",
    NOT_IN_BOOKS: "Not in the books",
    DUPLICATE: "Entered twice",
    NO_GSTIN: "Supplier GSTIN missing or wrong",
}
STATUSES = tuple(LABELS)
OPEN = frozenset({DIFFERS, TO_CONFIRM, NOT_IN_2B, NOT_IN_BOOKS, DUPLICATE, NO_GSTIN})

#: Two bills with similar numbers are offered as one only when dated this close: equal monthly bills are different bills. The same
#: reach across 31 March joins one bill that the books and the supplier date in different years.
NEAR_DAYS = 10
#: The day of the following month GSTR-2B is made on.
READY_DAY = 14


@dataclass
class _Period:
    start: datetime.date
    covers: tuple[datetime.date, datetime.date]
    after_year: bool
    run: ReconRun | None

    @property
    def month(self) -> str:
        return f"{self.start:%Y-%m}"

    @property
    def over(self) -> bool:
        return self.covers[1] <= timezone.localdate()

    @property
    def ready(self) -> bool:
        return self.covers[1].replace(day=READY_DAY) <= timezone.localdate()


def _periods(reg: GstRegistration, start: int) -> list[_Period]:
    """Every return period whose GSTR-2B can carry a bill of the year beginning in April ``start``, over or not."""
    quarterly = reg.filing_frequency == FilingFrequency.QUARTERLY
    april = datetime.date(start, 4, 1)
    months = [add_months(april, i) for i in range(19)]  # to October after the year
    if quarterly:
        months = [m for m in months if m.month in QUARTER_END_MONTHS]
    runs = {r.period_start: r for r in ReconRun.objects.filter(registration=reg, period_start__in=months).select_related("registration", "client")}
    year_end = add_months(april, 12)
    return [_Period(m, (add_months(m, -2) if quarterly else m, add_months(m, 1)), m >= year_end, runs.get(m)) for m in months]


def _tax(row) -> int:
    return sum(getattr(row, head) for head in TAX_HEADS)


def _sign(row) -> int:
    return -1 if row.section == Section.CDN.value else 1


def _key(row) -> tuple[str, str, bool]:
    return (*_number(row, row.invoice_no), row.section == Section.CDN.value)


def _number(row, number: str) -> tuple[str, str]:
    return matching.normalise_gstin(row.gstin), matching.normalise_invoice_no(number)


def _sum(rows) -> dict:
    return {"taxable": sum(r.taxable_paise * _sign(r) for r in rows), "tax": sum(_tax(r) * _sign(r) for r in rows)}


def _books(reg: GstRegistration, periods: list[_Period]) -> tuple[dict[str, list[RegisterInvoice]], set[str], int]:
    """The year's register by return period, the periods read from an uploaded file, and the bills no GSTIN could be told for."""
    uploaded = {
        p.month: p.run for p in periods
        if p.run and not p.after_year and not p.run.register_from_books and (p.run.register_document_id or p.run.register_rows.exists())
    }
    rows, unassigned = {}, 0
    for p in periods:
        if p.after_year or not p.over:
            continue
        if p.month in uploaded:
            rows[p.month] = list(uploaded[p.month].register_rows.all())
            continue
        run = p.run or ReconRun(firm_id=reg.firm_id, client=reg.client, registration=reg, period_start=p.start)
        rows[p.month], left_out = rows_from_books(run)
        unassigned += left_out
    return rows, set(uploaded), unassigned


def _reported(periods: list[_Period], first: datetime.date, after: datetime.date) -> tuple[list[tuple[_Period, int, Gstr2bInvoice]], set[str]]:
    """What the GSTR-2Bs say as it stands now, and the periods that have been fetched. The number beside each row says whether it is
    dated before the year (-1), in it (0) or after it (1).

    An invoice amended in a later month is there twice: the later one stands and takes the original's place. Only within one year:
    a supplier may start its numbers again each April, and last year's 1 amended is not this year's 1."""
    by_run = defaultdict(list)
    for row in Gstr2bInvoice.objects.filter(run__in=[p.run for p in periods if p.run]):
        by_run[row.run_id].append(row)
    fetched = {p.month for p in periods if p.run and (p.run.portal_document_id or by_run[p.run.pk])}
    standing: dict = {}
    for p in periods:
        for row in by_run[p.run.pk] if p.run else ():
            if row.invoice_date is None:
                side = 1 if p.after_year else 0
            else:
                side = -1 if row.invoice_date < first else 0 if row.invoice_date < after else 1
            if row.section in (Section.IMPG.value, Section.ISD.value):
                standing[row.pk] = (p, side, row)
                continue
            key = (_key(row), side)
            if row.original_no:
                standing.pop(((*_number(row, row.original_no), key[0][2]), side), None)
            standing[key] = (p, side, row)
    return list(standing.values()), fetched


def _the_years(rows, booked_rows) -> tuple[dict[str, list[Gstr2bInvoice]], set]:
    """The rows that belong to the year, by return period, and which of them are the previous year's bills.

    A row dated outside the year belongs only where the books hold that very bill: its number, its GST, and a date close by."""
    by_key = defaultdict(list)
    for row in booked_rows:
        by_key[_key(row)].append(row)
    inside = {_key(row) for _p, side, row in rows if side == 0}
    out, previous = defaultdict(list), set()
    for p, side, row in rows:
        if side:
            ours = row.invoice_date and _key(row) not in inside and any(
                b.invoice_date
                and abs((b.invoice_date - row.invoice_date).days) <= NEAR_DAYS
                and abs(_tax(b) - _tax(row)) <= TOLERANCE_PAISE * len(TAX_HEADS)
                for b in by_key.get(_key(row), ())
            )
            if not ours:
                if side > 0 or p.after_year:
                    continue
                if row.section not in (Section.IMPG.value, Section.ISD.value):
                    previous.add(row.pk)
        out[p.month].append(row)
    return out, previous


def _names(months: list[str]) -> str:
    names = [f"{datetime.date.fromisoformat(m + '-01'):%B %Y}" for m in months]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _decisions(periods: list[_Period]) -> dict[str, ReconDecision]:
    """The latest decision on each invoice in any of the year's runs."""
    made = ReconDecision.objects.filter(run__in=[p.run for p in periods if p.run]).exclude(match_key="").exclude(kind=DecisionKind.NOTE)
    latest: dict[str, ReconDecision] = {}
    for d in made.order_by("created_at", "id"):
        if d.kind == DecisionKind.EDIT:
            latest.pop(d.match_key, None)
        else:
            latest[d.match_key] = d
    return latest


def _status(match: matching.Match, book, portal, decision, book_period: _Period | None, portal_month: str, fetched: set[str]) -> str:
    kind = match.kind
    if kind in (MatchKind.IMPORT, MatchKind.ISD_CREDIT):
        return IMPORT
    if kind is MatchKind.DUPLICATE:
        return DUPLICATE
    if portal is None and kind is not MatchKind.RCM:
        if _tax(book) == 0:
            return NO_GST
        if book_period.month not in fetched:
            return WAITING
        return NO_GSTIN if kind is MatchKind.INVALID_GSTIN else NOT_IN_2B
    if kind is MatchKind.MISSING_IN_BOOKS:
        return NOT_IN_BOOKS
    if match.differences or kind is MatchKind.POSSIBLE_MATCH:
        settled = decision is not None and decision.kind in (DecisionKind.ACCEPT_MATCH, DecisionKind.CLAIM_ITC, DecisionKind.DISALLOW_ITC)
        return DECIDED if settled else TO_CONFIRM if kind is MatchKind.POSSIBLE_MATCH else DIFFERS
    if kind is MatchKind.RCM:
        return REVERSE_CHARGE
    return OTHER_MONTH if book_period.month != portal_month else MATCHED


def _remark(status: str, match, book, portal, decision, periods: list[_Period], fetched: set[str], at: int) -> str:
    said = []
    if status == NOT_IN_2B:
        rest = periods[at:]
        unread = [p.month for p in rest if p.over and p.month not in fetched]
        last = f"{periods[-1].start:%B %Y}"
        if unread:
            said.append(f"Not in the GSTR-2Bs fetched so far. Not fetched: {_names(unread)}.")
        elif not periods[-1].over:
            said.append(f"Not in any GSTR-2B yet. Ask the supplier to report it: {last}'s return is the last this year's credit can be claimed in.")
        else:
            said.append(f"Not in any GSTR-2B up to {last}, the last return this year's credit could be claimed in. Check the credit was not taken.")
    elif status == NOT_IN_BOOKS:
        said.append("In GSTR-2B but not booked in the year. Book it if it is the client's.")
    elif status == PREVIOUS_YEAR:
        said.append("Dated before the year and reported late. Check it was booked, and its credit taken once, in the previous year.")
    elif status in (DUPLICATE, NO_GSTIN):
        said.append(f"{match.cause} {match.action}")
    elif status == NO_GST:
        said.append("No GST booked, so there is nothing to find in GSTR-2B.")
    elif status == IMPORT:
        said.append(match.cause)
    elif status == TO_CONFIRM:
        said.append(f"The books say {book.invoice_no}, GSTR-2B says {portal.invoice_no}: same supplier and GST. Confirm it is the same bill.")
    elif match.kind is MatchKind.TAX_HEAD_MISMATCH:
        said.append(match.cause)
    elif status in (DIFFERS, DECIDED):
        said.append("The books and GSTR-2B differ on: " + ", ".join("taxable value" if h == "taxable_paise" else h.removesuffix("_paise").upper() for h in match.differences) + "." if match.differences else "Number differs.")
    if portal is not None and not portal.itc_available:
        said.append("GSTR-2B says the credit is not available.")
    if decision is not None:
        said.append(f"Decided: {DecisionKind(decision.kind).label}. {decision.note}".strip())
    return " ".join(s for s in said if s)


def _ways(reg: GstRegistration, open_rows: list, periods: list[_Period], uploaded) -> None:
    """Put on each open line how the books' side of it is corrected, with both sides' figures to do it from."""
    bills = corrections.bills_of(reg.client, [book for _line, _p, book, _theirs in open_rows if book is not None])
    alone = [(period, book, theirs) for _line, period, book, theirs in open_rows if book is None or theirs is None]
    halves = corrections.halves([b for _p, b, _t in alone if b is not None], [t for _p, _b, t in alone if t is not None])
    booked_in = {b.pk: p for p, b, _t in alone if b is not None}
    for line, period, book, theirs in open_rows:
        if book is None and theirs.pk in halves:
            book = halves[theirs.pk]
            period = booked_in[book.pk]
        elif theirs is None:
            theirs = halves.get(book.pk)
        if book is None and theirs.invoice_date:
            # A bill missing from the books goes into the month it is dated in, not the month it was reported in.
            period = next((p for p in periods if not p.after_year and p.covers[0] <= theirs.invoice_date < p.covers[1]), period)
        way = corrections.way(book, theirs, bills, uploaded=period.month in uploaded, run=period.run)
        line["edit"] = way and {**way, "twin": None, "book": report.invoice_dict(book), "portal": report.invoice_dict(theirs)}


def year_view(reg: GstRegistration, start: int) -> dict:
    """The year beginning in April ``start``: each return period's totals, every status's totals, and the documents."""
    first, after = datetime.date(start, 4, 1), datetime.date(start + 1, 4, 1)
    periods = _periods(reg, start)
    books, uploaded, unassigned = _books(reg, periods)
    reported_rows, fetched = _reported(periods, first, after)
    all_booked = [r for rows in books.values() for r in rows]
    services.fill_gstins(all_booked, [row for _p, _side, row in reported_rows])
    portal, previous = _the_years(reported_rows, all_booked)

    booked = {f"reg:{row.pk}": (month, row) for month, rows in books.items() for row in rows}
    reported = {f"2b:{row.pk}": (month, row) for month, rows in portal.items() for row in rows}
    rcm_parties = services.reverse_charge_parties(reg.client)
    result = matching.reconcile(
        [services._as_invoice(row, "reg", rcm_parties) for _month, row in booked.values()],
        [services._as_invoice(row, "2b", set()) for _month, row in reported.values() if row.pk not in previous],
        period_start=first,
        near_days=NEAR_DAYS,
    )
    decisions = _decisions(periods)
    at = {p.month: i for i, p in enumerate(periods)}

    lines, open_rows = [], []

    def add(match, book_ref, portal_ref, status=None):
        book_month, book = booked.get(book_ref, (None, None))
        portal_month, theirs = reported.get(portal_ref, (None, None))
        row = book or theirs
        decision = decisions.get(services.row_key(row))
        month = book_month or portal_month
        period = periods[at[month]]
        status = status or _status(match, book, theirs, decision, period if book else None, portal_month, fetched)
        sides = {}
        for name, side in (("books", book), ("portal", theirs)):
            sides |= {
                f"{name}_date": side and side.invoice_date,
                f"{name}_taxable": side and side.taxable_paise * _sign(side),
                f"{name}_tax": side and _tax(side) * _sign(side),
            }
        run = period.run or (periods[at[portal_month]].run if portal_month else None)
        lines.append({
            "id": str(len(lines)),
            "status": status,
            "open": status in OPEN,
            "supplier": row.supplier_name or (theirs.supplier_name if theirs else "") or "Unnamed supplier",
            "gstin": (theirs.gstin if theirs else "") or (book.gstin if book else ""),
            "number": row.invoice_no,
            "note": row.section == Section.CDN.value,
            "books_month": book_month,
            "portal_month": portal_month,
            **sides,
            "remark": _remark(status, match, book, theirs, decision, periods, fetched, at[month]),
            "run": str(run.pk) if run else None,
            "month": month,
            "edit": None,
        })
        if status in OPEN:
            open_rows.append((lines[-1], period, book, theirs))

    for match in result.matches:
        add(match, match.book and match.book.ref, match.portal and match.portal.ref)
    for ref, (_month, row) in reported.items():
        if row.pk in previous:
            add(None, None, ref, PREVIOUS_YEAR)
    _ways(reg, open_rows, periods, uploaded)
    lines.sort(key=lambda x: (STATUSES.index(x["status"]), x["supplier"].casefold(), x["month"], x["number"]))

    rows = []
    for p in periods:
        if not p.over:
            continue
        mine, theirs = _sum(books.get(p.month, ())), _sum(portal.get(p.month, ()))
        here = [x for x in lines if x["month"] == p.month]
        left = sum((x["books_tax"] or 0) - (x["portal_tax"] or 0) for x in here)
        rows.append({
            "month": p.month,
            "covers": [f"{add_months(p.covers[0], i):%Y-%m}" for i in range((p.covers[1].year - p.covers[0].year) * 12 + p.covers[1].month - p.covers[0].month)],
            "after_year": p.after_year,
            "ready": p.ready,
            "fetched": p.month in fetched,
            "signed_off": bool(p.run and p.run.status == RunStatus.SIGNED_OFF),
            "run": str(p.run.pk) if p.run else None,
            "source": "file" if p.month in uploaded else "books",
            "books": None if p.after_year else mine,
            "portal": theirs if p.month in fetched else None,
            # The part of the month's difference that is only a bill falling in one month here and another there; nil over the year.
            "timing": mine["tax"] - theirs["tax"] - left,
            "open": sum(x["open"] for x in here),
        })
    totals = []
    for status in STATUSES:
        got = [x for x in lines if x["status"] == status]
        if got:
            totals.append({
                "status": status, "label": LABELS[status], "open": status in OPEN, "count": len(got),
                "books_tax": sum(x["books_tax"] or 0 for x in got), "portal_tax": sum(x["portal_tax"] or 0 for x in got),
            })
    return {
        "start": start,
        "registration": {"id": str(reg.pk), "gstin": reg.gstin},
        "periods": rows,
        "missing": [p.month for p in periods if p.over and p.month not in fetched],
        "last_month": periods[-1].month,
        "unassigned": unassigned,
        "totals": totals,
        "lines": lines,
    }


def fetch(reg: GstRegistration, month: str, user) -> int:
    """Bring one return period's GSTR-2B from the portal into its monthly reconciliation, starting one if there is none.

    Nothing is started unless the portal answered with a GSTR-2B that can be read. A signed-off month is refused, as everywhere. A month that had been matched is
    matched again, and one with no register takes the booked bills and is matched, since its old matches go with the GSTR-2B they were made from; decisions follow the invoice and stay."""
    period = filing._period(month)
    if add_months(period, 1) > timezone.localdate():
        raise GstError(f"{period:%B %Y} is not over, so there is no GSTR-2B for it yet.")
    if reg.filing_frequency == FilingFrequency.QUARTERLY and period.month not in QUARTER_END_MONTHS:
        raise GstError(f"{reg.gstin} files quarterly: its GSTR-2B is made only for the last month of each quarter.")
    run = ReconRun.objects.filter(registration=reg, period_start=period).first()
    if run is not None:
        services._require_open(run, lock=False)
    data = services.download_gstr2b(reg, period)  # outside the transaction: a session found to have ended stays ended
    with transaction.atomic():
        run = run or services.get_or_create_run(reg, period, user)
        had_matches = run.matches.exists()
        count = services.load_portal(run, data, f"gstr2b-{month}{services.FETCHED}", user)
        # The month opens with what the year was worked out from: the client's booked bills, when it has any and no register was uploaded.
        no_register = run.register_document_id is None and not run.register_from_books and not run.register_rows.exists()
        taken = no_register and bool(rows_from_books(run)[0])
        if taken:
            load_register_from_books(run, user)
        if had_matches or taken:
            services.reconcile_run(run)
    return count
