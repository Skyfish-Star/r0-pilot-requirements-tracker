"""Create ``user_account`` (DAT-001, MOD-004).

Reviewed SQL, because the table needs an explicit collation on the login name, ``REGEXP`` checks
and ``ON UPDATE CURRENT_TIMESTAMP(6)``, none of which Django can express. The model is registered
in the migration state with the same columns (``makemigrations --check`` reports no changes).

Notes for the reviewer (DC-012, DC-020):

- In MariaDB 11.4 (PCRE) ``$`` also matches before a final newline, so ``abc`` followed by a
  newline would pass the anchored pattern. Each pattern is paired with ``NOT REGEXP
  '[[:cntrl:]]'``, and a newline is a control character.
- ``updated_at`` is maintained by the database (``DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE
  CURRENT_TIMESTAMP(6)``) because ``QuerySet.update()`` would skip a Django ``auto_now``; the
  restore detector reads it (SD-03, SEC-085). It is part of the ``CREATE TABLE`` here instead of
  a separate ``MODIFY`` step.
- No account is created here (SEC-078): the first Admin comes from ``create_first_admin``.

Reverse drops the table: all accounts, credentials and TOTP secrets. Take the pre-upgrade
backup first (ADR-009).
"""

import django.db.models.functions.datetime
from django.db import migrations, models

CREATE_USER_ACCOUNT = """
CREATE TABLE `user_account` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `login_name` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NOT NULL,
  `display_name` VARCHAR(100) NOT NULL,
  `role` VARCHAR(10) NOT NULL,
  `is_enabled` BOOLEAN NOT NULL DEFAULT 1,
  `must_change_password` BOOLEAN NOT NULL DEFAULT 1,
  `temp_password_expires_at` DATETIME(6) NULL DEFAULT NULL,
  `password_hash` VARCHAR(255) NULL DEFAULT NULL,
  `failed_login_count` SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  `locked_until` DATETIME(6) NULL DEFAULT NULL,
  `totp_secret_enc` VARBINARY(255) NULL DEFAULT NULL,
  `totp_pending_enc` VARBINARY(255) NULL DEFAULT NULL,
  `last_totp_step` BIGINT UNSIGNED NULL DEFAULT NULL,
  `anonymised` BOOLEAN NOT NULL DEFAULT 0,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
    ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_user_login_name` (`login_name`),
  KEY `ix_user_role_enabled` (`role`, `is_enabled`),
  KEY `ix_user_updated_at` (`updated_at`),
  CONSTRAINT `ck_user_role` CHECK (`role` IN ('Reporter', 'Triager', 'Admin')),
  CONSTRAINT `ck_user_login_name` CHECK (
    (`anonymised` = 0 AND `login_name` REGEXP '^[A-Za-z0-9._-]{3,64}$'
      AND `login_name` NOT REGEXP '[[:cntrl:]]')
    OR (`anonymised` = 1 AND `login_name` REGEXP '^Anonymised user [0-9]+$'
      AND `login_name` NOT REGEXP '[[:cntrl:]]')
  ),
  CONSTRAINT `ck_user_display_name` CHECK (
    CHAR_LENGTH(`display_name`) BETWEEN 1 AND 100 AND `display_name` NOT REGEXP '[[:cntrl:]]'
  ),
  CONSTRAINT `ck_user_password_present` CHECK (`anonymised` = 1 OR `password_hash` IS NOT NULL),
  CONSTRAINT `ck_user_anonymised` CHECK (
    `anonymised` = 0 OR (
      `is_enabled` = 0 AND `password_hash` IS NULL AND `totp_secret_enc` IS NULL
      AND `totp_pending_enc` IS NULL AND `last_totp_step` IS NULL
      AND `must_change_password` = 0 AND `temp_password_expires_at` IS NULL
    )
  ),
  CONSTRAINT `ck_user_totp` CHECK (
    NOT (`totp_secret_enc` IS NOT NULL AND `totp_pending_enc` IS NOT NULL)
    AND (`last_totp_step` IS NULL OR `totp_secret_enc` IS NOT NULL)
  ),
  CONSTRAINT `ck_user_temp_expiry`
    CHECK (`temp_password_expires_at` IS NULL OR `must_change_password` = 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

DROP_USER_ACCOUNT = "DROP TABLE `user_account`"


class Migration(migrations.Migration):
    initial = True

    dependencies: list[tuple[str, str]] = []

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL([CREATE_USER_ACCOUNT], [DROP_USER_ACCOUNT])],
            state_operations=[
                migrations.CreateModel(
                    name="User",
                    fields=[
                        ("id", models.AutoField(primary_key=True, serialize=False)),
                        ("login_name", models.CharField(max_length=64, unique=True)),
                        ("display_name", models.CharField(max_length=100)),
                        ("role", models.CharField(max_length=10)),
                        ("is_enabled", models.BooleanField(default=True)),
                        ("must_change_password", models.BooleanField(default=True)),
                        ("temp_password_expires_at", models.DateTimeField(null=True)),
                        (
                            "password",
                            models.CharField(db_column="password_hash", max_length=255, null=True),
                        ),
                        ("failed_login_count", models.PositiveSmallIntegerField(default=0)),
                        ("locked_until", models.DateTimeField(null=True)),
                        ("totp_secret_enc", models.BinaryField(max_length=255, null=True)),
                        ("totp_pending_enc", models.BinaryField(max_length=255, null=True)),
                        ("last_totp_step", models.PositiveBigIntegerField(null=True)),
                        ("anonymised", models.BooleanField(default=False)),
                        (
                            "created_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now()
                            ),
                        ),
                        (
                            "updated_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now(),
                                editable=False,
                            ),
                        ),
                    ],
                    options={"db_table": "user_account"},
                ),
            ],
        ),
    ]
