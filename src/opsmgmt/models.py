"""``ops_state`` of the ``tracker_ops`` schema (DAT-012, MOD-011).

The table is created by reviewed ``RunSQL`` in ``opsmgmt.0001_initial`` (the ``CHECK`` constraints
and ``ON UPDATE`` that Django cannot express). This model describes the columns for the ORM and
must stay equal to the migration state, which ``makemigrations --check`` verifies.

``updated_at`` is maintained by the database (``ON UPDATE CURRENT_TIMESTAMP(6)``, DC-020): the
field is never ``auto_now`` and code never writes it.
"""

from __future__ import annotations

from django.db import models
from django.db.models.functions import Now


class OpsState(models.Model):
    """One named value of the restore state: ``restore_state``, ``restore_reason``,
    ``max_updated_seen`` or ``ledger_review`` (the allowed values are in ``ck_state_value``)."""

    name = models.CharField(max_length=40, primary_key=True, db_collation="utf8mb4_bin")
    value = models.CharField(max_length=255, db_collation="utf8mb4_bin")
    updated_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        db_table = "`tracker_ops`.`ops_state`"

    def __str__(self) -> str:
        return f"ops state {self.name}"
