"""Bringing a client's Tally vouchers in, exactly as Tally had them.

Same shape as ``ledger.tally_import``: staging is mutable and the books are not. ``stage_vouchers`` reads the file, plans
every voucher, and writes one :class:`~ledger.models.LedgerImportRun` -- a preview, nothing else. ``confirm_vouchers`` writes
each voucher in its own transaction, and ``undo_run`` takes a whole run back out. Nothing here logs a name; the run records
counts and who.

The lines of a voucher are never rebuilt (see ``ledger.tally_plan``): the books must equal Tally's. No file is kept, so a
staged row carries everything its confirm needs.

A bank voucher is an entry like any other. It does not become a bank statement row: a real statement is uploaded on its own,
and an import over dates one already covers is warned about (see ``_overlap`` and ``_recheck_period``).
"""

from __future__ import annotations

import dataclasses
import datetime
import hashlib
import json
import logging
import os
from collections import Counter
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from banking.models import BankAccount, StatementTransaction
from classify.models import (
    CRYPTO_PURPOSE,
    ClassificationRule,
    LedgerAccount,
    LedgerGroup,
    Party,
    PartyRole,
)
from core.crypto import blind_index
from core.fy import financial_year
from core.identity import invoice_key, normalise_gstin, supplier_identity
from documents.models import Document, DocumentKind, DocumentStatus, PipelineTier
from integrations.registry import get_storage
from integrations.storage.base import StorageAdapter
from ledger import editing, oldest_first
from ledger.approval import allocate_voucher_number
from ledger.billing import BillingError, allocate, line_unallocated, open_amount
from ledger.consolidate import former_ledgers
from ledger.models import (
    AllocationKind,
    Bill,
    BillAllocation,
    BillKind,
    ChangeAction,
    CustomVoucherType,
    Direction,
    EntryKind,
    EntryMarker,
    ImportKind,
    ImportStatus,
    JournalEntry,
    JournalLine,
    LedgerImportRun,
    StockEntry,
    StockEntryKind,
    TallyVoucher,
    VoucherType,
)
from ledger.tally_bankreport import parse_bank_report
from ledger.tally_import import (
    TallyImportError,
    TallyOverlapError,
    TallyRunStaleError,
    _require_rights,
    chart_stamp,
)
from ledger.tally_learning import learn_rules
from ledger.tally_parse import normal_name
from ledger.tally_plan import Facts, Planned, is_known_type, is_mappable, plan_voucher
from ledger.tally_split import split_by_month
from ledger.tally_vouchers import ParsedVoucher, VoucherLine, parse_vouchers, voucher_file_limit

logger = logging.getLogger("autoca.tally")

_BANKS = (LedgerGroup.BANK, LedgerGroup.BANK_OD)

#: Which way stock moves for the vouchers that carry items: goods in on a purchase or a sales return, out on a sale or a purchase return.
_STOCK_DIRECTION = {
    VoucherType.PURCHASE: "IN",
    VoucherType.CREDIT_NOTE: "IN",
    VoucherType.SALES: "OUT",
    VoucherType.DEBIT_NOTE: "OUT",
}


def _facts(client) -> Facts:
    rows = list(LedgerAccount.objects.filter(firm_id=client.firm_id, client=client).values_list("name", "group"))
    groups: dict[str, str] = {}
    for name, group in rows:
        groups.setdefault(normal_name(name), group)
    for name, ledger in former_ledgers(client).items():
        groups.setdefault(name, ledger.group)
    banks = frozenset(normal_name(n) for n, g in rows if g in _BANKS)
    accounts = {
        normal_name(a.ledger_name): (str(a.pk), a.is_liability)
        for a in BankAccount.objects.filter(firm_id=client.firm_id, client=client)
    }
    return Facts(groups=groups, bank_ledgers=banks, accounts=accounts)


def _doc_name(run) -> str:
    return f"Tally import {run.pk}"


# ---------------------------------------------------------------------------
# Staging
# ---------------------------------------------------------------------------


def normalise_type_map(voucher_types: dict | None) -> dict[str, str]:
    """What the person said the firm's own voucher types count as, with the names normalised and only known answers kept."""
    return {normal_name(k): v for k, v in (voucher_types or {}).items() if is_mappable(v)}


def stage_month(client, user, vouchers, skipped, month: str, seed: str, type_map, document):
    """Stage one calendar month of a large file as an import of its own. Returns ``(run, reused)``; the same file, month and
    choices give the same run again."""
    digest = hashlib.sha256(f"{seed}|{month}".encode()).hexdigest()
    return _stage(client, user, vouchers, skipped, digest, None, None, type_map, document)


def month_seed(document, types: dict[str, str]) -> str:
    """What makes one reading of a large file, with one set of answers, itself: the same again finds the months already staged."""
    return f"{document.sha256}|{json.dumps(sorted(types.items()))}"


def _set_aside(run_ids) -> None:
    """Take previews that have been replaced out of the queue, unless somebody started posting one meanwhile."""
    # A run not yet written has no "posting" in its result (an empty object, or none), and SQL does not call that "not true": a plain
    # ``exclude(result__posting=True)`` dropped such a row, so the old preview stayed in the queue beside the one that replaced it.
    LedgerImportRun.objects.filter(pk__in=run_ids, status=ImportStatus.PREVIEW).filter(
        Q(result__isnull=True) | ~Q(result__has_key="posting") | Q(result__posting=False)
    ).update(status=ImportStatus.DISCARDED)


def replace_month(client, document, month: str, fresh: LedgerImportRun) -> None:
    """Leave ``fresh`` as the only waiting import of this month of the file."""
    older = LedgerImportRun.objects.filter(
        firm_id=client.firm_id, client=client, kind=ImportKind.VOUCHERS, document=document, counts__date_from__startswith=month
    ).exclude(pk=fresh.pk)
    _set_aside(list(older.values_list("pk", flat=True)))


def _read_months_again(run: LedgerImportRun, user, data: bytes, types) -> LedgerImportRun:
    """``refresh_run`` for one month of a large file: the file is read under the large-file limit and only the months concerned are staged.

    An answer about the firm's own voucher types settles every waiting month of the file that asked about them, not this one alone.
    """
    client, document = run.client, run.document
    types = normalise_type_map(types)
    month = run.counts["date_from"][:7]
    wanted = {month}
    waiting = LedgerImportRun.objects.filter(
        firm_id=client.firm_id, client=client, kind=ImportKind.VOUCHERS, document=document, status=ImportStatus.PREVIEW
    )
    for counts in waiting.values_list("counts", flat=True):
        if any(normal_name(name) in types for name in counts.get("unknown_types", {})):
            wanted.add(counts["date_from"][:7])
    parsed = parse_vouchers(data, document.original_filename, max_bytes=voucher_file_limit(document.original_filename))
    fresh = None
    with transaction.atomic():
        for number, (name, vouchers) in enumerate(split_by_month(parsed.vouchers)):
            if name not in wanted:
                continue
            skipped = parsed.skipped if number == 0 else []  # as when it was first read: they ride with the first month
            staged, _reused = stage_month(client, user, vouchers, skipped, name, month_seed(document, types), types, document)
            replace_month(client, document, name, staged)
            if name == month:
                fresh = staged
    if fresh is None:
        raise TallyImportError("This month is no longer in the stored file. Upload it again.")
    return fresh


def stage_vouchers(client, membership, user, *, data: bytes, filename: str, date_from=None, date_to=None, voucher_types=None):
    """Read ``data`` and stage a preview. Returns ``(run, reused)``.

    ``voucher_types`` says which standard type each of the firm's own voucher types counts as (``{"GST SALE": "sales"}``).
    """
    _require_rights(membership, client)
    type_map = normalise_type_map(voucher_types)
    digest = hashlib.sha256(data + repr(sorted(type_map.items())).encode()).hexdigest() if type_map else hashlib.sha256(data).hexdigest()
    parsed = parse_vouchers(data, filename, max_bytes=settings.MAX_TALLY_IMPORT_BYTES)
    if len(parsed.companies) > 1:
        raise TallyImportError("This file has vouchers from more than one company. Export one company at a time.")
    document = _keep_file(client, user, data, filename)
    return _stage(client, user, parsed.vouchers, parsed.skipped, digest, date_from, date_to, type_map, document)


#: A staged import waits in the queue until a person posts or discards it; it does not lapse.
QUEUE_LIFETIME = datetime.timedelta(days=3650)


def _keep_file(client, user, data: bytes, filename: str) -> Document:
    """Keep the file as uploaded, as the client's evidence (and so the queue can re-read it). One object per file, whoever uploads it."""
    digest = Document.digest(data)
    document = Document.objects.filter(firm_id=client.firm_id, client=client, sha256=digest).first()
    if document is not None:
        return document
    storage = get_storage()
    key = storage.tenant_key(client.firm_id, "clients", str(client.pk), "tally", f"{digest}{os.path.splitext(filename)[1].lower()}")
    storage.put(key, data, content_type="application/json" if filename.lower().endswith(".json") else "application/xml")
    return Document.objects.create(
        firm_id=client.firm_id,
        client=client,
        kind=DocumentKind.TALLY_EXPORT,
        original_filename=filename[:255],
        sha256=digest,
        storage_key=key,
        byte_size=len(data),
        pipeline_tier=PipelineTier.MANUAL,
        status=DocumentStatus.PARSED,
        uploaded_by=user,
    )


def _overlap(client, first, last) -> dict:
    return {
        "entries": JournalEntry.objects.filter(firm_id=client.firm_id, client=client, entry_date__gte=first, entry_date__lte=last).count(),
        "statement_rows": 0,
    }


def stage_bank_reports(client, membership, user, *, reports: list[tuple[str, bytes, object]], date_from=None, date_to=None):
    """Stage one preview from Tally bank ledger reports, each for one of the client's bank accounts. Returns ``(run, reused)``.

    Each row becomes a two-line voucher between its account's ledger and the row's other ledger, and goes through the same plan, preview,
    confirm and undo as a vouchers export. A transfer between two of the client's own accounts is printed in both accounts' reports with the
    same identity, so reports staged together write it once. Like any bank voucher it is an entry only: no statement row is made.
    """
    _require_rights(membership, client)
    if not reports:
        raise TallyImportError("Choose at least one report.")
    merged: dict[str, ParsedVoucher] = {}
    skipped = []
    digest = hashlib.sha256()
    used: set[str] = set()
    for filename, data, account_id in reports:
        account = BankAccount.objects.filter(pk=account_id, firm_id=client.firm_id, client=client).first()
        if account is None:
            raise TallyImportError("Choose one of this client's bank accounts for each report.")
        if str(account.pk) in used:
            raise TallyImportError(f"Two reports are for {account}. Choose a different account for each report.")
        used.add(str(account.pk))
        report = parse_bank_report(data, filename, max_bytes=settings.MAX_TALLY_IMPORT_BYTES)
        digest.update(hashlib.sha256(data).digest() + str(account.pk).encode())
        for voucher in _vouchers_from_report(report, account.ledger_name):
            merged.setdefault(voucher.guid, voucher)  # the other side of a transfer is the same voucher
        skipped.extend(report.skipped)
    return _stage(client, user, list(merged.values()), skipped, digest.hexdigest(), date_from, date_to)


def _vouchers_from_report(report, bank_ledger: str) -> list[ParsedVoucher]:
    """The bank report's rows as two-line vouchers. The identity of each is the same from either bank's side."""
    seen: dict[str, int] = {}
    out = []
    for row in report.rows:
        pair = "|".join(sorted((normal_name(bank_ledger), normal_name(row.counter))))
        key = f"report|{row.date.isoformat()}|{row.number}|{abs(row.signed_paise)}|{pair}"
        seen[key] = seen.get(key, 0) + 1
        out.append(
            ParsedVoucher(
                ordinal=row.ordinal,
                guid=hashlib.sha256(f"{key}|{seen[key]}".encode()).hexdigest(),
                tally_type=row.voucher_type,
                number=row.number,
                date=row.date,
                party="",
                narration=row.narration,
                reference="",
                party_gstin="",
                own_gstin="",
                lines=(
                    VoucherLine(bank_ledger, row.signed_paise, False),
                    VoucherLine(row.counter, -row.signed_paise, False),
                ),
            )
        )
    return out


def _stage(client, user, all_vouchers, skipped, digest, date_from, date_to, type_map=None, document=None):
    vouchers = [v for v in all_vouchers if (date_from is None or v.date >= date_from) and (date_to is None or v.date <= date_to)]
    if not vouchers:
        if skipped and not all_vouchers:
            # Every voucher in the file was left out: say why, rather than suggest the file is empty.
            reasons = Counter(s.reason for s in skipped).most_common(2)
            why = "; ".join(f"{n} {'voucher' if n == 1 else 'vouchers'}: {reason}" for reason, n in reasons)
            raise TallyImportError(
                f"{'The one voucher' if len(skipped) == 1 else f'None of the {len(skipped)} vouchers'} in this file {'cannot' if len(skipped) == 1 else 'can'} be imported. {why}"
            )
        raise TallyImportError("There are no vouchers to import in this file for that period.")
    first, last = min(v.date for v in vouchers), max(v.date for v in vouchers)
    year = financial_year(first)

    through = editing.locked_through(client.pk)
    if through is not None and first <= through:
        raise editing.EntryLockedError(
            f"The books are signed off through {through:%d-%m-%Y}, so vouchers dated from {first:%d-%m-%Y} cannot be imported. "
            f"Only the client's senior CA or a firm administrator can reopen the books."
        )
    # Entries or bank rows already in these dates are a warning for the accountant to decide on, not a refusal: the same voucher
    # (by Tally's id) is never written twice, but a manual entry or an uploaded statement for the same money would be counted twice.
    overlap = _overlap(client, first, last)

    stamp = chart_stamp(client, year)
    existing = LedgerImportRun.objects.filter(
        firm_id=client.firm_id,
        client=client,
        kind=ImportKind.VOUCHERS,
        file_sha256=digest,
        status=ImportStatus.PREVIEW,
        chart_stamp=stamp,
        expires_at__gt=timezone.now(),
    ).first()
    if existing is not None:
        return existing, True

    facts = _facts(client)
    rows: list[dict] = []
    accounts_used: set[str] = set()
    counts = {"vouchers": 0, "will_post": 0, "will_make_bill": 0, "skipped": 0, "bank_waiting": 0, "bank_rows": 0, "stock_lines": 0, "by_type": {}, "unknown_types": {}, "type_map": dict(type_map or {})}
    for v in vouchers:
        plan = plan_voucher(v, facts, type_map)
        if not is_known_type(normal_name(v.tally_type), type_map):  # a type the firm made up: the person is asked what it counts as
            counts["unknown_types"][v.tally_type] = counts["unknown_types"].get(v.tally_type, 0) + 1
        counts["vouchers"] += 1
        counts["by_type"][v.tally_type] = counts["by_type"].get(v.tally_type, 0) + 1
        row = {
            "ordinal": v.ordinal, "guid": v.guid, "type": v.tally_type, "number": v.number, "date": v.date.isoformat(),
            "party": v.party, "total_paise": sum(line.signed_paise for line in v.lines if line.signed_paise > 0),
            "action": "post", "bill": False, "reason": "", "note": "",
        }
        if isinstance(plan, Planned):
            counts["will_post"] += 1
            counts["will_make_bill"] += 1 if plan.bill else 0
            row.update(
                bill=plan.bill is not None,
                note=plan.note,
                voucher_type=plan.voucher_type,
                type_name=plan.type_name,
                entry_kind=plan.entry_kind,
                lines=[[line.ledger, line.signed_paise, [list(b) for b in line.bills]] for line in v.lines],
                narration=v.narration,
                reference=v.reference,
                gstin=v.party_gstin,
                own_gstin=v.own_gstin,
                figures=dataclasses.asdict(plan.bill) if plan.bill else None,
                items=(
                    [[i.name, i.unit, i.quantity, i.value_paise] for i in v.items] if plan.voucher_type in _STOCK_DIRECTION else []
                ),
                bank_accounts=list(plan.bank_accounts),
            )
            counts["stock_lines"] += len(v.items) if plan.voucher_type in _STOCK_DIRECTION else 0
            accounts_used.update(plan.bank_accounts)
        else:
            row["action"], row["reason"] = "skip", plan.reason
            counts["skipped"] += 1
        rows.append(row)
    for s in skipped:
        counts["skipped"] += 1
        rows.append({
            "ordinal": s.ordinal, "guid": "", "type": "", "number": s.name, "date": "", "party": "", "total_paise": 0,
            "action": "skip", "bill": False, "reason": s.reason, "note": "",
        })
    counts["date_from"], counts["date_to"] = first.isoformat(), last.isoformat()

    overlap["statement_rows"] = (
        StatementTransaction.objects.filter(
            firm_id=client.firm_id, bank_account_id__in=accounts_used, value_date__gte=first, value_date__lte=last
        ).count()
        if accounts_used
        else 0
    )
    counts["existing_entries"], counts["existing_statement_rows"] = overlap["entries"], overlap["statement_rows"]

    run = LedgerImportRun.objects.create(
        firm_id=client.firm_id,
        client=client,
        kind=ImportKind.VOUCHERS,
        financial_year=year,
        uploaded_by=user,
        file_sha256=digest,
        source_format="xml",
        include_openings=False,
        books_from=first,
        counts=counts,
        rows=rows,
        chart_stamp=stamp,
        expires_at=timezone.now() + QUEUE_LIFETIME,
        document=document,
    )
    return run, False


# ---------------------------------------------------------------------------
# Confirming
# ---------------------------------------------------------------------------


class _Refused(Exception):
    """A rule stopped this one voucher. The message is shown against it."""


def check_postable(run: LedgerImportRun, membership, *, allow_overlap: bool = False) -> None:
    """Raise the reason this queued import cannot be posted now (rights, state, ledgers changed, entries already in its dates)."""
    client = run.client
    _require_rights(membership, client)
    if run.kind != ImportKind.VOUCHERS:
        raise TallyImportError("This is not a vouchers import.")
    if run.status != ImportStatus.PREVIEW or run.expires_at <= timezone.now():
        raise TallyImportError("This import has been discarded or has expired. Upload the file again.")
    if chart_stamp(client, run.financial_year) != run.chart_stamp:
        raise TallyRunStaleError("The client's ledgers changed since this import was read. Read it again, and then post it.")
    _recheck_period(client, run, allow_overlap)


def discard_run(run: LedgerImportRun, membership) -> LedgerImportRun:
    """Take a queued import out of the queue. The stored file stays with the client's documents."""
    _require_rights(membership, run.client)
    with transaction.atomic():
        # Read again under a lock: a worker may have started posting since this request read the run.
        fresh = LedgerImportRun.objects.select_for_update().get(pk=run.pk)
        if fresh.kind != ImportKind.VOUCHERS or fresh.status != ImportStatus.PREVIEW:
            raise TallyImportError("Only an import still waiting to be posted can be discarded.")
        if (fresh.result or {}).get("posting"):
            raise TallyImportError("This import is being posted now. It can be discarded once that has finished.")
        fresh.status = ImportStatus.DISCARDED
        fresh.save(update_fields=["status"])
    return fresh


def refresh_run(run: LedgerImportRun, membership, user, *, voucher_types=None) -> LedgerImportRun:
    """Read the stored file again against the client's ledgers as they stand now, and queue that in place of this one.

    The queue is long-lived, so the ledgers can change between reading a file and posting it. Nothing needs uploading again.
    """
    client = run.client
    _require_rights(membership, client)
    if run.kind != ImportKind.VOUCHERS or run.status != ImportStatus.PREVIEW:
        raise TallyImportError("Only an import still waiting to be posted can be read again.")
    if (LedgerImportRun.objects.filter(pk=run.pk).values_list("result", flat=True).first() or {}).get("posting"):
        raise TallyImportError("This import is being posted now. It can be read again once that has finished.")
    document = run.document
    if document is None or not document.storage_key:
        raise TallyImportError("The file for this import is no longer stored, so it cannot be read again. Upload it again.")
    try:
        StorageAdapter.verify_tenant_key(document.storage_key, client.firm_id)
        data = get_storage().get(document.storage_key)
    except (PermissionError, FileNotFoundError, KeyError):
        raise TallyImportError("The file for this import is no longer stored, so it cannot be read again. Upload it again.") from None
    types = voucher_types if voucher_types is not None else run.counts.get("type_map")
    if len(data) > settings.TALLY_SYNC_READ_BYTES:
        return _read_months_again(run, user, data, types)
    fresh, _reused = stage_vouchers(client, membership, user, data=data, filename=document.original_filename, voucher_types=types)
    if fresh.pk != run.pk:  # only if nobody started posting the old one meanwhile
        _set_aside([run.pk])
    return fresh


def confirm_vouchers(run: LedgerImportRun, membership, user, *, allow_overlap: bool = False, on_progress=None) -> LedgerImportRun:
    """Write every voucher the preview marked ``post``, each in its own transaction. Idempotent.

    ``allow_overlap`` is the accountant's say-so that entries or bank rows already in these dates may stay beside the import;
    ``on_progress(done, total)`` is told as the vouchers are written.
    """
    client = run.client
    if run.status == ImportStatus.CONFIRMED:
        return run
    check_postable(run, membership, allow_overlap=allow_overlap)
    ledgers = former_ledgers(client) | {normal_name(a.name): a for a in LedgerAccount.objects.filter(firm_id=client.firm_id, client=client)}
    done = set(TallyVoucher.objects.filter(firm_id=client.firm_id, client=client).values_list("guid", flat=True))
    result = {"posted": 0, "bills": 0, "skipped": 0, "failed": [], "bank_rows": 0, "unmatched_bills": 0, "stock_entries": 0}
    todo = sorted((r for r in run.rows if r["action"] == "post"), key=lambda r: (r["date"], r["ordinal"]))
    for count, row in enumerate(todo, start=1):
        if on_progress is not None and (count % 10 == 0 or count == len(todo)):
            on_progress(count - 1, len(todo))
        if row["guid"] in done:
            result["skipped"] += 1
            continue
        try:
            with transaction.atomic():
                outcome = _write(client, user, run, row, ledgers)
        except _Refused as exc:
            result["failed"].append({"guid": row["guid"], "reason": str(exc)})
            continue
        except Exception as exc:  # one voucher must not stop the rest; its own savepoint has rolled back
            logger.warning("A Tally voucher could not be written (%s)", type(exc).__name__)
            result["failed"].append({"guid": row["guid"], "reason": "The voucher could not be written."})
            continue
        done.add(row["guid"])
        result["posted"] += 1
        result["bank_rows"] += outcome["bank_rows"]
        result["unmatched_bills"] += outcome["unmatched"]
        result["stock_entries"] += outcome["stock"]
        if outcome["bill"]:
            result["bills"] += 1
        elif outcome["bill"] is None:
            result["failed"].append({"guid": row["guid"], "reason": "Posted, but no bill was made: a duplicate invoice number."})
    try:
        with transaction.atomic():
            rule_ids = learn_rules(client, run, user)
    except Exception as exc:  # learning is a bonus; it must never undo or block the books
        logger.warning("Learning from a Tally import failed (%s)", type(exc).__name__)
        rule_ids = []
    # Payments Tally tied to no bill go to the oldest ones, now that this run's bills and payments are all in.
    try:
        result["matched_oldest_first"] = oldest_first.rebuild(client)
    except Exception as exc:  # the books are right without it; the payments simply stay unallocated
        logger.warning("Matching payments to the oldest bills failed (%s)", type(exc).__name__)
    result["rules_learned"] = len(rule_ids)
    result["rule_ids"] = rule_ids
    # Conditional: a run that is no longer waiting (discarded by someone meanwhile) is never turned back into a posted one.
    stamp = timezone.now()
    changed = LedgerImportRun.objects.filter(pk=run.pk, status=ImportStatus.PREVIEW).update(
        status=ImportStatus.CONFIRMED, result=result, confirmed_by=user, confirmed_at=stamp
    )
    if not changed:
        logger.warning("A Tally import changed state while it was being posted; its vouchers were written and are kept")
    run.refresh_from_db()
    return run


def _recheck_period(client, run, allow_overlap: bool = False) -> None:
    """Look at the period again before anything is written: the preview's warning may have grown, and a person must have said yes to it."""
    first = datetime.date.fromisoformat(run.counts["date_from"])
    last = datetime.date.fromisoformat(run.counts["date_to"])
    entries = _overlap(client, first, last)["entries"]
    accounts = {a for r in run.rows for a in _row_bank_accounts(r)}
    statement_rows = (
        StatementTransaction.objects.filter(firm_id=client.firm_id, bank_account_id__in=accounts, value_date__gte=first, value_date__lte=last).count()
        if accounts
        else 0
    )
    if allow_overlap or not (entries or statement_rows):
        return
    parts = []
    if entries:
        parts.append(f"{entries} entries")
    if statement_rows:
        parts.append(f"{statement_rows} bank statement rows")
    raise TallyOverlapError(
        f"This client already has {' and '.join(parts)} between {first:%d-%m-%Y} and {last:%d-%m-%Y}. Importing on top can count the same money "
        f"twice. Confirm that you want to import anyway, or take the other entries out first."
    )


def _row_bank_accounts(row) -> set[str]:
    """The bank accounts a staged voucher moves money in. A run staged before bank vouchers stopped becoming statement rows keeps
    them under ``bank``; it is read here only to warn about an overlap, and never to write a row."""
    accounts = set(row.get("bank_accounts") or [])
    if row.get("bank"):
        accounts.update(leg[1] for leg in row["bank"]["legs"])
    return accounts


def _write(client, user, run, row, ledgers) -> dict:
    """Write one voucher. ``bill`` in the answer is True when a bill was made, False when none was meant, None when it clashed."""
    date = datetime.date.fromisoformat(row["date"])
    through = editing.locked_through(client.pk)
    if through is not None and date <= through:
        raise _Refused(f"The books are signed off through {through:%d-%m-%Y}.")
    figures = row.get("figures")
    year = financial_year(date)

    bill_party = _party_for(client, figures, row, ledgers) if figures else None
    line_ledgers = [ledgers[normal_name(name)] for name, _signed, _bills in row["lines"]]
    parties = {p.ledger_id: p for p in Party.objects.filter(firm_id=client.firm_id, client=client, ledger__in=line_ledgers)}
    for ledger in line_ledgers:
        if ledger.pk not in parties and ledger.group in (LedgerGroup.DEBTOR, LedgerGroup.CREDITOR):
            party = _party_of_ledger(client, ledger)
            if party is not None:
                parties[ledger.pk] = party
    if bill_party is not None:
        parties[bill_party.ledger_id] = bill_party

    narration = row["narration"] or f"{row['type']} {row['number']} (from Tally)".strip()
    # A bank voucher is a plain entry like any other: no statement row is made for it. A run staged before that was so may still
    # name the bank kind, which needs a statement row behind it, so it is written as the plain kind it now is.
    entry_kind = EntryKind.JOURNAL if row["entry_kind"] == EntryKind.BANK else row["entry_kind"]
    if row.get("type_name"):  # the firm's own voucher type: made here, once, when its first voucher posts
        CustomVoucherType.objects.get_or_create(
            firm_id=client.firm_id, client=client, name=row["type_name"], defaults={"parent": row["voucher_type"]}
        )
    entry = JournalEntry.objects.create(
        firm_id=client.firm_id,
        client=client,
        entry_no=allocate_voucher_number(client, year, row["voucher_type"], row.get("type_name", "")),
        financial_year=year,
        entry_date=date,
        voucher_type=row["voucher_type"],
        type_name=row.get("type_name", ""),
        entry_kind=entry_kind,
        narration=narration,
        approved_by=user,
        approved_at=timezone.now(),
        marker=EntryMarker.NONE,
    )
    lines = [
        JournalLine.build(
            entry=entry,
            ledger_account=ledger,
            party=parties.get(ledger.pk),
            direction=Direction.DEBIT if signed > 0 else Direction.CREDIT,
            amount_paise=abs(signed),
        )
        for ledger, (_name, signed, _bills) in zip(line_ledgers, row["lines"], strict=True)
    ]
    JournalLine.objects.bulk_create(lines)
    TallyVoucher.objects.create(
        firm_id=client.firm_id, client=client, run=run, guid=row["guid"], tally_type=row["type"],
        tally_number=row["number"], reference=(row.get("reference") or "")[:64], entry=entry,
    )
    if not figures:
        _keep_gstin(row, line_ledgers, parties)
    unmatched = _settle(client, lines, row["lines"], money=row["voucher_type"] in oldest_first.MONEY_VOUCHERS)
    made = _bill(client, bill_party, entry, row, figures, date, year) if figures else False
    stock = _stock(client, user, run, row, date)
    return {"bill": made, "unmatched": unmatched, "bank_rows": 0, "stock": stock}


def _party_for(client, figures, row, ledgers) -> Party:
    ledger = ledgers[normal_name(figures["party_ledger"])]
    customer = figures["kind"] in (BillKind.SALES, BillKind.CREDIT_NOTE)
    role = PartyRole.CUSTOMER if customer else PartyRole.VENDOR
    party = Party.objects.filter(firm_id=client.firm_id, client=client, ledger=ledger).first()
    if party is None:
        party, _ = Party.objects.get_or_create(
            firm_id=client.firm_id, client=client, canonical_name=ledger.name, defaults={"role": role}
        )
        if party.ledger_id not in (None, ledger.pk):
            raise _Refused(f"A party named {ledger.name!r} already uses a different ledger.")
        if party.ledger_id is None:
            party.ledger = ledger
    if party.role != role and party.role != PartyRole.BOTH:
        party.role = PartyRole.BOTH
    if row.get("gstin") and not party.gstin:
        party.set_gstin(row["gstin"])
    party.save()
    return party


def _stock(client, user, run, row, date) -> int:
    """The movements of an item invoice's stock items, for the stock register. Goods in or out depends on the voucher's type."""
    direction = _STOCK_DIRECTION.get(row["voucher_type"])
    items = row.get("items") or []
    if direction is None or not items:
        return 0
    note = f"Tally {row['type']} {row['number']}"[:300]
    StockEntry.objects.bulk_create(
        [
            StockEntry(
                firm_id=client.firm_id,
                client=client,
                kind=StockEntryKind.TALLY,
                entry_date=date,
                direction=direction,
                name=name[:200],
                unit=unit[:16],
                quantity=Decimal(quantity),
                value_paise=value,
                note=note,
                created_by=user,
                run=run,
            )
            for name, unit, quantity, value in items
        ]
    )
    return len(items)


def _party_of_ledger(client, ledger) -> Party | None:
    """A debtor or creditor ledger is a party, so a payment on it can settle that party's bills. None when the name is taken."""
    role = PartyRole.CUSTOMER if ledger.group == LedgerGroup.DEBTOR else PartyRole.VENDOR
    party, _ = Party.objects.get_or_create(
        firm_id=client.firm_id, client=client, canonical_name=ledger.name, defaults={"role": role}
    )
    if party.ledger_id is None and not Party.objects.filter(ledger=ledger).exists():
        party.ledger = ledger
        party.save(update_fields=["ledger"])
    return party if party.ledger_id == ledger.pk else None


def _keep_gstin(row, line_ledgers, parties) -> None:
    """A journal names its party's GSTIN too (transport is often booked that way): keep it on a party that has none."""
    if not (row.get("gstin") and row.get("party")):
        return
    for ledger in line_ledgers:
        party = parties.get(ledger.pk)
        if party is not None and normal_name(ledger.name) == normal_name(row["party"]) and not party.gstin:
            party.set_gstin(row["gstin"])
            party.save()


def _bill_name(row, f) -> str:
    """What a purchase is called: the name Tally gave the bill (payments quote it), else the supplier's invoice number, else
    Tally's own voucher number."""
    party = normal_name(f["party_ledger"])
    named = {ref for name, _signed, bills in row["lines"] if normal_name(name) == party for ref, kind, _ in bills if kind == "New Ref"}
    return named.pop() if len(named) == 1 else (row.get("reference") or row["number"])


def _bill(client, party, entry, row, f, date, year) -> bool | None:
    purchase = f["kind"] in (BillKind.PURCHASE, BillKind.DEBIT_NOTE)
    # GSTR-2B knows a purchase by the supplier's number; a sale is known by ours.
    reference = (_bill_name(row, f) if purchase else row["number"] or row["reference"])[:64]
    identity = supplier_identity(party.gstin, party.pk) if purchase else supplier_identity(row.get("own_gstin", ""), client.pk)
    own = normalise_gstin(row.get("own_gstin", ""))
    try:
        with transaction.atomic():
            Bill.objects.create(
                firm_id=client.firm_id,
                client=client,
                party=party,
                kind=f["kind"],
                direction=Direction.CREDIT if f["kind"] in (BillKind.PURCHASE, BillKind.CREDIT_NOTE) else Direction.DEBIT,
                reference=reference,
                bill_date=date,
                booked_on=date,
                financial_year=year,
                taxable_paise=f["taxable_paise"],
                cgst_paise=f["cgst_paise"],
                sgst_paise=f["sgst_paise"],
                igst_paise=f["igst_paise"],
                cess_paise=f["cess_paise"],
                round_off_paise=f["round_off_paise"],
                tds_paise=f.get("tds_paise", 0),
                rcm=f.get("rcm", False),
                total_paise=f["total_paise"],
                entry=entry,
                invoice_key=invoice_key(client.firm_id, identity, reference),
                own_gstin_hash=blind_index(own, client.firm_id, CRYPTO_PURPOSE) if own else "",
            )
    except IntegrityError:
        return None
    return True


def _settle(client, line_objects, row_lines, *, money: bool = False) -> int:
    """Settle bills the way Tally's bill allocations say. Returns how many references could not be applied.

    ``money`` is a payment or receipt: a new reference on one of those is money Tally holds under its own name, not a bill.
    """
    unmatched = 0
    for obj, (_name, _signed, bills) in zip(line_objects, row_lines, strict=True):
        if obj.party_id is None:
            continue
        for ref, kind, paise in bills:
            if kind == "New Ref" and not money:
                continue  # this line is the bill itself
            bill = None
            if kind == "Agst Ref":
                bill = (
                    Bill.objects.filter(firm_id=client.firm_id, client=client, party_id=obj.party_id, reference=ref[:64])
                    .exclude(direction=obj.direction)
                    .first()
                )
                if bill is not None:
                    oldest_first.release(client, bills=[bill])  # Tally's own word comes before the system's match
            try:
                against = min(paise, open_amount(bill), line_unallocated(obj)) if bill is not None else 0
                if against > 0:
                    allocate(obj, amount_paise=against, bill=bill)
                rest = min(paise - against, line_unallocated(obj))
                if rest > 0:
                    allocate(obj, amount_paise=rest, kind=AllocationKind.ADVANCE if kind in ("Advance", "New Ref") else AllocationKind.ON_ACCOUNT)
                if bill is None and kind == "Agst Ref":
                    unmatched += 1  # named a bill that is not in these books: left on account for a person to apply
            except BillingError:
                unmatched += 1
    return unmatched


# ---------------------------------------------------------------------------
# Undoing
# ---------------------------------------------------------------------------


def undo_run(run: LedgerImportRun, membership, user) -> LedgerImportRun:
    """Take every entry a confirmed run wrote back out, while nothing outside the run depends on them."""
    client = run.client
    _require_rights(membership, client)
    if run.kind != ImportKind.VOUCHERS or run.status != ImportStatus.CONFIRMED:
        raise TallyImportError("Only an applied vouchers import can be undone.")
    with transaction.atomic():
        links = list(
            TallyVoucher.objects.select_for_update(of=("self",))
            .filter(firm_id=client.firm_id, client=client, run=run)
            .select_related("entry")
        )
        entry_ids = [link.entry_id for link in links]
        # The system's own matches are not somebody's work to protect: another month's payment on a bill of this one is let go.
        oldest_first.release(client, bills=list(Bill.objects.filter(entry__in=entry_ids).values_list("pk", flat=True)))
        for link in links:
            editing.require_editable(link.entry)
            bill = Bill.objects.filter(entry=link.entry).first()
            # Payments this same import wrote are taken back with it; one a person has entered since is not.
            if bill is not None and bill.allocations.exclude(line__entry_id__in=entry_ids).exists():
                raise TallyImportError(
                    f"Invoice {bill.reference!r} has a payment or adjustment applied to it, so this import cannot be "
                    f"undone. Release the payment first."
                )
        BillAllocation.objects.filter(line__entry_id__in=entry_ids).delete()
        StockEntry.objects.filter(firm_id=client.firm_id, client=client, run=run).delete()
        for link in links:
            entry = JournalEntry.objects.select_for_update().get(pk=link.entry_id)
            editing.record_change(
                entry, ChangeAction.REMOVED, actor=user, before=editing.snapshot(entry), note="Tally import undone"
            )
            Bill.objects.filter(entry=entry).delete()
            link.delete()
            entry.lines.all().delete()
            entry.delete()
        # Rules this import learned that nothing has used yet go back with it.
        ClassificationRule.objects.filter(
            firm_id=client.firm_id, client=client, pk__in=run.result.get("rule_ids", []), hit_count=0
        ).delete()
        # The placeholder statements, their rows and the rows' placements go with the entries they carried.
        Document.objects.filter(
            firm_id=client.firm_id, client=client, kind=DocumentKind.TALLY_EXPORT, original_filename=_doc_name(run)
        ).delete()
        run.status = ImportStatus.DISCARDED
        run.result = {**run.result, "undone": len(links)}
        run.save(update_fields=["status", "result"])
        oldest_first.rebuild(client)
    return run
