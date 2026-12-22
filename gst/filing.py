"""A period's GSTR-1 on the portal: upload, compare, summary, file. Or, with nothing to report, a nil return: summary, file.

Nothing here runs unless ``settings.GST_FILING_ENABLED``. Each step is one person's act; filing and clearing the portal's copy also
need the senior's rule (``core.access``), and filing the authorised signatory's OTP and the GSTIN repeated. It is refused when the
books have moved since the upload or the portal holds an invoice the books do not.

What is sent is the books' return, or, when a person has attached one, the return file Tally made (``gst.return_file``); every step after
that is the same for both.

The portal has the last word on whether a return is filed: it is asked before an upload, at a compare, and whenever the answer to a
filing is lost or refused, so a return filed on the portal itself, or just before a timeout, is recorded and never filed twice.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import uuid

from django.conf import settings
from django.utils import timezone

from core.access import require_sign_off
from core.crypto import decrypt_text_for_firm, encrypt_for_firm
from gst import gstr1_return, return_file, services
from gst.models import (
    QUARTER_END_MONTHS,
    FilingFrequency,
    FilingStatus,
    GstRegistration,
    GstReturnFile,
    GstReturnFiling,
    add_months,
)
from gst.services import GstError
from integrations.gstportal.base import PortalAlreadyFiled, PortalError, PortalSessionExpired
from integrations.gstportal.stub import StubGstPortal
from integrations.registry import get_gstportal
from ledger import gstr3b
from ledger.audit import record_master_change
from ledger.gst_uqc import HSN

SECTIONS = ("b2b", "b2cl", "b2cs", "cdnr", "cdnur")
#: Turnover (rupees) above which HSN codes need six digits, not four: notification 78/2020-Central Tax.
SIX_DIGIT_TURNOVER = 5_00_00_000
FILE_PURPOSE = "gst-return-file"


# -- what would be sent, and whether it may be


def _period(month: str) -> datetime.date:
    if not gstr3b.MONTH.match(month or ""):
        raise GstError("A month as YYYY-MM.")
    year, mon = (int(part) for part in month.split("-"))
    return datetime.date(year, mon, 1)


def _file(reg: GstRegistration, period: datetime.date) -> GstReturnFile | None:
    return GstReturnFile.objects.filter(registration=reg, period_start=period).first()


def _what(reg: GstRegistration, period: datetime.date) -> str:
    """What the portal is compared with, in words."""
    return "the Tally file" if GstReturnFile.objects.filter(registration=reg, period_start=period).exists() else "the books"


def _current(reg: GstRegistration, month: str) -> tuple[dict, dict, str]:
    """The books' working, what would be uploaded (the attached file's return, else the books' own), and that upload's hash."""
    work, payload = _books(reg, month)
    if held := _file(reg, _period(month)):
        payload = json.loads(decrypt_text_for_firm(bytes(held.payload_enc), reg.firm_id, FILE_PURPOSE))
    return work, payload, hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _books(reg: GstRegistration, month: str) -> tuple[dict, dict]:
    whole = gstr1_return.build(reg, month)
    work, built = {**whole["work"], "carried": whole}, whole["payload"]
    payload = {key: value for key, value in built.items() if key not in ("gt", "cur_gt", "version", "hash")}
    # A row without a valid code makes the portal refuse the HSN table, so those are left for a person (the checks say so).
    hsn = {side: [row for row in rows if HSN.match(row["hsn_sc"])] for side, rows in (payload.pop("hsn", None) or {}).items()}
    if hsn := {side: rows for side, rows in hsn.items() if rows}:
        payload["hsn"] = hsn
    return work, payload


def _switched_on(flag: str = "GST_FILING_ENABLED") -> None:
    if not getattr(settings, flag):
        raise GstError("Sending returns to the portal is not switched on for this server.")
    if isinstance(get_gstportal(), StubGstPortal) and not settings.GST_FILING_ALLOW_STUB:
        raise GstError("No GST provider is set up on this server, so nothing can be sent to the portal.")


def _return_period(reg: GstRegistration, month: str, *, iff: bool = False) -> datetime.date:
    """The month's first day, checked to be one this GSTIN files a GSTR-1 for (or, with ``iff``, can send an IFF for), and one that is over."""
    period = _period(month)
    if not iff and reg.filing_frequency == FilingFrequency.QUARTERLY and period.month not in QUARTER_END_MONTHS:
        end = add_months(period, (3 - period.month % 3) % 3)
        raise GstError(f"This GSTIN files by the quarter (QRMP). Choose {end:%B %Y}, whose return holds all three months.")
    if add_months(period, 1) > timezone.localdate():
        raise GstError("That period is not over yet, so its return cannot be sent.")
    return period


def _sendable(reg: GstRegistration, month: str) -> tuple[datetime.date, dict, str]:
    _switched_on()
    period = _return_period(reg, month, iff=True)
    work, payload, digest = _current(reg, month)
    if work["checks"]["blocking"] and not _file(reg, period):
        raise GstError("Put these right first: " + " ".join(work["checks"]["blocking"][:5]))
    if gstr1_return.is_iff(reg, period):
        value = sum(round(float(inv.get("val") or 0) * 100) for party in payload.get("b2b") or [] for inv in party["inv"])
        if value > gstr1_return.IFF_LIMIT_PAISE:
            raise GstError("An IFF can hold invoices of up to 50 lakh for a month, and these come to more. Leave them for the quarter's return.")
        if extra := [k for k in payload if k not in ("gstin", "fp", *gstr1_return.IFF_TABLES)]:
            raise GstError(f"An IFF holds only sales to registered buyers, and the file has other tables ({', '.join(extra)}).")
    if not any(payload.get(section) for section in (*SECTIONS, *return_file.EXTRA)):
        raise GstError("There is nothing in this period's tables to upload.")
    return period, payload, digest


def _nothing_to_report(work: dict) -> bool:
    other = work["exempt_nil_non_gst"]
    return not (work["bills"] or work["sales_without_invoice"] or work["unassigned"] or any(other.values()))


def _nil(reg: GstRegistration, month: str) -> tuple[datetime.date, str]:
    _switched_on()
    if gstr1_return.is_iff(reg, _period(month)):
        raise GstError("An IFF is sent only when there is something to send. Nothing needs filing for this month.")
    period = _return_period(reg, month)
    work, payload, digest = _current(reg, month)
    if _file(reg, period):
        raise GstError("A return file is attached, so this is not a nil return. Upload it, or remove the file.")
    if not _nothing_to_report(work) or any(payload.get(t) for t in (*SECTIONS, *return_file.EXTRA)):
        raise GstError("There are sales in this period, so it is not a nil return. Upload it instead.")
    return period, digest


# -- the portal


def _portal(reg: GstRegistration, call, *args):
    """One portal call with the registration's session, its failures put in words for a person."""
    token = services._live_token(reg)
    try:
        return call(token, *args)
    except PortalSessionExpired as exc:
        services._end_session(reg)
        raise GstError("The portal session has ended. Sign in again with a new OTP.") from exc
    except PortalAlreadyFiled as exc:
        raise GstError(f"{str(exc).rstrip('.')}. Use Compare with the books to bring in its acknowledgement.") from exc
    except PortalError as exc:
        raise GstError(str(exc)) from exc


def _year(start: int) -> str:
    return f"{start}-{(start + 1) % 100:02d}"


def _filed_on_portal(reg: GstRegistration, period: datetime.date, user) -> GstReturnFiling | None:
    """The return's record, marked filed, when the portal lists it as filed."""
    found = _portal(reg, get_gstportal().filed_gstr1, period.year, period.month)
    if not found:
        return None
    row = _record(reg, period, lock=True) or _new(reg, period)
    if row.status != FilingStatus.FILED:
        day = found["filed_on"]
        # Only a return made ready here is known to be what was filed; for any other there is nothing to compare the books with.
        row.payload_hash = row.payload_hash if row.status == FilingStatus.PROCEEDED else ""
        row.status, row.ack_num = FilingStatus.FILED, found["ack_num"]
        row.filed_at = timezone.make_aware(datetime.datetime.combine(day, datetime.time(12))) if day else None
        row.save()
        _audit(row, "found filed on the portal", user)
    return row


def _agrees_with_portal_profile(reg: GstRegistration, period: datetime.date, payload: dict) -> None:
    """What only the portal knows and an upload depends on: how the GSTIN files, what an IFF already sent, and its turnover."""
    portal, quarterly = get_gstportal(), reg.filing_frequency == FilingFrequency.QUARTERLY
    start = period.year if period.month >= 4 else period.year - 1
    if gstr1_return.is_iff(reg, period) and _portal(reg, portal.filed_gstr1, (end := add_months(period, (3 - period.month % 3) % 3)).year, end.month):
        raise GstError(f"The return for the quarter ending {end:%B %Y} is already filed, so nothing more can be sent by IFF.")
    said = _portal(reg, portal.filing_preference, _year(start)).get(f"Q{(period.month - 4) % 12 // 3 + 1}")
    if said in ("M", "Q") and (said == "Q") != quarterly:
        raise GstError(f"The portal has this GSTIN filing {'quarterly' if said == 'Q' else 'monthly'} for this period. Change it on the GST screen first.")
    codes = {str(row.get("hsn_sc") or "") for rows in (payload.get("hsn") or {}).values() if isinstance(rows, list) for row in rows} - {""}
    short = sorted(code for code in codes if len(code) < 6)
    if short and (_portal(reg, portal.turnover, _year(start - 1)) or 0) > SIX_DIGIT_TURNOVER:
        raise GstError(f"Turnover was above 5 crore last year, so HSN codes need at least 6 digits: {', '.join(short[:10])}.")


def _learn_iffs(reg: GstRegistration, period: datetime.date, user) -> None:
    """Before a quarter's return is made up: whether an IFF was filed for its first two months, and what it sent, from the portal when it
    was not sent from here. The quarter's return leaves those sales out."""
    if reg.filing_frequency != FilingFrequency.QUARTERLY or gstr1_return.is_iff(reg, period):
        return
    portal = get_gstportal()
    for back in (-2, -1):
        first = add_months(period, back)
        row = _filed_on_portal(reg, first, user)
        if row and not row.sent_enc:
            held = {name: _portal(reg, portal.gstr1_table, first.year, first.month, name) for name in gstr1_return.IFF_TABLES}
            row.sent_enc = encrypt_for_firm(json.dumps(held), reg.firm_id, gstr1_return.SENT_PURPOSE)
            row.save(update_fields=["sent_enc"])


# -- the record


def _record(reg: GstRegistration, period: datetime.date, *, lock: bool = False) -> GstReturnFiling | None:
    rows = GstReturnFiling.objects.filter(registration=reg, period_start=period)
    return (rows.select_for_update() if lock else rows).first()


def _new(reg: GstRegistration, period: datetime.date) -> GstReturnFiling:
    return GstReturnFiling(firm_id=reg.firm_id, client=reg.client, registration=reg, period_start=period)


def _unfiled(reg: GstRegistration, period: datetime.date) -> GstReturnFiling | None:
    row = _record(reg, period, lock=True)
    if row and row.status == FilingStatus.FILED:
        raise GstError(f"This GSTR-1 is already filed (acknowledgement {row.ack_num}).")
    return row


def _sent(reg: GstRegistration, period: datetime.date, *, lock: bool = False) -> GstReturnFiling:
    row = _unfiled(reg, period) if lock else _record(reg, period)
    if row is None or row.status == FilingStatus.CLEARED:
        raise GstError("Upload the return first.")
    if row.status == FilingStatus.FILED:
        raise GstError(f"This GSTR-1 is already filed (acknowledgement {row.ack_num}).")
    return row


def _audit(row: GstReturnFiling, what: str, user) -> None:
    record_master_change(
        row.client, "SETTING", uuid.uuid4(), "EDITED", label=f"GSTR-1 {row.period_start:%Y-%m} {what}",
        before={}, after={"status": row.status, "registration": str(row.registration_id), "ack_num": row.ack_num}, actor=user,
    )


def state(reg: GstRegistration, month: str) -> dict:
    row = _record(reg, _period(month))
    work, payload, digest = _current(reg, month)
    held, iff = _file(reg, _period(month)), gstr1_return.is_iff(reg, _period(month))
    return {
        "file": _about(reg, month, held, payload) if held else None,
        "enabled": settings.GST_FILING_ENABLED,
        "status": row.status if row else "",
        "uploaded_at": row.uploaded_at if row else None,
        "filed_at": row.filed_at if row else None,
        "ack_num": row.ack_num if row else "",
        "is_nil": bool(row) and row.is_nil,
        "nil_possible": held is None and _nothing_to_report(work) and not iff and not any(payload.get(t) for t in (*SECTIONS, *return_file.EXTRA)),
        "is_iff": iff,
        "carried": [] if held else work["carried"]["items"],
        "remarks": [] if held else work["carried"]["problems"],
        "books_changed": bool(row and row.payload_hash) and digest != row.payload_hash,
    }


# -- a return made in Tally


def _about(reg: GstRegistration, month: str, held: GstReturnFile, payload: dict) -> dict:
    """The attached file, and where it and the books do not agree. They may well not: the books need not hold a Tally client's sales."""
    books = _books(reg, month)[1]
    return {
        "filename": held.filename, "added_at": held.added_at,
        "sales": len(_figures(payload)),
        "differences": differences(books, payload, "the books", "the file", "") if any(books.get(s) for s in SECTIONS) else [],
        "books_empty": not any(books.get(s) for s in SECTIONS),
        "extra_tables": [name for key, name in return_file.EXTRA.items() if payload.get(key)],
    }


def attach_file(reg: GstRegistration, month: str, data: bytes, filename: str, user) -> dict:
    """Send this file's return for the period instead of the books' own. Replaces one attached before."""
    period = _return_period(reg, month, iff=True)
    _unfiled(reg, period)
    payload = return_file.read(data, gstin=reg.gstin, period=f"{period.month:02d}{period.year}", figures=_figures)
    GstReturnFile.objects.update_or_create(
        registration=reg, period_start=period,
        defaults={
            "firm_id": reg.firm_id, "client": reg.client, "filename": filename[-200:],
            "payload_enc": encrypt_for_firm(json.dumps(payload), reg.firm_id, FILE_PURPOSE), "added_at": timezone.now(), "added_by": user,
        },
    )
    _audit_file(reg, period, "Tally file attached", user)
    return state(reg, month)


def remove_file(reg: GstRegistration, month: str, user) -> dict:
    period = _period(month)
    _unfiled(reg, period)
    if GstReturnFile.objects.filter(registration=reg, period_start=period).delete()[0]:
        _audit_file(reg, period, "Tally file removed", user)
    return state(reg, month)


def _audit_file(reg: GstRegistration, period: datetime.date, what: str, user) -> None:
    record_master_change(
        reg.client, "SETTING", uuid.uuid4(), "EDITED", label=f"GSTR-1 {period:%Y-%m} {what}", before={}, after={"registration": str(reg.pk)}, actor=user,
    )


# -- the steps


def upload(reg: GstRegistration, month: str, user) -> dict:
    _switched_on()
    _learn_iffs(reg, _return_period(reg, month, iff=True), user)
    period, payload, digest = _sendable(reg, month)
    row = _unfiled(reg, period)
    if _filed_on_portal(reg, period, user):
        return state(reg, month)
    portal, where = get_gstportal(), (period.year, period.month)
    if row and row.status == FilingStatus.CLEARED and _portal(reg, portal.return_status, *where, row.upload_reference)[0] == "pending":
        raise GstError("The portal is still clearing the old copy. Try again in a minute.")
    _agrees_with_portal_profile(reg, period, payload)
    reference = _portal(reg, portal.save_gstr1, *where, payload)
    row = row or _new(reg, period)
    row.status, row.payload_hash, row.upload_reference, row.proceed_reference = FilingStatus.UPLOADED, digest, reference, ""
    row.is_nil, row.uploaded_at, row.uploaded_by = False, timezone.now(), user
    row.sent_enc = encrypt_for_firm(json.dumps(payload), reg.firm_id, gstr1_return.SENT_PURPOSE)
    row.effect = {} if _file(reg, period) else _books(reg, month)[0]["carried"]["effect"]
    row.save()
    _audit(row, "uploaded", user)
    return state(reg, month)


def clear(reg: GstRegistration, month: str, user, membership) -> dict:
    """Throw away what is saved, but not filed, on the portal for this period, whoever put it there."""
    require_sign_off(membership, reg.client)
    _switched_on()
    period = _return_period(reg, month, iff=True)
    row = _unfiled(reg, period)
    if _filed_on_portal(reg, period, user):
        return state(reg, month)
    row = row or _new(reg, period)
    row.upload_reference = _portal(reg, get_gstportal().reset_gstr1, period.year, period.month)
    row.status, row.payload_hash, row.proceed_reference, row.is_nil = FilingStatus.CLEARED, "", "", False
    row.sent_enc, row.effect = None, {}
    row.save()
    _audit(row, "cleared on the portal", user)
    return state(reg, month)


def check(reg: GstRegistration, month: str, user) -> dict:
    _switched_on()
    period = _period(month)
    where, portal = (period.year, period.month), get_gstportal()
    row = _record(reg, period)
    if row and row.status == FilingStatus.FILED:
        return state(reg, month)
    if _filed_on_portal(reg, period, user):
        return state(reg, month)
    row = _sent(reg, period)
    if row.is_nil:
        made, errors = _summary_state(reg, row)
        return {**state(reg, month), "portal_state": made, "errors": errors, "differences": [], "notes": []}
    portal_state, errors = _portal(reg, portal.return_status, *where, row.upload_reference)
    found, said = [], []
    if portal_state != "pending":
        found, said = _compare(reg, month, period)
    out = {**state(reg, month), "portal_state": portal_state, "errors": errors, "differences": found, "notes": said}
    if portal_state != "pending" and row.status == FilingStatus.PROCEEDED:
        out["portal_state"], failed = _summary_state(reg, row)
        out["errors"] = errors + failed
        if out["portal_state"] == "processed":
            out["summary"] = _with_records(_portal(reg, portal.gstr1_summary, *where))
    return out


def _compare(reg: GstRegistration, month: str, period: datetime.date) -> tuple[list[str], list[str]]:
    """The portal against what is being sent: what stops filing, and what does not."""
    portal, where, name = get_gstportal(), (period.year, period.month), _what(reg, period)
    ours = _current(reg, month)[1]
    held = _portal(reg, portal.gstr1_sections, *where, _extras(ours))
    found, said = differences(ours, held, name), notes(ours, held, name)
    # Tables this return does not have, but the portal holds: typed there, or left by a file uploaded before.
    also = [
        return_file.EXTRA[key] for row in _with_records(_portal(reg, portal.gstr1_summary, *where))
        if (key := str(row.get("sec_nm")).lower()) in return_file.EXTRA and not ours.get(key)
    ]
    if name == "the books":
        said += [f"{table}: on the portal, and filed with this return. The books cannot check it. If it should not be there, clear the portal's copy." for table in also]
    else:  # a file is the whole return
        found += [f"{table}: on the portal but not in the Tally file. Clear the portal's copy and upload again." for table in also]
    return found, said


def _summary_state(reg: GstRegistration, row: GstReturnFiling) -> tuple[str, list[str]]:
    """How far the portal has got with its summary. No reference means it said it had one ready."""
    if not row.proceed_reference:
        return "processed", []
    return _portal(reg, get_gstportal().return_status, row.period_start.year, row.period_start.month, row.proceed_reference)


def proceed(reg: GstRegistration, month: str, user) -> dict:
    period, _, digest = _sendable(reg, month)
    row = _sent(reg, period, lock=True)
    if row.is_nil:
        raise GstError("This was made ready as a nil return, but there are sales now. Upload it.")
    if digest != row.payload_hash:
        raise GstError("The books have changed since the upload. Upload again first.")
    portal, where = get_gstportal(), (period.year, period.month)
    checked = check(reg, month, user)
    if checked["status"] == FilingStatus.FILED:
        return checked
    if checked["portal_state"] == "pending":
        raise GstError("The portal is still processing the upload. Try again in a minute.")
    if checked["errors"] or checked["differences"]:
        raise GstError("The portal does not yet agree: " + " ".join((checked["errors"] + checked["differences"])[:5]))
    row.proceed_reference = _portal(reg, portal.proceed_gstr1, *where, reg.gstin)
    row.status = FilingStatus.PROCEEDED
    row.save(update_fields=["proceed_reference", "status"])
    _audit(row, "summary made", user)
    # The portal makes its summary in its own time. Until it has, there is none to show, and filing waits for it.
    made, errors = _summary_state(reg, row)
    held = _portal(reg, portal.gstr1_summary, *where) if made == "processed" else {}
    return {**state(reg, month), "portal_state": made, "errors": errors, "notes": checked["notes"], "summary": _with_records(held)}


def prepare_nil(reg: GstRegistration, month: str, user) -> dict:
    """Tell the portal there is nothing to report, so the nil return can be filed."""
    period, digest = _nil(reg, month)
    row = _unfiled(reg, period)
    if _filed_on_portal(reg, period, user):
        return state(reg, month)
    _agrees_with_portal_profile(reg, period, {})
    portal, where = get_gstportal(), (period.year, period.month)
    held = _portal(reg, portal.gstr1_sections, *where)
    # The summary also knows of the tables AutoCA does not send (exports, advances, amendments), typed on the portal itself.
    if any(held.get(section) for section in SECTIONS) or _with_records(_portal(reg, portal.gstr1_summary, *where)):
        raise GstError("The portal already holds sales for this period that the books do not. Look at them there before filing a nil return.")
    row = row or _new(reg, period)
    row.proceed_reference = _portal(reg, portal.proceed_gstr1, *where, reg.gstin, True)
    row.status, row.payload_hash, row.is_nil, row.upload_reference = FilingStatus.PROCEEDED, digest, True, ""
    row.uploaded_at, row.uploaded_by = timezone.now(), user
    row.save()
    _audit(row, "nil return made ready", user)
    return state(reg, month)


def _ready_to_file(reg: GstRegistration, month: str, membership, *, lock: bool = False) -> GstReturnFiling:
    require_sign_off(membership, reg.client)
    _switched_on()
    row = _sent(reg, _period(month), lock=lock)
    digest = _nil(reg, month)[1] if row.is_nil else _sendable(reg, month)[2]
    if row.status != FilingStatus.PROCEEDED:
        raise GstError("Make the portal's summary before filing.")
    if digest != row.payload_hash:
        raise GstError("The books have changed since the upload. Upload again before filing.")
    return row


def request_evc(reg: GstRegistration, month: str, pan: str, membership) -> None:
    _ready_to_file(reg, month, membership)
    _portal(reg, get_gstportal().request_evc, pan, "gstr-1")


def file(reg: GstRegistration, month: str, *, pan: str, otp: str, gstin: str, user, membership) -> dict:
    row = _ready_to_file(reg, month, membership, lock=True)
    if gstin.strip().upper() != reg.gstin:
        raise GstError("The GSTIN given is not the one being filed. Type it again to confirm.")
    portal, period = get_gstportal(), row.period_start
    where = (period.year, period.month)
    made, errors = _summary_state(reg, row)
    if made != "processed":
        raise GstError("The portal has not finished its summary. " + (" ".join(errors[:5]) or "Try again in a minute."))
    # What is filed is what the portal holds now, and something may have been typed there since the summary was made.
    if not row.is_nil and (found := _compare(reg, month, period)[0]):
        raise GstError("The portal no longer agrees, so nothing was filed: " + " ".join(found[:5]))
    # Filing needs both named; the summary does not always carry them.
    named = {"gstin": reg.gstin, "ret_period": f"{period.month:02d}{period.year}"}
    summary = {**named, "isnil": "Y"} if row.is_nil else {**_portal(reg, portal.gstr1_summary, *where), **named}
    try:
        row.ack_num = _portal(reg, portal.file_gstr1, *where, pan, otp, summary)
    except GstError as refused:
        # The answer may have been lost after the portal filed it: ask before saying it failed.
        try:
            filed = _filed_on_portal(reg, period, user)
        except GstError:
            raise GstError(
                f"{str(refused).rstrip('.')}. It is not known whether the return was filed: use Compare with the books, or look on the portal, before trying again."
            ) from refused
        if filed is None:
            raise
        return state(reg, month)
    row.status, row.filed_at, row.filed_by = FilingStatus.FILED, timezone.now(), user
    row.save(update_fields=["ack_num", "status", "filed_at", "filed_by"])
    _audit(row, "filed", user)
    return state(reg, month)


# -- the portal's figures against the books'


def _figures(sections: dict) -> dict:
    """``{(what, which): (taxable, igst, cgst, sgst, cess, (place, buyer's GSTIN, kind of supply…))}`` from a return in the portal's shape."""

    def sums(items: list, *who: str) -> tuple:
        details = [item.get("itm_det", item) for item in items]
        return (*(round(sum(float(d.get(k) or 0) for d in details), 2) for k in ("txval", "iamt", "camt", "samt", "csamt")), tuple(w or "" for w in who))

    def kind(doc: dict) -> tuple[str, str]:
        return doc.get("inv_typ") or "R", str(doc.get("rchrg") or "N").upper()

    def number(text) -> str:
        return str(text or "").strip().upper()

    out = {}
    for party in sections.get("b2b") or []:
        for inv in party.get("inv") or []:
            out[("Invoice", number(inv.get("inum")))] = sums(inv.get("itms") or [], inv.get("pos"), party.get("ctin"), *kind(inv))
    for group in sections.get("b2cl") or []:
        for inv in group.get("inv") or []:
            out[("Invoice", number(inv.get("inum")))] = sums(inv.get("itms") or [], group.get("pos"), "")
    for party in sections.get("cdnr") or []:
        for note in party.get("nt") or []:
            out[("Credit note", number(note.get("nt_num")))] = sums(note.get("itms") or [], note.get("pos"), party.get("ctin"), note.get("ntty") or "C", *kind(note))
    for note in sections.get("cdnur") or []:
        out[("Credit note", number(note.get("nt_num")))] = sums(note.get("itms") or [], note.get("pos"), "", note.get("ntty") or "C", note.get("typ") or "B2CL")
    for row in sections.get("b2cs") or []:
        out[("Sales to unregistered buyers", f"state {row.get('pos')} at {float(row.get('rt') or 0):g}%")] = sums([row], row.get("pos"), "")
    return out


def _extras(payload: dict) -> tuple[str, ...]:
    """The less common tables this return has: the portal is asked for those too."""
    return tuple(name for name in return_file.EXTRA if payload.get(name))


def differences(books: dict, portal: dict, our_name: str = "the books", their_name: str = "the portal", fix: str | None = None) -> list[str]:
    """Every invoice, note and rate-wise total that is not the same on both sides. Against the portal, any of them stops filing."""
    ours, theirs = _figures(books), _figures(portal)
    if fix is None:
        put = "Book it" if our_name == "the books" else "Add it in Tally and attach the file again"
        fix = f" {put}, or clear the portal's copy and upload again."
    out = []
    for key in sorted(set(ours) | set(theirs), key=str):
        name = f"{key[0]} {key[1]}"
        if key not in theirs:
            out.append(f"{name}: not {_in(their_name)}.")
        elif key not in ours:
            out.append(f"{name}: {_in(their_name)} but not {_in(our_name)}.{fix}")
        elif any(abs(a - b) > 0.01 for a, b in zip(ours[key][:-1], theirs[key][:-1], strict=True)) or ours[key][-1] != theirs[key][-1]:
            out.append(f"{name}: {their_name} has taxable {theirs[key][0]:.2f}, {our_name} {ours[key][0]:.2f} (or the tax, the state, the buyer's GSTIN or the kind of supply differs).")
    if their_name == "the portal":
        for name in _extras(books):
            mine, there = return_file.total(books[name]), return_file.total(portal.get(name))
            if abs(mine - there) > 0.01:
                out.append(f"{return_file.EXTRA[name]}: the amounts add up to {there:.2f} on the portal, {mine:.2f} {_in(our_name)}.")
    return out


def _in(name: str) -> str:
    return f"on {name}" if name == "the portal" else f"in {name}"


def _tables_12_13(sections: dict) -> dict:
    """The HSN summary by code and rate, and the documents issued by kind, as ``{name: figure}``."""
    hsn, out = sections.get("hsn") or {}, {}
    for side in ("hsn_b2b", "hsn_b2c", "data"):
        for row in hsn.get(side) or []:
            key = f"HSN {row.get('hsn_sc')} at {float(row.get('rt') or 0):g}%"
            out[key] = round(out.get(key, 0) + float(row.get("txval") or 0), 2)
    for group in (sections.get("doc_issue") or {}).get("doc_det") or []:
        for row in group.get("docs") or []:
            key = {1: "Invoices issued", 5: "Credit notes issued"}.get(group.get("doc_num"), f"Documents issued, kind {group.get('doc_num')}")
            out[key] = out.get(key, 0) + int(row.get("net_issue") or 0)
    return out


def notes(books: dict, portal: dict, our_name: str = "the books") -> list[str]:
    """Where tables 12 and 13 differ. These do not stop filing: a person completes both on the portal where the books cannot."""
    ours, theirs = _tables_12_13(books), _tables_12_13(portal)
    return [
        f"{key}: the portal has {theirs.get(key, 0):.15g}, {our_name} {ours.get(key, 0):.15g}."
        for key in sorted(set(ours) | set(theirs)) if abs(ours.get(key, 0) - theirs.get(key, 0)) > 0.01
    ]


def _with_records(summary: dict) -> list[dict]:
    """The sections that hold something, without the sub-sections the portal repeats them in (``B2B_4A`` beside ``B2B``)."""
    return [
        row for row in summary.get("sec_sum") or []
        if "_" not in str(row.get("sec_nm")).replace("DOC_ISSUE", "") and any(row.get(k) for k in ("ttl_rec", "net_doc_issued", "ttl_val", "ttl_tax"))
    ]
