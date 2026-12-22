"""Which of the books belong to which of the client's GSTINs, for the return workings.

A bill carries a blind index of the GSTIN it was booked under (``Bill.own_gstin_hash``). With one registration (or none) everything
is that registration's, including what was booked without a GSTIN. With several, only what names a registration is in its return;
the rest is counted as unassigned and shown, never guessed, until a person says which it belongs to (``BillSupplyDetail``). The
GSTR-2B register follows the same rule (``gst.books``).
"""

from __future__ import annotations

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db.models import Q, QuerySet

from gst.models import GstRegistration


@dataclass(frozen=True)
class Scope:
    registration: GstRegistration | None
    registrations: tuple[GstRegistration, ...]

    @property
    def sole(self) -> bool:
        return len(self.registrations) <= 1

    def bills(self, queryset: QuerySet) -> QuerySet:
        if self.registration is None:
            return queryset
        mine = self._under([self.registration.gstin_hash])
        if self.sole:
            mine |= Q(own_gstin_hash="")
        return queryset.filter(mine)

    @staticmethod
    def _under(hashes: list[str]) -> Q:
        """Booked under one of these GSTINs, or put under it by a person since."""
        return Q(own_gstin_hash__in=hashes) | Q(supply_detail__own_gstin_hash__in=hashes)

    def unassigned(self, queryset: QuerySet) -> QuerySet:
        """The bills that name none of the client's GSTINs, so are in no return."""
        if self.registration is None:
            return queryset.none()
        named = self._under([r.gstin_hash for r in self.registrations])
        if self.sole:
            named |= Q(own_gstin_hash="")
        return queryset.exclude(pk__in=queryset.filter(named).values("pk"))

    def unassigned_bills(self, queryset: QuerySet) -> int:
        return self.unassigned(queryset).count()

    def entry_keys(self, month: str) -> list[str]:
        """Where the month's typed-in figures are kept, the first that exists winning. A client that had one GSTIN kept them
        under the month alone; when a second arrives, those stay with the one registered first."""
        if self.sole or self.registration is None:
            return [month]
        first = min(self.registrations, key=lambda r: r.created_at)
        keys = [f"{self.registration.pk}/{month}"]
        return [*keys, month] if first.pk == self.registration.pk else keys

    def as_dict(self) -> dict:
        def row(r: GstRegistration) -> dict:
            return {"id": str(r.pk), "gstin": r.gstin}

        return {
            "registration": row(self.registration) if self.registration else None,
            "registrations": [row(r) for r in self.registrations],
        }


def scope_for(client, registration_id: str | None = None) -> Scope:
    """The scope for one registration of the client; the first active one when none is named."""
    everything = tuple(
        GstRegistration.objects.filter(firm_id=client.firm_id, client=client).order_by("state_code", "created_at")
    )
    # A GSTIN taken off the client (entered wrongly, say) must not make it look as though it has several.
    registrations = tuple(r for r in everything if r.is_active)
    if registration_id:
        chosen = next((r for r in everything if str(r.pk) == str(registration_id)), None)
        if chosen is None:
            raise ValidationError("No such GST registration for this client.")
        if not chosen.is_active:
            registrations = (*registrations, chosen)
    else:
        chosen = registrations[0] if registrations else None
    return Scope(chosen, registrations)
