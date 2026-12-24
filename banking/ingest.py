"""Upload bytes in, proved rows out.

The only entry point business code should use is :func:`ingest_statement`. It
runs the whole path in one place so the ordering of its steps is a property of
the system rather than of whoever wired it up:

    bytes -> document registry -> text layer -> detect bank
          -> parse and prove -> continuity check -> persist

Three of those steps are refusals rather than transformations. A scan is
rejected instead of being parsed to zero rows; a statement whose arithmetic does
not close raises before anything is written; and a statement that does not
continue from the last one for that account is a blocking warning, not something
quietly absorbed. Nothing partially-parsed reaches the database, because the
alternative is a client's books silently missing a page.

The caller supplies the tenant context. This module never opens one: a function
that sets its own firm context can be called with the wrong firm and will
happily comply, whereas one that inherits the ambient context cannot.
"""

from __future__ import annotations

import datetime
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from django.db import transaction

from banking import coverage, openings, scan
from banking.models import AccountKind, BankAccount, Statement, StatementTransaction
from banking.parsers import ParsedStatement, detect_parser
from banking.parsers.base import StatementParseError
from banking.parsers.explain import cut_short
from banking.parsers.sections import end_where_cut, read_joined, row_key
from core.models import Client
from core.money import format_inr
from documents.models import Document, DocumentKind, DocumentStatus, PipelineTier
from integrations import debug_archive, files
from integrations.registry import get_llm, get_storage


class StatementContinuityError(RuntimeError):
    """Kept so queued jobs that name it still load. Nothing raises it: a statement that leaves a gap is loaded, and the gap is shown on the
    account until the statement that fills it arrives (``banking.coverage``)."""


class StatementConflictError(RuntimeError):
    """This statement and one on file print different transactions for the same days. Both cannot be right, so neither is guessed."""


@dataclass(frozen=True)
class IngestResult:
    statement: Statement
    document: Document
    #: None when this file had already been ingested -- it is not re-parsed, so
    #: there is no fresh parse to hand back.
    parsed: ParsedStatement | None
    rows_created: int
    rows_already_present: int
    #: False when this exact file had been ingested before. The caller gets the
    #: original statement back rather than a duplicate or an exception, because
    #: re-uploading the same file is a user action, not a user error.
    is_new: bool
    #: True when the account's opening was filled in from this very statement, or
    #: could not be, so a person should look at it. A client onboarding mid-year
    #: has history this system never saw.
    needs_opening_confirmation: bool = False
    #: True when the statement printed an opening balance of nothing that its rows contradict, so the opening shown was worked
    #: back from the first row. The person is told to check it against the client's books.
    opening_inferred: bool = False
    #: What the books said this account held the day before the statement starts, when that differs from the statement's own
    #: opening and everything before it is posted (typically history imported from Tally). None when they agree or cannot be told.
    books_balance_before_paise: int | None = None
    #: The statement's opening beside the books' closing the day before. None for a file already on record.
    opening: openings.OpeningCheck | None = None
    #: Periods the bank itself says it stopped printing at its entry limit (see ``banking.parsers.explain.cut_short``). The rows that
    #: are there prove out, so nothing else would reveal that the last ones are absent.
    cut_short: tuple[dict, ...] = ()
    #: Every stretch this file gave. More than one when it is several statements joined together with a gap or two accounts among them;
    #: ``statement`` is the first.
    statements: tuple[Statement, ...] = ()
    #: Parts of a joined file that could not be read, as ``{"pages", "period", "message"}``. The rest was loaded.
    unread: tuple[dict, ...] = ()
    #: Rows a joined file prints more than once, counted once.
    repeated_in_file: int = 0

    @property
    def bank_account(self) -> BankAccount:
        return self.statement.bank_account


class StatementOverlapsTallyError(RuntimeError):
    """This account's rows for these dates already came in from a Tally import, so the statement would count them twice."""


class StatementElsewhereError(RuntimeError):
    """Kept so queued jobs that name it still load. Nothing raises it: the same file for two clients is two documents."""


class _ScanReader:
    """Stands in for a parser on a statement read from page images, so its rows say where they came from."""

    version = "scan-1"


@dataclass(frozen=True)
class FileRead:
    """A statement file read and proved, before anything is written: what :func:`ingest_statement` persists."""

    loaded: object
    document: object
    parsed: ParsedStatement
    parser: object
    tier: str
    #: The stretches of a joined file (``banking.parsers.sections``); empty for an ordinary statement, which is ``parsed``.
    parts: tuple[ParsedStatement, ...] = ()
    unread: tuple[dict, ...] = ()
    repeated: int = 0


def already_ingested(client: Client, data: bytes) -> IngestResult | None:
    """The original result if this very file already produced a statement for ``client`` (it is then not read again)."""
    existing = Document.objects.filter(firm_id=client.firm_id, client=client, sha256=Document.digest(data)).first()
    statements = tuple(existing.statements.order_by("period_start")) if existing is not None else ()
    if statements and len(statements) >= statements[0].file_parts:
        statement = statements[0]
        return IngestResult(
            statement=statement,
            document=existing,
            parsed=None,
            rows_created=0,
            rows_already_present=sum(s.transaction_count for s in statements),
            is_new=False,
            statements=statements,
        )
    return None


def read_statement_file(
    *, client: Client, data: bytes, filename: str = "", layout: dict | None = None, password: str | None = None
) -> FileRead:
    """Open, read and prove a statement file. The slow part (about 19 s for 238 pages) and the part with no database in it.

    Nothing is written and no tenant is needed for the text path, so a caller can run it with no transaction open. The one
    thing that can reach out is the model reading a scanned page, and it too writes nothing here.
    """
    loaded = files.load(data, filename, password)
    document = loaded.document
    tier = PipelineTier.TEXT_LAYER
    scanned = scan.needs_vision(document)
    with debug_archive.trace("statement", client=client, name=filename or "statement") as archive:
        archive.text("extracted.txt", document.text)
        if scanned and scan.enabled():
            # A page with no text cannot be read as text. The page images are read by the model instead, and what comes
            # back must prove out against the statement's own balances like any other read.
            parsed = scan.read_statement(data, document, get_llm(), client=client, page_images=loaded.images)
            parser = _ScanReader
            tier = PipelineTier.VISION
            parts, unread, repeated = (), (), 0
        else:
            parser = detect_parser(document, layout) if layout else detect_parser(document)
            parts, unread, repeated = (), (), 0
            try:
                parsed = parser.parse(document)
            except StatementParseError:
                # Several statements joined into one file do not follow on from each other as one. Each is read on its own instead;
                # when none can be, the first refusal stands, since it says what is wrong with the file as a whole.
                def one(section):
                    return (detect_parser(section, layout) if layout else detect_parser(section)).parse(section)

                joined = read_joined(document, one)
                if joined is None:
                    raise
                parts, unread, repeated = joined.parts, joined.unread, joined.repeated
                parsed = parts[0]
            else:
                if cut_short(document.text):
                    parsed = end_where_cut(parsed, document.text)
        if debug_archive.enabled():
            archive.json(
                "outcome.json",
                {
                    "reader": parser.__name__ if hasattr(parser, "__name__") else type(parser).__name__,
                    "tier": str(tier),
                    "bank_code": parsed.bank_code,
                    "period": [str(parsed.period_start), str(parsed.period_end)],
                    "opening_balance_paise": parsed.opening_balance_paise,
                    "closing_balance_paise": parsed.closing_balance_paise,
                    "rows": len(parsed.transactions),
                    "stated_total_debit_paise": parsed.stated_total_debit_paise,
                    "stated_total_credit_paise": parsed.stated_total_credit_paise,
                },
            )
    return FileRead(loaded=loaded, document=document, parsed=parsed, parser=parser, tier=tier, parts=parts, unread=unread, repeated=repeated)


def ingest_statement(
    *,
    client: Client,
    data: bytes,
    filename: str = "",
    uploaded_by=None,
    store_original: bool = True,
    allow_gap: bool = False,
    layout: dict | None = None,
    password: str | None = None,
    read: FileRead | None = None,
) -> IngestResult:
    """Parse ``data`` as a bank statement for ``client`` and persist its rows.

    ``read`` is the file already read by :func:`read_statement_file` (a worker reads first, outside any transaction, then
    writes); without it the file is read here.
    """
    digest = Document.digest(data)
    repeat = already_ingested(client, data)
    if repeat is not None:
        return repeat
    # Registered by an earlier attempt that failed before producing a statement, or nothing at all.
    existing = Document.objects.filter(firm_id=client.firm_id, client=client, sha256=digest).first()

    if read is None:
        read = read_statement_file(client=client, data=data, filename=filename, layout=layout, password=password)
    loaded, document, parser = read.loaded, read.document, read.parser

    with transaction.atomic():
        # ``existing`` here means the file was registered by an earlier attempt
        # that failed before producing a statement. Reuse the row rather than
        # colliding with its unique hash, and bring its status up to date.
        record = existing or Document(
            firm_id=client.firm_id,
            client=client,
            kind=DocumentKind.BANK_STATEMENT,
            sha256=digest,
            uploaded_by=uploaded_by,
        )
        record.original_filename = filename[:255] or record.original_filename
        record.byte_size = len(data)
        record.page_count = document.page_count
        record.pipeline_tier = read.tier
        record.status = DocumentStatus.PARSED
        record.failure_reason = ""
        record.save()

        statements, created, skipped = [], 0, 0
        parts = read.parts or (read.parsed,)
        for part in parts:
            account = _account_for(client, part)
            kept = record.statements.filter(bank_account=account, period_start=part.period_start, period_end=part.period_end).first()
            if kept is not None:  # this part of the file is still on file; only what was removed is put back
                statements.append(kept)
                skipped += len(part)
                continue
            _refuse_over_tally_history(account, part)
            _refuse_conflict(account, part)
            statement = Statement.objects.create(
                firm_id=client.firm_id,
                document=record,
                bank_account=account,
                period_start=part.period_start,
                period_end=part.period_end,
                opening_balance_paise=part.opening_balance_paise,
                closing_balance_paise=part.closing_balance_paise,
                total_debit_paise=part.total_debit_paise,
                total_credit_paise=part.total_credit_paise,
                transaction_count=len(part),
                file_parts=len(parts),
                parser=part.bank_code,
                parser_version=parser.version,
            )
            new, known = _persist_rows(statement, account, part)
            statements.append(statement)
            created += new
            skipped += known

        # Once for each account, when every part of the file is in: the earliest of them is what the books start from.
        accounts = {s.bank_account_id: s.bank_account for s in statements}
        for statement in statements:
            statement.bank_account = accounts[statement.bank_account_id]
        for account in accounts.values():
            openings.refresh(account)

        # Last, so a file that is refused above leaves nothing in storage.
        if store_original:
            record.storage_key = _store_original(client, digest, data, loaded.extension, loaded.content_type)
            record.save(update_fields=["storage_key"])

    first = statements[0]
    opening = openings.check(first.bank_account, first)
    return IngestResult(
        statement=first,
        document=record,
        parsed=read.parsed,
        rows_created=created,
        rows_already_present=skipped,
        is_new=True,
        needs_opening_confirmation=opening.status in ("UNKNOWN", "CALCULATED") or opening_to_confirm(first.bank_account) is not None,
        opening_inferred=read.parsed.opening_inferred,
        books_balance_before_paise=_books_disagree(first.bank_account, read.parsed),
        opening=opening,
        cut_short=tuple(cut_short(document.text)),
        statements=tuple(statements),
        unread=read.unread,
        repeated_in_file=read.repeated,
    )


def opening_to_confirm(account: BankAccount, cover=None) -> dict | None:
    """The opening balance a person should confirm, as ``{"as_of", "balance_paise"}``, or ``None`` when the one on record stands.

    Asked for when there is none yet, and again when statements from before it have arrived and run up to it without a gap: the books then
    begin earlier, and what the later opening stood for is now in the rows. Until it is moved those earlier rows cannot be posted
    (``ledger.approval``), or the same money would be counted in the opening and again in the entries.
    """
    spans = (cover or coverage.coverage(account)).spans
    if not spans:
        return None
    if not account.has_opening_balance:
        return {"as_of": spans[0].start, "balance_paise": spans[0].opening_paise}
    reaching = next((s for s in spans if s.start < account.opening_as_of <= s.end), None)
    if reaching is None:
        # The earlier statement may end the day before the opening's date, with the later statements not on file at all.
        day_before = account.opening_as_of - datetime.timedelta(days=1)
        reaching = next((s for s in spans if s.end == day_before and s.closing_paise == account.opening_balance_paise), None)
    return {"as_of": reaching.start, "balance_paise": reaching.opening_paise} if reaching else None


def _books_disagree(account: BankAccount, parsed: ParsedStatement) -> int | None:
    """The books' balance for this account on the day before the statement, when it is not what the statement opens at.

    Said only when the books can answer: the opening balance is confirmed on or before that day and nothing up to it waits to be
    posted. A difference then is a real break between the client's history (a Tally import, an earlier statement) and the bank, which
    month-end reconciliation would show only when someone asks for that exact day.
    """
    from ledger.reconciliation import _unapproved_up_to, ledger_balance

    day_before = parsed.period_start - datetime.timedelta(days=1)
    if not account.has_opening_balance or account.opening_as_of > day_before:
        return None
    if any(gap.before <= parsed.period_start for gap in coverage.coverage(account).gaps):
        return None  # a missing period explains it, and is shown as one
    if _unapproved_up_to(account, day_before):
        return None
    books = ledger_balance(account, day_before)
    return books if books != parsed.opening_balance_paise else None


class OpeningDiffersError(RuntimeError):
    """The opening balance typed disagrees with the statement that starts on that date, and nobody said it should."""


def check_against_statement(account: BankAccount, *, balance_paise: int, as_of) -> None:
    """Refuse an opening that contradicts the statement beginning on its date, unless the person says it is meant.

    A client's books can legitimately open at a figure other than the statement's (it onboarded earlier, or the statement
    is a later extract), so a difference is allowed, but never silently: a sign slip on an overdraft (typing 41,64,365.67
    for -41,74,365.67) looks entirely plausible and misstates every balance from then on.
    """
    statement = (
        Statement.objects.filter(firm_id=account.firm_id, bank_account=account, period_start=as_of)
        .order_by("period_start")
        .first()
    )
    if statement is None or statement.opening_balance_paise == int(balance_paise):
        return
    printed = statement.opening_balance_paise
    entered = int(balance_paise)
    sign_flipped = printed != 0 and entered != 0 and (printed < 0) != (entered < 0)
    why = (
        "It has the opposite sign: a negative figure is an overdrawn account."
        if sign_flipped
        else f"It differs by {format_inr(abs(entered - printed))}."
    )
    raise OpeningDiffersError(
        f"The statement beginning {as_of:%d-%m-%Y} opens at {format_inr(printed)}, but you entered {format_inr(entered)}. "
        f"{why} If the books really open at your figure, confirm it deliberately."
    )


def confirm_opening_balance(
    account: BankAccount, *, balance_paise: int, as_of, check_difference: bool = False
) -> BankAccount:
    """Record the balance a client's books actually started from.

    Pre-filled from the first statement's own opening line, but confirmed by a
    person rather than assumed, because the statement's opening line is only the
    truth if the client has been with the firm since that date. A client
    onboarding in October has six months this system never saw, and starting
    them at the October statement's opening figure quietly misstates every
    balance from then on.

    Once the client's books are signed off through a date on or after the
    opening's date, the figure is part of what was signed and cannot change
    quietly: the Trial Balance would move under a signature.
    """
    from ledger import editing

    through = editing.locked_through(account.client_id)
    if through is not None:
        same = (
            account.opening_balance_paise == int(balance_paise) and account.opening_as_of == as_of
        )
        dates = [d for d in (as_of, account.opening_as_of) if d is not None]
        if not same and any(d <= through for d in dates):
            raise editing.EntryLockedError(
                f"This client's books are signed off through {through:%d-%m-%Y}, which covers "
                f"the opening balance date, so the opening balance can no longer be changed. "
                f"Only the client's senior CA or a firm administrator can reopen the books."
            )
    if check_difference:
        check_against_statement(account, balance_paise=balance_paise, as_of=as_of)
    account.opening_balance_paise = int(balance_paise)
    account.opening_as_of = as_of
    account.opening_basis = ""
    account.opening_reaches_back = openings.reaches_back(account)
    account.save(update_fields=["opening_balance_paise", "opening_as_of", "opening_basis", "opening_reaches_back"])
    return account


def _refuse_over_tally_history(account: BankAccount, parsed: ParsedStatement) -> None:
    """A statement for dates a Tally import already filled would put every row in twice."""
    imported = (
        Statement.objects.filter(
            firm_id=account.firm_id,
            bank_account=account,
            document__kind=DocumentKind.TALLY_EXPORT,
            period_start__lte=parsed.period_end,
            period_end__gte=parsed.period_start,
        )
        .order_by("period_start")
        .first()
    )
    if imported is not None:
        raise StatementOverlapsTallyError(
            f"This statement covers {parsed.period_start:%d-%m-%Y} to {parsed.period_end:%d-%m-%Y}, but {account} already has "
            f"{imported.period_start:%d-%m-%Y} to {imported.period_end:%d-%m-%Y} from the Tally import. Uploading it as well "
            f"would count those rows twice. Upload a statement that starts after {imported.period_end:%d-%m-%Y}, or undo the "
            f"Tally import first."
        )
    # A Tally import no longer makes statement rows; its bank vouchers are entries on the account's ledger. The same money
    # on a real statement would be posted a second time, so those entries are what a statement is checked against.
    from ledger.models import JournalEntry

    voucher_dates = list(
        JournalEntry.objects.filter(
            firm_id=account.firm_id,
            client_id=account.client_id,
            tally_voucher__isnull=False,
            superseded_by_set__isnull=True,
            lines__ledger_account__name__iexact=account.ledger_name,
            entry_date__gte=parsed.period_start,
            entry_date__lte=parsed.period_end,
        )
        .order_by("entry_date")
        .values_list("entry_date", flat=True)
        .distinct()
    )
    if voucher_dates:
        raise StatementOverlapsTallyError(
            f"This statement covers {parsed.period_start:%d-%m-%Y} to {parsed.period_end:%d-%m-%Y}, but {account} already has "
            f"entries from the Tally import between {voucher_dates[0]:%d-%m-%Y} and {voucher_dates[-1]:%d-%m-%Y}. Uploading it as "
            f"well would count that money twice. Upload a statement that starts after {voucher_dates[-1]:%d-%m-%Y}, or undo the "
            f"Tally import first."
        )


def _refuse_conflict(account: BankAccount, parsed: ParsedStatement) -> None:
    """Days this statement shares with one on file must hold the same transactions.

    Both proved their own balances, so if they differ one of them is a different version of the account (a value date for a transaction
    date, an edited file) and loading it would put money in the books twice. The first and last day of a statement can be part of a day,
    so there one may simply hold more than the other. Rows that went with a removed statement may be filled in.
    """
    others = list(
        Statement.objects.filter(
            firm_id=account.firm_id, bank_account=account, period_start__lte=parsed.period_end, period_end__gte=parsed.period_start
        )
        .exclude(document__kind=DocumentKind.TALLY_EXPORT)
        .select_related("document")
    )
    if not others:
        return
    spans = coverage.coverage(account).spans
    ours, theirs = defaultdict(Counter), defaultdict(Counter)
    for row in parsed.transactions:
        ours[row.date][row_key(row)] += 1
    for key in StatementTransaction.objects.filter(
        firm_id=account.firm_id, bank_account=account, value_date__range=(parsed.period_start, parsed.period_end)
    ).values_list("value_date", "debit_paise", "credit_paise", "balance_paise"):
        theirs[key[0]][key] += 1

    for day in sorted({*ours, *theirs}):
        covering = [s for s in others if s.period_start <= day <= s.period_end]
        new, held = ours[day], theirs[day]
        if not covering or new == held:
            continue
        inside = parsed.period_start < day < parsed.period_end and any(s.period_start < day < s.period_end for s in covering)
        whole = any(span.complete and span.start <= day <= span.end for span in spans)
        if inside:
            agrees = not (held - new) and not whole
        else:
            agrees = not (held - new) or not (new - held) or not (held & new)
        if not agrees:
            other = covering[0]
            raise StatementConflictError(
                f"This statement and {other.document.original_filename or 'one already on file'} ({other.period_start:%d-%m-%Y} to "
                f"{other.period_end:%d-%m-%Y}) print different transactions for {day:%d-%m-%Y}: {sum(new.values())} here, "
                f"{sum(held.values())} on file. Check which file is right; to use this one, remove the other statement first."
            )


def account_digits_tail(account_number: str) -> str:
    """The last digits of an account number as printed, after any mask: "979XXXXXXXX458" is "458", "97940100000190" is "0190"."""
    import re

    run = re.search(r"(\d+)\s*$", account_number or "")
    return run.group(1)[-4:] if run and len(run.group(1)) >= 3 else ""


def ledger_names_account(ledger_name: str, account_number: str) -> bool:
    """Whether a ledger's name carries this account number: in full, or (when the statement masks it) ending in the digits it shows."""
    import re

    tail = account_digits_tail(account_number)
    if not tail:
        return False
    masked = bool(re.search(r"[Xx*]", account_number or ""))
    full = re.sub(r"\D", "", account_number or "")
    for run in re.findall(r"\d{3,}", ledger_name):
        if run.endswith(tail) and (masked or run == full or full.endswith(run)):
            return True
        if len(run) <= 4 and not masked and full.endswith(run):  # a ledger named after the last digits only ("CC 691")
            return True
    return False


def _tally_ledger_for(client: Client, account_number: str, kind: str) -> str:
    """The name of the client's existing bank, overdraft or loan ledger that carries this account number, or "" when there is not exactly one.

    Tally names a bank ledger after the account ("Bank Of Baroda CC 691", "HDFC OD A/c 50200104940014"). Matched on the digits: the number
    in full, or, when the statement masks it, its last digits at the end of the ledger's name. A ledger an account already uses is not
    offered again.
    """

    from classify.models import LedgerAccount, LedgerGroup

    if not account_digits_tail(account_number):
        return ""
    taken = set(BankAccount.objects.filter(firm_id=client.firm_id, client=client).values_list("ledger_name", flat=True))
    matches = [
        ledger.name
        for ledger in LedgerAccount.objects.filter(
            firm_id=client.firm_id, client=client, group__in=[LedgerGroup.BANK, LedgerGroup.BANK_OD, LedgerGroup.LOAN]
        )
        if ledger.name not in taken and ledger_names_account(ledger.name, account_number)
    ]
    return matches[0] if len(matches) == 1 else ""


def numbers_name_one_account(saved: str, printed: str) -> bool:
    """Whether two account numbers, either of which may be masked ("979XXXXXXXX458"), are the same account.

    Two full numbers are the same only when equal. When one is masked, the digits it shows after the mask must end the other.
    """
    import re

    masked = lambda n: bool(re.search(r"[Xx*]", n or ""))  # noqa: E731
    if not masked(saved) and not masked(printed):
        return re.sub(r"\D", "", saved or "") == re.sub(r"\D", "", printed or "") != ""
    for shown, other in ((printed, saved), (saved, printed)):
        if masked(shown):
            tail = re.search(r"(\d{3,})\s*$", shown or "")
            if tail and re.sub(r"\D", "", other or "").endswith(tail.group(1)) and not (masked(other) and other != shown):
                return True
    return False


def _same_account_otherwise(client: Client, parsed: ParsedStatement, lookup: str) -> BankAccount | None:
    """The client's account this statement is for when the exact match missed: the same number saved under another bank code (an
    account set up from Tally is named after its ledger, not by a statement reader), or the same account with its number masked on one
    side. Only ever one: two candidates are not guessed between, and a new account is opened instead, as before.
    """
    same_kind = BankAccount.objects.filter(firm_id=client.firm_id, client=client, kind=parsed.kind)
    if not (parsed.account_number or "").strip():
        return _account_by_opening(same_kind, parsed)
    by_number = list(same_kind.filter(account_number_hash=lookup))
    if len(by_number) == 1:
        return by_number[0]
    by_digits = [a for a in same_kind if numbers_name_one_account(a.account_number, parsed.account_number)]
    return by_digits[0] if len(by_digits) == 1 else None


def _account_by_opening(accounts, parsed: ParsedStatement) -> BankAccount | None:
    """For a file that prints no account number (a bank's CSV export often does not): the one account whose books stand at exactly
    this statement's opening on the day before it starts. A figure to the paisa on a confirmed opening is the statement's own evidence of
    whose it is; none, or two, and nothing is guessed.
    """
    from ledger.reconciliation import ledger_balance

    day_before = parsed.period_start - datetime.timedelta(days=1)
    matching = [
        a
        for a in accounts
        if a.has_opening_balance and a.opening_as_of <= day_before and ledger_balance(a, day_before) == parsed.opening_balance_paise
    ]
    return matching[0] if len(matching) == 1 else None


_CASH_CREDIT = re.compile(r"\b(cc|od|overdraft|cash credit)\b", re.IGNORECASE)


def _cash_credit_as_a_bank_account(client: Client, parsed: ParsedStatement, account: BankAccount | None, lookup: str) -> BankAccount | None:
    """A cash credit or overdraft set up from Tally is saved as a loan, because that is its group there, but the bank prints its
    statement like any current account's, overdrawn balances and all. The first such statement settles it: the account becomes a bank
    account on the same ledger, so the statement and the imported vouchers stay one. Only while no statement has been read as a loan's.
    """
    if parsed.kind != AccountKind.BANK or (account is not None and account.kind != AccountKind.LOAN) or not (parsed.account_number or "").strip():
        return account
    if account is None:
        loans = BankAccount.objects.filter(firm_id=client.firm_id, client=client, kind=AccountKind.LOAN)
        same = [a for a in loans if a.account_number_hash == lookup or numbers_name_one_account(a.account_number, parsed.account_number)]
        if len(same) != 1:
            return None
        account = same[0]
    if account.statements.exists() or not _CASH_CREDIT.search(account.ledger_name):
        return account
    account.kind = AccountKind.BANK
    if account.has_opening_balance:  # a loan's opening is what is owed; a bank account's is what is held
        account.opening_balance_paise = -account.opening_balance_paise
    account.save(update_fields=["kind", "opening_balance_paise"])
    return account


def _account_for(client: Client, parsed: ParsedStatement) -> BankAccount:
    """Find or open the account this statement belongs to.

    Matching is on the account number the statement itself prints, via its blind
    index -- the number is encrypted, so this is the only way to find the row. A
    firm does not pre-register accounts before uploading: the statement is the
    source of truth for which account it is, and a dropdown just adds a way to
    file a statement against the wrong one.
    """
    lookup = BankAccount.lookup_hash(parsed.account_number, client.firm_id)
    exact = BankAccount.objects.filter(
        firm_id=client.firm_id,
        client=client,
        bank_code=parsed.bank_code,
        account_number_hash=lookup,
    ).first()
    if (parsed.account_number or "").strip():
        account = exact or _same_account_otherwise(client, parsed, lookup)
    else:
        # No number printed: an empty number identifies nothing, so the account whose books meet this statement's opening comes first.
        account = _same_account_otherwise(client, parsed, lookup) or exact

    account = _cash_credit_as_a_bank_account(client, parsed, account, lookup)
    if account is not None and account.kind != parsed.kind:
        raise StatementParseError(
            f"This account was first saved as a {account.get_kind_display().lower()}, but this statement reads "
            f"as a {parsed.kind.lower()} account. They cannot be mixed in one ledger."
        )

    if account is None:
        account = BankAccount(
            firm_id=client.firm_id,
            client=client,
            bank_code=parsed.bank_code,
            ifsc=parsed.ifsc,
            kind=parsed.kind,
        )
        account.set_account_number(parsed.account_number)
        account.set_account_holder(parsed.account_holder)
        # A client set up from Tally already has this account's ledger under Tally's own name. Use it, so the statement and the
        # imported vouchers are one account, and the overlap check below can see the vouchers.
        adopted = _tally_ledger_for(client, parsed.account_number, parsed.kind)
        if adopted:
            account.ledger_name = adopted
        account.save()
        return account

    changed = []
    if parsed.ifsc and account.ifsc != parsed.ifsc:
        account.ifsc = parsed.ifsc
        changed.append("ifsc")
    if parsed.account_holder and account.account_holder != parsed.account_holder:
        account.set_account_holder(parsed.account_holder)
        changed.append("account_holder_enc")
    if changed:
        account.save(update_fields=changed)
    return account


def _store_original(client: Client, digest: str, data: bytes, extension: str = "pdf", content_type: str = "application/pdf") -> str:
    """Keep the source file. The parse is derived; the file as sent is the evidence.

    Keyed by content hash under the firm's storage prefix, so the same file
    uploaded twice occupies one object and no key can be built that points at
    another firm's prefix.
    """
    storage = get_storage()
    key = storage.tenant_key(
        client.firm_id, "clients", str(client.id), "statements", f"{digest}.{extension}"
    )
    storage.put(key, data, content_type=content_type)
    return key


def _persist_rows(
    statement: Statement, account: BankAccount, parsed: ParsedStatement
) -> tuple[int, int]:
    """Write the rows, skipping any this account has already seen.

    Overlapping statement periods are normal, so a collision on ``dedupe_hash``
    is an expected outcome and not an error.
    """
    rows = []
    digests = set()
    seen: dict[str, int] = {}
    for txn in parsed.transactions:
        fields = {
            "account_hash": account.account_number_hash,
            "value_date": txn.date,
            "narration": txn.narration,
            "debit_paise": txn.debit_paise,
            "credit_paise": txn.credit_paise,
            "balance_paise": txn.balance_paise,
        }
        digest = StatementTransaction.compute_dedupe_hash(**fields)
        # A row identical to an earlier one in this statement (same day, payee, amount and balance, with others between that
        # cancel out) is a row of its own, told apart by its position among the identical ones; the first keeps its hash.
        repeat = seen.get(digest, 0)
        seen[digest] = repeat + 1
        if repeat:
            digest = StatementTransaction.compute_dedupe_hash(**fields, occurrence=repeat)
        digests.add(digest)
        rows.append(
            StatementTransaction(
                firm_id=statement.firm_id,
                statement=statement,
                bank_account=account,
                row_number=txn.row_number,
                value_date=txn.date,
                narration=txn.narration,
                cheque_number=txn.cheque_number,
                debit_paise=txn.debit_paise,
                credit_paise=txn.credit_paise,
                balance_paise=txn.balance_paise,
                branch_code=txn.branch_code,
                dedupe_hash=digest,
            )
        )

    already = set()
    held: Counter = Counter()
    for digest, *key in StatementTransaction.objects.filter(
        firm_id=statement.firm_id, bank_account=account, value_date__range=(parsed.period_start, parsed.period_end)
    ).values_list("dedupe_hash", "value_date", "debit_paise", "credit_paise", "balance_paise"):
        held[tuple(key)] += 1
        if digest in digests:
            already.add(digest)
    # The same row can be worded differently in a bank's PDF and its Excel sheet, which the hash cannot see. The date, the amount and the
    # balance after it say it is the same transaction; two that share all three are told apart by how many are on file.
    left = []
    for row in rows:
        if row.dedupe_hash in already:
            held[_held_key(row)] -= 1
        else:
            left.append(row)
    fresh = []
    for row in left:
        if held[_held_key(row)] > 0:
            held[_held_key(row)] -= 1
        else:
            fresh.append(row)
    StatementTransaction.objects.bulk_create(fresh)
    return len(fresh), len(rows) - len(fresh)


def _held_key(row: StatementTransaction) -> tuple:
    return row.value_date, row.debit_paise, row.credit_paise, row.balance_paise
