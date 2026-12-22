"""The steps the GSTR-3B and the GSTR-9 share on their way to the portal: figures a person may add, save, compare, EVC, file.

``gst.return_3b`` and ``gst.return_9`` say what is in each and what each does besides. Nothing here runs unless that form's own setting is on.
Filing needs the senior's rule, the signatory's OTP and the GSTIN repeated. The portal is asked whether a return is already filed before one is
saved, and whenever the answer to a filing is lost, so none is filed twice.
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
from gst import filing
from gst.models import GstPortalReturn, GstRegistration, ReturnStatus
from gst.services import GstError
from ledger.audit import record_master_change

PURPOSE = "gst-return-sheet"
#: The portal's names for the amounts of a row, and ours.
COLUMNS = {"txval": "taxable", "iamt": "igst", "camt": "cgst", "samt": "sgst", "csamt": "cess"}
FULL = tuple(COLUMNS)
TAXES = ("iamt", "camt", "samt", "csamt")


def rupees(paise: int) -> float:
    return round(paise / 100, 2)


def paise(value) -> int:
    return round(float(value or 0) * 100)


def about(row: dict, names: tuple[str, ...]) -> dict:
    """The named amounts of a portal row, in paise."""
    return {name: paise(row.get(name)) for name in names}


class PortalReturn:
    """One GSTIN's return of one form for one period."""

    form = ""
    title = ""
    flag = ""
    #: What the portal calls the form when an OTP is asked for.
    kind = ""

    def __init__(self, reg: GstRegistration, period: str):
        self.reg, self.period = reg, period
        self.start = self._start(period)

    # -- what each form says

    def _start(self, period: str):
        raise NotImplementedError

    def sheet(self) -> list[dict]:
        """The rows a person sees: ``{key, table, label, values: {column: paise}, editable: [columns], from_books}``."""
        raise NotImplementedError

    def payload(self) -> dict:
        raise NotImplementedError

    def problems(self) -> list[str]:
        """What stops a save."""
        raise NotImplementedError

    def remarks(self) -> list[str]:
        return []

    def _may_type(self, key: str) -> tuple[str, ...]:
        """The columns a person may type in this row; none when there is no such row."""
        raise NotImplementedError

    def _found_filed(self, token: str) -> dict | None:
        raise NotImplementedError

    def _save(self, token: str, payload: dict) -> str:
        raise NotImplementedError

    def _held(self, token: str) -> dict:
        raise NotImplementedError

    def _cells(self, held: dict) -> dict[str, int]:
        """A return in the portal's shape as ``{what, in words: paise}``."""
        raise NotImplementedError

    def _where(self) -> tuple[int, int]:
        """The year and month the portal files this return under."""
        raise NotImplementedError

    def _file(self, token: str, pan: str, otp: str, row: GstPortalReturn) -> str:
        raise NotImplementedError

    def _may_file(self, row: GstPortalReturn) -> None:
        raise NotImplementedError

    # -- the record

    def record(self, *, lock: bool = False) -> GstPortalReturn | None:
        rows = GstPortalReturn.objects.filter(registration=self.reg, form=self.form, period_start=self.start)
        return (rows.select_for_update() if lock else rows).first()

    def _row(self) -> GstPortalReturn:
        return self.record(lock=True) or GstPortalReturn(
            firm_id=self.reg.firm_id, client=self.reg.client, registration=self.reg, form=self.form, period_start=self.start
        )

    def kept(self) -> dict:
        """What is stored beside the books: ``typed`` by a person, and for a GSTR-9 the portal's own figures."""
        if not hasattr(self, "_kept"):
            row = self.record()
            self._kept = json.loads(decrypt_text_for_firm(bytes(row.figures_enc), self.reg.firm_id, PURPOSE)) if row and row.figures_enc else {}
        return self._kept

    def typed(self) -> dict[str, dict[str, int]]:
        return self.kept().get("typed") or {}

    def _keep(self, row: GstPortalReturn, kept: dict) -> None:
        row.figures_enc = encrypt_for_firm(json.dumps(kept), self.reg.firm_id, PURPOSE)
        row.save()
        for worked_out in ("_kept", "_built"):
            self.__dict__.pop(worked_out, None)

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.payload(), sort_keys=True).encode()).hexdigest()

    def _audit(self, row: GstPortalReturn, what: str, user, **more) -> None:
        record_master_change(
            self.reg.client, "SETTING", uuid.uuid4(), "EDITED", label=f"{self.title} {self.period} {what}",
            before={}, after={"status": row.status, "registration": str(self.reg.pk), "ack_num": row.ack_num, **more}, actor=user,
        )

    def _portal(self, call, *args):
        return filing._portal(self.reg, call, *args)

    @property
    def api(self):
        return filing.get_gstportal()

    def state(self) -> dict:
        row = self.record()
        return {
            "form": self.form, "period": self.period, "enabled": bool(getattr(settings, self.flag)),
            "status": row.status if row else "", "is_nil": bool(row and row.is_nil),
            "rows": self.sheet(), "typed": self.typed(), "problems": self.problems(), "remarks": self.remarks(),
            "saved_at": row.saved_at if row else None, "paid_at": row.paid_at if row else None, "payment": (row.payment or None) if row else None,
            "filed_at": row.filed_at if row else None, "ack_num": row.ack_num if row else "",
            "books_changed": bool(row and row.payload_hash) and row.payload_hash != self.digest(),
            **self._more(row),
        }

    def _more(self, row: GstPortalReturn | None) -> dict:
        return {"nil_possible": False, "fetched_at": None}

    # -- the steps

    def type_in(self, rows: dict[str, dict[str, int]], user) -> dict:
        """Replace what a person has added. Nothing goes to the portal."""
        row = self._open()
        for key, values in rows.items():
            wrong = set(values) - set(self._may_type(key))
            if wrong:
                raise GstError(f"There is nothing to type under {', '.join(sorted(wrong))} in {key}.")
        before = self.typed()
        self._keep(row, {**self.kept(), "typed": rows})
        record_master_change(
            self.reg.client, "SETTING", uuid.uuid4(), "EDITED", label=f"{self.title} {self.period} figures", before=before, after=rows, actor=user,
        )
        return self.state()

    def _open(self) -> GstPortalReturn:
        """The record, locked, while its figures can still change."""
        row = self._row()
        if row.status == ReturnStatus.FILED:
            raise GstError(f"This {self.title} is already filed (acknowledgement {row.ack_num}).")
        if row.status == ReturnStatus.PAID:
            raise GstError("The tax is paid, and the portal lets nothing in the return change after that.")
        return row

    def filed_on_portal(self, user) -> GstPortalReturn | None:
        found = self._portal(self._found_filed)
        if not found:
            return None
        row = self._row()
        if row.status != ReturnStatus.FILED:
            day = found["filed_on"]
            row.status, row.ack_num = ReturnStatus.FILED, found["ack_num"]
            row.filed_at = timezone.make_aware(datetime.datetime.combine(day, datetime.time(12))) if day else None
            row.save()
            self._audit(row, "found filed on the portal", user)
        return row

    def save(self, user) -> dict:
        filing._switched_on(self.flag)
        row = self._open()
        if self.filed_on_portal(user):
            return self.state()
        if wrong := self.problems():
            raise GstError("Put these right first: " + " ".join(wrong[:5]))
        self._before_save()
        payload = self.payload()
        row.save_reference = self._portal(self._save, payload)
        row.status, row.payload_hash, row.proceed_reference, row.is_nil = ReturnStatus.SAVED, self.digest(), "", False
        row.saved_at, row.saved_by = timezone.now(), user
        row.save()
        self._audit(row, "saved on the portal", user)
        return self.state()

    def _before_save(self) -> None:
        """What only the portal knows and a save depends on."""

    def _saved(self, *, lock: bool = False) -> GstPortalReturn:
        row = self.record(lock=lock)
        if row is None or not row.status:
            raise GstError("Save the return on the portal first.")
        if row.status == ReturnStatus.FILED:
            raise GstError(f"This {self.title} is already filed (acknowledgement {row.ack_num}).")
        return row

    def check(self, user, **asked) -> dict:
        """What the portal made of the save, and everything that is not the same there as here."""
        filing._switched_on(self.flag)
        row = self.record()
        if (row and row.status == ReturnStatus.FILED) or self.filed_on_portal(user):
            return self.state()
        row = self._saved()
        out = {"portal_state": "processed", "errors": [], "differences": [], "warnings": []}
        if not row.is_nil:
            out["portal_state"], out["errors"] = self._asked(row.save_reference)
            if out["portal_state"] == "processed":
                out |= self._compared(row, user=user, **asked)
        return {**self.state(), **out}

    def _asked(self, reference: str) -> tuple[str, list[str]]:
        return self._portal(self.api.return_status, *self._where(), reference) if reference else ("processed", [])

    def _compared(self, row: GstPortalReturn, **_asked) -> dict:
        return {"differences": self.differences(self._portal(self._held))}

    def differences(self, held: dict) -> list[str]:
        ours, theirs = self._cells(self.payload()), self._cells(held)
        return [
            f"{what}: {theirs.get(what, 0) / 100:,.2f} on the portal, {ours.get(what, 0) / 100:,.2f} here."
            for what in sorted(ours.keys() | theirs.keys()) if ours.get(what, 0) != theirs.get(what, 0)
        ]

    def _agreed(self, row: GstPortalReturn) -> dict:
        """What the portal holds, once it has taken the save and it is what would be sent now."""
        state, errors = self._asked(row.save_reference)
        if state == "pending":
            raise GstError("The portal is still processing the save. Try again in a minute.")
        if errors:
            raise GstError("The portal refused the save: " + " ".join(errors[:5]))
        if row.payload_hash != self.digest():
            raise GstError("The figures have changed since the save. Save again first.")
        held = self._portal(self._held)
        if found := self.differences(held):
            raise GstError("The portal does not hold the same figures: " + " ".join(sorted(found)[:5]))
        return held

    def request_evc(self, pan: str, membership) -> None:
        self._ready(membership)
        self._portal(self.api.request_evc, pan, self.kind)

    def _ready(self, membership, *, lock: bool = False) -> GstPortalReturn:
        require_sign_off(membership, self.reg.client)
        filing._switched_on(self.flag)
        row = self._saved(lock=lock)
        self._may_file(row)
        return row

    def file(self, *, pan: str, otp: str, gstin: str, user, membership, approve: str = "") -> dict:
        self.approved = approve
        row = self._ready(membership, lock=True)
        if gstin.strip().upper() != self.reg.gstin:
            raise GstError("The GSTIN given is not the one being filed. Type it again to confirm.")
        try:
            row.ack_num = self._portal(self._file, pan, otp, row)
        except GstError as refused:
            # The answer may have been lost after the portal filed it: ask before saying it failed.
            try:
                filed = self.filed_on_portal(user)
            except GstError:
                raise GstError(
                    f"{str(refused).rstrip('.')}. It is not known whether the return was filed: compare again, or look on the portal, before trying again."
                ) from refused
            if filed is None:
                raise
            return self.state()
        row.status, row.filed_at, row.filed_by = ReturnStatus.FILED, timezone.now(), user
        row.save(update_fields=["ack_num", "status", "filed_at", "filed_by"])
        self._audit(row, "filed", user)
        return self.state()
