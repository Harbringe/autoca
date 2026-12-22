"""The client's parties, products and ledgers that look like one thing kept twice, and making them one."""

from __future__ import annotations

import logging

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from api.permissions import HasFirmPermission
from api.views.base import ClientScopedMixin
from classify.models import Party
from core.access import require_posting_rights
from core.rbac import require_permission
from ledger import consolidate
from ledger.models import StockItem

logger = logging.getLogger(__name__)


class SameRecordSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    note = serializers.CharField(allow_blank=True, help_text="What tells it from the others: a party's role, a product's unit.")


class DuplicateSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["party", "item", "ledger"])
    keep = SameRecordSerializer(help_text="The one that would be kept.")
    others = SameRecordSerializer(many=True, help_text="The ones that would be made one with it.")
    sure = serializers.BooleanField(help_text="Certain enough for the system to do by itself when the next bill is booked.")
    why = serializers.CharField(help_text="What they have in common, in words.")


class DuplicatesSerializer(serializers.Serializer):
    duplicates = DuplicateSerializer(many=True)


class MergeSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["party", "item", "ledger"])
    keep = serializers.UUIDField()
    others = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=50)


class MergedSerializer(serializers.Serializer):
    merged = serializers.IntegerField(help_text="How many records were made one with the kept one.")
    entries = serializers.IntegerField(help_text="How many booked entries moved to the kept one.")


def _named(record) -> dict:
    note = record.get_role_display() if isinstance(record, Party) else getattr(record, "unit", "")
    return {"id": record.pk, "name": getattr(record, "canonical_name", None) or record.name, "note": note}


@extend_schema(tags=["masters"])
class DuplicateViewSet(ClientScopedMixin, viewsets.GenericViewSet):
    """Two records of one party, product or ledger, found and made one."""

    permission_classes = [HasFirmPermission]
    required_permission = {"GET": "client.view", "POST": "ledger.manage"}
    queryset = StockItem.objects.none()
    serializer_class = DuplicatesSerializer
    pagination_class = None

    @extend_schema(summary="Records that look like one thing kept twice", responses=DuplicatesSerializer)
    def list(self, request, client_id=None):
        found = consolidate.find(self.client)
        rows = [{"kind": d.kind, "keep": _named(d.keep), "others": [_named(o) for o in d.others], "sure": d.sure, "why": d.why} for d in found]
        return Response(DuplicatesSerializer({"duplicates": rows}).data)

    @extend_schema(
        summary="Make records one",
        description=(
            "Everything the others have (entries, bills, rules, cheques) moves to the kept one, their names are remembered as its other "
            "names, and they are removed. All of them or none. Refused for two different GSTINs, two different groups, or entries inside "
            "signed-off books. Every entry moved is in the change log as it was."
        ),
        request=MergeSerializer,
        responses=MergedSerializer,
    )
    @action(detail=False, methods=["post"])
    def merge(self, request, client_id=None):
        payload = MergeSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        # It changes entries already posted, so it takes the right to post them as well.
        require_permission(request.membership, "journal.approve")
        require_posting_rights(request.membership, self.client)
        data = payload.validated_data
        model = consolidate.MERGERS[data["kind"]][0]
        mine = model.objects.filter(firm_id=request.firm.pk, client=self.client)
        keep = get_object_or_404(mine, pk=data["keep"])
        others = [get_object_or_404(mine, pk=pk) for pk in dict.fromkeys(data["others"])]
        try:
            entries = consolidate.merge_all(data["kind"], others, keep, actor=request.user)
        except consolidate.ConsolidateError as exc:
            logger.exception("Consolidation merge failed for client=%s kind=%s", self.client.pk, data["kind"])
            raise serializers.ValidationError({"detail": "Unable to merge records due to a business rule conflict."}) from exc
        return Response(MergedSerializer({"merged": len(others), "entries": entries}).data)
