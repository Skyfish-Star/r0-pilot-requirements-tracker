"""Create ``tracker_ops.login_failure`` and ``tracker_ops.login_throttle`` (DAT-010, DAT-011).

Reviewed SQL, for the VARBINARY address columns, the length checks and the exact keys. The data
design creates ``pending_login`` (DAT-009) in the same migration; it belongs to the code step of
INC-04, so it is created by the migration that increment adds (see the build report).

Reverse drops both tables: failure counters and blocks reset (an attacker's counters too,
accepted; the tables are disposable, DAT-010, DAT-011).
"""

import django.db.models.functions.datetime
from django.db import migrations, models

CREATE_LOGIN_FAILURE = """
CREATE TABLE `tracker_ops`.`login_failure` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `address` VARBINARY(16) NOT NULL,
  `user_id` INT UNSIGNED NULL DEFAULT NULL,
  `failed_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  KEY `ix_failure_addr_time` (`address`, `failed_at`),
  KEY `ix_failure_time` (`failed_at`),
  CONSTRAINT `ck_failure_address` CHECK (LENGTH(`address`) IN (4, 16))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

CREATE_LOGIN_THROTTLE = """
CREATE TABLE `tracker_ops`.`login_throttle` (
  `address` VARBINARY(16) NOT NULL,
  `blocked_until` DATETIME(6) NOT NULL,
  `audit_logged_at` DATETIME(6) NULL DEFAULT NULL,
  PRIMARY KEY (`address`),
  KEY `ix_throttle_until` (`blocked_until`),
  CONSTRAINT `ck_throttle_address` CHECK (LENGTH(`address`) IN (4, 16))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

DROP_LOGIN_FAILURE = "DROP TABLE `tracker_ops`.`login_failure`"
DROP_LOGIN_THROTTLE = "DROP TABLE `tracker_ops`.`login_throttle`"


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL([CREATE_LOGIN_FAILURE], [DROP_LOGIN_FAILURE]),
                migrations.RunSQL([CREATE_LOGIN_THROTTLE], [DROP_LOGIN_THROTTLE]),
            ],
            state_operations=[
                migrations.CreateModel(
                    name="LoginFailure",
                    fields=[
                        ("id", models.BigAutoField(primary_key=True, serialize=False)),
                        ("address", models.BinaryField(max_length=16)),
                        ("user_id", models.PositiveIntegerField(null=True)),
                        (
                            "failed_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now()
                            ),
                        ),
                    ],
                    options={"db_table": "`tracker_ops`.`login_failure`"},
                ),
                migrations.CreateModel(
                    name="LoginThrottle",
                    fields=[
                        (
                            "address",
                            models.BinaryField(max_length=16, primary_key=True, serialize=False),
                        ),
                        ("blocked_until", models.DateTimeField()),
                        ("audit_logged_at", models.DateTimeField(null=True)),
                    ],
                    options={"db_table": "`tracker_ops`.`login_throttle`"},
                ),
            ],
        ),
    ]
