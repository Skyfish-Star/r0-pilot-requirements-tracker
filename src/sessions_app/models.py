"""Session and action-token tables of the ``tracker_ops`` schema (DAT-008, DAT-014, MOD-003).

The tables are created by reviewed ``RunSQL`` in the migrations (character sets, collations,
CHECK constraints and keys that Django cannot express). These models describe the columns for
the ORM and must stay equal to the migration state, which ``makemigrations --check`` verifies.
"""

from __future__ import annotations

from django.db import models
from django.db.models.functions import Now


class Session(models.Model):
    """Server-side session (DAT-008). Key and payload are secret."""

    session_key = models.CharField(max_length=40, primary_key=True)
    session_data = models.TextField()
    expire_date = models.DateTimeField()
    user_id = models.PositiveIntegerField(null=True)
    created_at = models.DateTimeField(db_default=Now())
    # Written only by RateLimitMiddleware with one UPDATE statement (DC-019), never by save().
    rate_minute = models.PositiveIntegerField(default=0)
    rate_count = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = "`tracker_ops`.`session`"

    def __str__(self) -> str:
        return "session"  # never the key or the payload


class ActionToken(models.Model):
    """Single-use token of the Admin forms (DAT-014). Only the SHA-256 hash is stored."""

    token_hash = models.CharField(max_length=64, primary_key=True)
    user_id = models.PositiveIntegerField()
    purpose = models.CharField(max_length=14)
    target_id = models.PositiveIntegerField(null=True)
    created_at = models.DateTimeField(db_default=Now())
    expires_at = models.DateTimeField()

    class Meta:
        db_table = "`tracker_ops`.`action_token`"

    def __str__(self) -> str:
        return "action token"  # never the hash
