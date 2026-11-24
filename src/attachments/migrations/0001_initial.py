"""Create ``attachment`` (DAT-005, MOD-007).

Reviewed SQL, because the table needs the native ``UUID`` type, ``CHECK`` constraints and named
foreign keys that Django's ``CreateModel`` does not give in this form. The model is registered in
the migration state with the same columns (``makemigrations --check`` reports no changes).

Notes for the reviewer:

- No path and no client file name is stored: the file is ``<aa>/<uuid>.<ext>``, built from ``uuid``
  and ``format_code`` (SEC-039, SEC-040).
- There is no ``ix_attachment_uploader_time`` (DC-009): the upload rate counts ``upload_attempt``.
- The limit of five not-removed attachments is a count taken under the item row lock (MOD-007),
  not a ``CHECK``.
- The foreign keys are ``ON DELETE RESTRICT``: people and items are never deleted (REQ-044).

Reverse drops the table: all attachment metadata. The files stay in the volume.
"""

import django.db.models.deletion
import django.db.models.functions.datetime
from django.conf import settings
from django.db import migrations, models

CREATE_ATTACHMENT = """
CREATE TABLE `attachment` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `item_id` BIGINT UNSIGNED NOT NULL,
  `uuid` UUID NOT NULL,
  `format_code` TINYINT UNSIGNED NOT NULL,
  `size_bytes` INT UNSIGNED NOT NULL,
  `uploaded_by_id` INT UNSIGNED NOT NULL,
  `uploaded_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `removed_at` DATETIME(6) NULL DEFAULT NULL,
  `removed_by_id` INT UNSIGNED NULL DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_attachment_uuid` (`uuid`),
  KEY `ix_attachment_item` (`item_id`, `removed_at`),
  CONSTRAINT `fk_attachment_item` FOREIGN KEY (`item_id`)
    REFERENCES `item` (`id`) ON DELETE RESTRICT,
  CONSTRAINT `fk_attachment_uploader` FOREIGN KEY (`uploaded_by_id`)
    REFERENCES `user_account` (`id`) ON DELETE RESTRICT,
  CONSTRAINT `fk_attachment_remover` FOREIGN KEY (`removed_by_id`)
    REFERENCES `user_account` (`id`) ON DELETE RESTRICT,
  CONSTRAINT `ck_attachment_format` CHECK (`format_code` BETWEEN 1 AND 4),
  CONSTRAINT `ck_attachment_size` CHECK (`size_bytes` BETWEEN 1 AND 12000000),
  CONSTRAINT `ck_attachment_removed` CHECK ((`removed_at` IS NULL) = (`removed_by_id` IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

DROP_ATTACHMENT = "DROP TABLE `attachment`"


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("items", "0001_initial"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL([CREATE_ATTACHMENT], [DROP_ATTACHMENT])],
            state_operations=[
                migrations.CreateModel(
                    name="Attachment",
                    fields=[
                        ("id", models.BigAutoField(primary_key=True, serialize=False)),
                        ("uuid", models.UUIDField(unique=True)),
                        ("format_code", models.PositiveSmallIntegerField()),
                        ("size_bytes", models.PositiveIntegerField()),
                        (
                            "uploaded_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now()
                            ),
                        ),
                        ("removed_at", models.DateTimeField(null=True)),
                        (
                            "item",
                            models.ForeignKey(
                                db_column="item_id",
                                on_delete=django.db.models.deletion.PROTECT,
                                related_name="+",
                                to="items.item",
                            ),
                        ),
                        (
                            "uploaded_by",
                            models.ForeignKey(
                                db_column="uploaded_by_id",
                                on_delete=django.db.models.deletion.PROTECT,
                                related_name="+",
                                to=settings.AUTH_USER_MODEL,
                            ),
                        ),
                        (
                            "removed_by",
                            models.ForeignKey(
                                db_column="removed_by_id",
                                null=True,
                                on_delete=django.db.models.deletion.PROTECT,
                                related_name="+",
                                to=settings.AUTH_USER_MODEL,
                            ),
                        ),
                    ],
                    options={"db_table": "attachment"},
                ),
            ],
        ),
    ]
