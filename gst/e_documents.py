"""Registering a sale as an e-invoice, and making the e-way bill its goods travel on.

Goods that come back from a customer, or go back to a supplier, travel on an e-way bill of their own, made from the credit or debit note. Several
e-way bills in one vehicle can be put on a consolidated one (``gst.trip_sheets``).

Nothing here is sent unless ``settings.GST_EINVOICE_ENABLED``, and each step is one person's act on one bill. An e-invoice cannot be changed: it
can be cancelled within 24 hours of being made, and its number can never be registered again. So a bill whose e-invoice stands is not edited or
removed in the books either (``ledger.editing``).

When an answer is lost, the register is asked what it holds for that invoice number before anything is sent again.
"""

from __future__ import annotations

import datetime
import json
import re
import uuid
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.utils import timezone

from core.crypto import decrypt_text_for_firm, encrypt_for_firm
from gst import filing
from gst.models import GstEDocument, GstNicLogin, GstRegistration, NicService
from gst.services import GstError, portal_connected
from integrations.nic import (
    DUPLICATE,
    DUPLICATE_CANCELLED,
    NicError,
    NicSessionEnded,
    SandboxNic,
    get_nic,
    moment,
)
from ledger import einvoice
from ledger.audit import record_master_change
from ledger.models import Bill, BillKind

LOGIN_PURPOSE = "gst-nic-login"
SIGNED_PURPOSE = "gst-e-document"
CANCEL_WITHIN = datetime.timedelta(hours=24)
RENEW_BEFORE = datetime.timedelta(minutes=10)
#: Turnover above which e-invoicing applies, in rupees, in any year since 2017-18 (notification 10/2023-Central Tax).
EINVOICE_TURNOVER = 5_00_00_000
IRN_REASONS = {"1": "Duplicate", "2": "Data entry mistake", "3": "Order cancelled", "4": "Other"}
EWAY_REASONS = {"1": "Duplicate", "2": "Order cancelled", "3": "Data entry mistake", "4": "Other"}
VEHICLE_REASONS = {"1": "Breakdown", "2": "Transshipment", "3": "Other", "4": "First time"}
EXTEND_REASONS = {"1": "Natural calamity", "2": "Law and order", "4": "Transshipment", "5": "Accident", "99": "Other"}
MODES = {"ROAD": "1", "RAIL": "2", "AIR": "3", "SHIP": "4"}


def _nic() -> SandboxNic:
    if not settings.GST_EINVOICE_ENABLED:
        raise GstError("E-invoices and e-way bills are not switched on for this server.")
    nic = get_nic()
    if nic is None:
        raise GstError("No GST provider is set up on this server, so nothing can be sent.")
    return nic


# -- the taxpayer's logins at NIC


def save_login(reg: GstRegistration, service: str, username: str, password: str, user) -> None:
    """Keep the API user the taxpayer made on NIC's site, once NIC has accepted it. Never shown again."""
    nic = _nic()
    try:
        token, until = nic.sign_in(service, username, password, reg.gstin)
    except NicError as exc:
        raise GstError(f"NIC did not accept this login: {exc}") from exc
    GstNicLogin.objects.update_or_create(
        registration=reg, service=service,
        defaults={
            "firm_id": reg.firm_id, "client": reg.client, "added_by": user, "token_expires_at": until,
            **{f"{name}_enc": encrypt_for_firm(value, reg.firm_id, LOGIN_PURPOSE) for name, value in (("username", username), ("password", password), ("token", token))},
        },
    )
    _audit_login(reg, service, "added", user)


def remove_login(reg: GstRegistration, service: str, user) -> None:
    if GstNicLogin.objects.filter(registration=reg, service=service).delete()[0]:
        _audit_login(reg, service, "removed", user)


def _audit_login(reg: GstRegistration, service: str, what: str, user) -> None:
    record_master_change(
        reg.client, "SETTING", uuid.uuid4(), "EDITED", label=f"{NicService(service).label} login {what}", before={}, after={"registration": str(reg.pk)}, actor=user,
    )


def logins(reg: GstRegistration) -> dict[str, bool]:
    kept = set(GstNicLogin.objects.filter(registration=reg).values_list("service", flat=True))
    return {service: service in kept for service in NicService.values}


def _token(nic: SandboxNic, login: GstNicLogin, *, again: bool = False) -> str:
    def read(field: str) -> str:
        return decrypt_text_for_firm(bytes(getattr(login, f"{field}_enc")), login.firm_id, LOGIN_PURPOSE)

    if not again and login.token_enc and login.token_expires_at and login.token_expires_at - timezone.now() > RENEW_BEFORE:
        return read("token")
    try:
        token, login.token_expires_at = nic.sign_in(login.service, read("username"), read("password"), login.registration.gstin)
    except NicError as exc:
        # Not tried over and over: NIC locks a user after a few wrong passwords.
        raise GstError(f"NIC did not accept the saved {NicService(login.service).label} login: {exc} Check it on the GST screen.") from exc
    login.token_enc = encrypt_for_firm(token, login.firm_id, LOGIN_PURPOSE)
    login.save(update_fields=["token_enc", "token_expires_at"])
    return token


def _ask(reg: GstRegistration, service: str, call, *args) -> dict | str:
    """One call with the session of ``service`` (either login opens e-way bills), signing in again once if NIC has ended it."""
    nic = _nic()
    wanted = [service] if service == NicService.EINVOICE else [NicService.EWAYBILL, NicService.EINVOICE]
    kept = {row.service: row for row in GstNicLogin.objects.select_related("registration").filter(registration=reg, service__in=wanted)}
    login = next((kept[s] for s in wanted if s in kept), None)
    if login is None:
        raise GstError(f"Add this GSTIN's {NicService(service).label} API login on the GST screen first.")
    try:
        return call(nic, _token(nic, login), *args)
    except NicSessionEnded:
        return call(nic, _token(nic, login, again=True), *args)


def applies(reg: GstRegistration) -> dict:
    """Whether e-invoicing applies, from the turnover the portal holds for each year since 2017-18."""
    if not portal_connected(reg):
        raise GstError("Connect to the GST portal first: the turnover is read from there.")
    today = timezone.localdate()
    years = [f"{y}-{(y + 1) % 100:02d}" for y in range(2017, today.year if today.month < 4 else today.year + 1)]
    token = filing.services._live_token(reg)
    portal = filing.get_gstportal()
    with ThreadPoolExecutor(4) as pool:
        asked = {year: pool.submit(portal.turnover, token, year) for year in years}
    found = {}
    for year, got in asked.items():
        try:
            found[year] = got.result()
        except Exception as exc:  # noqa: BLE001 -- any year may be unknown (before registration); the rest still answer
            if isinstance(exc, filing.PortalSessionExpired):
                raise GstError("The portal session has ended. Sign in again with a new OTP.") from exc
            found[year] = None
    over = [year for year, amount in found.items() if (amount or 0) > EINVOICE_TURNOVER]
    return {"applies": bool(over), "years_over": over, "unknown": [year for year, amount in found.items() if amount is None]}


# -- one bill


def record(bill: Bill, *, lock: bool = False) -> GstEDocument | None:
    rows = GstEDocument.objects.filter(bill=bill)
    return (rows.select_for_update() if lock else rows).first()


def _issued_here(bill: Bill) -> None:
    if bill.kind not in (BillKind.SALES, BillKind.CREDIT_NOTE):
        raise GstError("Only a sales invoice, or a credit or debit note to a customer, can be registered.")


def _can_travel(bill: Bill) -> bool:
    return bill.kind in (BillKind.SALES, *einvoice.RETURNED)


def _reg(bill: Bill) -> GstRegistration:
    reg = einvoice._seller(bill.client, bill)
    if reg is None:
        raise GstError("This bill's GSTIN is not among the client's registrations.")
    return reg


def details_kept(bill: Bill) -> dict:
    """Addresses sent before: the client's from its last document, the buyer's from the last one to it."""
    out: dict = {}
    rows = GstEDocument.objects.filter(client=bill.client).exclude(signed_enc=None).order_by("-created_at")
    for prefix, found in (("seller_", rows.filter(registration=_reg(bill)).first()), ("buyer_", rows.filter(bill__party=bill.party_id).first())):
        if found:
            kept = _signed(found).get("details") or {}
            out |= {k: v for k, v in kept.items() if k.startswith(prefix) or (prefix == "buyer_" and k == "country")}
    if own := record(bill):
        out |= _signed(own).get("details") or {}
    return out


def _signed(row: GstEDocument) -> dict:
    return json.loads(decrypt_text_for_firm(bytes(row.signed_enc), row.firm_id, SIGNED_PURPOSE)) if row.signed_enc else {}


def state(bill: Bill) -> dict:
    row, reg = record(bill), einvoice._seller(bill.client, bill)
    now = timezone.now()

    def open_for_cancel(at, cancelled) -> bool:
        return bool(at) and not cancelled and now - at < CANCEL_WITHIN

    return {
        "enabled": settings.GST_EINVOICE_ENABLED,
        "can_issue": bill.kind in (BillKind.SALES, BillKind.CREDIT_NOTE) and reg is not None,
        "can_travel": _can_travel(bill) and reg is not None,
        "going": {BillKind.CREDIT_NOTE: "from_customer", BillKind.DEBIT_NOTE: "to_supplier"}.get(bill.kind, "to_customer"),
        "registration": str(reg.pk) if reg else None,
        "logins": logins(reg) if reg else dict.fromkeys(NicService.values, False),
        "irn": row.irn if row else "", "irn_ack_no": row.irn_ack_no if row else "", "irn_at": row.irn_at if row else None,
        "irn_cancelled_at": row.irn_cancelled_at if row else None,
        "irn_cancellable": bool(row) and open_for_cancel(row.irn_at, row.irn_cancelled_at),
        "ewb_no": row.ewb_no if row else "", "ewb_at": row.ewb_at if row else None, "ewb_valid_until": row.ewb_valid_until if row else None,
        "ewb_cancelled_at": row.ewb_cancelled_at if row else None,
        "ewb_cancellable": bool(row) and open_for_cancel(row.ewb_at, row.ewb_cancelled_at),
        "details": details_kept(bill) if reg else {},
    }


def _row(bill: Bill, reg: GstRegistration) -> GstEDocument:
    # The bill itself is locked, so two people cannot register it at once before there is a record to lock.
    Bill.objects.select_for_update(of=("self",)).get(pk=bill.pk)
    return record(bill, lock=True) or GstEDocument(firm_id=bill.firm_id, client=bill.client, registration=reg, bill=bill)


def _audit(row: GstEDocument, what: str, user) -> None:
    record_master_change(
        row.client, "SETTING", uuid.uuid4(), "EDITED", label=f"{row.bill.reference}: {what}", before={}, after={"irn": row.irn, "eway_bill": row.ewb_no}, actor=user,
    )


def _keep(row: GstEDocument, **more) -> None:
    row.signed_enc = encrypt_for_firm(json.dumps({**_signed(row), **more}), row.firm_id, SIGNED_PURPOSE)


def _draft(bill: Bill, details: dict) -> tuple[dict, dict]:
    said = {**details_kept(bill), **{k: v for k, v in details.items() if v not in ("", None)}}
    return einvoice.draft(bill.client, bill, said), said


def _refuse_missing(missing: list[str]) -> None:
    if missing:
        raise GstError("Still needed: " + " ".join(missing[:8]))


def register(bill: Bill, details: dict, user) -> dict:
    """Register the invoice and keep its number (IRN), its signed copy and its QR code."""
    _issued_here(bill)
    _nic()
    reg = _reg(bill)
    row = _row(bill, reg)
    if row.irn and not row.irn_cancelled_at:
        raise GstError(f"This invoice is already registered (IRN {row.irn}).")
    if row.irn_cancelled_at:
        raise GstError("This invoice number's e-invoice was cancelled, and the register never takes a number twice. Book it again under a new number.")
    made, said = _draft(bill, details)
    _refuse_missing(made["e_invoice"]["missing"])
    invoice = einvoice.as_numbers(made["e_invoice"]["json"])
    doc = invoice["DocDtls"]
    try:
        got = _ask(reg, NicService.EINVOICE, SandboxNic.register, invoice)
    except NicError as exc:
        if exc.code == DUPLICATE_CANCELLED:
            raise GstError("The register has this invoice number as cancelled, and never takes a number twice. Book it again under a new number.") from exc
        if exc.code != DUPLICATE and not exc.lost:
            raise GstError(f"The e-invoice register refused it: {exc}") from exc
        got = _found(reg, doc, exc)
        _same_invoice(got, invoice)
    row.irn, row.irn_ack_no, row.irn_by = str(got["Irn"]), str(got.get("AckNo") or ""), user
    row.irn_at = moment(got.get("AckDt")) or timezone.now()
    _keep(row, invoice=got.get("SignedInvoice") or "", qr=got.get("SignedQRCode") or "", details=said)
    row.save()
    _audit(row, "e-invoice registered", user)
    return state(bill)


def _found(reg: GstRegistration, doc: dict, why: NicError) -> dict:
    """What the register holds for this number, when it says it has it or its answer was lost."""
    try:
        return _ask(reg, NicService.EINVOICE, SandboxNic.registered, doc["Typ"], doc["No"], doc["Dt"])
    except NicError as exc:
        if exc.lost:
            raise GstError("The register did not answer, so it is not known whether the e-invoice was made. Try again: the register is asked first.") from why
        raise GstError(f"The e-invoice was not made: {why}") from exc


def read_signed(signed: str) -> dict:
    """The invoice inside a signed copy. The signature is the register's and is not checked here: the copy came from the register itself."""
    import base64

    try:
        body = signed.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))["data"]
        return json.loads(data) if isinstance(data, str) else data
    except (IndexError, KeyError, ValueError, TypeError):
        return {}


def _same_invoice(got: dict, invoice: dict) -> None:
    """An e-invoice found for this number is taken as this bill's only if it is for the same buyer and value."""
    held = read_signed(got.get("SignedInvoice") or "")
    theirs, ours = held.get("ValDtls") or {}, invoice["ValDtls"]
    same = abs(float(theirs.get("TotInvVal") or 0) - ours["TotInvVal"]) < 0.01 and (held.get("BuyerDtls") or {}).get("Gstin") == invoice["BuyerDtls"]["Gstin"]
    if not same:
        raise GstError(f"The register already has invoice {invoice['DocDtls']['No']} for another buyer or value (IRN {got.get('Irn')}). Look at it there.")


def _standing(bill: Bill, *, eway: bool) -> GstEDocument:
    row = record(bill, lock=True)
    number, cancelled = (row.ewb_no, row.ewb_cancelled_at) if row and eway else (row.irn, row.irn_cancelled_at) if row else ("", None)
    if not number or cancelled:
        raise GstError("This bill has no e-way bill in force." if eway else "This bill has no e-invoice in force.")
    return row


def cancel_irn(bill: Bill, reason: str, remark: str, user) -> dict:
    row = _standing(bill, eway=False)
    if row.ewb_no and not row.ewb_cancelled_at:
        raise GstError("Cancel the e-way bill first. The register refuses to cancel an e-invoice that goods are moving on.")
    if timezone.now() - row.irn_at >= CANCEL_WITHIN:
        raise GstError("An e-invoice can be cancelled only within 24 hours. Issue a credit note instead.")
    try:
        got = _ask(row.registration, NicService.EINVOICE, SandboxNic.cancel_irn, row.irn, reason, remark)
    except NicError as exc:
        raise GstError(_unsure(exc, "cancelled")) from exc
    row.irn_cancelled_at = moment(got.get("CancelDate")) or timezone.now()
    row.save(update_fields=["irn_cancelled_at"])
    _audit(row, f"e-invoice cancelled ({IRN_REASONS[reason]}: {remark})", user)
    return state(bill)


def _unsure(exc: NicError, what: str) -> str:
    return f"NIC did not answer, so it is not known whether it was {what}. Look again before repeating it." if exc.lost else f"NIC refused: {exc}"


def refresh(bill: Bill, user) -> dict:
    """What NIC holds now, for what was cancelled or extended elsewhere, or when an answer was lost."""
    row = record(bill, lock=True)
    if row is None:
        raise GstError("Nothing has been registered for this bill.")
    try:
        if row.irn and not row.irn_cancelled_at and str(_ask(row.registration, NicService.EINVOICE, SandboxNic.by_irn, row.irn).get("Status")) == "CNL":
            row.irn_cancelled_at = timezone.now()
        if row.ewb_no and not row.ewb_cancelled_at:
            got = _ask(row.registration, NicService.EWAYBILL, SandboxNic.eway_by_number, row.ewb_no)
            row.ewb_valid_until = moment(got.get("validUpto")) or row.ewb_valid_until
            if str(got.get("status")) == "CNL":
                row.ewb_cancelled_at = timezone.now()
    except NicError as exc:
        raise GstError(_unsure(exc, "changed")) from exc
    row.save(update_fields=["irn_cancelled_at", "ewb_cancelled_at", "ewb_valid_until"])
    _audit(row, "looked up at NIC", user)
    return state(bill)


# -- e-way bills


def _transport(said: dict) -> dict:
    """Part B, in the e-invoice register's names; problems are raised."""
    mode = MODES[str(said.get("mode") or "ROAD").upper()]
    vehicle, carrier = re.sub(r"\W", "", str(said.get("vehicle_no") or "")).upper(), str(said.get("transporter_id") or "").strip().upper()
    paper, day = str(said.get("transport_doc_no") or "").strip(), said.get("transport_doc_date")
    if mode == "1" and not vehicle and not carrier:
        raise GstError("Still needed: a vehicle number, or the transporter's id for the transporter to give it later.")
    if mode != "1" and not (paper and day):
        raise GstError("Still needed: the transport document's number and date, for goods sent by rail, air or ship.")
    out = {"Distance": int(said.get("distance_km") or 0)}  # nought: NIC works it out from the pincodes
    if carrier:
        out |= {"TransId": carrier, "TransName": str(said.get("transporter_name") or "")[:100]}
    if vehicle or paper:
        out |= {"TransMode": mode}
    if vehicle:
        out |= {"VehNo": vehicle, "VehType": said.get("vehicle_type") or "R"}
    if paper:
        out |= {"TransDocNo": paper[:15]}
    if day:
        out |= {"TransDocDt": datetime.date.fromisoformat(str(day)).strftime("%d/%m/%Y")}
    return {k: v for k, v in out.items() if v != ""}


def make_eway(bill: Bill, details: dict, user) -> dict:
    """The e-way bill: from the e-invoice when there is one, else from the bill itself."""
    if not _can_travel(bill):
        raise GstError("An e-way bill is made here for goods sold or returned.")
    _nic()
    reg = _reg(bill)
    row = _row(bill, reg)
    if row.ewb_no and not row.ewb_cancelled_at:
        raise GstError(f"This bill already has an e-way bill ({row.ewb_no}).")
    made, said = _draft(bill, details)
    transport = _transport(said)
    # The register makes one from an invoice only, not from a credit or debit note.
    from_irn = bool(row.irn) and not row.irn_cancelled_at and made["e_invoice"]["json"]["DocDtls"]["Typ"] == "INV"
    if from_irn:
        make, look = (SandboxNic.eway_for_irn, row.irn, transport), (SandboxNic.eway_of_irn, row.irn)
    else:
        if made["e_invoice"] and made["e_invoice"]["json"]["BuyerDtls"]["Stcd"] == einvoice.ABROAD:
            if bill.kind == BillKind.CREDIT_NOTE:
                raise GstError("Goods returned from abroad come in on a bill of entry. Their e-way bill is made on the e-way bill site.")
            raise GstError("Register this export as an e-invoice first. Without one, its e-way bill is made on the e-way bill site.")
        _refuse_missing([m for m in made["eway_bill"]["missing"] if "distance" not in m and "vehicle" not in m])
        body = einvoice.eway_request(made["eway_bill"]["json"], transport)
        make, look = (SandboxNic.eway, body), (SandboxNic.eway_of_document, body["docType"], body["docNo"])
    service = NicService.EINVOICE if from_irn else NicService.EWAYBILL
    try:
        got = _ask(reg, service, *make)
    except NicError as exc:
        if not exc.lost and exc.code not in ("4002", "604"):
            raise GstError(f"NIC refused the e-way bill: {exc}") from exc
        try:
            got = _ask(reg, service, *look)
        except NicError as again:
            raise GstError("NIC did not answer, so it is not known whether the e-way bill was made. Try again: it is asked first." if again.lost else f"The e-way bill was not made: {exc}") from exc
    row.ewb_no = str(got.get("EwbNo") or got.get("ewayBillNo") or "")
    if not row.ewb_no:
        raise GstError("NIC gave no e-way bill number.")
    row.ewb_at = moment(got.get("EwbDt") or got.get("ewayBillDate")) or timezone.now()
    # No validity until a vehicle is given: it runs from when the goods move.
    row.ewb_valid_until = moment(got.get("EwbValidTill") or got.get("validUpto"))
    row.ewb_by, row.ewb_cancelled_at = user, None
    _keep(row, details=said)
    row.save()
    _audit(row, "e-way bill made", user)
    return state(bill)


def change_eway(bill: Bill, what: str, body: dict, user) -> dict:
    """``what``: "cancel", "vehicle" (Part B), "transporter" or "extend"."""
    row = _standing(bill, eway=True)
    if what == "cancel" and timezone.now() - row.ewb_at >= CANCEL_WITHIN:
        raise GstError("An e-way bill can be cancelled only within 24 hours.")
    at = {"fromPlace": body.get("place", ""), "fromState": int(body.get("state") or 0)}
    vehicle = re.sub(r"\W", "", str(body.get("vehicle_no") or "")).upper()
    paper = {"transDocNo": body.get("transport_doc_no") or "", "transDocDate": body["transport_doc_date"].strftime("%d/%m/%Y") if body.get("transport_doc_date") else ""}
    sent = {
        "cancel": lambda: {"cancelRsnCode": int(body["reason"]), "cancelRmrk": body["remark"]},
        "transporter": lambda: {"transporterId": body["transporter_id"]},
        "vehicle": lambda: {
            "vehicleNo": vehicle, **at, "reasonCode": body["reason"], "reasonRem": body["remark"], **paper, "transMode": MODES[body["mode"]], "vehicleType": body["vehicle_type"],
        },
        "extend": lambda: {
            "vehicleNo": vehicle, **at, "remainingDistance": body["distance_km"], **paper, "transMode": "5" if body["in_transit"] else MODES[body["mode"]],
            "extnRsnCode": int(body["reason"]), "extnRemarks": body["remark"], "fromPincode": int(body["pin"]),
            "consignmentStatus": "T" if body["in_transit"] else "M", "transitType": "R" if body["in_transit"] else "",
            "addressLine1": body["place"], "addressLine2": body["place"], "addressLine3": body["place"],
        },
    }[what]()
    try:
        got = _ask(row.registration, NicService.EWAYBILL, SandboxNic.change_eway, row.ewb_no, what, sent)
    except NicError as exc:
        raise GstError(_unsure(exc, "changed")) from exc
    if what == "cancel":
        row.ewb_cancelled_at = moment(got.get("cancelDate")) or timezone.now()
    elif what in ("vehicle", "extend"):
        row.ewb_valid_until = moment(got.get("validUpto")) or row.ewb_valid_until
    row.save(update_fields=["ewb_cancelled_at", "ewb_valid_until"])
    _audit(row, f"e-way bill: {what}", user)
    return state(bill)


def pdf(bill: Bill, which: str) -> str:
    """A link to the printed e-invoice or e-way bill, good for a short while."""
    row = record(bill)
    try:
        if which == "eway":
            if not row or not row.ewb_no:
                raise GstError("This bill has no e-way bill.")
            return _ask(row.registration, NicService.EWAYBILL, SandboxNic.eway_pdf, row.ewb_no)
        signed = _signed(row) if row and row.irn else {}
        if not signed.get("invoice"):
            raise GstError("This bill has no e-invoice.")
        return _nic().einvoice_pdf(row.irn, signed["invoice"], signed["qr"])
    except NicError as exc:
        raise GstError(str(exc)) from exc


# -- any e-invoice the taxpayer is a party to


def look_up(reg: GstRegistration, irn: str) -> dict:
    """An e-invoice of the last six months by its IRN, sold or bought, from the GST portal; and the bill in the books it is for."""
    got = filing._portal(reg, filing.get_gstportal().einvoice, irn)
    held = read_signed(got.get("SignedInvoice") or "")
    if not held:
        raise GstError("The portal gave no readable e-invoice for this IRN.")
    doc, seller, buyer, value = (held.get(k) or {} for k in ("DocDtls", "SellerDtls", "BuyerDtls", "ValDtls"))
    sold = seller.get("Gstin") == reg.gstin
    kinds = (BillKind.SALES, BillKind.CREDIT_NOTE) if sold else (BillKind.PURCHASE, BillKind.DEBIT_NOTE)
    number = str(doc.get("No") or "")
    other = str((buyer if sold else seller).get("Gstin") or "")
    ours = next((
        b for b in Bill.objects.filter(client=reg.client, kind__in=kinds, reference__iexact=number).select_related("party")
        if b.party.gstin == other or (not b.party.gstin and other == "URP")
    ), None)
    total = round(float(value.get("TotInvVal") or 0) * 100)
    return {
        "irn": irn, "status": "cancelled" if str(got.get("Status")) == "CNL" else "active", "ack_no": str(got.get("AckNo") or ""), "sold": sold,
        "kind": str(doc.get("Typ") or ""), "number": number, "date": str(doc.get("Dt") or ""),
        "party": str((buyer if sold else seller).get("LglNm") or ""), "gstin": other,
        **{name: round(float(value.get(key) or 0) * 100) for name, key in (
            ("taxable_paise", "AssVal"), ("igst_paise", "IgstVal"), ("cgst_paise", "CgstVal"), ("sgst_paise", "SgstVal"), ("cess_paise", "CesVal"),
        )},
        "total_paise": total, "bill": str(ours.pk) if ours else None,
        # A purchase may be booked to the rupee.
        "agrees": bool(ours) and abs(ours.total_paise - total) <= 100,
    }
