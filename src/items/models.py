"""Item and priority-level models (MOD-006, DAT-003, DAT-004).

The tables are created by reviewed ``RunSQL`` (``items.0001_initial``): the checks, the unique
``(priority_id, level_rank)`` index and the foreign keys are written there. These models describe
the columns for the ORM and must stay equal to the migration state, which ``makemigrations
--check`` verifies. ``level_rank`` is the "rank" of the design (RANK is a MariaDB function name).

``updated_at`` has no ``ON UPDATE`` (DAT-004): an item whose rank only shifted keeps its date, so
the code sets it only for the item whose own fields changed. Items are never deleted (SEC-062).
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models.functions import Now


class PriorityLevel(models.Model):
    """One of the four levels (DAT-003); also the lock row of every rank change (ADR-004)."""

    id = models.PositiveSmallIntegerField(primary_key=True)
    name = models.CharField(max_length=10, unique=True)

    class Meta:
        db_table = "priority_level"

    def __str__(self) -> str:
        return str(self.name)


class Item(models.Model):
    """A requirement or a bug (DAT-004)."""

    id = models.BigAutoField(primary_key=True)
    type = models.CharField(max_length=11)
    title = models.CharField(max_length=200)
    description = models.TextField()
    bug_steps = models.TextField(null=True)  # noqa: DJ001 - NULL means "not provided" (REQ-007)
    bug_expected = models.TextField(null=True)  # noqa: DJ001
    bug_actual = models.TextField(null=True)  # noqa: DJ001
    priority = models.ForeignKey(
        PriorityLevel, on_delete=models.PROTECT, db_column="priority_id", related_name="+"
    )
    status = models.CharField(max_length=20, default="New")
    level_rank = models.PositiveIntegerField()
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        db_column="reporter_id",
        related_name="+",
    )
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        db_column="assignee_id",
        related_name="+",
        null=True,
    )
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = "item"

    def __str__(self) -> str:
        return f"item {self.pk}"  # never the title
