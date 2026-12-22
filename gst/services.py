"""Running a GST reconciliation: load, match, decide, sign off.

The only module that writes ``gst`` rows. Views call these; they do not touch
the models directly, so the rules below hold however a request arrives.

The rules, all enforced here rather than trusted to a caller:

* A run belongs to one GSTIN and one month, and both files must agree with it.
  A GSTR-2B for a different GSTIN or month is refused, not reconciled -- it would
  produce a plausible report about the wrong return.
* A signed-off run is frozen. Nothing loads into it, re-matches it or decides on
  it; a change after sign-off is a reopen, and there is no reopen yet.
* Sign-off is the client's lead or a firm admin (``core.access``), checked here
  as well as in the view.
* Every human decision is appended, never edited, and survives a re-match.
"""

from __future__ import annotations

import dataclasses
import datetime
import logging
import re
from dataclasses import dataclass

from django.db import models, transaction
from django.db.models import ProtectedError
from django.utils import timezone

from classify.models import Party
from core.access import require_sign_off
from core.identifiers import is_valid_gstin
from core.identity import invoice_key
from core.models import Client, FirmMembership, User
from documents.models import Document, DocumentKind, DocumentStatus
from gst import matching
from gst.matching import Invoice, ItcStatus, MatchKind, Section
from gst.models import (
    QUARTER_END_MONTHS,
    DecisionKind,
    FilingFrequency,
    Gstr2bInvoice,
    GstRegistration,
    ReconDecision,
    ReconMatch,
    ReconRun,
    RegisterInvoice,
    RegistrationType,
    RunStatus,
    add_months,
)
from gst.parsers import parse_gstr2b_json, parse_register, parse_tally_gstr2b_report
from integrations.gstportal.base import PortalError, PortalSessionExpired
from integrations.registry import get_gstportal, get_storage

logger = logging.getLogger("autoca.gst")


class GstError(RuntimeError):
    """A reconciliation rule refused the request. The message is for a person."""


class PortalSignInNeeded(GstError):
    """The taxpayer has to sign in to the GST portal (again) before anything more can be fetched."""


# ---------------------------------------------------------------------------
# Registrations and runs
# ---------------------------------------------------------------------------


def add_registration(
    client: Client,
    gstin: str,
    registration_type: str = RegistrationType.REGULAR,
    filing_frequency: str = FilingFrequency.MONTHLY,
) -> GstRegistration:
    gstin = matching.normalise_gstin(gstin)
    if not is_valid_gstin(gstin):
        raise GstError(f"{gstin or 'That'} is not a valid GSTIN.")
    reg = GstRegistration(
        firm_id=client.firm_id,
        client=client,
        state_code=gstin[:2],
        registration_type=registration_type,
        filing_frequency=filing_frequency,
    )
    reg.set_gstin(gstin)
    existing = GstRegistration.objects.filter(client=client, gstin_hash=reg.gstin_hash).first()
    if existing is not None:
        if existing.is_active:
            raise GstError(f"{gstin} is already registered for {client.name}.")
        # Removed earlier: adding it again brings it back with its history, rather than meeting its own unique row.
        existing.is_active = True
        existing.registration_type = registration_type
        existing.filing_frequency = filing_frequency
        existing.save(update_fields=["is_active", "registration_type", "filing_frequency"])
        return existing
    reg.save()
    return reg


@transaction.atomic
def remove_registration(reg: GstRegistration) -> GstRegistration:
    """Take a GSTIN off the client's list. It is hidden, not erased: its reconciliations stay on file and come back if it is added again.

    Refused when a return for it has been signed off, because that is a finished piece of work the client's records rely on. The
    registration's row is locked while that is checked and the GSTIN hidden, and signing a run off takes the same lock, so a sign-off
    cannot slip in between: one of the two goes first and the other sees the result.
    """
    reg = GstRegistration.objects.select_for_update().get(pk=reg.pk)
    if ReconRun.objects.filter(registration=reg, status=RunStatus.SIGNED_OFF).exists():
        raise GstError("This GSTIN has a signed-off reconciliation, so it is kept. Reopen or leave it; it cannot be removed.")
    reg.is_active = False
    reg.save(update_fields=["is_active"])
    return reg


def set_filing_frequency(reg: GstRegistration, filing_frequency: str) -> GstRegistration:
    """Monthly or quarterly. A quarterly filer's quarter-end runs read the books over the whole quarter from their next load."""
    reg.filing_frequency = filing_frequency
    reg.save(update_fields=["filing_frequency"])
    return reg


def get_or_create_run(
    registration: GstRegistration, period_start: datetime.date, user: User | None
) -> ReconRun:
    period_start = period_start.replace(day=1)
    quarterly = registration.filing_frequency == FilingFrequency.QUARTERLY
    if quarterly and period_start.month not in QUARTER_END_MONTHS:
        exists = ReconRun.objects.filter(registration=registration, period_start=period_start).exists()
        if not exists:  # one made before the GSTIN was marked quarterly can still be opened
            quarter_end = add_months(period_start, (3 - period_start.month % 3) % 3)
            raise GstError(
                f"{registration.gstin} files quarterly, so the portal makes its GSTR-2B only for the last month of each quarter. "
                f"Start the run for {quarter_end:%B %Y}: it covers {add_months(quarter_end, -2):%B} to {quarter_end:%B %Y}."
            )
    run, _ = ReconRun.objects.get_or_create(
        firm_id=registration.firm_id,
        registration=registration,
        period_start=period_start,
        defaults={"client": registration.client, "created_by": user},
    )
    return run


def _require_in_period(run: ReconRun, invoices: list[Invoice]) -> None:
    """Refuse a register whose invoices are all dated after the run's period: credit cannot be claimed before the invoice.

    One dated earlier is normal (a bill claimed in the month it reaches GSTR-2B), and so is a whole register of them, up to the
    claim deadline; that is shown as a warning on the run instead (``register_period_note``)."""
    dated = sorted(inv.invoice_date for inv in invoices if inv.invoice_date)
    first, after = run.covers
    if dated and dated[0] >= after:
        raise GstError(
            f"This register's invoices are dated {dated[0]:%d %b %Y} to {dated[-1]:%d %b %Y}, after this run's period "
            f"({_covers_words(run)}). Upload it to the run for {_suggested_run(run, dated[-1])}."
        )


def _covers_words(run: ReconRun) -> str:
    first, after = run.covers
    last = add_months(after, -1)
    return f"{first:%B %Y}" if first == last else f"{first:%B %Y} to {last:%B %Y}"


def _suggested_run(run: ReconRun, latest: datetime.date) -> str:
    month = latest.replace(day=1)
    if run.registration.filing_frequency == FilingFrequency.QUARTERLY:
        end = add_months(month, (3 - month.month % 3) % 3)
        return f"{add_months(end, -2):%B}-{end:%B %Y}"
    return f"{month:%B %Y} (or that quarter, if the GSTIN files quarterly: set it in the GSTINs list first)"


def register_period_note(run: ReconRun) -> str:
    """A warning when none of the register's invoices falls in the run's period, naming their dates and the run that fits.

    Seen 2026-12-01: a quarter's Tally report for October-December 2025 went into a November 2026 run without a word."""
    dates = run.register_rows.exclude(invoice_date=None).aggregate(lo=models.Min("invoice_date"), hi=models.Max("invoice_date"))
    lo, hi = dates["lo"], dates["hi"]
    first, after = run.covers
    if lo is None or hi >= first:
        return ""
    return (
        f"Every invoice in this register is dated before this run's period ({lo:%d %b %Y} to {hi:%d %b %Y}; the run is "
        f"{_covers_words(run)}). That is right only for credit claimed late. Otherwise upload it to the run for "
        f"{_suggested_run(run, hi)}."
    )


def _with_party_gstins(run: ReconRun, invoices: list[Invoice]) -> list[Invoice]:
    """Fill each row's supplier GSTIN from the client's party of that name (Tally's report names the party, not its GSTIN).

    The name is compared as Tally wrote it, ignoring case and spacing. A party with no GSTIN, or none of that name, leaves the
    row without one, and matching then asks for the GSTIN to be set rather than guessing."""
    names: dict[str, str] = {}
    for party in Party.objects.filter(client=run.client).exclude(gstin_hash=""):
        names.setdefault(" ".join(party.canonical_name.split()).casefold(), party.gstin)
    return [
        dataclasses.replace(inv, gstin=names.get(" ".join(inv.supplier_name.split()).casefold(), "")) for inv in invoices
    ]


@transaction.atomic
def delete_run(run: ReconRun) -> None:
    """Delete a reconciliation that was started by mistake or for the wrong month.

    Only a draft nobody has decided anything on: a signed-off run is finished work the client's records rely on, and a decision
    is a record of someone's judgement that the database keeps for good (``gst_recon_decision`` is append-only). Its rows and
    matches go with it. The files it was built from go too, unless another reconciliation still uses the same file; otherwise
    they would stay behind as documents that belong to nothing.
    """
    run = ReconRun.objects.select_for_update().get(pk=run.pk)
    if run.status == RunStatus.SIGNED_OFF:
        raise GstError("This reconciliation has been signed off, so it is kept. It cannot be deleted.")
    if run.decisions.exists():
        raise GstError(
            "Decisions have been recorded on this reconciliation, and they are kept for good. It cannot be deleted; "
            "replace its files and match again instead."
        )
    documents = [d for d in (run.register_document, run.portal_document) if d is not None]
    run.delete()  # its register rows, GSTR-2B rows and matches cascade
    for document in {d.pk: d for d in documents}.values():
        still_used = ReconRun.objects.filter(
            models.Q(register_document=document) | models.Q(portal_document=document)
        ).exists()
        if still_used or document.kind not in (DocumentKind.REGISTER, DocumentKind.GSTR2B):
            continue
        key = document.storage_key
        try:
            with transaction.atomic():
                document.delete()
        except ProtectedError:
            continue  # something else points at the same file; it stays
        if key:
            transaction.on_commit(lambda key=key: _forget_file(key))


def _forget_file(key: str) -> None:
    try:
        get_storage().delete(key)
    except Exception:  # noqa: BLE001 -- the record is gone; an orphaned file is a cleanup, not a failure
        logger.warning("could not delete stored GST file %s", key)


def _require_open(run: ReconRun, *, lock: bool = True) -> None:
    """Refuse a change to a run that has been signed off.

    The run in hand may have been read a while ago (a large upload is parsed for seconds before anything is written), so the answer
    comes from the row itself, locked until the surrounding transaction ends: a sign-off cannot slip in between this check and the
    writes, and one already in flight is waited for and then seen. ``lock`` is False only for an early look made outside a
    transaction, which the transaction that does the writing repeats.
    """
    if lock:
        status = ReconRun.objects.select_for_update().values_list("status", flat=True).get(pk=run.pk)
        run.status = status
    if run.status == RunStatus.SIGNED_OFF:
        raise GstError("This reconciliation has been signed off and can no longer be changed.")


# ---------------------------------------------------------------------------
# Loading files
# ---------------------------------------------------------------------------


#: How the name of a GSTR-2B this app fetched itself ends, so the screen can tell it from an uploaded one.
FETCHED = "-from-portal.json"


def _register_document(run: ReconRun, data: bytes, filename: str, kind, user) -> Document:
    """Keep the uploaded file as evidence, once per distinct content."""
    digest = Document.digest(data)
    doc = Document.objects.filter(firm_id=run.firm_id, client_id=run.client_id, sha256=digest).first()
    if doc is not None:
        return doc
    storage = get_storage()
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "bin"
    key = storage.tenant_key(run.firm_id, "clients", str(run.client_id), "gst", f"{digest}.{ext}")
    storage.put(key, data, content_type="application/octet-stream")
    return Document.objects.create(
        firm_id=run.firm_id,
        client=run.client,
        kind=kind,
        sha256=digest,
        original_filename=filename[:255],
        storage_key=key,
        byte_size=len(data),
        status=DocumentStatus.PARSED,
        uploaded_by=user,
    )


def _row_fields(inv: Invoice, firm_id) -> dict:
    return {
        "invoice_no": inv.invoice_no[:64],
        "invoice_date": inv.invoice_date,
        "supplier_name": inv.supplier_name[:255],
        "hsn": inv.hsn[:16],
        "section": inv.section.value,
        "taxable_paise": inv.taxable_paise,
        "igst_paise": inv.igst_paise,
        "cgst_paise": inv.cgst_paise,
        "sgst_paise": inv.sgst_paise,
        "cess_paise": inv.cess_paise,
        "source_row": int(inv.ref.rsplit(":", 1)[-1] or 0),
        "itc_available": inv.itc_available,
        "itc_reason": inv.itc_reason[:16],
        "original_no": inv.original_no[:64],
    }


@transaction.atomic
def load_register(
    run: ReconRun,
    data: bytes,
    filename: str,
    user: User | None,
    *,
    mapping: dict[str, str] | None = None,
) -> int:
    """Replace the run's purchase-register rows with those in the file."""
    _require_open(run)
    if filename.lower().endswith(".xml"):
        invoices = _with_party_gstins(run, parse_tally_gstr2b_report(data))
    else:
        invoices = parse_register(data, filename, mapping=mapping)
    _require_in_period(run, invoices)
    run.register_document = _register_document(run, data, filename, DocumentKind.REGISTER, user)
    run.register_from_books = False
    run.save(update_fields=["register_document", "register_from_books"])
    before = list(run.register_rows.all())
    run.register_rows.all().delete()
    rows = []
    for inv in invoices:
        row = RegisterInvoice(
            firm_id=run.firm_id,
            run=run,
            category=inv.category[:128],
            rcm=inv.rcm,
            **_row_fields(inv, run.firm_id),
        )
        row.set_gstin(inv.gstin)
        rows.append(row)
    RegisterInvoice.objects.bulk_create(rows)
    _replaced(run, before, rows, user)
    return len(rows)


def _replaced(run: ReconRun, before: list, after: list, user) -> None:
    from gst import corrections

    corrections.register_replaced(run, before, after, user)


@transaction.atomic
def load_portal(run: ReconRun, data: bytes, filename: str, user: User | None) -> int:
    """Replace the run's GSTR-2B rows, after checking it is *this* return's 2B."""
    _require_open(run)
    if filename.lower().endswith(".json"):
        parsed = parse_gstr2b_json(data)
        invoices = parsed.invoices
        if parsed.gstin and parsed.gstin != run.registration.gstin:
            raise GstError(
                f"This GSTR-2B is for {parsed.gstin}, but this reconciliation is for "
                f"{run.registration.gstin}."
            )
        if parsed.period_start and parsed.period_start != run.period_start:
            raise GstError(
                f"This GSTR-2B is for {parsed.period_start:%B %Y}, but this reconciliation "
                f"is for {run.period_start:%B %Y}."
            )
    else:
        invoices = parse_register(data, filename, portal=True)
    run.portal_document = _register_document(run, data, filename, DocumentKind.GSTR2B, user)
    run.save(update_fields=["portal_document"])
    run.portal_rows.all().delete()
    rows = []
    for inv in invoices:
        row = Gstr2bInvoice(firm_id=run.firm_id, run=run, rcm=inv.rcm, **_row_fields(inv, run.firm_id))
        row.set_gstin(inv.gstin)
        rows.append(row)
    Gstr2bInvoice.objects.bulk_create(rows)
    return len(rows)


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


def match_key(firm_id, gstin: str, invoice_no: str) -> str:
    """An invoice's identity across re-matches: supplier + normalised number."""
    return invoice_key(firm_id, gstin, invoice_no)


def reverse_charge_parties(client: Client) -> set[str]:
    return set(Party.objects.filter(client=client, rcm_default=True).exclude(gstin_hash="").values_list("gstin_hash", flat=True))


def _as_invoice(row, prefix: str, rcm_parties: set[str]) -> Invoice:
    gstin = row.gstin
    return Invoice(
        ref=f"{prefix}:{row.pk}",
        gstin=gstin,
        invoice_no=row.invoice_no,
        invoice_date=row.invoice_date,
        taxable_paise=row.taxable_paise,
        igst_paise=row.igst_paise,
        cgst_paise=row.cgst_paise,
        sgst_paise=row.sgst_paise,
        cess_paise=row.cess_paise,
        supplier_name=row.supplier_name,
        hsn=row.hsn,
        category=getattr(row, "category", ""),
        section=Section(row.section),
        rcm=getattr(row, "rcm", False) or (row.gstin_hash in rcm_parties),
        blocked=getattr(row, "blocked", False),
        itc_available=row.itc_available,
        itc_reason=row.itc_reason,
        original_no=row.original_no,
    )


def _other_months(run: ReconRun):
    """What the same GSTIN's *other* months say about invoices in this one.

    Two questions a CA answers by flipping between workbooks: is this missing
    invoice in another month's GSTR-2B, and did an earlier month already take
    its credit. Only this registration's runs are consulted, and only rows the
    caller could already see (RLS scopes the queries to the firm regardless).
    """
    others = ReconRun.objects.filter(registration=run.registration).exclude(pk=run.pk)
    other_periods: dict[tuple[str, str], datetime.date] = {}
    for row in Gstr2bInvoice.objects.filter(run__in=others).select_related("run"):
        if row.section in (Section.B2B.value, Section.DN.value):
            other_periods.setdefault(
                (matching.normalise_gstin(row.gstin), matching.normalise_invoice_no(row.invoice_no)),
                row.run.period_start,
            )
    claimed: dict[tuple[str, str], datetime.date] = {}
    # Only earlier months can have "already taken" it; two drafts flagging each
    # other for the same invoice would be noise, not protection.
    taken = ReconMatch.objects.filter(
        run__in=others.filter(period_start__lt=run.period_start), kind=MatchKind.MATCHED.value, eligible_paise__gt=0
    ).select_related("run", "register_invoice")
    for m in taken:
        r = m.register_invoice
        if r is not None:
            claimed.setdefault(
                (matching.normalise_gstin(r.gstin), matching.normalise_invoice_no(r.invoice_no)),
                m.run.period_start,
            )
    return other_periods, claimed


@transaction.atomic
@transaction.atomic
def _gstins_from_2b(run: ReconRun) -> int:
    """Give a register row that has no supplier GSTIN the GSTIN of the GSTR-2B invoice it plainly is.

    Tally's GSTR-2B Reconciliation report, and many hand-kept registers, name the supplier but carry no GSTIN, so every row
    would fall out as "invalid GSTIN" and every 2B invoice as "not in books" (seen 2026-12-01: 60 and 52 of the same
    invoices). A row takes a 2B invoice's GSTIN only when the invoice number is the same and the taxable value and the tax both
    agree within the rounding tolerance -- what a CA checks by eye -- and only when exactly one 2B invoice fits that way, or
    exactly one of those has the supplier's name. Failing that, a row whose supplier name GSTR-2B gives exactly one GSTIN for
    takes that GSTIN: the invoice itself may be missing from 2B, or carry another number, and the match then says which. So does a
    row whose supplier's other rows, as the register spells the name, all turned out to be one GSTIN.
    Anything less certain is left for a person. Returns how many were filled.
    """
    filled = fill_gstins(run.register_rows.all(), run.portal_rows.all())
    for row in filled:
        row.save(update_fields=["gstin_enc", "gstin_hash"])
    return len(filled)


def fill_gstins(register_rows, portal_rows) -> list[RegisterInvoice]:
    """The rule of ``_gstins_from_2b`` over any two lists of rows. Sets the GSTINs without saving, and returns the rows it set."""
    portal_by_no: dict[str, list[Gstr2bInvoice]] = {}
    for p in portal_rows:
        if p.gstin:
            portal_by_no.setdefault(matching.normalise_invoice_no(p.invoice_no), []).append(p)
    if not portal_by_no:
        return []
    tolerance = matching.TOLERANCE_PAISE

    def tax(row) -> int:
        return row.igst_paise + row.cgst_paise + row.sgst_paise + row.cess_paise

    def name(text: str) -> str:
        return re.sub(r"[^a-z0-9]", "", (text or "").casefold().replace("m/s", ""))

    # A supplier name that GSTR-2B gives exactly one GSTIN for: the same supplier, whatever the invoice.
    gstins_by_name: dict[str, set[str]] = {}
    for rows in portal_by_no.values():
        for p in rows:
            if name(p.supplier_name):
                gstins_by_name.setdefault(name(p.supplier_name), set()).add(p.gstin)

    filled, left = [], []
    # What the register's own supplier names turned out to be, from the rows whose GSTIN is known.
    known: dict[str, set[str]] = {}
    for row in register_rows:
        if row.gstin:
            if is_valid_gstin(row.gstin):
                known.setdefault(name(row.supplier_name), set()).add(row.gstin)
            continue
        by_name = gstins_by_name.get(name(row.supplier_name), set())
        fits = [
            p
            for p in portal_by_no.get(matching.normalise_invoice_no(row.invoice_no), [])
            if abs(p.taxable_paise - row.taxable_paise) <= tolerance and abs(tax(p) - tax(row)) <= tolerance * 4
        ]
        if len(fits) > 1:
            fits = [p for p in fits if name(p.supplier_name) and name(p.supplier_name) == name(row.supplier_name)]
        gstins = {p.gstin for p in fits} or (set(by_name) if len(by_name) == 1 else set())
        if len(gstins) != 1:
            left.append(row)
            continue
        row.set_gstin(gstins.pop())
        known.setdefault(name(row.supplier_name), set()).add(row.gstin)
        filled.append(row)
    # The books may spell a supplier their own way ("Acme Ltd Regular"). When its other bills all belong to one GSTIN, so does this
    # one, though its amount is a little off (seen 2026-12-22: two bills out by Rs 2 were listed as missing on both sides).
    for row in left:
        gstins = known.get(name(row.supplier_name), set())
        if name(row.supplier_name) and len(gstins) == 1:
            row.set_gstin(next(iter(gstins)))
            filled.append(row)
    return filled


def reconcile_run(run: ReconRun) -> matching.Reconciliation:
    """Match the run's two datasets and store the verdicts, replacing earlier ones."""
    _require_open(run)
    # An empty side is a real answer once it has been loaded: books with no purchase bills for the month, or a GSTR-2B in
    # which no supplier reported anything. Matching then lists everything on the other side as missing from this one.
    if not (run.register_from_books or run.register_document_id or run.register_rows.exists()):
        raise GstError("Upload the purchase register first.")
    if not (run.portal_document_id or run.portal_rows.exists()):
        raise GstError("Upload the GSTR-2B first.")

    _gstins_from_2b(run)
    # A party the client already treats as reverse-charge stays that way here.
    rcm_parties = reverse_charge_parties(run.client)
    books = {f"reg:{r.pk}": r for r in run.register_rows.all()}
    portal = {f"2b:{r.pk}": r for r in run.portal_rows.all()}
    other_periods, claimed_elsewhere = _other_months(run)
    result = matching.reconcile(
        [_as_invoice(r, "reg", rcm_parties) for r in books.values()],
        [_as_invoice(r, "2b", set()) for r in portal.values()],
        # The first day the return covers: for a quarterly filer's quarter-end return, the quarter's first day, so July's and
        # August's invoices are judged as recent as September's.
        period_start=run.covers[0],
        other_periods=other_periods,
        claimed_elsewhere=claimed_elsewhere,
    )

    run.matches.all().delete()
    ReconMatch.objects.bulk_create(
        ReconMatch(
            firm_id=run.firm_id,
            run=run,
            kind=m.kind.value,
            itc_status=m.itc_status.value,
            register_invoice=books[m.book.ref] if m.book else None,
            portal_invoice=portal[m.portal.ref] if m.portal else None,
            eligible_paise=m.eligible_paise,
            ineligible_paise=m.ineligible_paise,
            cause=m.cause,
            action=m.action,
            differences=m.differences,
            timing=m.timing,
        )
        for m in result.matches
    )
    return result


# ---------------------------------------------------------------------------
# Decisions and sign-off
# ---------------------------------------------------------------------------

#: What may be decided about which kind of row. A decision that could not change
#: anything (claiming credit on an invoice that is not in GSTR-2B) is refused
#: rather than recorded, since a record of it would read as though it had.
_ALLOWED = {
    DecisionKind.ACCEPT_MATCH: {
        MatchKind.POSSIBLE_MATCH,
        MatchKind.AMOUNT_MISMATCH,
        MatchKind.TAX_HEAD_MISMATCH,
    },
    DecisionKind.CLAIM_ITC: {
        MatchKind.POSSIBLE_MATCH,
        MatchKind.AMOUNT_MISMATCH,
        MatchKind.TAX_HEAD_MISMATCH,
    },
    DecisionKind.DISALLOW_ITC: {
        MatchKind.MATCHED,
        MatchKind.POSSIBLE_MATCH,
        MatchKind.AMOUNT_MISMATCH,
        MatchKind.TAX_HEAD_MISMATCH,
        MatchKind.IMPORT,
        MatchKind.ISD_CREDIT,
    },
}


#: A credit note's decisions are filed apart from those of an invoice carrying the same number.
_NOTE_KEY = "cdn:"


def decision_key(match: ReconMatch) -> str:
    return row_key(match.register_invoice or match.portal_invoice)


def row_key(row: RegisterInvoice | Gstr2bInvoice) -> str:
    key = match_key(row.firm_id, row.gstin, row.invoice_no)
    return (_NOTE_KEY + key)[:64] if row.section == Section.CDN.value else key


#: Kinds of row a person has to look at before the run can be signed off.
_NEEDS_A_PERSON = {MatchKind.POSSIBLE_MATCH.value, MatchKind.AMOUNT_MISMATCH.value, MatchKind.TAX_HEAD_MISMATCH.value}


def needs_decision(standing) -> bool:
    match = standing.match
    return standing.decision is None and (match.kind in _NEEDS_A_PERSON or _differs_under_reverse_charge(match))


def _differs_under_reverse_charge(match: ReconMatch) -> bool:
    return match.kind == MatchKind.RCM.value and bool(match.differences)


@transaction.atomic
def decide(run: ReconRun, match: ReconMatch, kind: str, note: str, user: User) -> ReconDecision:
    _require_open(run)
    if match.run_id != run.pk:
        raise GstError("That row is not part of this reconciliation.")
    kind = DecisionKind(kind)
    if kind in (DecisionKind.EDIT, DecisionKind.SIGN_OFF):
        raise GstError("That is not a decision about a bill.")
    # A reverse-charge invoice that differs from GSTR-2B can be accepted as the same invoice, though it earns no credit by it.
    accepting_rcm = kind == DecisionKind.ACCEPT_MATCH and _differs_under_reverse_charge(match)
    if kind in _ALLOWED and MatchKind(match.kind) not in _ALLOWED[kind] and not accepting_rcm:
        raise GstError(
            f"'{kind.label}' does not apply to a row that is "
            f"'{MatchKind(match.kind).value.replace('_', ' ')}'."
        )
    return ReconDecision.objects.create(
        firm_id=run.firm_id, run=run, match_key=decision_key(match), kind=kind, note=note[:2000],
        decided_by=user,
    )


@dataclass(frozen=True)
class Standing:
    """A match with the latest decision on it applied."""

    match: ReconMatch
    decision: ReconDecision | None
    eligible_paise: int
    ineligible_paise: int


def standings(run: ReconRun) -> list[Standing]:
    latest: dict[str, ReconDecision] = {}
    edited = set()
    for d in run.decisions.exclude(match_key="").order_by("created_at", "id"):
        if d.kind == DecisionKind.EDIT:
            # Decided on other figures than the ones here now.
            latest.pop(d.match_key, None)
            edited.add(d.match_key)
        elif d.kind != DecisionKind.NOTE:
            latest[d.match_key] = d
    out = []
    matches = list(run.matches.select_related("register_invoice", "portal_invoice"))
    keys = [decision_key(m) for m in matches]
    for m, key in zip(matches, keys, strict=True):
        d = latest.get(key)
        if d is None and key.startswith(_NOTE_KEY) and key not in edited:
            # Recorded before credit notes had keys of their own, unless an invoice here has the same number.
            plain = match_key(m.firm_id, (m.register_invoice or m.portal_invoice).gstin, (m.register_invoice or m.portal_invoice).invoice_no)
            if plain not in keys:
                d = latest.get(plain)
        eligible, ineligible = m.eligible_paise, m.ineligible_paise
        if d is not None:
            if d.kind in (DecisionKind.ACCEPT_MATCH, DecisionKind.CLAIM_ITC) and eligible == 0 and m.kind != MatchKind.RCM.value:
                book, portal = m.register_invoice, m.portal_invoice
                sign = -1 if book.section == Section.CDN.value else 1
                if m.kind == MatchKind.TAX_HEAD_MISMATCH.value:
                    # Credit follows the heads the supplier declared on the portal.
                    credit = sum(getattr(portal, h) for h in matching.TAX_HEADS) * sign
                else:
                    credit = sum(
                        min(getattr(book, h), getattr(portal, h)) for h in matching.TAX_HEADS
                    ) * sign
                # Accepting a match does not lift a blocked category.
                if matching.blocked_reason(_as_invoice(book, "reg", set())):
                    eligible, ineligible = 0, credit
                else:
                    eligible, ineligible = credit, 0
            elif d.kind == DecisionKind.DISALLOW_ITC:
                eligible, ineligible = 0, ineligible + eligible
        out.append(Standing(m, d, eligible, ineligible))
    return out


def unresolved(run: ReconRun) -> int:
    """Rows a person has to look at that nobody has decided yet."""
    return sum(1 for s in standings(run) if needs_decision(s))


@transaction.atomic
def sign_off_run(run: ReconRun, user: User, membership: FirmMembership | None) -> ReconRun:
    require_sign_off(membership, run.client)
    # Same lock as removing the GSTIN (see remove_registration): a GSTIN taken off the list is not signed off behind its back.
    if not GstRegistration.objects.select_for_update().filter(pk=run.registration_id, is_active=True).exists():
        raise GstError("This GSTIN has been removed from the client. Add it again to sign this reconciliation off.")
    _require_open(run)
    if not run.matches.exists():
        raise GstError("Run the reconciliation before signing it off.")
    open_rows = unresolved(run)
    if open_rows:
        raise GstError(
            f"{open_rows} mismatched or uncertain invoice(s) have no decision. "
            "Accept, claim, disallow or defer each one before signing off."
        )
    ReconDecision.objects.create(
        firm_id=run.firm_id, run=run, kind=DecisionKind.SIGN_OFF, decided_by=user
    )
    run.status = RunStatus.SIGNED_OFF
    run.signed_off_by = user
    run.signed_off_at = timezone.now()
    run.save(update_fields=["status", "signed_off_by", "signed_off_at"])
    return run


def summarise(run: ReconRun) -> dict:
    """The report's headline numbers, with decisions applied."""
    rows = standings(run)
    counts: dict[str, int] = {}
    eligible = blocked = ineligible = rcm = unclaimed = 0
    for s in rows:
        m = s.match
        counts[m.kind] = counts.get(m.kind, 0) + 1
        eligible += s.eligible_paise
        if m.itc_status == ItcStatus.BLOCKED.value:
            blocked += s.ineligible_paise
        else:
            ineligible += s.ineligible_paise
        if m.kind == MatchKind.RCM.value and m.register_invoice:
            r = m.register_invoice
            rcm += r.igst_paise + r.cgst_paise + r.sgst_paise + r.cess_paise
        if m.kind == MatchKind.MISSING_IN_BOOKS.value and m.portal_invoice:
            p = m.portal_invoice
            unclaimed += p.igst_paise + p.cgst_paise + p.sgst_paise + p.cess_paise
    return {
        "counts": counts,
        "eligible_paise": eligible,
        "blocked_paise": blocked,
        "ineligible_paise": ineligible,
        "rcm_liability_paise": rcm,
        "unclaimed_in_2b_paise": unclaimed,
        "unresolved": unresolved(run),
    }


# ---------------------------------------------------------------------------
# The GST portal as the taxpayer: sign in once with an OTP, then fetch returns
# ---------------------------------------------------------------------------

#: A session closer to its end than this is renewed before it is used.
SESSION_RENEW_BEFORE = datetime.timedelta(minutes=15)


def portal_connected(reg: GstRegistration) -> bool:
    return bool(reg.portal_session_enc) and reg.portal_session_expires is not None and reg.portal_session_expires > timezone.now()


def portal_start(reg: GstRegistration, username: str) -> None:
    """Ask the portal to send the taxpayer an OTP. The password is never involved."""
    username = (username or "").strip()
    if not username:
        raise GstError("Give the username the taxpayer uses on the GST portal.")
    try:
        get_gstportal().request_otp(reg.gstin, username)
    except PortalError as exc:
        raise GstError(str(exc)) from exc


def portal_finish(reg: GstRegistration, username: str, otp: str) -> GstRegistration:
    """Complete the sign-in with the OTP and keep the session, encrypted."""
    username = (username or "").strip()
    try:
        session = get_gstportal().verify_otp(reg.gstin, username, (otp or "").strip())
    except PortalError as exc:
        raise GstError(str(exc)) from exc
    reg.set_portal_session(username, session.token, session.expires_at)
    reg.save(update_fields=["portal_username_enc", "portal_session_enc", "portal_session_expires"])
    return reg


def portal_disconnect(reg: GstRegistration) -> None:
    reg.set_portal_session("", "", None)
    reg.portal_username_enc = None
    reg.save(update_fields=["portal_username_enc", "portal_session_enc", "portal_session_expires"])


def _end_session(reg: GstRegistration) -> None:
    reg.set_portal_session(reg.portal_username, "", None)
    reg.save(update_fields=["portal_session_enc", "portal_session_expires"])


def _live_token(reg: GstRegistration) -> str:
    """The session token, renewed first when it is near its end. Raises ``GstError`` when the taxpayer must sign in again."""
    if not portal_connected(reg):
        raise PortalSignInNeeded("Connect to the GST portal first: the taxpayer signs in once with an OTP.")
    if reg.portal_session_expires - timezone.now() < SESSION_RENEW_BEFORE:
        renew_portal_session(reg)
    return reg.portal_session


def renew_portal_session(reg: GstRegistration) -> None:
    """Extend the session now. The portal extends it until the API-access period the taxpayer chose when switching API access on
    (6 hours to 30 days); past that it refuses, the session is forgotten and ``GstError`` asks for a new OTP."""
    try:
        session = get_gstportal().refresh(reg.portal_session)
    except PortalSessionExpired as exc:
        _end_session(reg)
        raise PortalSignInNeeded("The portal session has ended. Sign in again with a new OTP.") from exc
    except PortalError as exc:
        raise GstError(str(exc)) from exc
    reg.set_portal_session(reg.portal_username, session.token, session.expires_at)
    reg.save(update_fields=["portal_session_enc", "portal_session_expires"])


#: The keep-alive renews a session with less than this left. It runs hourly, so this must exceed an hour with room for a late run.
KEEP_ALIVE_WITHIN = datetime.timedelta(hours=2)


def keep_portal_sessions_alive(within: datetime.timedelta = KEEP_ALIVE_WITHIN) -> dict:
    """Renew this firm's portal sessions that are near their end, so one OTP lasts the whole period the taxpayer allowed instead of
    the few hours of one token. Runs inside a firm context. Returns counts of renewed, ended (taxpayer's period over) and failed."""
    counts = {"renewed": 0, "ended": 0, "failed": 0}
    now = timezone.now()
    due = GstRegistration.objects.filter(
        portal_session_enc__isnull=False, portal_session_expires__gt=now, portal_session_expires__lt=now + within
    )
    for reg in due:
        try:
            renew_portal_session(reg)
            counts["renewed"] += 1
        except GstError as exc:
            if reg.portal_session_enc:
                counts["failed"] += 1  # the provider refused or was down; the next run tries again while time is left
                logger.warning("portal session for registration %s not renewed: %s", reg.pk, exc)
            else:
                counts["ended"] += 1
    return counts


def fetch_portal(run: ReconRun, user: User | None) -> int:
    """Download this return's GSTR-2B from the portal and load it exactly as an uploaded file is loaded."""
    _require_open(run, lock=False)  # an early refusal; ``load_portal`` below checks again under the lock
    data = download_gstr2b(run.registration, run.period_start)
    return load_portal(run, data, f"gstr2b-{run.period_start:%Y-%m}{FETCHED}", user)


def download_gstr2b(reg: GstRegistration, period_start: datetime.date) -> bytes:
    token = _live_token(reg)
    try:
        return get_gstportal().fetch_gstr2b(token, period_start.year, period_start.month)
    except PortalSessionExpired as exc:
        _end_session(reg)
        raise PortalSignInNeeded("The portal session has ended. Sign in again with a new OTP.") from exc
    except PortalError as exc:
        raise GstError(str(exc)) from exc
