"""Create ``recovery_code`` (DAT-002) and ``tracker_ops.pending_login`` (DAT-009).

Reviewed SQL, for the BINARY(32) hash columns, the foreign key with ``ON DELETE CASCADE``, the
unique key that makes a recovery check one lookup, and the window check of the pending record.
The data design places these two tables in ``accounts.0001`` and ``accounts.0002``; they belong
to the code step of INC-04, so they are created here (build report, INC-03 deviation 3).

Reverse drops both tables: every recovery code (an account with TOTP then has none) and every
pending login (a user in the middle of a login logs in again). Take the pre-upgrade backup first
(ADR-009).
"""

import django.db.models.deletion
import django.db.models.functions.datetime
from django.conf import settings
from django.db import migrations, models

CREATE_RECOVERY_CODE = """
CREATE TABLE `recovery_code` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_id` INT UNSIGNED NOT NULL,
  `code_hmac` BINARY(32) NOT NULL,
  `used_at` DATETIME(6) NULL DEFAULT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_recovery_user_hmac` (`user_id`, `code_hmac`),
  CONSTRAINT `fk_recovery_user` FOREIGN KEY (`user_id`)
    REFERENCES `user_account` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

CREATE_PENDING_LOGIN = """
CREATE TABLE `tracker_ops`.`pending_login` (
  `token_hash` BINARY(32) NOT NULL,
  `user_id` INT UNSIGNED NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `expires_at` DATETIME(6) NOT NULL,
  PRIMARY KEY (`token_hash`),
  KEY `ix_pending_expires` (`expires_at`),
  KEY `ix_pending_user` (`user_id`),
  CONSTRAINT `ck_pending_window` CHECK (`expires_at` > `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

DROP_RECOVERY_CODE = "DROP TABLE `recovery_code`"
DROP_PENDING_LOGIN = "DROP TABLE `tracker_ops`.`pending_login`"


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_ops_login_tables")]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL([CREATE_RECOVERY_CODE], [DROP_RECOVERY_CODE]),
                migrations.RunSQL([CREATE_PENDING_LOGIN], [DROP_PENDING_LOGIN]),
            ],
            state_operations=[
                migrations.CreateModel(
                    name="RecoveryCode",
                    fields=[
                        ("id", models.BigAutoField(primary_key=True, serialize=False)),
                        ("code_hmac", models.BinaryField(max_length=32)),
                        ("used_at", models.DateTimeField(null=True)),
                        (
                            "created_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now()
                            ),
                        ),
                        (
                            "user",
                            models.ForeignKey(
                                db_column="user_id",
                                on_delete=django.db.models.deletion.CASCADE,
                                to=settings.AUTH_USER_MODEL,
                            ),
                        ),
                    ],
                    options={"db_table": "recovery_code"},
                ),
                migrations.CreateModel(
                    name="PendingLogin",
                    fields=[
                        (
                            "token_hash",
                            models.BinaryField(max_length=32, primary_key=True, serialize=False),
                        ),
                        ("user_id", models.PositiveIntegerField()),
                        (
                            "created_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now()
                            ),
                        ),
                        ("expires_at", models.DateTimeField()),
                    ],
                    options={"db_table": "`tracker_ops`.`pending_login`"},
                ),
            ],
        ),
    ]
