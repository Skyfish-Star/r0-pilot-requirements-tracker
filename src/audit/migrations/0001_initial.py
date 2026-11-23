"""Create ``tracker_audit.audit_log`` (DAT-007, MOD-009).

Reviewed SQL, because the table needs VARBINARY, an ``utf8mb4_bin`` column and regular-expression
checks. ``ck_audit_detail`` pairs the pattern with ``NOT REGEXP '[[:cntrl:]]'``: the PCRE ``$``
of MariaDB 11.4 also matches before a final newline, so the second term refuses it (DC-012); the
binary collation makes ``[a-z]`` case-sensitive. A new action code needs a new migration of
``ck_audit_action``. Reverse drops the table (the whole audit log of the 365-day window: take
the pre-upgrade backup first, ADR-009).
"""

import django.db.models.functions.datetime
from django.db import migrations, models

CREATE_AUDIT_LOG = """
CREATE TABLE `tracker_audit`.`audit_log` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `occurred_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `actor_type` VARCHAR(8) NOT NULL,
  `actor_user_id` INT UNSIGNED NULL DEFAULT NULL,
  `actor_address` VARBINARY(16) NULL DEFAULT NULL,
  `action` VARCHAR(32) NOT NULL,
  `target_type` VARCHAR(10) NULL DEFAULT NULL,
  `target_id` BIGINT UNSIGNED NULL DEFAULT NULL,
  `outcome` VARCHAR(8) NOT NULL,
  `detail` VARCHAR(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_audit_time` (`occurred_at`),
  KEY `ix_audit_action_time` (`action`, `occurred_at`),
  CONSTRAINT `ck_audit_actor_type`
    CHECK (`actor_type` IN ('user', 'address', 'operator', 'system')),
  CONSTRAINT `ck_audit_actor_shape` CHECK (
    (`actor_type` = 'user' AND `actor_user_id` IS NOT NULL AND `actor_address` IS NULL)
    OR (`actor_type` = 'address' AND `actor_address` IS NOT NULL AND `actor_user_id` IS NULL)
    OR (`actor_type` IN ('operator', 'system')
        AND `actor_user_id` IS NULL AND `actor_address` IS NULL)
  ),
  CONSTRAINT `ck_audit_address_only`
    CHECK ((`actor_type` = 'address') = (`action` IN ('login_failure', 'throttle'))),
  CONSTRAINT `ck_audit_action` CHECK (`action` IN (
    'login_success', 'recovery_code_used', 'login_failure', 'account_lock', 'throttle',
    'password_change', 'mfa_enrol', 'sessions_end_others', 'user_create', 'role_change',
    'user_disable', 'user_enable', 'account_unlock', 'password_reset', 'mfa_reset', 'anonymise',
    'item_create', 'item_edit', 'status_change', 'priority_change', 'rank_change',
    'assignee_change', 'access_denied', 'attachment_upload', 'attachment_remove',
    'first_admin_create', 'mfa_reset_operator', 'restore_begin', 'restore_post',
    'restore_detected', 'totp_key_rotate'
  )),
  CONSTRAINT `ck_audit_target_type`
    CHECK (`target_type` IS NULL OR `target_type` IN ('user', 'item', 'attachment')),
  CONSTRAINT `ck_audit_target_pair` CHECK ((`target_type` IS NULL) = (`target_id` IS NULL)),
  CONSTRAINT `ck_audit_outcome` CHECK (`outcome` IN ('success', 'refused')),
  CONSTRAINT `ck_audit_detail` CHECK (
    `detail` IS NULL
    OR (`detail` REGEXP '^[a-z_]+(,[a-z_]+)*$' AND `detail` NOT REGEXP '[[:cntrl:]]')
  )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

DROP_AUDIT_LOG = "DROP TABLE `tracker_audit`.`audit_log`"


class Migration(migrations.Migration):
    initial = True

    dependencies: list[tuple[str, str]] = []

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL([CREATE_AUDIT_LOG], [DROP_AUDIT_LOG])],
            state_operations=[
                migrations.CreateModel(
                    name="AuditLog",
                    fields=[
                        ("id", models.BigAutoField(primary_key=True, serialize=False)),
                        (
                            "occurred_at",
                            models.DateTimeField(
                                db_default=django.db.models.functions.datetime.Now()
                            ),
                        ),
                        ("actor_type", models.CharField(max_length=8)),
                        ("actor_user_id", models.PositiveIntegerField(null=True)),
                        ("actor_address", models.BinaryField(max_length=16, null=True)),
                        ("action", models.CharField(max_length=32)),
                        ("target_type", models.CharField(max_length=10, null=True)),
                        ("target_id", models.PositiveBigIntegerField(null=True)),
                        ("outcome", models.CharField(max_length=8)),
                        (
                            "detail",
                            models.CharField(db_collation="utf8mb4_bin", max_length=255, null=True),
                        ),
                    ],
                    options={"db_table": "`tracker_audit`.`audit_log`"},
                ),
            ],
        ),
    ]
