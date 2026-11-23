"""Create ``tracker_ops.session`` (DAT-008, MOD-003).

The table is created by reviewed SQL so that the key collation, the secondary keys and the
counter columns are exactly as the data design states. The model is registered in the migration
state with the same columns. Reverse drops the table (all sessions; users log in again).
"""

import django.db.models.functions.datetime
from django.db import migrations, models

CREATE_SESSION = """
CREATE TABLE `tracker_ops`.`session` (
  `session_key` VARCHAR(40) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `session_data` LONGTEXT NOT NULL,
  `expire_date` DATETIME(6) NOT NULL,
  `user_id` INT UNSIGNED NULL DEFAULT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `rate_minute` INT UNSIGNED NOT NULL DEFAULT 0,
  `rate_count` SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  PRIMARY KEY (`session_key`),
  KEY `ix_session_expire` (`expire_date`),
  KEY `ix_session_user` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

DROP_SESSION = "DROP TABLE `tracker_ops`.`session`"


class Migration(migrations.Migration):
    initial = True

    dependencies: list[tuple[str, str]] = []

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL([CREATE_SESSION], [DROP_SESSION])],
            state_operations=[
                migrations.CreateModel(
                    name="Session",
                    fields=[
                        (
                            "session_key",
                            models.CharField(max_length=40, primary_key=True, serialize=False),
                        ),
                        ("session_data", models.TextField()),
                        ("expire_date", models.DateTimeField()),
                        ("user_id", models.PositiveIntegerField(null=True)),
                        (
                            "created_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now()
                            ),
                        ),
                        ("rate_minute", models.PositiveIntegerField(default=0)),
                        ("rate_count", models.PositiveSmallIntegerField(default=0)),
                    ],
                    options={"db_table": "`tracker_ops`.`session`"},
                ),
            ],
        ),
    ]
