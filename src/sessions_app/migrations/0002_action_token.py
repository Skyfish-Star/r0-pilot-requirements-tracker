"""Create ``tracker_ops.action_token`` (DAT-014, MOD-003, DC-001).

Reviewed SQL, because the hash column needs the ``ascii`` character set with the binary
collation ``ascii_bin`` and ``ck_token_hash`` is a regular-expression check that Django cannot
express. The pattern is a negated class with no ``$`` anchor: the PCRE ``$`` of MariaDB 11.4
also matches before a final newline, a negated class does not (DC-012), and under ``ascii_bin``
the match is case-sensitive, so upper-case hex is refused. Reverse drops the table (pending
single-use tokens; open Admin forms are reissued by reloading them).
"""

import django.db.models.functions.datetime
from django.db import migrations, models

CREATE_TABLE_SQL = """
CREATE TABLE `tracker_ops`.`action_token` (
  `token_hash` CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `user_id` INT UNSIGNED NOT NULL,
  `purpose` VARCHAR(14) NOT NULL,
  `target_id` INT UNSIGNED NULL DEFAULT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `expires_at` DATETIME(6) NOT NULL,
  PRIMARY KEY (`token_hash`),
  UNIQUE KEY `uq_token_user_purpose` (`user_id`, `purpose`),
  KEY `ix_token_expires` (`expires_at`),
  CONSTRAINT `ck_token_hash`
    CHECK (CHAR_LENGTH(`token_hash`) = 64 AND `token_hash` NOT REGEXP '[^0-9a-f]'),
  CONSTRAINT `ck_token_purpose`
    CHECK (`purpose` IN ('new_user', 'disable', 'reset-password', 'reset-mfa', 'anonymise')),
  CONSTRAINT `ck_token_target` CHECK ((`purpose` = 'new_user') = (`target_id` IS NULL)),
  CONSTRAINT `ck_token_window` CHECK (`expires_at` > `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

DROP_TABLE_SQL = "DROP TABLE `tracker_ops`.`action_token`"


class Migration(migrations.Migration):
    dependencies = [("sessions_app", "0001_initial")]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL([CREATE_TABLE_SQL], [DROP_TABLE_SQL])],
            state_operations=[
                migrations.CreateModel(
                    name="ActionToken",
                    fields=[
                        (
                            "token_hash",
                            models.CharField(max_length=64, primary_key=True, serialize=False),
                        ),
                        ("user_id", models.PositiveIntegerField()),
                        ("purpose", models.CharField(max_length=14)),
                        ("target_id", models.PositiveIntegerField(null=True)),
                        (
                            "created_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now()
                            ),
                        ),
                        ("expires_at", models.DateTimeField()),
                    ],
                    options={"db_table": "`tracker_ops`.`action_token`"},
                ),
            ],
        ),
    ]
