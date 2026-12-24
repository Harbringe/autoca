"""Payments Tally tied to no bill, matched to the party's oldest bills first.

Many firms never use Tally's bill-by-bill references, so an import knows what was billed and what was paid but not which payment paid
which bill, and every bill would look unpaid. This applies those payments the way a party's account is read by hand: the opening
balance first, then the bills in date order, the last one part-paid. What is left over stays unallocated on the party's account.

These matches are the system's own and are marked ``auto``. They are worked out afresh for a party after an import, an undo,
a person's decision on a payment, or a bill changed or removed, so the order in which months are imported makes no difference, and they give way to anything Tally or a person says: an
allocation that is not ``auto`` is never touched. Nothing inside signed-off books is matched or unmatched.
"""

from __future__ import annotations

from collections import defaultdict, deque

from django.db import transaction
from django.db.models import Q, Sum

from classify.models import Party
from ledger import editing
from ledger.models import (
    AllocationKind,
    Bill,
    BillAllocation,
    BillKind,
    Direction,
    JournalLine,
    LedgerOpening,
    VoucherType,
)

#: The vouchers that move money. A journal or a note on a party's account is an adjustment somebody meant for something in particular.
MONEY_VOUCHERS = (VoucherType.PAYMENT, VoucherType.RECEIPT)


def release(client, *, parties=None, bills=None) -> None:
    """Take back the system's own matches for these parties or bills, outside signed-off books."""
    held = BillAllocation.objects.filter(firm_id=client.firm_id, client=client, auto=True)
    if parties is not None:
        held = held.filter(line__party__in=parties)
    if bills is not None:
        held = held.filter(bill__in=bills)
    through = editing.locked_through(client.pk)
    if through is not None:
        held = held.exclude(line__entry__entry_date__lte=through)
    held.delete()


def _opening_left(client, parties) -> dict:
    """``{(party pk, side that settles it): paise}``: an opening balance not broken into bills is older than any bill, so it is paid first."""
    openings: dict = {}
    for ledger_id, year, signed in (
        LedgerOpening.objects.filter(firm_id=client.firm_id, ledger_id__in=[p.ledger_id for p in parties])
        .order_by("financial_year")
        .values_list("ledger_id", "financial_year", "signed_paise")
    ):
        openings.setdefault(ledger_id, (year, signed))
    billed = defaultdict(int)
    for party_id, year, total in Bill.objects.filter(
        firm_id=client.firm_id, party__in=parties, kind=BillKind.OPENING
    ).values_list("party_id", "financial_year", "total_paise"):
        billed[party_id, year] += total
    left = {}
    for party in parties:
        year, signed = openings.get(party.ledger_id, (None, 0))
        if signed:
            settles = Direction.CREDIT if signed > 0 else Direction.DEBIT
            left[party.pk, settles] = max(0, abs(signed) - billed[party.pk, year])
    return left


@transaction.atomic
def rebuild(client, parties=None) -> int:
    """Match again for these parties (all of the client's by default). Returns how many payments were matched to a bill."""
    chosen = Party.objects.select_for_update().filter(firm_id=client.firm_id, client=client, ledger__isnull=False)
    if parties is not None:
        chosen = chosen.filter(pk__in=[getattr(p, "pk", p) for p in parties])
    chosen = list(chosen.order_by("pk"))
    if not chosen:
        return 0
    release(client, parties=chosen)

    lines = (
        JournalLine.objects.filter(
            Q(allocations__isnull=True),
            firm_id=client.firm_id,
            party__in=chosen,
            ledger_account_id__in=[p.ledger_id for p in chosen],
            entry__client=client,
            entry__tally_voucher__isnull=False,
            entry__voucher_type__in=MONEY_VOUCHERS,
            entry__supersedes__isnull=True,
            entry__superseded_by_set__isnull=True,
        )
        .order_by("entry__entry_date", "entry__entry_no", "pk")
        .only("pk", "party_id", "ledger_account_id", "direction", "amount_paise")
    )
    through = editing.locked_through(client.pk)
    if through is not None:
        lines = lines.exclude(entry__entry_date__lte=through)
    lines = list(lines)
    if not lines:
        return 0

    settled = dict(
        BillAllocation.objects.filter(firm_id=client.firm_id, client=client, bill__party__in=chosen)
        .order_by()
        .values_list("bill_id")
        .annotate(total=Sum("amount_paise"))
    )
    #: (party, the side that settles it) -> [[bill pk, still open], ...], oldest first.
    waiting: dict = defaultdict(deque)
    for pk, party_id, direction, total in (
        Bill.objects.filter(firm_id=client.firm_id, client=client, party__in=chosen)
        .order_by("bill_date", "reference", "pk")
        .values_list("pk", "party_id", "direction", "total_paise")
    ):
        if (left := total - settled.get(pk, 0)) > 0:
            waiting[party_id, Direction.CREDIT if direction == Direction.DEBIT else Direction.DEBIT].append([pk, left])
    opening = _opening_left(client, chosen)

    made, matched = [], 0
    ledger_of = {p.pk: p.ledger_id for p in chosen}
    for line in lines:
        if ledger_of[line.party_id] != line.ledger_account_id:
            continue
        key = (line.party_id, line.direction)
        left = line.amount_paise
        to_opening = min(left, opening.get(key, 0))
        if to_opening:
            opening[key] -= to_opening
            left -= to_opening
        bills = waiting[key]
        before = len(made)
        while left and bills:
            part = min(left, bills[0][1])
            made.append(
                BillAllocation(
                    firm_id=client.firm_id, client=client, line=line, bill_id=bills[0][0], kind=AllocationKind.AGAINST_BILL, amount_paise=part, auto=True
                )
            )
            left -= part
            bills[0][1] -= part
            if not bills[0][1]:
                bills.popleft()
        matched += len(made) > before
    BillAllocation.objects.bulk_create(made, batch_size=500)
    return matched
