"""Support tickets: what a reply, an assignment and a change of state do. Used by the desk (support.py) and by the firm app
(firm_support.py). Callers are inside a request, so row-level security has already decided which tickets exist for them."""

from __future__ import annotations

import datetime

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from platform_admin.models import Ticket, TicketEntry, TicketFile, TicketPresence

LIMIT = 10_000
#: How long after someone's browser last asked they still count as here, and as writing.
HERE, WRITING = datetime.timedelta(seconds=25), datetime.timedelta(seconds=7)


def locked(number) -> Ticket | None:
    """The ticket, held until the request ends, so two people acting at once are taken in turn."""
    return Ticket.objects.select_for_update(of=("self",)).filter(pk=number).first()


def name_of(user) -> str:
    return user.full_name or user.email


def write(ticket, user, kind, text, *, from_firm=False, files=()) -> TicketEntry:
    entry = TicketEntry.objects.create(ticket=ticket, target_firm=ticket.target_firm, kind=kind, from_firm=from_firm,
                                      author=user.pk, author_name=name_of(user)[:255], text=text)
    TicketFile.objects.bulk_create(
        TicketFile(id=f.id, entry=entry, ticket=ticket, target_firm=ticket.target_firm, private=kind == TicketEntry.NOTE, name=f.name,
                   content_type=f.content_type, size=f.size, key=f.key) for f in files)
    if kind in (TicketEntry.REPLY, TicketEntry.NOTE):
        TicketPresence.objects.filter(ticket=ticket, from_firm=from_firm).update(typing_at=None)
    return entry


def pulse(ticket, user, *, from_firm, doing) -> dict:
    """What an open ticket asks every few seconds: has anything changed, and is the other side here or writing? ``doing`` is "here",
    "typing", or nothing when the person is not looking. A private note being written must be sent as "here"."""
    now = timezone.now()
    if doing in ("here", "typing"):
        mine = TicketPresence.objects.filter(ticket=ticket, from_firm=from_firm)
        said = {"name": name_of(user)[:255], "at": now, **({"typing_at": now} if doing == "typing" else {})}
        # Written when it says something new, not at every ask.
        if doing == "typing" or not mine.filter(at__gte=now - HERE / 3).exists():
            TicketPresence.objects.update_or_create(ticket=ticket, from_firm=from_firm, defaults={**said, "target_firm": ticket.target_firm})
    other = TicketPresence.objects.filter(ticket=ticket, from_firm=not from_firm, at__gte=now - HERE).first()
    lines = ticket.entries.filter(kind__in=TicketEntry.PUBLIC) if from_firm else ticket.entries
    last = lines.order_by("-id").values_list("id", flat=True).first()
    seen = "" if from_firm or not ticket.seen_at else ticket.seen_at.timestamp()
    return {"stamp": f"{last}:{ticket.state}:{seen}", "here": other.name if other else None,
            "typing": bool(other and other.typing_at and other.typing_at >= now - WRITING)}


def _set_state(ticket, state) -> None:
    now = timezone.now()
    ticket.state, ticket.updated_at = state, now
    ticket.resolved_at = now if state == Ticket.RESOLVED else None
    ticket.waiting_since = now if state == Ticket.OPEN else None


# --- from the firm


@transaction.atomic
def ask(firm, user, *, subject, topic, text, stuck=False, details=None, files=()) -> Ticket:
    ticket = Ticket.objects.create(
        target_firm=firm.pk, firm_name=firm.name, opened_by=user.pk, opened_by_name=name_of(user)[:255], opened_by_email=user.email,
        subject=subject, topic=topic, priority="urgent" if stuck else "normal", seen_at=timezone.now(), details=details or {})
    write(ticket, user, TicketEntry.REPLY, text, from_firm=True, files=files)
    return ticket


def firm_reply(ticket, user, text, files=()) -> None:
    if ticket.state == Ticket.RESOLVED:
        write(ticket, user, TicketEntry.STATE, "Reopened", from_firm=True)
    write(ticket, user, TicketEntry.REPLY, text, from_firm=True, files=files)
    if ticket.state == Ticket.OPEN:
        ticket.updated_at = timezone.now()  # still waiting since their first unanswered message
    else:
        _set_state(ticket, Ticket.OPEN)
    ticket.save()


def firm_resolve(ticket, user) -> None:
    if ticket.state != Ticket.RESOLVED:
        write(ticket, user, TicketEntry.STATE, "Resolved", from_firm=True)
        _set_state(ticket, Ticket.RESOLVED)
        ticket.save()


# --- from the desk


def assign(ticket, user, to) -> None:
    if ticket.assigned_to_id == (to.pk if to else None):
        return
    if to is None:
        said = "Took it off " + (name_of(ticket.assigned_to) if ticket.assigned_to else "everyone")
    else:
        said = "Took it" if to.pk == user.pk else f"Assigned it to {name_of(to)}"
    ticket.assigned_to = to
    write(ticket, user, TicketEntry.CHANGE, said)


def set_state(ticket, user, state) -> None:
    """Resolving and reopening are told to the firm; whose turn it is, is ours."""
    if state == ticket.state:
        return
    if state == Ticket.RESOLVED:
        write(ticket, user, TicketEntry.STATE, "Resolved")
    elif ticket.state == Ticket.RESOLVED:
        write(ticket, user, TicketEntry.STATE, "Reopened")
    else:
        write(ticket, user, TicketEntry.CHANGE, "Marked as waiting for the firm" if state == Ticket.WAITING else "Marked as waiting for us")
        # Not something the firm sees, so it must not look like news to them.
        was = ticket.updated_at
        _set_state(ticket, state)
        ticket.updated_at = was
        return
    _set_state(ticket, state)


def desk_reply(ticket, user, text, then, files=()) -> None:
    write(ticket, user, TicketEntry.REPLY, text, files=files)
    now = timezone.now()
    ticket.first_reply_at = ticket.first_reply_at or now
    ticket.last_reply_at = now
    if ticket.assigned_to_id is None:
        assign(ticket, user, user)
    if then == Ticket.RESOLVED or ticket.state == Ticket.RESOLVED:
        set_state(ticket, user, then)
    else:
        _set_state(ticket, then)
    ticket.updated_at = now
    ticket.save()


def holders():
    """Who a ticket can be given to: support agents who can sign in, and the owner."""
    return get_user_model().objects.filter(Q(is_superuser=True) | Q(support_agent__is_active=True), is_active=True).order_by("full_name", "email")
