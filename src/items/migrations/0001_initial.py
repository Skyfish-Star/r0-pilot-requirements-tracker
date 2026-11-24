"""Create ``priority_level`` and ``item`` (DAT-003, DAT-004, MOD-006).

Reviewed SQL, because the tables need explicit collations, ``CHECK`` constraints and a unique
index that Django's ``CreateModel`` does not give in this form. The models are registered in the
migration state with the same columns (``makemigrations --check`` reports no changes).

Notes for the reviewer:

- ``type`` and ``status`` are ``utf8mb4_bin`` (the design gives no collation). Under the default
  case-insensitive collation the checks ``type IN ('requirement', 'bug')`` and the status list
  would also accept ``BUG`` or ``new``; the code only ever writes the exact values.
- ``updated_at`` has no ``ON UPDATE`` on purpose (DAT-004): an item whose rank only shifted keeps
  its date (REQ-010). The code sets it for the item whose own fields changed.
- The three foreign keys are ``ON DELETE RESTRICT``: items keep their reporter and assignee after
  anonymisation, which changes the account row and never deletes it (REQ-044, REQ-059).
- ``level_rank`` is the rank of the design; the ADR-004 renumber moves ranks up by 100,000 for a
  moment, hence the upper bound 1,000,000.
- The four priority rows are seeded by ``0002_seed_priority_levels``.

Reverse drops the tables: all items. Take the pre-upgrade backup first (ADR-009).
"""

import django.db.models.deletion
import django.db.models.functions.datetime
from django.conf import settings
from django.db import migrations, models

CREATE_PRIORITY_LEVEL = """
CREATE TABLE `priority_level` (
  `id` TINYINT UNSIGNED NOT NULL,
  `name` VARCHAR(10) NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_priority_name` (`name`),
  CONSTRAINT `ck_priority_id` CHECK (`id` BETWEEN 1 AND 4)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

CREATE_ITEM = """
CREATE TABLE `item` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `type` VARCHAR(11) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `title` VARCHAR(200) NOT NULL,
  `description` TEXT NOT NULL,
  `bug_steps` TEXT NULL DEFAULT NULL,
  `bug_expected` TEXT NULL DEFAULT NULL,
  `bug_actual` TEXT NULL DEFAULT NULL,
  `priority_id` TINYINT UNSIGNED NOT NULL,
  `status` VARCHAR(20) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT 'New',
  `level_rank` INT UNSIGNED NOT NULL,
  `reporter_id` INT UNSIGNED NOT NULL,
  `assignee_id` INT UNSIGNED NULL DEFAULT NULL,
  `version` INT UNSIGNED NOT NULL DEFAULT 1,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_item_level_rank` (`priority_id`, `level_rank`),
  KEY `ix_item_status_prio_rank` (`status`, `priority_id`, `level_rank`),
  KEY `ix_item_updated_at` (`updated_at`),
  CONSTRAINT `fk_item_priority` FOREIGN KEY (`priority_id`)
    REFERENCES `priority_level` (`id`) ON DELETE RESTRICT,
  CONSTRAINT `fk_item_reporter` FOREIGN KEY (`reporter_id`)
    REFERENCES `user_account` (`id`) ON DELETE RESTRICT,
  CONSTRAINT `fk_item_assignee` FOREIGN KEY (`assignee_id`)
    REFERENCES `user_account` (`id`) ON DELETE RESTRICT,
  CONSTRAINT `ck_item_type` CHECK (`type` IN ('requirement', 'bug')),
  CONSTRAINT `ck_item_status`
    CHECK (`status` IN ('New', 'In progress', 'Ready for testing', 'Completed')),
  CONSTRAINT `ck_item_title` CHECK (CHAR_LENGTH(`title`) BETWEEN 1 AND 200),
  CONSTRAINT `ck_item_description` CHECK (CHAR_LENGTH(`description`) BETWEEN 1 AND 10000),
  CONSTRAINT `ck_item_bug_len` CHECK (
    (`bug_steps` IS NULL OR CHAR_LENGTH(`bug_steps`) <= 5000)
    AND (`bug_expected` IS NULL OR CHAR_LENGTH(`bug_expected`) <= 5000)
    AND (`bug_actual` IS NULL OR CHAR_LENGTH(`bug_actual`) <= 5000)
  ),
  CONSTRAINT `ck_item_bug_only` CHECK (
    `type` = 'bug'
    OR (`bug_steps` IS NULL AND `bug_expected` IS NULL AND `bug_actual` IS NULL)
  ),
  CONSTRAINT `ck_item_rank` CHECK (`level_rank` BETWEEN 1 AND 1000000),
  CONSTRAINT `ck_item_version` CHECK (`version` >= 1),
  CONSTRAINT `ck_item_dates` CHECK (`updated_at` >= `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

DROP_ITEM = "DROP TABLE `item`"
DROP_PRIORITY_LEVEL = "DROP TABLE `priority_level`"


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    [CREATE_PRIORITY_LEVEL, CREATE_ITEM], [DROP_ITEM, DROP_PRIORITY_LEVEL]
                )
            ],
            state_operations=[
                migrations.CreateModel(
                    name="PriorityLevel",
                    fields=[
                        ("id", models.PositiveSmallIntegerField(primary_key=True, serialize=False)),
                        ("name", models.CharField(max_length=10, unique=True)),
                    ],
                    options={"db_table": "priority_level"},
                ),
                migrations.CreateModel(
                    name="Item",
                    fields=[
                        ("id", models.BigAutoField(primary_key=True, serialize=False)),
                        ("type", models.CharField(max_length=11)),
                        ("title", models.CharField(max_length=200)),
                        ("description", models.TextField()),
                        ("bug_steps", models.TextField(null=True)),
                        ("bug_expected", models.TextField(null=True)),
                        ("bug_actual", models.TextField(null=True)),
                        ("status", models.CharField(default="New", max_length=20)),
                        ("level_rank", models.PositiveIntegerField()),
                        ("version", models.PositiveIntegerField(default=1)),
                        (
                            "created_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now()
                            ),
                        ),
                        (
                            "updated_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now()
                            ),
                        ),
                        (
                            "priority",
                            models.ForeignKey(
                                db_column="priority_id",
                                on_delete=django.db.models.deletion.PROTECT,
                                related_name="+",
                                to="items.prioritylevel",
                            ),
                        ),
                        (
                            "reporter",
                            models.ForeignKey(
                                db_column="reporter_id",
                                on_delete=django.db.models.deletion.PROTECT,
                                related_name="+",
                                to=settings.AUTH_USER_MODEL,
                            ),
                        ),
                        (
                            "assignee",
                            models.ForeignKey(
                                db_column="assignee_id",
                                null=True,
                                on_delete=django.db.models.deletion.PROTECT,
                                related_name="+",
                                to=settings.AUTH_USER_MODEL,
                            ),
                        ),
                    ],
                    options={"db_table": "item"},
                ),
            ],
        ),
    ]
