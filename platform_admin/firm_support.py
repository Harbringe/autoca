"""``/api/v1/support/`` in the firm app: asking support and reading the answers.

Anyone in the firm may ask, whatever their role. A person sees their own tickets; a firm administrator sees the firm's, because a
ticket can name a client that others are not on. Private notes and who has the ticket never leave the desk.
"""

from __future__ import annotations

import contextlib

from django.http import Http404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import IsFirmMember
from api.throttles import enforce
from core.models import Role
from platform_admin import context, files
from platform_admin import tickets as rules
from platform_admin.models import Ticket, TicketEntry, TicketFile


class AskSerializer(serializers.Serializer):
    subject = serializers.CharField(max_length=160)
    topic = serializers.ChoiceField(choices=Ticket.TOPICS)
    text = serializers.CharField(max_length=rules.LIMIT)
    stuck = serializers.BooleanField(default=False)
    details = serializers.JSONField(default=dict)

    def validate_details(self, value):
        return context.from_browser(value)


class ReplySerializer(serializers.Serializer):
    text = serializers.CharField(max_length=rules.LIMIT, allow_blank=True, default="")


class _Unfit(APIException):
    """Its words are the message, so the person is told which file and why."""

    status_code, default_code = 400, "file_refused"


@contextlib.contextmanager
def _sent(request):
    """The files that came with a message, stored for as long as saving it goes well."""
    try:
        with files.stored(request.firm.pk, request.FILES.getlist("files")) as kept:
            yield kept
    except files.Unfit as exc:
        raise _Unfit("One or more files could not be accepted.") from exc


def _mine(request):
    rows = Ticket.objects.filter(target_firm=request.firm.pk)
    return rows if request.membership.role == Role.FIRM_ADMIN else rows.filter(opened_by=request.user.pk)


def _row(t, me) -> dict:
    own = t.opened_by == me
    return {
        "number": t.pk, "subject": t.subject, "topic": t.topic, "state": t.state, "from_name": t.opened_by_name, "is_mine": own,
        "created_at": t.created_at, "updated_at": t.updated_at,
        "unread": own and t.last_reply_at is not None and (t.seen_at is None or t.seen_at < t.last_reply_at),
    }


def _who(entry) -> str:
    # An agent with no name on record is not introduced by their email address.
    return "Support" if not entry.from_firm and "@" in entry.author_name else entry.author_name


@extend_schema(exclude=True)
class _View(APIView):
    permission_classes = [IsFirmMember]
    parser_classes = [JSONParser, MultiPartParser]

    def mine(self, request, number) -> Ticket:
        row = _mine(request).filter(pk=number).first()
        if row is None:
            raise Http404
        return row

    def held(self, request, number) -> Ticket:
        self.mine(request, number)
        return rules.locked(number)


class TicketsView(_View):
    def get(self, request):
        return Response({"tickets": [_row(t, request.user.pk) for t in _mine(request)[:300]]})

    def post(self, request):
        enforce(request, self, "support")
        data = AskSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        asked = data.validated_data
        asked["details"]["found"] = context.from_server(request)
        with _sent(request) as kept:
            number = rules.ask(request.firm, request.user, **asked, files=kept).pk
        return Response({"number": number}, status=201)


class TicketView(_View):
    def get(self, request, number):
        row = self.mine(request, number)
        answer = {**_row(row, request.user.pk), "details": row.details, "entries": [
            {"id": e.pk, "at": e.at, "kind": e.kind, "from_firm": e.from_firm, "who": _who(e), "text": e.text,
             "files": files.described(e.files.all())}
            for e in row.entries.filter(kind__in=TicketEntry.PUBLIC).prefetch_related("files")]}
        if answer["unread"]:
            Ticket.objects.filter(pk=row.pk).update(seen_at=timezone.now())
        return Response(answer)


class ReplyView(_View):
    def post(self, request, number):
        enforce(request, self, "supportchat")
        data = ReplySerializer(data=request.data)
        data.is_valid(raise_exception=True)
        said = data.validated_data["text"]
        if not said and not request.FILES:
            raise serializers.ValidationError({"text": ["Write something first."]})
        self.mine(request, number)
        with _sent(request) as kept:
            rules.firm_reply(self.held(request, number), request.user, said, kept)
        return Response({})


class ResolveView(_View):
    def post(self, request, number):
        rules.firm_resolve(self.held(request, number), request.user)
        return Response({})


class LiveView(_View):
    def get(self, request, number):
        answer = rules.pulse(self.mine(request, number), request.user, from_firm=True, doing=request.query_params.get("doing"))
        if answer["here"] and "@" in answer["here"]:
            answer["here"] = "Support"
        return Response(answer)


class FileView(_View):
    def get(self, request, number, file_id):
        row = TicketFile.objects.filter(pk=file_id, ticket=self.mine(request, number), private=False).first()
        if row is None:
            raise Http404
        return files.respond(request, row)
