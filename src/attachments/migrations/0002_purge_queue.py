"""Create ``tracker_ops.attachment_purge_queue`` (DAT-006, MOD-007).

Reviewed SQL, because the 48-hour delay is a generated stored column (``purge_after``): no code
can queue a shorter delay (ADR-005, REQ-034). The ORM model has no ``purge_after`` field. Reverse
drops the table: pending purge entries (the files stay on disk, an orphan file and no data loss).
"""

import django.db.models.functions.datetime
from django.db import migrations, models

CREATE_QUEUE = """
CREATE TABLE `tracker_ops`.`attachment_purge_queue` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `attachment_uuid` UUID NOT NULL,
  `format_code` TINYINT UNSIGNED NOT NULL,
  `queued_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `purge_after` DATETIME(6) AS (`queued_at` + INTERVAL 48 HOUR) STORED,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_purge_uuid` (`attachment_uuid`),
  KEY `ix_purge_after` (`purge_after`),
  CONSTRAINT `ck_purge_format` CHECK (`format_code` BETWEEN 1 AND 4)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

DROP_QUEUE = "DROP TABLE `tracker_ops`.`attachment_purge_queue`"


class Migration(migrations.Migration):
    dependencies = [("attachments", "0001_initial")]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL([CREATE_QUEUE], [DROP_QUEUE])],
            state_operations=[
                migrations.CreateModel(
                    name="PurgeQueueEntry",
                    fields=[
                        ("id", models.BigAutoField(primary_key=True, serialize=False)),
                        ("attachment_uuid", models.UUIDField(unique=True)),
                        ("format_code", models.PositiveSmallIntegerField()),
                        (
                            "queued_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now()
                            ),
                        ),
                    ],
                    options={"db_table": "`tracker_ops`.`attachment_purge_queue`"},
                ),
            ],
        ),
    ]
