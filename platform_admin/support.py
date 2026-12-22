"""The support desk's API. Tickets are open to the owner and to support agents; who is an agent is the owner's alone."""

from __future__ import annotations

import datetime
import statistics
from collections import Counter

from django.contrib.auth.tokens import default_token_generator
from django.contrib.sessions.models import Session
from django.core.validators import validate_email
from django.db.models import Count, Q
from django.http import JsonResponse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django_otp.plugins.otp_static.models import StaticDevice
from django_otp.plugins.otp_totp.models import TOTPDevice

from core.models import User
from platform_admin import files
from platform_admin import tickets as rules
from platform_admin.access import desk
from platform_admin.http import NotFound, Refused, body, endpoint, text
from platform_admin.models import SupportAgent, Ticket, TicketEntry, TicketFile
from platform_admin.record import record
from platform_admin.sessions import end_sessions

REASON = "Give a reason. It is kept permanently."
#: Every ticket still open is always listed; of the resolved ones, the newest.
RESOLVED_SHOWN = 500


def _iso(value):
    return value.isoformat() if value else None


def _row(t) -> dict:
    return {
        "number": t.pk, "subject": t.subject, "topic": t.topic, "priority": t.priority, "state": t.state,
        "firm_id": str(t.target_firm), "firm_name": t.firm_name, "from_name": t.opened_by_name, "from_email": t.opened_by_email,
        "assigned_to": str(t.assigned_to_id) if t.assigned_to_id else None,
        "assigned_name": rules.name_of(t.assigned_to) if t.assigned_to else None,
        "created_at": _iso(t.created_at), "updated_at": _iso(t.updated_at), "waiting_since": _iso(t.waiting_since),
        "first_reply_at": _iso(t.first_reply_at), "resolved_at": _iso(t.resolved_at), "seen_at": _iso(t.seen_at),
    }


def _people() -> list[dict]:
    return [{"id": str(u.pk), "name": rules.name_of(u)} for u in rules.holders()]


@endpoint("GET", gate=desk)
def tickets(request):
    rows = Ticket.objects.select_related("assigned_to")
    if firm := request.GET.get("firm"):
        rows = rows.filter(target_firm=firm)
    month = timezone.now() - datetime.timedelta(days=30)
    waits = [(first - made).total_seconds() for first, made in
             rows.filter(first_reply_at__gte=month).values_list("first_reply_at", "created_at")]
    done = rows.filter(resolved_at__gte=month).order_by().values_list("assigned_to").annotate(Count("id"))
    return JsonResponse({
        "tickets": [_row(t) for t in [*rows.exclude(state=Ticket.RESOLVED), *rows.filter(state=Ticket.RESOLVED)[:RESOLVED_SHOWN]]],
        "people": _people(),
        "resolved_30d": {str(who) if who else "": n for who, n in done},
        "first_reply_seconds": round(statistics.median(waits)) if waits else None,
    })


@endpoint("GET", gate=desk)
def ticket(request, number):
    row = Ticket.objects.select_related("assigned_to").filter(pk=number).first()
    if row is None:
        raise NotFound("That ticket does not exist.")
    return JsonResponse({
        "ticket": _row(row), "details": row.details, "people": _people(),
        "entries": [{"id": e.pk, "at": _iso(e.at), "kind": e.kind, "from_firm": e.from_firm, "who": e.author_name, "text": e.text,
                     "files": files.described(e.files.all())}
                    for e in row.entries.prefetch_related("files")],
    })


@endpoint("GET", gate=desk)
def pulse(request):
    """Has anything happened on any ticket? Every change writes a line, so the newest line's number answers it."""
    return JsonResponse({"stamp": TicketEntry.objects.order_by("-id").values_list("id", flat=True).first() or 0,
                         "waiting": Ticket.objects.filter(state=Ticket.OPEN).count()})


@endpoint("GET", gate=desk)
def live(request, number):
    row = Ticket.objects.filter(pk=number).first()
    if row is None:
        raise NotFound("That ticket does not exist.")
    return JsonResponse(rules.pulse(row, request.user, from_firm=False, doing=request.GET.get("doing")))


@endpoint("GET", gate=desk)
def file(request, number, file_id):
    row = TicketFile.objects.filter(pk=file_id, ticket=number).first()
    if row is None:
        raise NotFound("That file does not exist.")
    return files.respond(request, row)


def _held(number) -> Ticket:
    row = rules.locked(number)
    if row is None:
        raise NotFound("That ticket does not exist.")
    return row


@endpoint("POST", gate=desk)
def reply(request, number):
    data, sent = body(request), request.FILES.getlist("files")
    said = text(data, "text", required="" if sent else "Write something first.", limit=rules.LIMIT)
    note, then = data.get("note", False), text(data, "then") or Ticket.WAITING
    if note not in (True, False, "true"):
        raise Refused("Say whether this is a private note.")  # never guessed: a wrong guess would show it to the firm
    if then not in Ticket.STATES:
        raise Refused("Choose what happens next.")
    firm = Ticket.objects.filter(pk=number).values_list("target_firm", flat=True).first()
    if firm is None:
        raise NotFound("That ticket does not exist.")
    try:
        with files.stored(firm, sent) as kept:
            row = _held(number)
            if note:
                rules.write(row, request.user, TicketEntry.NOTE, said, files=kept)
            else:
                rules.desk_reply(row, request.user, said, then, files=kept)
    except files.Unfit as exc:
        raise Refused(str(exc)) from exc
    return JsonResponse({})


@endpoint("POST", gate=desk)
def change(request, number):
    """Any of: who has it, how urgent it is, what it is about, whose turn it is."""
    data, row = body(request), _held(number)
    if "assigned_to" in data:
        to = None
        if data["assigned_to"]:
            to = next((u for u in rules.holders() if str(u.pk) == str(data["assigned_to"])), None)
            if to is None:
                raise Refused("That person cannot be given tickets.")
        rules.assign(row, request.user, to)
    for field, allowed, said in (("priority", Ticket.PRIORITIES, "Priority"), ("topic", Ticket.TOPICS, "Topic")):
        if field in data:
            if data[field] not in allowed:
                raise Refused("Choose one from the list.")
            if data[field] != getattr(row, field):
                rules.write(row, request.user, TicketEntry.CHANGE, f"{said}: {getattr(row, field)} to {data[field]}")
                setattr(row, field, data[field])
    if "state" in data:
        if data["state"] not in Ticket.STATES:
            raise Refused("Choose one from the list.")
        rules.set_state(row, request.user, data["state"])
    row.save()
    return JsonResponse({})


# --- who is a support agent. The owner's alone.


def _token(user) -> str:
    return f"{urlsafe_base64_encode(force_bytes(user.pk))}.{default_token_generator.make_token(user)}"


@endpoint("GET", "POST")
def agents(request):
    if request.method == "GET":
        open_sessions = Counter(s.get_decoded().get("_auth_user_id") for s in Session.objects.filter(expire_date__gt=timezone.now()).iterator())
        enrolled = set(TOTPDevice.objects.filter(confirmed=True).values_list("user_id", flat=True))
        held = dict(Ticket.objects.exclude(state=Ticket.RESOLVED).order_by().values_list("assigned_to").annotate(Count("id")))
        return JsonResponse({"agents": [{
            "id": str(a.user_id), "name": a.user.full_name, "email": a.user.email, "is_active": a.is_active, "added_at": _iso(a.added_at),
            "joined": a.user.has_usable_password(), "two_step": a.user_id in enrolled, "last_login": _iso(a.user.last_login),
            "sessions": open_sessions.get(str(a.user_id), 0), "open": held.get(a.user_id, 0),
        } for a in SupportAgent.objects.select_related("user").order_by("user__full_name", "user__email")]})
    data = body(request)
    name = text(data, "name", required="Give their name. Firms see it on replies.", limit=255)
    email = text(data, "email", required="Their email address is needed.", limit=254).lower()
    validate_email(email)
    if User.objects.filter(email__iexact=email).exists():
        # Never turned into an agent: it may be a firm's account, with a password and a second step of its own.
        raise Refused("That address already has an account. Use one that is only for support.")
    user = User.objects.create_user(email=email, password=None, full_name=name)
    SupportAgent.objects.create(user=user)
    record(request, "agent.add", target_type="user", target_id=user.pk, target_label=email, after={"name": name})
    return JsonResponse({"token": _token(user)}, status=201)


@endpoint("POST")
def agent_step(request, user_id, step):
    reason = text(body(request), "reason", required=REASON)
    agent = SupportAgent.objects.select_for_update(of=("self",)).select_related("user").filter(pk=user_id).first()
    if agent is None:
        raise NotFound("That person is not on the support team.")
    user, answer, after = agent.user, {}, {}
    if step in ("enable", "disable"):
        agent.is_active = step == "enable"
        agent.save(update_fields=["is_active"])
        after = {"is_active": agent.is_active}
        if step == "disable":
            # Nothing may wait on somebody who cannot sign in.
            theirs = list(Ticket.objects.select_for_update(of=("self",)).filter(~Q(state=Ticket.RESOLVED), assigned_to=user))
            for row in theirs:
                rules.assign(row, request.user, None)
                row.save(update_fields=["assigned_to"])
            after["tickets_unassigned"] = len(theirs)
    elif step == "password":
        if not agent.is_active:
            raise Refused("Turn their access on first.")
        answer = {"token": _token(user)}
    else:
        TOTPDevice.objects.filter(user=user).delete()
        StaticDevice.objects.filter(user=user).delete()
    if step != "enable":
        after["sessions_ended"] = end_sessions(user)
    record(request, f"agent.{step.replace('-', '_')}", target_type="user", target_id=user.pk, target_label=user.email, after=after, reason=reason)
    return JsonResponse(answer)
