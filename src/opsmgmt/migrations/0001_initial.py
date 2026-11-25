"""Create ``tracker_ops.ops_state`` (DAT-012, MOD-011) and seed the three gate rows.

Reviewed SQL, because the table needs binary collations on the name and the value, two ``CHECK``
constraints and ``ON UPDATE CURRENT_TIMESTAMP(6)``, none of which Django can express.

- ``ck_state_value`` allows, per name, only the values of DAT-012. The timestamp term uses a
  negated character class with no ``$`` anchor: the PCRE ``$`` of MariaDB 11.4 also matches
  before a final newline, a negated class does not (DC-012). ``restore_reason`` allows ``none``,
  ``manual`` and ``detected`` only: the ledger case sets ``ledger_review`` instead (TC-323).
- ``updated_at`` gets its ``ON UPDATE`` from a separate ``RunSQL`` (DC-020, TC-344), so the
  reverse SQL can remove it again without touching the table. The ORM field is not ``auto_now``.
- The seed (``RunPython``) writes ``restore_state`` = ``clear``, ``restore_reason`` = ``none`` and
  ``ledger_review`` = ``reviewed``, so a fresh install opens the gate. ``max_updated_seen`` is
  not seeded: the first detector check inserts it (DAT-012).

Reverse drops the table: the restore flag and the detector value are lost. The runbook forbids a
downgrade while the flag is set (ADR-009); the table is disposable otherwise.
"""

from typing import Any

import django.db.models.functions.datetime
from django.db import migrations, models

CREATE_OPS_STATE = """
CREATE TABLE `tracker_ops`.`ops_state` (
  `name` VARCHAR(40) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `value` VARCHAR(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`name`),
  CONSTRAINT `ck_state_name`
    CHECK (`name` IN ('restore_state', 'restore_reason', 'max_updated_seen', 'ledger_review')),
  CONSTRAINT `ck_state_value` CHECK (
    (`name` = 'restore_state' AND `value` IN ('clear', 'pending'))
    OR (`name` = 'restore_reason' AND `value` IN ('none', 'manual', 'detected'))
    OR (`name` = 'ledger_review' AND `value` IN ('reviewed', 'unreviewed'))
    OR (`name` = 'max_updated_seen' AND CHAR_LENGTH(`value`) = 26
        AND `value` NOT REGEXP '[^0-9 :.-]')
  )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

DROP_OPS_STATE = "DROP TABLE `tracker_ops`.`ops_state`"

SET_ON_UPDATE = (
    "ALTER TABLE `tracker_ops`.`ops_state` MODIFY `updated_at` DATETIME(6) NOT NULL "
    "DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"
)
UNSET_ON_UPDATE = (
    "ALTER TABLE `tracker_ops`.`ops_state` MODIFY `updated_at` DATETIME(6) NOT NULL "
    "DEFAULT CURRENT_TIMESTAMP(6)"
)

SEED = (
    ("restore_state", "clear"),
    ("restore_reason", "none"),
    ("ledger_review", "reviewed"),
)


def seed_gate_rows(apps: Any, schema_editor: Any) -> None:
    state = apps.get_model("opsmgmt", "OpsState")
    for name, value in SEED:
        state.objects.using(schema_editor.connection.alias).get_or_create(
            name=name, defaults={"value": value}
        )


class Migration(migrations.Migration):
    initial = True

    dependencies: list[tuple[str, str]] = []

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL([CREATE_OPS_STATE], [DROP_OPS_STATE]),
                migrations.RunSQL([SET_ON_UPDATE], [UNSET_ON_UPDATE]),
            ],
            state_operations=[
                migrations.CreateModel(
                    name="OpsState",
                    fields=[
                        (
                            "name",
                            models.CharField(
                                db_collation="utf8mb4_bin",
                                max_length=40,
                                primary_key=True,
                                serialize=False,
                            ),
                        ),
                        ("value", models.CharField(db_collation="utf8mb4_bin", max_length=255)),
                        (
                            "updated_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now(),
                                editable=False,
                            ),
                        ),
                    ],
                    options={"db_table": "`tracker_ops`.`ops_state`"},
                ),
            ],
        ),
        migrations.RunPython(seed_gate_rows, migrations.RunPython.noop),
    ]
