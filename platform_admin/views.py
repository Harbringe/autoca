"""The admin's API. Reads come from the gated views in superadmin/sql.py; writes go through teams.service, which applies
each firm's own rules inside that firm's context. Nothing here reads a firm's books."""

from __future__ import annotations

import datetime
import uuid

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.db.models import Q
from django.http import JsonResponse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django_otp.plugins.otp_static.models import StaticDevice
from django_otp.plugins.otp_totp.models import TOTPDevice

from core.db.session import firm_context
from core.models import FirmMembership, Role, User
from core.provisioning import create_firm
from platform_admin import control
from platform_admin import usage as usage_report
from platform_admin.access import desk
from platform_admin.console import access_row
from platform_admin.http import NotFound, Refused, body, endpoint, text
from platform_admin.models import AdminAction, FirmNote
from platform_admin.phrases import phrase
from platform_admin.record import record
from platform_admin.sessions import end_sessions
from superadmin.models import (
    PlatformAuditLog,
    PlatformClient,
    PlatformFirmStats,
    PlatformInvite,
    PlatformJob,
    PlatformMembership,
)
from teams import service
from teams.models import Invite

#: The most rows a log answers with, newest first. Searching looks through all of them.
SHOWN = 500


def _iso(value):
    return value.isoformat() if value else None


def _firm_row(row) -> dict:
    return {
        "id": str(row.id), "name": row.name, "is_active": row.is_active, "people": row.active_members,
        "pending_invites": row.pending_invites, "clients": row.clients, "last_activity": _iso(row.last_activity),
        "created_at": _iso(row.created_at),
    }


def _with_second_step(rows) -> list[dict]:
    """People rows, each saying whether they have an authenticator set up. One query for the lot."""
    rows = list(rows)
    enrolled = set(TOTPDevice.objects.filter(confirmed=True, user_id__in=[r.user_id for r in rows]).values_list("user_id", flat=True))
    return [{**_person_row(r), "two_step": r.user_id in enrolled} for r in rows]


def _limits_row(limits) -> dict:
    end = limits.get("trial_ends_at")
    return {"max_members": limits.get("max_members"), "max_clients": limits.get("max_clients"),
            "trial_ends_on": timezone.localtime(end).date().isoformat() if end else None}


def _person_row(row) -> dict:
    return {
        "membership_id": str(row.id), "user_id": str(row.user_id), "firm_id": str(row.firm_id), "firm_name": row.firm_name,
        "email": row.email, "full_name": row.full_name, "role": row.role, "is_active": row.is_active, "is_owner": row.is_owner,
    }


def _stats(firm_id):
    row = PlatformFirmStats.objects.filter(id=firm_id).first()
    if row is None:
        raise NotFound("That firm does not exist.")
    return row


@endpoint("GET", gate=desk)
def me(request):
    return JsonResponse({"email": request.user.email, "id": str(request.user.pk), "role": request.admin_role})


@endpoint("GET", "POST")
def firms(request):
    if request.method == "GET":
        limited = control.restricted()
        return JsonResponse({"firms": [{**_firm_row(r), "read_only": str(r.id) in limited, "failed_jobs": r.failed_jobs_30d,
                                        "trial_ends_on": _limits_row({"trial_ends_at": r.trial_ends_at})["trial_ends_on"]}
                                       for r in PlatformFirmStats.objects.all().order_by("name")]})
    data = body(request)
    name = text(data, "name", limit=255)
    if len(name) < 2:
        raise Refused("Give the firm a name.")
    email = text(data, "owner_email", required="The owner's email address is needed.", limit=254)
    created = create_firm(name)
    _invite, secret = service.platform_invite_owner(created.pk, email=email, full_name=text(data, "owner_name", limit=255))
    record(request, "firm.create", target_type="firm", target_id=created.pk, target_label=name, firm=created.pk,
           after={"owner_email": email.lower()})
    return JsonResponse({"id": str(created.pk), "link": f"{settings.FRONTEND_URL}/invite/{secret}"}, status=201)


@endpoint("GET")
def firm_detail(request, firm_id):
    row = _stats(firm_id)
    limits = service.platform_firm_limits(firm_id)
    onboarding = service.platform_firm_onboarding(firm_id)
    return JsonResponse({
        "firm": {**_firm_row(row), "suspended_message": limits.get("suspended_message", "")},
        "onboarding": {k: (str(v) if isinstance(v, uuid.UUID) else _iso(v) if hasattr(v, "isoformat") else v)
                       for k, v in onboarding.items()},
        "people": _with_second_step(PlatformMembership.objects.filter(firm_id=firm_id).order_by("email")),
        "limits": _limits_row(limits),
        "access": access_row(firm_id),
        "note": FirmNote.objects.filter(pk=firm_id).values_list("text", flat=True).first() or "",
        "clients": [{"id": str(c.id), "name": c.name, "lead": c.lead_email, "team_size": c.team_size,
                     "bank_accounts": c.bank_account_count, "statements": c.statement_count, "created_at": _iso(c.created_at)}
                    for c in PlatformClient.objects.filter(firm_id=firm_id).order_by("name")],
        "invites": [{"id": str(i.id), "email": i.email, "role": i.role, "owner": i.make_owner, "state": i.state,
                     "expires_at": _iso(i.expires_at)}
                    for i in PlatformInvite.objects.filter(firm_id=firm_id, used_at__isnull=True, revoked_at__isnull=True)],
    })


def _set_in_service(request, firm_id, active: bool):
    data = body(request)
    reason = text(data, "reason", required="Give a reason. It is kept permanently.")
    message = "" if active else text(data, "message")
    row = _stats(firm_id)
    limits = service.platform_firm_limits(firm_id)
    service.platform_update_firm(firm_id, name=row.name, is_active=active)
    service.platform_set_limits(
        firm_id, max_members=limits.get("max_members"), max_clients=limits.get("max_clients"),
        trial_ends_at=limits.get("trial_ends_at"), suspended_message=message,
    )
    record(request, "firm.enable" if active else "firm.disable", target_type="firm", target_id=firm_id, target_label=row.name,
           firm=firm_id, before={"is_active": row.is_active}, after={"is_active": active, "message": message}, reason=reason)
    return JsonResponse({})


@endpoint("POST")
def firm_disable(request, firm_id):
    return _set_in_service(request, firm_id, False)


@endpoint("POST")
def firm_enable(request, firm_id):
    return _set_in_service(request, firm_id, True)


@endpoint("POST")
def invites(request, firm_id):
    data = body(request)
    row = _stats(firm_id)
    email = text(data, "email", required="An email address is needed.", limit=254)
    role = text(data, "role") or Role.STAFF
    full_name = text(data, "full_name", limit=255)
    if role == "OWNER":
        # For a firm left without one, such as after its owner's invitation was cancelled. Refused if it has an owner.
        _record, secret = service.platform_invite_owner(firm_id, email=email, full_name=full_name)
    else:
        _record, secret = service.platform_invite_member(firm_id, email=email, full_name=full_name, role=role)
    record(request, "member.invite", target_type="invite", target_id=_record.pk, target_label=email.lower(), firm=firm_id,
           after={"role": role, "firm": row.name})
    return JsonResponse({"link": f"{settings.FRONTEND_URL}/invite/{secret}"}, status=201)


@endpoint("POST")
def invite_step(request, firm_id, invite_id, step):
    with firm_context(firm_id):
        invite = Invite.objects.filter(firm_id=firm_id, pk=invite_id).first()
        email = invite.email if invite else ""
    if invite is None:
        raise NotFound("That invitation does not exist.")
    answer = {}
    if step == "reissue":
        _fresh, secret = service.platform_reissue_invite(invite_id, firm_id)
        answer = {"link": f"{settings.FRONTEND_URL}/invite/{secret}"}
    else:
        service.platform_revoke_invite(invite_id, firm_id)
    record(request, f"invite.{step}", target_type="invite", target_id=invite_id, target_label=email, firm=firm_id)
    return JsonResponse(answer)


@endpoint("POST")
def member_step(request, firm_id, member_id, step):
    data = body(request)
    reason = text(data, "reason", required="Give a reason. It is kept permanently.")
    with firm_context(firm_id):
        target = FirmMembership.objects.select_related("user").filter(firm_id=firm_id, pk=member_id).first()
        if target is None:
            raise NotFound("That person is not in this firm.")
        email = target.user.email
        before = {"role": target.role, "is_active": target.is_active}
        manager_id, scope, role, active = target.manager_id, target.scope_all_clients, target.role, target.is_active

    after = dict(before)
    if step == "remove":
        service.platform_remove(member_id, firm_id)
        after = {"removed": True}
    elif step == "make-owner":
        # The firm's owner is an administrator who reports to nobody; the service hands the ownership over.
        service.platform_update(member_id, firm_id, role=role, manager_id=manager_id, scope_all_clients=scope,
                                is_active=active, make_owner=True)
        after = {"owner": True}
    else:
        if step == "role":
            role = text(data, "role", required="Choose a role.")
            if role != before["role"]:
                # A manager from the old level may not be valid for the new one: let the firm's rules choose.
                manager_id, scope = None, role == Role.FIRM_ADMIN
        else:
            active = step == "enable"
        service.platform_update(member_id, firm_id, role=role, manager_id=manager_id, scope_all_clients=scope,
                                is_active=active, make_owner=False)
        after = {"role": role, "is_active": active}
    record(request, f"member.{step}", target_type="member", target_id=member_id, target_label=email, firm=firm_id,
           before=before, after=after, reason=reason)
    return JsonResponse({})


def _person(user_id) -> User:
    # The platform owner's own account is reset from the server, never from a browser session.
    user = User.objects.filter(pk=user_id, is_superuser=False).first()
    if user is None:
        raise NotFound("That person does not exist.")
    return user


def _firm_of(user):
    row = PlatformMembership.objects.filter(user_id=user.pk).first()
    return row.firm_id if row else None


@endpoint("POST")
def reset_password(request, user_id):
    reason = text(body(request), "reason", required="Give a reason. It is kept permanently.")
    user = _person(user_id)
    ended = end_sessions(user)
    token = f"{urlsafe_base64_encode(force_bytes(user.pk))}.{default_token_generator.make_token(user)}"
    record(request, "user.reset_password", target_type="user", target_id=user.pk, target_label=user.email, firm=_firm_of(user),
           after={"sessions_ended": ended}, reason=reason)
    return JsonResponse({"link": f"{settings.FRONTEND_URL}/reset/{token}"})


@endpoint("POST")
def reset_two_step(request, user_id):
    reason = text(body(request), "reason", required="Give a reason. It is kept permanently.")
    user = _person(user_id)
    TOTPDevice.objects.filter(user=user).delete()
    StaticDevice.objects.filter(user=user).delete()
    ended = end_sessions(user)
    record(request, "user.reset_two_step", target_type="user", target_id=user.pk, target_label=user.email, firm=_firm_of(user),
           after={"sessions_ended": ended}, reason=reason)
    return JsonResponse({})


@endpoint("GET")
def people(request):
    return JsonResponse({"people": _with_second_step(PlatformMembership.objects.all().order_by("firm_name", "email"))})


def _limit(data, key):
    value = data.get(key)
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise Refused("A limit is a whole number, or left empty for no limit.") from exc


@endpoint("POST")
def firm_limits(request, firm_id):
    data = body(request)
    reason = text(data, "reason", required="Give a reason. It is kept permanently.")
    row = _stats(firm_id)
    current = service.platform_firm_limits(firm_id)
    day = text(data, "trial_ends_on", limit=10)
    try:
        end = timezone.make_aware(datetime.datetime.combine(datetime.date.fromisoformat(day), datetime.time(23, 59, 59))) if day else None
    except ValueError as exc:
        raise Refused("The trial date must be a date.") from exc
    members, clients = _limit(data, "max_members"), _limit(data, "max_clients")
    service.platform_set_limits(firm_id, max_members=members, max_clients=clients, trial_ends_at=end,
                                suspended_message=current["suspended_message"])
    record(request, "firm.limits", target_type="firm", target_id=firm_id, target_label=row.name, firm=firm_id,
           before=_limits_row(current), after={"max_members": members, "max_clients": clients, "trial_ends_on": day or None}, reason=reason)
    return JsonResponse({})


@endpoint("GET")
def jobs(request):
    # The job's message is left out: it can name a file.
    return JsonResponse({"jobs": [{"id": str(j.id), "firm_name": j.firm_name, "kind": j.kind, "status": j.status, "progress": j.progress,
                                   "error_code": j.error_code, "created_at": _iso(j.created_at), "finished_at": _iso(j.finished_at)}
                                  for j in PlatformJob.objects.all().order_by("-created_at")[:SHOWN]], "shown": SHOWN})


@endpoint("GET")
def activity(request):
    actions, requests = AdminAction.objects.all(), PlatformAuditLog.objects.all()
    firm = request.GET.get("firm", "")
    if firm:
        try:
            firm_id = uuid.UUID(firm)
        except ValueError as exc:
            raise Refused("That is not a firm.") from exc
        actions, requests = actions.filter(target_firm=firm_id), requests.filter(firm_id=firm_id)
    words = request.GET.get("q", "").strip()[:100]
    if words:
        actions = actions.filter(Q(action__icontains=words) | Q(target_label__icontains=words) | Q(reason__icontains=words))
        requests = requests.filter(Q(path__icontains=words) | Q(user_email__icontains=words))
    return JsonResponse({
        "actions": [{"at": _iso(a.at), "who": a.actor_email, "action": a.action, "target": a.target_label,
                     "firm_id": str(a.target_firm) if a.target_firm else None, "reason": a.reason, "before": a.before, "after": a.after}
                    for a in actions[:SHOWN]],
        "requests": [{"at": _iso(r.created_at), "who": r.user_email, "firm_name": r.firm_name, "method": r.method,
                      "path": r.path, "status": r.status_code, "what": phrase(r.method, r.path)} for r in requests.order_by("-created_at")[:SHOWN]],
        "shown": SHOWN,
    })


def _month(request) -> str:
    month = request.GET.get("month") or timezone.localdate().strftime("%Y-%m")
    try:
        usage_report.bounds(month)
    except ValueError as exc:
        raise Refused("Give a month as YYYY-MM.") from exc
    return month


@endpoint("GET")
def usage(request):
    firms_ = [(r.id, r.name) for r in PlatformFirmStats.objects.all().order_by("name")]
    return JsonResponse(usage_report.by_firm(_month(request), firms_))


@endpoint("GET")
def firm_usage(request, firm_id):
    month = _month(request)
    _stats(firm_id)
    return JsonResponse({"month": month, "clients": usage_report.by_client(month, firm_id)})


@endpoint("POST")
def firm_rename(request, firm_id):
    data = body(request)
    reason = text(data, "reason", required="Give a reason. It is kept permanently.")
    row = _stats(firm_id)
    name = text(data, "name", limit=255)
    service.platform_update_firm(firm_id, name=name, is_active=row.is_active)
    record(request, "firm.rename", target_type="firm", target_id=firm_id, target_label=name, firm=firm_id,
           before={"name": row.name}, after={"name": name}, reason=reason)
    return JsonResponse({})
