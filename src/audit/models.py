"""Audit table of the ``tracker_audit`` schema (DAT-007, MOD-009).

Created by a reviewed ``RunSQL`` (VARBINARY, collation and CHECK constraints). The ``app``
account has INSERT and SELECT only, so the model is used to insert and to read, never to update.
"""

from __future__ import annotations

from django.db import models
from django.db.models.functions import Now


class AuditLog(models.Model):
    id = models.BigAutoField(primary_key=True)
    occurred_at = models.DateTimeField(db_default=Now())
    actor_type = models.CharField(max_length=8)
    actor_user_id = models.PositiveIntegerField(null=True)
    actor_address = models.BinaryField(max_length=16, null=True)
    action = models.CharField(max_length=32)
    target_type = models.CharField(max_length=10, null=True)  # noqa: DJ001 - DAT-007: NULL, not ''
    target_id = models.PositiveBigIntegerField(null=True)
    outcome = models.CharField(max_length=8)
    detail = models.CharField(  # noqa: DJ001 - DAT-007: NULL, not ''
        max_length=255, null=True, db_collation="utf8mb4_bin"
    )

    class Meta:
        db_table = "`tracker_audit`.`audit_log`"

    def __str__(self) -> str:
        return f"audit entry {self.pk}"
