"""Create ``tracker_ops.upload_attempt`` (DAT-015, MOD-007, DC-009).

One row per authorised upload attempt, refused ones included: user and time only, no file name,
size, outcome or address. No foreign key (another schema). Reverse drops the table: the attempt
counts of the last hour (users could upload again at once, accepted; the table is disposable).
"""

import django.db.models.functions.datetime
from django.db import migrations, models

CREATE_ATTEMPT = """
CREATE TABLE `tracker_ops`.`upload_attempt` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_id` INT UNSIGNED NOT NULL,
  `attempted_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  KEY `ix_upload_user_time` (`user_id`, `attempted_at`),
  KEY `ix_upload_time` (`attempted_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

DROP_ATTEMPT = "DROP TABLE `tracker_ops`.`upload_attempt`"


class Migration(migrations.Migration):
    dependencies = [("attachments", "0002_purge_queue")]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL([CREATE_ATTEMPT], [DROP_ATTEMPT])],
            state_operations=[
                migrations.CreateModel(
                    name="UploadAttempt",
                    fields=[
                        ("id", models.BigAutoField(primary_key=True, serialize=False)),
                        ("user_id", models.PositiveIntegerField()),
                        (
                            "attempted_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now()
                            ),
                        ),
                    ],
                    options={"db_table": "`tracker_ops`.`upload_attempt`"},
                ),
            ],
        ),
    ]
