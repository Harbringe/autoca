"""Consolidated e-way bills: one paper for a vehicle carrying the goods of several e-way bills.

It changes none of the e-way bills on it and cannot be cancelled; when the goods change vehicle, the same e-way bills go on a new one. The
e-way bills may have been made here or on NIC's own site: NIC decides whether they can travel together.
"""

from __future__ import annotations

import re
import uuid

from django.db.models import Q
from django.utils import timezone

from gst.e_documents import MODES, _ask, _nic
from gst.models import GstEDocument, GstRegistration, GstTripSheet, NicService
from gst.services import GstError
from integrations.nic import NicError, SandboxNic, moment
from ledger.audit import record_master_change


def _in_force(reg: GstRegistration):
    """The e-way bills made here that goods can travel on now."""
    rows = GstEDocument.objects.filter(registration=reg, ewb_cancelled_at=None).exclude(ewb_no="")
    return rows.filter(Q(ewb_valid_until=None) | Q(ewb_valid_until__gt=timezone.now())).select_related("bill__party").order_by("-ewb_at")


def state(reg: GstRegistration) -> dict:
    return {
        "can_go": [
            {"ewb_no": row.ewb_no, "reference": row.bill.reference, "party": row.bill.party.canonical_name, "total_paise": row.bill.total_paise, "valid_until": row.ewb_valid_until}
            for row in _in_force(reg)[:200]
        ],
        "made": [
            {
                "id": str(row.pk), "number": row.number, "made_at": row.made_at, "eways": row.eways, "vehicle_no": row.moving.get("vehicleNo") or row.moving.get("transDocNo", ""),
                "place": row.moving.get("fromPlace", ""), "replaced_by": next((r.number for r in row.replaced_by.all()), ""),
            }
            for row in GstTripSheet.objects.filter(registration=reg).prefetch_related("replaced_by")[:50]
        ],
    }


def _moving(said: dict) -> dict:
    vehicle = re.sub(r"\W", "", said.get("vehicle_no") or "").upper()
    day = said.get("transport_doc_date")
    return {
        "fromPlace": said["place"], "fromState": int(said["state"]), "vehicleNo": vehicle, "transMode": MODES[said["mode"]],
        "transDocNo": said.get("transport_doc_no") or "", "transDocDate": day.strftime("%d/%m/%Y") if day else "",
    }


def _keep(reg: GstRegistration, number: str, at, eways: list[str], moving: dict, user, replaces: GstTripSheet | None = None) -> None:
    row = GstTripSheet.objects.create(
        firm_id=reg.firm_id, client=reg.client, registration=reg, number=number, made_at=at or timezone.now(), made_by=user, eways=eways, moving=moving, replaces=replaces,
    )
    record_master_change(
        reg.client, "SETTING", uuid.uuid4(), "EDITED", label=f"Consolidated e-way bill {row.number}", before={"replaces": replaces.number} if replaces else {},
        after={"e-way bills": eways}, actor=user,
    )


def make(reg: GstRegistration, numbers: list[str], said: dict, user) -> dict:
    _nic()
    numbers = list(dict.fromkeys(numbers))
    if len(numbers) < 2:
        raise GstError("Choose at least two e-way bills. One travels on its own.")
    here = {row.ewb_no: row for row in GstEDocument.objects.filter(registration=reg, ewb_no__in=numbers)}
    good = set(_in_force(reg).filter(ewb_no__in=numbers).values_list("ewb_no", flat=True))
    if over := sorted(set(here) - good):
        raise GstError(f"Cancelled, or no longer valid: {', '.join(over)}.")
    moving = _moving(said)
    try:
        got = _ask(reg, NicService.EWAYBILL, SandboxNic.consolidate, {**moving, "tripSheetEwbBills": [{"ewbNo": int(n)} for n in numbers]})
    except NicError as exc:
        raise GstError(_lost_or(exc)) from exc
    number = str(got.get("cEwbNo") or "")
    if not number:
        raise GstError("NIC gave no consolidated e-way bill number.")
    _keep(reg, number, moment(got.get("cEwbDate")), numbers, moving, user)
    return state(reg)


def _lost_or(exc: NicError) -> str:
    if exc.lost:
        return "NIC did not answer, so it may have been made. Look on the e-way bill site; making another does no harm, since it changes none of the e-way bills."
    return f"NIC refused: {exc}"


def _mine(reg: GstRegistration, pk) -> GstTripSheet:
    row = GstTripSheet.objects.filter(registration=reg, pk=pk).first()
    if row is None:
        raise GstError("No such consolidated e-way bill for this GSTIN.")
    return row


def change_vehicle(reg: GstRegistration, pk, said: dict, user) -> dict:
    """The same e-way bills in another vehicle. NIC gives it a new number."""
    row = _mine(reg, pk)
    if row.replaced_by.exists():
        raise GstError("A newer one was made in place of this. Change that one.")
    moving = _moving(said)
    try:
        got = _ask(reg, NicService.EWAYBILL, SandboxNic.reconsolidate, row.number, {**moving, "reasonCode": said["reason"], "reasonRem": said["remark"]})
    except NicError as exc:
        raise GstError(_lost_or(exc)) from exc
    number = str(got.get("tripSheetNo") or got.get("cEwbNo") or "")
    if not number:
        raise GstError("NIC gave no new number. Look on the e-way bill site.")
    if number == row.number:
        row.moving = moving
        row.save(update_fields=["moving"])
    else:
        _keep(reg, number, moment(got.get("cEwbDate")), row.eways, moving, user, replaces=row)
    return state(reg)


def look(reg: GstRegistration, number: str) -> dict:
    """What NIC has on a consolidated e-way bill, made here or not."""
    _nic()
    try:
        got = _ask(reg, NicService.EWAYBILL, SandboxNic.consolidated, number)
    except NicError as exc:
        raise GstError(f"NIC refused: {exc}") from exc
    return {
        "number": number, "status": "cancelled" if str(got.get("status")) == "CNL" else "active", "vehicle_no": str(got.get("vehicleNo") or ""), "place": str(got.get("fromPlace") or ""),
        "bills": [
            {
                "ewb_no": str(b.get("ewbNo") or ""), "reference": str(b.get("docNo") or ""), "from_name": str(b.get("fromTradeName") or ""), "to_name": str(b.get("toTradeName") or ""),
                "total_paise": round(float(b.get("totInvValue") or 0) * 100), "valid_until": moment(b.get("validUpto")), "active": str(b.get("status") or "ACT") == "ACT",
            }
            for b in got.get("tripSheetEwbBills") or []
        ],
    }
