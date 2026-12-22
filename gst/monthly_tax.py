"""A quarterly filer's tax for each of the first two months of a quarter, deposited by a PMT-06 challan by the 25th of the next month.

CBIC Circular 143/13/2020-GST, paragraphs 6 and 8, gives two ways, free to change each month:

* Fixed sum: 35% of the tax paid in cash in the last quarter's GSTR-3B, or, where that quarter was filed by the month, all the tax paid in cash in its
  last month. Not offered while that return is not filed. No interest if it is paid in time and the quarter's own return is too.
* Self-assessment: the tax on the quarter so far, less credit, less what the cash ledger already holds.

Nothing need be deposited while the ledgers already cover the quarter's tax so far. No provider makes a challan, so the taxpayer makes it on the GST
portal. This says how much, and reads the cash ledger to see whether it has arrived. It changes nothing on the portal.
"""

from __future__ import annotations

import datetime

from django.utils import timezone

from gst import filing
from gst.models import FilingFrequency, ReturnForm
from gst.portal_return import PortalReturn, paise
from gst.services import GstError
from ledger import gstr3b

HEADS = gstr3b.HEADS
FIXED, SELF = "fixed", "self_assessed"
_PAID = {"igst": "ipd", "cgst": "cpd", "sgst": "spd", "cess": "cspd"}


def _rupee_up(amount: int) -> int:
    return -(-amount // 100) * 100


class MonthlyTax(PortalReturn):
    """The working for one month. The record it keeps is the same as a return's, with no status: there is nothing to file."""

    form, title = ReturnForm.MONTHLY, "Monthly tax"

    def _start(self, period: str) -> datetime.date:
        return filing._period(period)

    def _why_not(self) -> str:
        if self.reg.filing_frequency != FilingFrequency.QUARTERLY:
            return "This GSTIN files by the month, so its tax is paid with each GSTR-3B."
        if self.start.month % 3 == 0:
            return "The last month's tax is paid with the quarter's GSTR-3B."
        return ""

    def _quarter(self) -> datetime.date:
        return self.start.replace(month=(self.start.month - 1) // 3 * 3 + 1)

    # -- the portal

    def fetch(self, user) -> dict:
        if why := self._why_not():
            raise GstError(why)
        row = self._row()
        got = self._portal(self._read)
        self._keep(row, {**self.kept(), **got, "fetched_at": timezone.now().isoformat()})
        self._audit(row, "ledgers read from the portal", user)
        return self.state()

    def _read(self, token: str) -> dict:
        """Read only."""
        last = filing.add_months(self._quarter(), -1)
        year = last.year - (last.month < 4)
        said = self.api.filing_preference(token, f"{year}-{(year + 1) % 100:02d}").get(f"Q{(last.month - 4) % 12 // 3 + 1}") or ""
        filed, paid = bool(self.api.filed_gstr3b(token, last.year, last.month)), None
        if filed and (payment := self.api.gstr3b(token, last.year, last.month).get("tx_pmt")):
            paid = {h: sum(paise(r.get(name)) for r in payment.get("pdcash") or []) for h, name in _PAID.items()}
        ledgers = self.api.ledger_balances(token, self.start.year, self.start.month)
        since, until = filing.add_months(self.start, 1), min(filing.add_months(self.start, 2) - datetime.timedelta(days=1), timezone.localdate())
        lines = self.api.cash_ledger(token, since, until) if since <= until else []
        return {
            "basis": {"month": f"{last:%Y-%m}", "by": said[:1].upper(), "filed": filed, "paid": paid},
            "cash": {h: paise(((ledgers.get("cash_bal") or {}).get(h) or {}).get("tx")) for h in HEADS},
            "credit": {h: paise((ledgers.get("itc_bal") or {}).get(f"{h}_bal")) for h in HEADS},
            "deposits": [
                {"date": str(r.get("dpt_dt") or ""), "reference": str(r.get("ref_no") or ""), **{h: paise((r.get(h) or {}).get("tx")) for h in HEADS}}
                for r in lines if str(r.get("tr_typ") or "").upper().startswith("CR")
            ],
        }

    # -- the working

    def _fixed(self) -> dict:
        kept = self.kept()
        none = {"amounts": None, "still": None}
        if not kept.get("fetched_at"):
            return {"available": False, "why": "Read the ledgers from the portal first.", **none}
        basis = kept["basis"]
        last = datetime.date.fromisoformat(basis["month"] + "-01")
        if basis["filed"] and basis["paid"] is None:  # not nothing: unknown
            return {"available": False, "why": f"The portal did not show what was paid with the GSTR-3B for {last:%B %Y}. Use the amount it fills in on the challan.", **none}
        if not basis["filed"]:
            return {"available": False, "why": f"The GSTR-3B for {last:%B %Y} is not filed, and the portal offers this only after it.", **none}
        if basis["by"] not in ("Q", "M"):
            return {"available": False, "why": "The portal did not say whether the last quarter was filed by the month or the quarter. Use the amount it fills in on the challan.", **none}
        quarterly = basis["by"] == "Q"
        amounts = {h: (v * 35 // 100 + 50) // 100 * 100 if quarterly else v for h, v in basis["paid"].items()}
        why = f"35% of the tax paid in cash for the quarter ending {last:%B %Y}." if quarterly else f"The tax paid in cash for {last:%B %Y}."
        into = {h: sum(d[h] for d in kept["deposits"]) for h in HEADS}
        return {"available": True, "why": why, "amounts": amounts, "still": {h: max(amounts[h] - into[h], 0) for h in HEADS}}

    def _so_far(self) -> tuple[dict[str, int], dict[str, int]]:
        """``(tax to be met in cash for the quarter up to this month, credit the books bring into it)``."""
        months, at = [], self._quarter()
        while at <= self.start:
            months.append(gstr3b.build(self.reg.client, f"{at:%Y-%m}", str(self.reg.pk)))
            at = filing.add_months(at, 1)
        cash = {h: sum(m["paid_in_cash"][f"{h}_paise"] - m["interest"][f"{h}_paise"] for m in months) for h in HEADS}
        return cash, {h: months[0]["opening_credit"][f"{h}_paise"] for h in HEADS}

    def state(self) -> dict:
        why, kept = self._why_not(), self.kept()
        due = filing.add_months(self.start, 1).replace(day=25)
        out = {"month": self.period, "applies": not why, "why": why, "due_on": due, "fetched_at": kept.get("fetched_at"), "method": kept.get("method") or "", "remarks": []}
        if why:
            return {**out, "cash_balance": None, "fixed": None, "self_assessed": None, "deposits": [], "nothing_needed": False}
        cash, brought = self._so_far()
        held = kept.get("cash")
        still = {h: _rupee_up(max(cash[h] - (held[h] if held else 0), 0)) for h in HEADS}
        remarks = []
        if kept.get("credit") and any(abs(kept["credit"][h] - brought[h]) > 100 for h in HEADS):
            remarks.append(
                "The credit ledger on the portal does not hold what the books bring into this quarter, so the self-assessed figure may differ. Set the opening credit in the GSTR-3B working."
            )
        if due < timezone.localdate() and held and any(still.values()):
            remarks.append("The 25th has passed. Interest runs until the deposit and is paid with the quarter's GSTR-3B; the portal works it out.")
        return {
            **out, "remarks": remarks, "cash_balance": held, "fixed": self._fixed(), "deposits": kept.get("deposits") or [],
            "nothing_needed": held is not None and not any(still.values()),
            "self_assessed": {"available": True, "why": "The tax on the quarter so far, after credit, less what the cash ledger holds.", "amounts": cash, "still": still},
        }

    def choose(self, method: str, user) -> dict:
        if why := self._why_not():
            raise GstError(why)
        if method == FIXED and not (fixed := self._fixed())["available"]:
            raise GstError(fixed["why"])
        row = self._row()
        self._keep(row, {**self.kept(), "method": method})
        self._audit(row, "method chosen", user, method=method)
        return self.state()
