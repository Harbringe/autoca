"""The permanent record of what the platform owner did. Insert-only in the database (migration 0001)."""

from __future__ import annotations

import uuid

from django.db import models
from django.utils import timezone


class UsageDay(models.Model):
    """How much of one thing one firm's client used on one day. Written by platform_admin.meter."""

    target_firm = models.UUIDField()
    target_client = models.UUIDField()  # all zeros: not tied to a client
    day = models.DateField()
    measure = models.CharField(max_length=24)
    value = models.BigIntegerField(default=0)

    class Meta:
        db_table = "platform_usage_day"
        constraints = [models.UniqueConstraint(fields=["target_firm", "target_client", "day", "measure"], name="uq_usage_day")]
        indexes = [models.Index(fields=["day", "target_firm"], name="idx_usage_day_firm")]

    def __str__(self) -> str:
        return f"{self.day} {self.measure} {self.value}"


class AdminAction(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    at = models.DateTimeField(default=timezone.now, db_index=True)
    actor_id = models.UUIDField()
    # Copies, not links: the record must read the same after the person or firm is gone.
    actor_email = models.EmailField()
    action = models.CharField(max_length=40)
    target_type = models.CharField(max_length=20, blank=True, default="")
    target_id = models.CharField(max_length=64, blank=True, default="")
    target_label = models.CharField(max_length=255, blank=True, default="")
    # Deliberately not named firm_id: this is the platform's table, not one firm's.
    target_firm = models.UUIDField(null=True, blank=True, db_index=True)
    before = models.JSONField(default=dict, blank=True)
    after = models.JSONField(default=dict, blank=True)
    reason = models.TextField(blank=True, default="")
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    request_id = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "platform_admin_action"
        ordering = ["-at"]

    def __str__(self) -> str:
        return f"{self.action} {self.target_label}"
