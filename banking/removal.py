"""Taking a wrongly uploaded statement back out.

A statement is evidence and a working draft at once: the rows are the bank's,
but until a senior signs the books off everything *derived* from them is still
being worked on. So removal follows the same line as everything else in the
review workflow -- a CA may undo their own work, and nobody may undo signed-off
books.

What goes: the entries posted from its rows (each one through
``ledger.editing.remove_entry``, so each is logged with its previous state), the
rows and their classifications, the parse, the document record and the stored
file. What stays: rules and party aliases learned along the way -- they describe
the payees, not the file -- and the bank account, which other statements may use.
"""

from __future__ import annotations

from django.db import transaction
from django.db.models import ProtectedError

from banking import openings
from banking.models import Statement, StatementTransaction
from documents.models import DocumentKind
from ledger import editing
from ledger.models import JournalEntry


class StatementRemovalError(RuntimeError):
    """The statement cannot be removed as things stand."""


def _hand_over_shared_rows(statement) -> int:
    """Give the rows another statement also prints to that statement, entries and all. Returns how many stay.

    Two statements that share days keep each row once, with whichever was uploaded first. Removing that one must not take the rows out
    from under the other. Every day strictly inside the other statement is shared; its first and last day may be part of a day, so those
    rows go with it only when its own balances need them.
    """
    kept = 0
    sign = -1 if statement.bank_account.is_liability else 1
    others = Statement.objects.filter(
        firm_id=statement.firm_id, bank_account_id=statement.bank_account_id,
        period_start__lte=statement.period_end, period_end__gte=statement.period_start,
    ).exclude(pk=statement.pk).exclude(document__kind=DocumentKind.TALLY_EXPORT)
    for other in others:
        rows = list(
            StatementTransaction.objects.filter(
                firm_id=statement.firm_id, bank_account_id=statement.bank_account_id,
                value_date__range=(other.period_start, other.period_end),
            ).order_by("value_date", "row_number")
        )
        edges = {other.period_start, other.period_end}
        held = [r for r in rows if r.value_date not in edges or r.statement_id == other.pk]
        first = [r for r in rows if r.value_date == other.period_start and r.statement_id != other.pk]
        last = [r for r in rows if r.value_date == other.period_end and r.statement_id != other.pk and other.period_end != other.period_start]
        need = sign * (other.closing_balance_paise - other.opening_balance_paise)
        chosen = held
        for extra in ([], first, last, [*first, *last]):
            if sum(r.credit_paise - r.debit_paise for r in [*held, *extra]) == need:
                chosen = [*held, *extra]
                break
        moving = [r for r in chosen if r.statement_id == statement.pk]
        if not moving:
            continue
        number = max(
            [other.transaction_count, *StatementTransaction.objects.filter(firm_id=other.firm_id, statement=other).values_list("row_number", flat=True)]
        )
        for row in moving:
            number += 1
            row.statement = other
            row.row_number = number
        StatementTransaction.objects.bulk_update(moving, ["statement", "row_number"])
        kept += len(moving)
    return kept


def entries_from(statement) -> list[JournalEntry]:
    return list(
        JournalEntry.objects.filter(
            firm_id=statement.firm_id, source_transaction__statement=statement
        ).order_by("entry_date", "entry_no")
    )


@transaction.atomic
def remove_statement(statement, *, actor, note: str = "") -> dict:
    """Remove ``statement`` and everything derived from it, or nothing at all."""
    if statement.document.kind == DocumentKind.TALLY_EXPORT:
        raise StatementRemovalError("This statement came from a Tally import, so it is taken back with that import. Undo the import instead.")
    kept = _hand_over_shared_rows(statement)
    entries = entries_from(statement)

    locked = [e for e in entries if editing.is_locked(e)]
    if locked:
        latest = max(e.entry_date for e in locked)
        raise editing.EntryLockedError(
            f"{len(locked)} entr{'y' if len(locked) == 1 else 'ies'} from this statement "
            f"(up to {latest:%d-%m-%Y}) are inside books a senior has signed off, so the "
            f"statement can no longer be removed. Ask a senior to reopen the books first."
        )

    why = note or "Removed with the statement it came from."
    try:
        # A correction points at the entry it replaced, and the database will not let an entry
        # go while something points at it. So the corrections go first, then what they replaced.
        remaining = list(entries)
        while remaining:
            ready = [e for e in remaining if not any(o.supersedes_id == e.pk for o in remaining)]
            if not ready:
                raise StatementRemovalError("These entries correct one another in a loop and cannot be removed.")
            for entry in ready:
                editing.remove_entry(entry, actor=actor, note=why)
            done = {e.pk for e in ready}
            remaining = [e for e in remaining if e.pk not in done]
        document = statement.document
        storage_key = document.storage_key
        bank_account = statement.bank_account
        removed = {
            "statement": str(statement.pk),
            "filename": document.original_filename,
            "rows": statement.transactions.count(),
            #: Rows another statement on file prints as well: they stay in the books, with that statement.
            "rows_kept": kept,
            "entries": len(entries),
        }
        statement.delete()  # rows and their classifications cascade
        if document.statements.exists():
            storage_key = ""  # the file gave other statements too, which still stand on it
        else:
            document.delete()
    except ProtectedError as exc:
        raise StatementRemovalError(
            "Something else still depends on an entry from this statement (a correction "
            "made to it earlier). Remove or reopen that first."
        ) from exc

    if storage_key:
        transaction.on_commit(lambda: _forget_file(storage_key))
    openings.refresh(bank_account)  # one filled in from this statement goes with it, or is taken from the next
    removed["account_now_empty"] = not bank_account.statements.exists()
    return removed


def _forget_file(key: str) -> None:
    from integrations.registry import get_storage

    try:
        get_storage().delete(key)
    except Exception:  # the record is gone; an orphaned file is a cleanup, not a failure
        import logging

        logging.getLogger("autoca.banking").warning("could not delete stored file %s", key)
