# Data design

WI-0001 Pilot requirements tracker. Inputs: `software-design.md` (MOD-001 to MOD-016, API-001 to API-047, SEC-099, SEC-100), ADR-004, ADR-005, ADR-009, ADR-010 and the others they cite, the personal data table in `security-requirements.md`, the data stores in `architecture.md`, and the decision logs UD-01 to UD-12, AD-01 to AD-18, SD-01 to SD-04. Profile: `python-mariadb-docker` (Django ORM and migrations, MariaDB 11.4 LTS, utf8mb4, strict `sql_mode`).

Conventions for every table:

- Table names are set with `db_table` (schema-qualified for `tracker_ops` and `tracker_audit`, ADR-005). Column names are lower case with underscores.
- Times are `DATETIME(6)` in UTC (NFR-012). The server runs with `default-time-zone='+00:00'` and Django has `USE_TZ=True`. "now" below means `CURRENT_TIMESTAMP(6)`.
- Classification uses the four levels of the baseline: public, internal, confidential (personal data), secret (credentials and keys).
- CHECK constraints are enforced by MariaDB 11.4. They are written as Django `CheckConstraint`s; where Django cannot express one (for example a regular expression) a reviewed `RunSQL` with reverse SQL is used (SEC-033 allows raw SQL in reviewed migrations only).
- There are no foreign keys across schemas. `tracker_audit` and `tracker_ops` hold plain integer IDs, so a restore of `tracker` never fails on or rewrites them (ADR-005, ADR-009).
- No table has a delete route for items, attachments or accounts (SEC-062, REQ-043). Foreign keys to `user_account` and `item` are therefore `RESTRICT`, so no code path or stray `DELETE` silently removes history.

## Schema

| ID | Table | Schema | Owning module | Covers |
| --- | --- | --- | --- | --- |
| DAT-001 | `user_account` | `tracker` | MOD-004 (MOD-005, MOD-010 write it) | REQ-001, REQ-035 to REQ-045, REQ-047 to REQ-049, REQ-051, REQ-059, REQ-063 to REQ-069, NFR-012, SEC-003, SEC-004, SEC-007 to SEC-010, SEC-012, SEC-013, SEC-015, SEC-052, SEC-058 to SEC-060, SEC-070, SEC-078 |
| DAT-002 | `recovery_code` | `tracker` | MOD-004 | REQ-048, REQ-050, REQ-051, SEC-011, SEC-012, SEC-060, SEC-070, SEC-080 |
| DAT-003 | `priority_level` | `tracker` | MOD-006 | REQ-011, REQ-014, REQ-015, REQ-052, REQ-062, SEC-031, SEC-078 |
| DAT-004 | `item` | `tracker` | MOD-006 | REQ-003 to REQ-018, REQ-019 to REQ-025, REQ-029, REQ-044, REQ-052, REQ-059, REQ-061, REQ-062, NFR-001, NFR-003, NFR-012, SEC-031, SEC-062 |
| DAT-005 | `attachment` | `tracker` | MOD-007 | REQ-010, REQ-030, REQ-031, REQ-033, REQ-034, REQ-053, REQ-060, NFR-003, SEC-036, SEC-037, SEC-039, SEC-062, SEC-092 |
| DAT-006 | `attachment_purge_queue` | `tracker_ops` | MOD-007 (MOD-013 consumes) | REQ-034, REQ-053, SEC-062, SEC-085, SEC-092, SEC-095 |
| DAT-007 | `audit_log` | `tracker_audit` | MOD-009 | REQ-046, REQ-067, NFR-012, SEC-046 to SEC-050, SEC-053, SEC-061, SEC-064, SEC-065, SEC-069, SEC-079, SEC-085, SEC-099, SEC-100 |
| DAT-008 | `session` | `tracker_ops` | MOD-003 | REQ-002, REQ-057, REQ-071, SEC-016 to SEC-018, SEC-020, SEC-021, SEC-045, SEC-076, SEC-077, SEC-080 |
| DAT-009 | `pending_login` | `tracker_ops` | MOD-004 | REQ-048, SEC-007, SEC-018, SEC-070 |
| DAT-010 | `login_failure` | `tracker_ops` | MOD-004 | SEC-005, SEC-067, SEC-070 |
| DAT-011 | `login_throttle` | `tracker_ops` | MOD-004 | SEC-005, SEC-067, SEC-070 |
| DAT-012 | `ops_state` | `tracker_ops` | MOD-011 (MOD-001 reads, MOD-010 writes the review gate) | NFR-006, SEC-058, SEC-085, SEC-093 |
| DAT-013 | `django_migrations` | `tracker` | MOD-015 (Django) | NFR-010, SEC-053 |
| DAT-014 | `action_token` | `tracker_ops` | MOD-003 (MOD-005 and MOD-010 call `issue_token` and `consume_token`) | REQ-035, REQ-037, REQ-039, REQ-043, REQ-051, REQ-063, SEC-012, SEC-013, SEC-100 |
| DAT-015 | `upload_attempt` | `tracker_ops` | MOD-007 | REQ-030, SEC-045 |

### DAT-001 `user_account` (`tracker`, MOD-004)

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| id | INT UNSIGNED AUTO_INCREMENT | no | | internal |
| login_name | VARCHAR(64), collation `utf8mb4_general_ci` | no | | confidential |
| display_name | VARCHAR(100) | no | | confidential |
| role | VARCHAR(10) | no | | internal |
| is_enabled | BOOLEAN | no | 1 | internal |
| must_change_password | BOOLEAN | no | 1 | internal |
| temp_password_expires_at | DATETIME(6) | yes | NULL | internal |
| password_hash | VARCHAR(255) (Argon2id encoded string, salt inside) | yes | NULL | secret |
| failed_login_count | SMALLINT UNSIGNED | no | 0 | internal |
| locked_until | DATETIME(6) | yes | NULL | internal |
| totp_secret_enc | VARBINARY(255) (Fernet token) | yes | NULL | secret |
| totp_pending_enc | VARBINARY(255) (Fernet token, enrolment not yet confirmed) | yes | NULL | secret |
| last_totp_step | BIGINT UNSIGNED | yes | NULL | secret |
| anonymised | BOOLEAN | no | 0 | internal |
| created_at | DATETIME(6) | no | now | internal |
| updated_at | DATETIME(6), `ON UPDATE now` | no | now | internal |

`updated_at` is maintained by the database (`DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)`, set by `RunSQL` in `accounts.0001_initial`, DC-020). The Django field must **not** be `auto_now` or `auto_now_add`: those are applied only by `Model.save()` and are skipped by `QuerySet.update()` and F-expression updates, so a role, disable or MFA change made that way would not move the value the restore detector reads (SD-03, SEC-085). The field is declared `editable=False` with `db_default`, and the code never writes it.

Keys and constraints:

- PK `id`.
- UNIQUE `uq_user_login_name` on `login_name`: the case-insensitive collation makes "Anna" and "anna" collide at the database (REQ-065); also keeps placeholders "Anonymised user N" unique (ADR-010).
- CHECK `ck_user_role`: `role IN ('Reporter','Triager','Admin')` (REQ-066, SEC-031).
- CHECK `ck_user_login_name`: `(anonymised = 0 AND login_name REGEXP '^[A-Za-z0-9._-]{3,64}$' AND login_name NOT REGEXP '[[:cntrl:]]') OR (anonymised = 1 AND login_name REGEXP '^Anonymised user [0-9]+$' AND login_name NOT REGEXP '[[:cntrl:]]')` (REQ-066, ADR-010). The `NOT REGEXP '[[:cntrl:]]'` term is needed because MariaDB 11.4 uses PCRE, where `$` also matches before a final newline, so `abc\n` would pass the anchored pattern alone (DC-012). A newline is a control character, so the extra term refuses it. Written by `RunSQL` (see Migrations).
- CHECK `ck_user_display_name`: `CHAR_LENGTH(display_name) BETWEEN 1 AND 100 AND display_name NOT REGEXP '[[:cntrl:]]'` (REQ-066).
- CHECK `ck_user_password_present`: `anonymised = 1 OR password_hash IS NOT NULL` (an account always has a hash, temporary or chosen, SEC-003, SEC-013).
- CHECK `ck_user_anonymised`: `anonymised = 0 OR (is_enabled = 0 AND password_hash IS NULL AND totp_secret_enc IS NULL AND totp_pending_enc IS NULL AND last_totp_step IS NULL AND must_change_password = 0 AND temp_password_expires_at IS NULL)`: the database refuses a half-anonymised or re-enabled anonymised account (REQ-043, REQ-047, SEC-060).
- CHECK `ck_user_totp`: `NOT (totp_secret_enc IS NOT NULL AND totp_pending_enc IS NOT NULL) AND (last_totp_step IS NULL OR totp_secret_enc IS NOT NULL)` (API-007 answers 409 when enrolled; replay step only with a secret, SEC-010).
- CHECK `ck_user_temp_expiry`: `temp_password_expires_at IS NULL OR must_change_password = 1` (the 24-hour expiry applies only while the temporary password is unused, REQ-064, SEC-013).
- INDEX `ix_user_role_enabled` on `(role, is_enabled)`: the last-enabled-Admin guard locks these rows with `SELECT ... FOR UPDATE` (REQ-038). The rule itself is not a database constraint: it spans rows and a trigger cannot serialise two concurrent changes of two different Admins, so MOD-005 enforces it with the row lock (see Design issues).
- INDEX `ix_user_updated_at` on `updated_at`: input of the restore detector (SD-03, see Design issues 1).
- No stored last-login time or address: only the listed personal fields exist (SEC-059).

### DAT-002 `recovery_code` (`tracker`, MOD-004)

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| id | BIGINT UNSIGNED AUTO_INCREMENT | no | | internal |
| user_id | INT UNSIGNED | no | | internal |
| code_hmac | BINARY(32) (HMAC-SHA256 with `recovery_code_key`) | no | | secret |
| used_at | DATETIME(6) | yes | NULL | internal |
| created_at | DATETIME(6) | no | now | internal |

Keys and constraints:

- PK `id`.
- FK `fk_recovery_user` `user_id` to `user_account.id`, `ON DELETE CASCADE`: codes die with the account row if an operator ever removes one; anonymisation and MFA reset delete the rows explicitly (SEC-060, SEC-012).
- UNIQUE `uq_recovery_user_hmac` on `(user_id, code_hmac)`: a check is one lookup for at most two HMAC values (current and fallback key), SEC-089; a duplicate code for one user is impossible.
- The limit of 10 codes per user is a code rule (a CHECK cannot count rows).

### DAT-003 `priority_level` (`tracker`, MOD-006)

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| id | TINYINT UNSIGNED | no | | internal |
| name | VARCHAR(10) | no | | public |

Keys and constraints:

- PK `id`. Four seeded rows (Seed data): 1 Critical, 2 High, 3 Medium, 4 Low, so ascending `id` is the list order (REQ-011). The mapping is an **assumption** of the data design; the list shows the names.
- UNIQUE `uq_priority_name` on `name`.
- CHECK `ck_priority_id`: `id BETWEEN 1 AND 4` (REQ-003).
- Purpose besides the value list: one row per level that every rank change locks first with `SELECT ... FOR UPDATE`, so two concurrent changes into an empty level serialise (software-design issue 6, ADR-004). The app has no INSERT-only restriction here, but no code path inserts or deletes rows.

### DAT-004 `item` (`tracker`, MOD-006)

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| id | BIGINT UNSIGNED AUTO_INCREMENT | no | | internal |
| type | VARCHAR(11) | no | | internal |
| title | VARCHAR(200) | no | | confidential |
| description | TEXT | no | | confidential |
| bug_steps | TEXT | yes | NULL | confidential |
| bug_expected | TEXT | yes | NULL | confidential |
| bug_actual | TEXT | yes | NULL | confidential |
| priority_id | TINYINT UNSIGNED | no | | internal |
| status | VARCHAR(20) | no | 'New' | internal |
| level_rank | INT UNSIGNED (the "rank" of the design; renamed because RANK is a MariaDB function name) | no | | internal |
| reporter_id | INT UNSIGNED | no | | confidential |
| assignee_id | INT UNSIGNED | yes | NULL | confidential |
| version | INT UNSIGNED | no | 1 | internal |
| created_at | DATETIME(6) | no | now | confidential |
| updated_at | DATETIME(6), no `ON UPDATE` | no | now | confidential |

Keys and constraints:

- PK `id`.
- FK `fk_item_priority` `priority_id` to `priority_level.id`, `ON DELETE RESTRICT`: only the four values are possible (SEC-031).
- FK `fk_item_reporter` `reporter_id` to `user_account.id`, `ON DELETE RESTRICT`: items keep their reporter after anonymisation, which changes the account row and never deletes it (REQ-044).
- FK `fk_item_assignee` `assignee_id` to `user_account.id`, `ON DELETE RESTRICT`: a disabled or anonymised assignee stays on the item (REQ-059). "Enabled assignee" at set time (REQ-018) is checked in code, because a CHECK cannot read another table.
- UNIQUE `uq_item_level_rank` on `(priority_id, level_rank)`: ranks in a level are unique (REQ-062). The ordered list query (priority, then rank) reads this index (REQ-011, NFR-001). Gap-free 1 to n is not expressible as a constraint; it is kept by the ADR-004 transaction and checked by a test.
- CHECK `ck_item_type`: `type IN ('requirement','bug')`.
- CHECK `ck_item_status`: `status IN ('New','In progress','Ready for testing','Completed')` (REQ-005, REQ-019 to REQ-025). The transition table stays in MOD-002 (ADR-004 rejects triggers).
- CHECK `ck_item_title`: `CHAR_LENGTH(title) BETWEEN 1 AND 200`; CHECK `ck_item_description`: `CHAR_LENGTH(description) BETWEEN 1 AND 10000` (REQ-004, REQ-008).
- CHECK `ck_item_bug_len`: each bug field is NULL or at most 5,000 characters (REQ-008).
- CHECK `ck_item_bug_only`: `type = 'bug' OR (bug_steps IS NULL AND bug_expected IS NULL AND bug_actual IS NULL)` (REQ-007).
- CHECK `ck_item_rank`: `level_rank BETWEEN 1 AND 1000000`: the ADR-004 renumber moves ranks up by 100,000 for a moment; a level never holds that many items.
- CHECK `ck_item_version`: `version >= 1`. Compare-and-increment is in the `UPDATE ... WHERE id = ? AND version = ?` (REQ-029, ADR-004).
- CHECK `ck_item_dates`: `updated_at >= created_at`.
- `updated_at` has no `ON UPDATE`: an item whose rank only shifted must keep its date (REQ-010); the app sets it only for the item whose own fields changed.
- INDEX `ix_item_status_prio_rank` on `(status, priority_id, level_rank)`: filtered list by status in list order (REQ-012). Type has two values; the filter is applied on the rows read (REQ-013). INDEX on `reporter_id` and `assignee_id` (created by the FKs). INDEX `ix_item_updated_at` on `updated_at` (restore detector, SD-03).
- No `DELETE` path exists (SEC-062).

### DAT-005 `attachment` (`tracker`, MOD-007)

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| id | BIGINT UNSIGNED AUTO_INCREMENT | no | | internal |
| item_id | BIGINT UNSIGNED | no | | internal |
| uuid | UUID (native type; Django `UUIDField`) | no | | internal |
| format_code | TINYINT UNSIGNED (1 PNG, 2 JPEG, 3 WebP, 4 GIF, as API-044) | no | | internal |
| size_bytes | INT UNSIGNED (size after re-encoding) | no | | internal |
| uploaded_by_id | INT UNSIGNED | no | | confidential |
| uploaded_at | DATETIME(6) | no | now | confidential |
| removed_at | DATETIME(6) | yes | NULL | internal |
| removed_by_id | INT UNSIGNED | yes | NULL | confidential |

Keys and constraints:

- PK `id`.
- UNIQUE `uq_attachment_uuid` on `uuid`: one file per row; the file path `<aa>/<uuid>.<ext>` is derived from `uuid` and `format_code`, never stored, so no path or client file name sits in the database (SEC-039, SEC-040, SEC-048).
- FK `fk_attachment_item` `item_id` to `item.id`, `RESTRICT`; FK `fk_attachment_uploader` and `fk_attachment_remover` to `user_account.id`, `RESTRICT` (REQ-044 style: people are never deleted).
- CHECK `ck_attachment_format`: `format_code BETWEEN 1 AND 4` (SEC-036).
- CHECK `ck_attachment_size`: `size_bytes BETWEEN 1 AND 12000000` (the worker reply cap of API-044; the 10,000,000-byte limit of REQ-060 applies to the upload, which is counted in code).
- CHECK `ck_attachment_removed`: `(removed_at IS NULL) = (removed_by_id IS NULL)`.
- INDEX `ix_attachment_item` on `(item_id, removed_at)`: attachments of an item and the count of not-removed ones (REQ-031, REQ-033). The limit of 5 is a count and not a CHECK; MOD-007 locks the item row (`SELECT ... FOR UPDATE`) before counting (see Design issues 4).
- No index `ix_attachment_uploader_time` any more (DC-009): the 30 uploads an hour rule no longer reads `uploaded_at`; it counts attempts in `upload_attempt` (DAT-015), refused ones included. Nothing else queries attachments by uploader and time, so the index would only cost writes. `fk_attachment_uploader` still creates its own index on `uploaded_by_id`. The index is removed from `attachments.0001_initial` (the migration has not been applied anywhere yet; if it had been, a separate `RemoveIndex` migration would be added).
- The 12 GB quota is `SUM(size_bytes)` of rows with `removed_at IS NULL` plus rows whose `uuid` is still in `tracker_ops.attachment_purge_queue` (removed files not yet purged, SEC-092). The `app` account may read both schemas.
- Removed rows are kept (metadata only, no file) for the life of the item (SEC-062, intake: items indefinitely).

### DAT-006 `attachment_purge_queue` (`tracker_ops`, MOD-007)

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| id | BIGINT UNSIGNED AUTO_INCREMENT | no | | internal |
| attachment_uuid | UUID | no | | internal |
| format_code | TINYINT UNSIGNED | no | | internal |
| queued_at | DATETIME(6) | no | now | internal |
| purge_after | DATETIME(6), generated stored `queued_at + INTERVAL 48 HOUR` | no | generated | internal |

Keys and constraints:

- PK `id`. UNIQUE `uq_purge_uuid` on `attachment_uuid` (a file is queued once).
- CHECK `ck_purge_format`: `format_code BETWEEN 1 AND 4`: the extension of the path comes from this allowlist (ADR-005, SEC-095).
- The 48-hour delay is a generated column, so no code can queue a shorter delay (ADR-005, REQ-034). INDEX `ix_purge_after` on `purge_after`.
- Holds the uuid and format code only, never a path (ADR-005, TM-027). `post_restore` clears the table (API-036). Not backed up.

### DAT-007 `audit_log` (`tracker_audit`, MOD-009)

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| id | BIGINT UNSIGNED AUTO_INCREMENT | no | | internal |
| occurred_at | DATETIME(6) (UTC) | no | now | confidential |
| actor_type | VARCHAR(8) | no | | internal |
| actor_user_id | INT UNSIGNED (internal user ID, no FK) | yes | NULL | confidential |
| actor_address | VARBINARY(16) (packed IPv4 or IPv6) | yes | NULL | confidential |
| action | VARCHAR(32) | no | | internal |
| target_type | VARCHAR(10) | yes | NULL | internal |
| target_id | BIGINT UNSIGNED | yes | NULL | internal |
| outcome | VARCHAR(8) | no | | internal |
| detail | VARCHAR(255), collation `utf8mb4_bin` | yes | NULL | internal |

Keys and constraints:

- PK `id`. No foreign keys (different schema, survives a restore of `tracker`, ADR-005, ADR-010).
- CHECK `ck_audit_actor_type`: `actor_type IN ('user','address','operator','system')`. `operator` is the fixed value for commands (ADR-010); `address` is a failed-login or throttle entry (SEC-047); `system` is for `account_lock`, written when the fifth failure locks an account (target the locked account), and for `restore_detected`, written when the SD-03 detector sets the restore flag (no target; the shape rule below already allows it).
- CHECK `ck_audit_actor_shape`: `(actor_type = 'user' AND actor_user_id IS NOT NULL AND actor_address IS NULL) OR (actor_type = 'address' AND actor_address IS NOT NULL AND actor_user_id IS NULL) OR (actor_type IN ('operator','system') AND actor_user_id IS NULL AND actor_address IS NULL)`.
- CHECK `ck_audit_address_only`: `(actor_type = 'address') = (action IN ('login_failure','throttle'))`: a client address is stored only on failed-login and throttle entries (ADR-010, SEC-067, SEC-048).
- CHECK `ck_audit_action`: `action IN (` `login_success`, `recovery_code_used`, `login_failure`, `account_lock`, `throttle`, `password_change`, `mfa_enrol`, `sessions_end_others`, `user_create`, `role_change`, `user_disable`, `user_enable`, `account_unlock`, `password_reset`, `mfa_reset`, `anonymise`, `item_create`, `item_edit`, `status_change`, `priority_change`, `rank_change`, `assignee_change`, `access_denied`, `attachment_upload`, `attachment_remove`, `first_admin_create`, `mfa_reset_operator`, `restore_begin`, `restore_post`, `restore_detected`, `totp_key_rotate` `)`. This is the fixed list of the software design plus `totp_key_rotate` (API-037 needs an audit entry and the list had no code for it) and `restore_detected` (the SD-03 detector; actor type `system`, no target), both added in `software-design.md` (Design issues 13 and 14) and listed in Design issues 6. A new code needs a migration; that is intended (SEC-046).
- CHECK `ck_audit_target_type`: `target_type IS NULL OR target_type IN ('user','item','attachment')`; CHECK `ck_audit_target_pair`: `(target_type IS NULL) = (target_id IS NULL)`.
- CHECK `ck_audit_outcome`: `outcome IN ('success','refused')`.
- CHECK `ck_audit_detail`: `detail IS NULL OR (detail REGEXP '^[a-z_]+(,[a-z_]+)*$' AND detail NOT REGEXP '[[:cntrl:]]')`: the column can hold only lower-case names separated by commas (the changed field names of SEC-099, or `recovery`), so no free text, title, description or login name can be stored (SEC-048, SD-01). The `NOT REGEXP '[[:cntrl:]]'` term refuses a trailing newline, which the PCRE `$` of MariaDB 11.4 would accept (DC-012). The column uses collation `utf8mb4_bin`, so `[a-z]` is case-sensitive (under a case-insensitive collation MariaDB would let upper-case letters match). MOD-009 additionally checks each name against the field allowlist.
- INDEX `ix_audit_time` on `(occurred_at)`: the viewer by date range newest first (REQ-046), the 365-day delete (SEC-050), `post_restore` listing events newer than the backup time. INDEX `ix_audit_action_time` on `(action, occurred_at)`: the viewer filter by action code.
- Append-only is enforced by grants: `app` has INSERT and SELECT only (SEC-049); only `audit_retention` can DELETE (SEC-069). Nobody has UPDATE except `migrate` and `root`.

### DAT-008 `session` (`tracker_ops`, MOD-003)

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| session_key | VARCHAR(40) | no | | secret |
| session_data | LONGTEXT (Django signed payload, holds the CSRF secret, `CSRF_USE_SESSIONS`) | no | | secret |
| expire_date | DATETIME(6) | no | | internal |
| user_id | INT UNSIGNED (no FK) | yes | NULL | internal |
| created_at | DATETIME(6) | no | now | internal |
| rate_minute | INT UNSIGNED (minute number since epoch of the current bucket) | no | 0 | internal |
| rate_count | SMALLINT UNSIGNED | no | 0 | internal |

Keys and constraints:

- PK `session_key` (Django 32 characters, more than 128 bits, SEC-077).
- INDEX `ix_session_expire` on `expire_date`: expiry check and the daily prune (SEC-016). INDEX `ix_session_user` on `user_id`: `revoke_all` and `revoke_others` (SEC-020, SEC-021, SEC-080, REQ-071).
- `created_at` carries the 12-hour absolute limit (SEC-017). `user_id` is NULL for the short-lived login-page sessions (15 minutes, SD-04).
- `rate_minute` and `rate_count` are real columns that hold the 300 requests a minute counter (SEC-045, ADR-013). They are written only by `RateLimitMiddleware` with one single-statement `UPDATE session SET rate_count = IF(rate_minute = :m, rate_count + 1, 1), rate_minute = :m WHERE session_key = :k`, in autocommit, outside the view transaction and outside the session payload save (DC-019). `SessionStore.save()` writes `session_data`, `expire_date` and `user_id` only and never these two columns, so a concurrent payload save cannot overwrite an increment. The statement needs only UPDATE on the table, which `app` has.
- No address is stored on a session.
- The payload holds no single-use token: `form_token` and `confirm_token` live in `action_token` (DAT-014), because a session payload is loaded at request start and saved after the view (last writer wins) and cannot give an atomic consume (DC-001).
- Lives in `tracker_ops`, so a restore of `tracker` brings back no revoked session (SEC-085, ADR-003).

### DAT-009 `pending_login` (`tracker_ops`, MOD-004)

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| token_hash | BINARY(32) (SHA-256 of the random token held in the pending cookie value) | no | | secret |
| user_id | INT UNSIGNED (no FK) | no | | internal |
| created_at | DATETIME(6) | no | now | internal |
| expires_at | DATETIME(6) | no | | internal |

Keys and constraints:

- PK `token_hash`. CHECK `ck_pending_window`: `expires_at > created_at`. INDEX `ix_pending_expires` on `expires_at`; INDEX `ix_pending_user` on `user_id` (deleted on success, on password change and reset).
- Expiry is 5 minutes (app sets it); the row grants no privileges (API-004). Only the hash of the token is stored.

### DAT-010 `login_failure` (`tracker_ops`, MOD-004)

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| id | BIGINT UNSIGNED AUTO_INCREMENT | no | | internal |
| address | VARBINARY(16) | no | | confidential |
| user_id | INT UNSIGNED (no FK) | yes | NULL | internal |
| failed_at | DATETIME(6) | no | now | internal |

Keys and constraints:

- PK `id`. CHECK `ck_failure_address`: `LENGTH(address) IN (4,16)`.
- INDEX `ix_failure_addr_time` on `(address, failed_at)`: the count of failures in the last 5 minutes, checked before any hashing (SEC-005). INDEX `ix_failure_time` on `failed_at` for the prune.
- Wrong password, wrong TOTP code and wrong recovery code each add one row (SEC-070). The submitted login name is never stored (SEC-047).

### DAT-011 `login_throttle` (`tracker_ops`, MOD-004)

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| address | VARBINARY(16) | no | | confidential |
| blocked_until | DATETIME(6) | no | | internal |
| audit_logged_at | DATETIME(6) | yes | NULL | internal |

Keys and constraints:

- PK `address`. CHECK `ck_throttle_address`: `LENGTH(address) IN (4,16)`. INDEX `ix_throttle_until` on `blocked_until`.
- Holds the 15-minute block that starts when the tenth failure in 5 minutes is reached (SEC-005: counting rows in `login_failure` alone would end the block after 5 minutes). `audit_logged_at` makes the `throttle` audit entry once per address per window (ADR-010).

### DAT-012 `ops_state` (`tracker_ops`, MOD-011)

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| name | VARCHAR(40) | no | | internal |
| value | VARCHAR(255) | no | | internal |
| updated_at | DATETIME(6), `ON UPDATE now` | no | now | internal |

As for `user_account.updated_at`, the `ON UPDATE` is set by `RunSQL` in `opsmgmt.0001_initial` and the ORM field must not be `auto_now` (DC-020).

Keys and constraints:

- PK `name`. CHECK `ck_state_name`: `name IN ('restore_state','restore_reason','max_updated_seen','ledger_review')`.
- CHECK `ck_state_value` (values per name, `RunSQL`, DC-013): `(name = 'restore_state' AND value IN ('clear','pending')) OR (name = 'restore_reason' AND value IN ('none','manual','detected')) OR (name = 'ledger_review' AND value IN ('reviewed','unreviewed')) OR (name = 'max_updated_seen' AND CHAR_LENGTH(value) = 26 AND value NOT REGEXP '[^0-9 :.-]')`. The last term is a timestamp text `YYYY-MM-DD HH:MM:SS.ffffff` (UTC); the negated class has no `$` anchor, so a trailing newline is refused (DC-012).
- `restore_state` holds `clear` or `pending`; `restore_reason` holds `none` (state clear), `manual` (`begin_restore`), `detected` (SD-03); the ledger case (a ledger line for a non-anonymised account, SEC-093) is not a `restore_reason` and sets `ledger_review` = `unreviewed`; `ledger_review` holds `reviewed` or `unreviewed` (the review gate MOD-010 writes and MOD-001 reads); `max_updated_seen` holds the highest `updated_at` seen in `tracker` (SD-03).
- **Absent rows (DC-013).** `maint` can delete rows in this schema and a lost `tracker_ops` volume loses all of them, so each name has a defined result when its row is absent:
  - `restore_state` absent: the gate answers 503 (fail closed, as before).
  - `ledger_review` absent: counts as `unreviewed`, the gate answers 503 (fail closed, MOD-001), and so does any value other than `reviewed`.
  - `restore_reason` absent: counts as `unknown` and the gate answers 503 (fail closed, as MOD-001 and MOD-011 do for any missing gate row); the WARNING log line and the `post_restore` output print `unknown`. A deleted row therefore never lets the gate open or hides that something is wrong.
  - `max_updated_seen` absent: it is not a gate input. `restore_detector.check()` inserts it on the first check with the computed `GREATEST(MAX(item.updated_at), MAX(user_account.updated_at))` and flags nothing, but only when `restore_state` is present and `clear` (an absent `restore_state` already closes the gate, and `post_restore` writes the baseline). If both maxima are NULL (no accounts or items yet) nothing is stored and the next check retries. The insert is written with a WARNING log line, so a deleted baseline is visible. Known limit: a row deleted by `maint` immediately before a restore lets the detector take the restored (older) maximum as the new baseline; the other controls (the `begin_restore` runbook, the backup-age warning) still apply, and a `maint` compromise cannot also run the restore, which needs `root` (accepted, see Design issues 13).
  - The migration seeds `restore_state` = `clear`, `restore_reason` = `none` and `ledger_review` = `reviewed` (Seed data), so a fresh install opens the gate; it does not seed `max_updated_seen`.
- Not backed up and not restored (ADR-005): that is what lets it detect an older `tracker`.

### DAT-014 `action_token` (`tracker_ops`, MOD-003)

Single-use tokens of the Admin forms (`form_token` of API-023, `confirm_token` of API-047). Consumption is one atomic `DELETE` (DC-001).

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| token_hash | CHAR(64), charset `ascii`, collation `ascii_bin` (SHA-256 of the 128-bit token, hex) | no | | secret |
| user_id | INT UNSIGNED (the Admin, no FK) | no | | internal |
| purpose | VARCHAR(14) | no | | internal |
| target_id | INT UNSIGNED (the account the action applies to, no FK) | yes | NULL | internal |
| created_at | DATETIME(6) | no | now | internal |
| expires_at | DATETIME(6) (issue time plus 5 minutes, set by the app) | no | | internal |

Keys and constraints:

- PK `token_hash`: the consume is a primary-key lookup, and the row lock it takes makes the second of two concurrent POSTs wait and then delete nothing. Only the hash is stored, never the token.
- UNIQUE `uq_token_user_purpose` on `(user_id, purpose)`: a new issue replaces the old row (`issue_token` deletes then inserts), so one Admin holds at most one live token per purpose.
- CHECK `ck_token_hash`: `CHAR_LENGTH(token_hash) = 64 AND token_hash NOT REGEXP '[^0-9a-f]'` (lower-case hex only; no `$` anchor, so no trailing-newline gap, DC-012).
- CHECK `ck_token_purpose`: `purpose IN ('new_user','disable','reset-password','reset-mfa','anonymise')`.
- CHECK `ck_token_target`: `(purpose = 'new_user') = (target_id IS NULL)`: `new_user` has no target, every other purpose must name one.
- CHECK `ck_token_window`: `expires_at > created_at`.
- INDEX `ix_token_expires` on `expires_at`: `prune_ops` deletes expired rows.
- Consume statement (MOD-003): `DELETE FROM action_token WHERE token_hash = ? AND user_id = ? AND purpose = ? AND target_id <=> ? AND expires_at > CURRENT_TIMESTAMP(6)`, exactly one affected row or `ConflictError`, inside the action's transaction (a rollback restores the row). It needs DELETE and SELECT on the table.
- No FK to `user_account`: different schema, so a restore of `tracker` never fails on it (ADR-005, ADR-009). Not backed up.

### DAT-015 `upload_attempt` (`tracker_ops`, MOD-007)

One row per authorised upload attempt, refused ones included (DC-009). API-018 is `non_atomic_requests` (DC-015), so the row is inserted outside any atomic block and is committed at once; a later refusal or exception cannot roll it back. It is not written inside `ATOMIC_REQUESTS`, where a refusal that raises would remove it.

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| id | BIGINT UNSIGNED AUTO_INCREMENT | no | | internal |
| user_id | INT UNSIGNED (no FK) | no | | confidential |
| attempted_at | DATETIME(6) (UTC) | no | now | confidential |

Keys and constraints:

- PK `id`. INDEX `ix_upload_user_time` on `(user_id, attempted_at)`: the count of attempts of one user in the last hour (SEC-045, 30 an hour; more than 30 answers 429 before the body is read). INDEX `ix_upload_time` on `attempted_at`: the prune.
- No FK (different schema). No file name, size, outcome or address is stored: only who and when. Not backed up.
- Classification is confidential because a user ID with a time is personal data (as `attachment.uploaded_by_id` and `uploaded_at`).

### DAT-013 `django_migrations` (`tracker`, Django)

| Column | Type | Null | Default | Class |
| --- | --- | --- | --- | --- |
| id | BIGINT AUTO_INCREMENT | no | | internal |
| app | VARCHAR(255) | no | | internal |
| name | VARCHAR(255) | no | | internal |
| applied | DATETIME(6) | no | | internal |

- Standard Django table, PK `id`. It records the migrations of all three schemas and lives in `tracker` (the default connection). It is written only by the `migrate` account (the runtime `app` account is not meant to run migrations, ADR-005); `app` still has the schema-wide DML rights, which Django does not use on it. The framework tables `django_content_type` and `auth_permission` that `contrib.auth` creates are listed under Design issues 8; they hold no application data.

## Retention and deletion

| Data | Class | Kept | Removal or anonymisation |
| --- | --- | --- | --- |
| `user_account.login_name`, `display_name` | confidential | While the account exists, indefinitely (the account row is never deleted) | Anonymisation of a disabled account (REQ-043): both replaced by "Anonymised user N" in one transaction (ADR-010); `ck_user_login_name` and `ck_user_anonymised` hold the end state |
| `user_account.password_hash`, `temp_password_expires_at`, `must_change_password` | secret | Hash while the account is active; the temporary hash for at most 24 hours before it is replaced by the first password change (REQ-064) | Hash set NULL on anonymisation; replaced on password change or reset; an expired temporary password is refused at login (the row stays until replaced) |
| `user_account.totp_secret_enc`, `totp_pending_enc`, `last_totp_step` | secret | While MFA is enrolled; the pending secret until confirmed or replaced | Set NULL on anonymisation, MFA reset by the Admin (API-028) or the operator (API-034); re-encrypted by `rotate_totp_keys` |
| `user_account.role`, `is_enabled`, `anonymised`, counters, `created_at`, `updated_at` | internal | Indefinitely (role kept on anonymisation, security table) | Not removed |
| `recovery_code.*` | secret | Until used up or replaced | Rows deleted on anonymisation, MFA reset, and when MFA is re-enrolled |
| `item.title`, `description`, `bug_*` | confidential | Indefinitely (user's answer; security table) | Not scrubbed automatically. An Admin edits them case by case through API-012; there is no item delete (SEC-062). Anonymisation does not rewrite them (ADR-010, A7) |
| `item.reporter_id`, `assignee_id`, `created_at`, `updated_at` | confidential | Indefinitely | Reference kept and points to the anonymised record (REQ-044) |
| `attachment` row (`uploaded_by_id`, `uploaded_at`, `removed_by_id`) | confidential | Indefinitely with the item | Not removed; removal marks `removed_at` and the file goes to the purge queue |
| Attachment files (volume, not a column) | internal | Indefinitely until removed | Removed attachments: file deleted by `purge_removed_attachments` 48 hours after queueing (SEC-062); older backup sets keep it for up to about 60 days (ADR-009, AD-15) |
| `attachment_purge_queue.*` | internal | 48 hours, then until the daily job runs | Row deleted after its file; cleared by `post_restore` |
| `audit_log.occurred_at`, `actor_user_id`, `actor_address`, `target_id`, `detail` | confidential | 365 days (SEC-050; item-change entries included, SD-01) | `prune_audit` deletes rows older than 365 days daily as `audit_retention`. Not rewritten on anonymisation (they hold IDs, no names); client addresses of failed logins stay the 365 days (accepted, ADR-010) |
| `session.*` | secret | 30 minutes idle, 12 hours absolute, 15 minutes for unauthenticated sessions | Expired rows deleted by `prune_ops`; deleted on logout, disable, password change or reset, MFA reset, anonymisation (SEC-020, SEC-021, SEC-076, SEC-080) |
| `pending_login.*` | secret | 5 minutes | Deleted on success; expired rows deleted by `prune_ops` |
| `action_token.token_hash` (and `user_id`, `purpose`, `target_id`, times) | secret | 5 minutes | Deleted by the consuming action (atomic `DELETE`), replaced when the same Admin issues a new token for the same purpose; expired rows deleted by `prune_ops` (an expired row is already refused by `expires_at > now()` in the consume) |
| `upload_attempt.user_id`, `attempted_at` | confidential | The counted window is 1 hour; rows older than 1 hour are deleted by `prune_ops` (**assumption**: it runs daily like the other prunes, so a row can stay up to about 25 hours; it is never counted after 1 hour) | Deleted by `prune_ops` as `maint`; the table is never backed up |
| `login_failure.address`, `failed_at` | confidential | 24 hours (**assumption**: the counted window is 5 minutes and the block 15 minutes; no source states a period, the access-log limit of 30 days, SEC-071, is the ceiling) | Deleted by `prune_ops` when older than 24 hours |
| `login_throttle.address`, `blocked_until` | confidential | Until 24 hours after `blocked_until` (**assumption**, as above) | Deleted by `prune_ops` |
| `ops_state.*` | internal | While in force | Rewritten by the commands; never holds personal data |
| Backups of `tracker` and `tracker_audit` (not a column) | all of the above except `tracker_ops` | 30 days (SEC-066, AD-02) | Removed by the backup job. Anonymised data may therefore stay in an older backup for up to 30 days; the ledger re-applies anonymisations after a restore (SEC-058, SEC-081). Audit rows deleted after 365 days can remain in a backup for up to 30 days more. `tracker_ops` is never backed up |

## Database accounts

Accounts, secrets and the init script follow ADR-005; MOD-015 creates them in `db/init/*.sh`. All grants are schema-level, no account has `GRANT OPTION`, `SUPER`, `FILE`, `PROCESS`, `RELOAD` or any global privilege. Hosts are limited to the `backend` subnet of the compose file (**assumption**: the exact subnet is set in MOD-015).

| Account | Used by | `tracker` | `tracker_audit` | `tracker_ops` |
| --- | --- | --- | --- | --- |
| `app` | web app and operator commands (MOD-001 to MOD-011) | SELECT, INSERT, UPDATE, DELETE | SELECT, INSERT | SELECT, INSERT, UPDATE, DELETE |
| `migrate` | one-shot migrate service | ALL PRIVILEGES (no GRANT OPTION) | ALL PRIVILEGES (no GRANT OPTION) | ALL PRIVILEGES (no GRANT OPTION) |
| `audit_retention` | maintenance, `prune_audit` | none | SELECT, DELETE | none |
| `maint` | maintenance, `prune_ops`, `purge_removed_attachments` | none | none | SELECT, DELETE |
| `backup` | backup job | SELECT, SHOW VIEW, TRIGGER, LOCK TABLES | SELECT, SHOW VIEW, TRIGGER, LOCK TABLES | none |
| `root` | restore and break-glass by the operator; secret mounted in `db` only | all | all | all |

Notes per account:

- `app` has no CREATE, ALTER, DROP, INDEX or REFERENCES, so it cannot change structure (SEC-053). On `tracker_audit` it has no UPDATE or DELETE (SEC-049). `SELECT ... FOR UPDATE` needs SELECT and UPDATE, which `app` has on `tracker`. The schema-level DELETE on `tracker` is wider than the code needs (no delete route for items, attachments or accounts); ADR-005 chose schema-level grants because MariaDB cannot subtract a table-level privilege. Accepted, noted in Design issues 9.
- `audit_retention` and `maint` cannot read the application tables: `maint` has nothing on `tracker`, `tracker_audit` has only its own account (SEC-069, SEC-095). `maint` has no INSERT or UPDATE, so it cannot forge or change any row (see Design issues 1 and 2 for what follows from this).
- New tables in `tracker_ops` (DC-001, DC-009). What the code needs, per table (the grants stay schema-level on `tracker_ops`, so the effective rights are the table above; the list is the part the code uses, and a test checks that no code path uses more):

  | Table | `app` needs | `maint` needs |
  | --- | --- | --- |
  | `action_token` (DAT-014) | INSERT, SELECT, DELETE (`issue_token` deletes then inserts; `consume_token` is a `DELETE` with a `WHERE`, which also reads) | DELETE (expired rows; the `WHERE expires_at < now()` also needs SELECT) |
  | `upload_attempt` (DAT-015) | INSERT, SELECT (insert the attempt, count the last hour) | DELETE (rows older than one hour; the `WHERE` needs SELECT) |

  Neither table needs UPDATE. Because MariaDB cannot subtract a table-level privilege from a schema-level grant (ADR-005, Design issues 9), `app` also holds UPDATE on them; no code uses it. `maint` has no INSERT or UPDATE on either table, so a compromised maintenance container cannot forge or replay a token or hide upload attempts, only delete rows (which at worst lets a user upload more, or voids a pending form, accepted).
- `backup` can read both backed-up schemas and cannot read `tracker_ops` (not backed up).
- Connection limits (**assumption**, to be confirmed by the operator): `app` MAX_USER_CONNECTIONS 30 (gunicorn 2 x 4 threads plus commands), `migrate`, `audit_retention`, `maint` and `backup` 2 each, so a runaway client cannot exhaust the server (NFR-004).
- Passwords come from the Docker secret files and are never in the repository, an image or a migration (SEC-051, SEC-078).

## Migrations

All migrations are Django migrations run by the `migrate` account at `docker compose up` (ADR-005). Reverse order is the reverse of the table. Every migration is reversible by Django's automatic reverse of `CreateModel` or by the reverse code named below. A reverse drops data, so before any upgrade the operator runs `backup run --on-demand` (API-042, ADR-009); the backup covers `tracker` and `tracker_audit`, and `tracker_ops` is disposable.

| Migration | Forward | Backward (rollback) | Data at risk |
| --- | --- | --- | --- |
| `contenttypes` and `auth` built-in migrations (as shipped with Django; assumption that `contrib.auth` is installed for `AbstractBaseUser`) | Create `django_content_type`, `auth_permission`, `django_migrations` | Django's own reverse (drops those tables) | None of ours; `django_migrations` content is rebuilt by a forward run |
| `accounts.0001_initial` | Create `user_account` (DAT-001) with its checks and indexes, and `recovery_code` (DAT-002). `ck_user_login_name` is added with `RunSQL` (reverse SQL: `ALTER TABLE ... DROP CONSTRAINT`) because Django cannot express the `REGEXP` check; the RunSQL notes in the file state that `$` in MariaDB 11.4 PCRE also matches before a final newline, so each pattern is paired with `NOT REGEXP '[[:cntrl:]]'` (DC-012). A second `RunSQL` (DC-020): `ALTER TABLE user_account MODIFY updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)`, because Django cannot express `ON UPDATE`; reverse SQL: `ALTER TABLE user_account MODIFY updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)`. The ORM field is not `auto_now` | `DeleteModel` in reverse order (drops `recovery_code`, then `user_account`) | All accounts, credentials, TOTP secrets and recovery codes. Cover: the pre-upgrade backup; the first Admin can be recreated with `create_first_admin` |
| `items.0001_initial` | Create `priority_level` (DAT-003) and `item` (DAT-004) with FKs, unique `(priority_id, level_rank)`, checks and indexes | Drops `item`, then `priority_level` | All items. Cover: the pre-upgrade backup (ADR-009) |
| `items.0002_seed_priority_levels` | Insert the four priority rows (Seed data) with `RunPython` | `RunPython` reverse deletes the four rows; this fails with the FK error if items still exist, which is correct because `0001` is not reversed first | None (reference data) |
| `attachments.0001_initial` | Create `attachment` (DAT-005) with FKs, unique `uuid`, checks and indexes (no `ix_attachment_uploader_time`, DC-009) | Drops `attachment` | All attachment metadata rows; the files stay in the volume and are covered by the attachment backup sets (ADR-009) |
| `audit.0001_initial` | Create `tracker_audit.audit_log` (DAT-007) with all checks, the action list including `restore_detected` and `totp_key_rotate` (`RunSQL` for the `REGEXP` check `ck_audit_detail`, with reverse SQL; the RunSQL notes state that the PCRE `$` of MariaDB 11.4 accepts a trailing newline, so the check carries `AND detail NOT REGEXP '[[:cntrl:]]'` and the column is `utf8mb4_bin`, DC-012) | Drops `audit_log` | The whole audit log within the 365-day window. Cover: the nightly dump of `tracker_audit` (30 days). Reverse in production needs the operator and a backup first |
| `attachments.0002_purge_queue` | Create `tracker_ops.attachment_purge_queue` (DAT-006) with the generated `purge_after` column (`RunSQL`, with reverse SQL) | Drops the table | Pending purge entries: the files stay on disk and are not purged (an orphan file, not a data loss); the entries are disposable (not restored) |
| `sessions_app.0001_initial` | Create `tracker_ops.session` (DAT-008) | Drops `session` | All sessions (users log in again); disposable |
| `accounts.0002_ops_login_tables` | Create `tracker_ops.pending_login`, `login_failure`, `login_throttle` (DAT-009 to DAT-011) | Drops the three tables | Throttle counters and pending logins; disposable (an attacker's counters reset, accepted) |
| `sessions_app.0002_action_token` | Create `tracker_ops.action_token` (DAT-014) with PK, unique `(user_id, purpose)`, checks and index; `ck_token_hash` is written in `RunSQL` with reverse SQL (the negated-class pattern has no trailing-newline gap, DC-012) | Drops `action_token` | Pending single-use tokens: open Admin forms fail with "already submitted" and are reissued by reloading the form; disposable |
| `attachments.0003_upload_attempt` | Create `tracker_ops.upload_attempt` (DAT-015) with PK and the two indexes | Drops `upload_attempt` | Attempt counts of the last hour (users could upload again at once, accepted); disposable |
| `opsmgmt.0001_initial` | Create `tracker_ops.ops_state` (DAT-012), add `ck_state_value` (`RunSQL`, reverse SQL; `restore_reason` allows only `none`, `manual`, `detected`), set `updated_at` with `RunSQL` (DC-020): `ALTER TABLE tracker_ops.ops_state MODIFY updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)`, reverse SQL: the same without `ON UPDATE` (the ORM field is not `auto_now`), and seed `restore_state` = `clear`, `restore_reason` = `none`, `ledger_review` = `reviewed` (`RunPython`) | Drops the table | The restore flag and the detector value. If a restore is pending while this is reversed, the gate is lost; the runbook forbids a downgrade while the flag is set. Disposable otherwise |

Rules for later migrations: no migration creates an account or credential (SEC-078); adding an audit action code needs a migration of `ck_audit_action`; migrations run only as the `migrate` account.

## Seed data

| Seeded | Where | Why |
| --- | --- | --- |
| `priority_level` rows 1 Critical, 2 High, 3 Medium, 4 Low | `items.0002_seed_priority_levels` | Value list for the foreign key and the per-level lock rows (ADR-004, software-design issue 6). Not credentials |
| `ops_state` row `restore_state` = `clear` | `opsmgmt.0001_initial` | Makes the restore gate fail closed: a missing row means "pending" (Design issues 2). Not credentials |
| `ops_state` row `restore_reason` = `none` | `opsmgmt.0001_initial` | A missing row closes the gate (DC-013), so a fresh install needs it present. Not credentials |
| `ops_state` row `ledger_review` = `reviewed` | `opsmgmt.0001_initial` | A missing row counts as unreviewed and closes the gate (DC-013); a fresh install has no ledger lines, so `reviewed` is the true state. Not credentials |

Not seeded: `ops_state.max_updated_seen` (the first detector check inserts it, DAT-012; a fresh database has no rows to take a maximum from), and nothing in `action_token` or `upload_attempt`.

Nothing is seeded that creates an account, a role, a password or a key. The first Admin is made by `create_first_admin` (API-033), never by a migration or fixture; a test searches the repository for this (SEC-078). No fixture ships with the product.

## Design issues

Items the data model cannot give as written, or that the data design needed to add. Numbers 1, 2, 3, 4 and 6 are **resolved** by the software designer in `software-design.md` (Design issues 13 and 14); they are kept below as the record. This file does not change `software-design.md`.

1. **Resolved (software-design.md, Design issues 13 and 14).** **SD-03 restore detector cannot run in `prune_ops`.** `software-design.md` says "the app and `prune_ops` store the highest `updated_at` seen in `tracker` into `tracker_ops`". The `maint` account has no rights on `tracker` and only SELECT, DELETE on `tracker_ops` (ADR-005, SEC-095), so it can neither read the maximum nor write `ops_state`. The detector must live in the app only (at start-up and every five minutes, in `RestoreGateMiddleware` or a start-up check in MOD-001 and MOD-011). The data design supports it with `ops_state.max_updated_seen`. Two limits for MOD-011: (a) the maximum must be `GREATEST(MAX(item.updated_at), MAX(user_account.updated_at))`; the data design added `user_account.updated_at` (and an index) because a restore that only loses account changes (role, disable, MFA) would otherwise go unseen; (b) a restore backing up to a day on which nothing had changed is not detectable, which is harmless.
2. **Resolved (software-design.md, Design issues 13 and 14).** **Restore flag could be deleted by `maint`.** `ops_state` sits in `tracker_ops`, where `maint` has DELETE (schema-level grants, ADR-005). A compromised maintenance container could delete the `restore_pending` row and open the gate. The data design makes the flag fail closed: the row `restore_state` is seeded as `clear` and MOD-001/MOD-011 must treat a missing row or any value other than `clear` as 503. Fresh installs work because the migration seeds the row; a lost `tracker_ops` volume yields 503 until `post_restore` is run, which is the right reaction after a possible restore. This needs a line in MOD-001 and MOD-011.
3. **Resolved (software-design.md, Design issues 13 and 14).** **Tables the software design implies but does not name.** The data design adds `priority_level` (the per-level lock of software-design issue 6, DAT-003), `login_throttle` (SEC-005 needs the 15-minute block as state; counting `login_failure` rows only ends the block after 5 minutes, DAT-011), `pending_login` (DAT-009), `ops_state` (DAT-012) and the rate columns `rate_minute` and `rate_count` on `session` (DAT-008). MOD-003, MOD-004, MOD-006 and MOD-011 should name these models. The rank service must lock the `priority_level` row of the level (both levels, in ascending `id` order, on a priority change) before any rank write, to avoid deadlock between two crossing changes.
4. **Resolved (software-design.md, Design issues 13 and 14).** **Attachment limit of 5 and item rank gap-freeness are not database constraints.** A CHECK cannot count other rows. MOD-007 must take `SELECT ... FOR UPDATE` on the item row before counting not-removed attachments; MOD-006 must keep ranks 1 to n in the ADR-004 transaction. The unique `(priority_id, level_rank)` guarantees uniqueness only. Tests (phase 4) must cover concurrent uploads and a forced-failure rank run.
5. **Last-enabled-Admin guard (REQ-038) is code only.** A trigger would not make two concurrent changes of two different Admins safe and ADR-004 rejected triggers; MOD-005's `FOR UPDATE` on the enabled Admin rows (index `ix_user_role_enabled`) is the control.
6. **Resolved (software-design.md, Design issues 13 and 14).** **Audit action codes.** `totp_key_rotate` is in the code list because API-037 requires an audit entry. `restore_detected` is in the list for the SD-03 detector: actor type `system`, no target. `account_lock` has actor type `system` with the target the locked account, which keeps client addresses to the two entry kinds ADR-010 allows. MOD-009 `ACTION_CODES` and MOD-011 carry the same codes. Both codes are in `audit.0001_initial`.
7. **Session keys are stored in clear (decided by the software designer, software-design.md Design issues 13 and 14).** Django's database session backend stores `session_key` as is (ADR-003). Anyone with read access to `tracker_ops` could hijack a live session, but such a reader already acts as the `app` account, so hashing would add little. The software designer chose not to hash session keys and to keep the `pending_login` token hashed (`token_hash` as designed). No change to the data design.
8. **Framework tables.** If `django.contrib.auth` is installed, Django creates `django_content_type`, `auth_permission`, and (only with `PermissionsMixin`) group and user-permission tables. MOD-004 should use `AbstractBaseUser` without `PermissionsMixin` and drop `last_login` (set the field to `None`), so no unused permission tables and no personal last-login date exist (SEC-059). Policy is in MOD-002, not Django permissions.
9. **Wider rights than needed.** `app` has DELETE on all `tracker` tables and UPDATE and DELETE on `tracker_ops`; ADR-005 chose this. The protection for items, attachments and accounts is the absence of any delete code and the `RESTRICT` foreign keys, not the grant. Accepted; a table-level revoke is not possible in MariaDB.
10. **Backup holds data the live system removed.** Anonymised accounts and audit rows older than 365 days can survive in `tracker` and `tracker_audit` backups for 30 days, and removed attachments for up to about 60 days (ADR-009, AD-15). This is within the stated retention and the ledger re-applies anonymisations after a restore; recorded so the privacy note does not claim immediate erasure.
11. **UUID storage.** `attachment.uuid` and `attachment_purge_queue.attachment_uuid` use the native `UUID` type of MariaDB 11.4 (Django 5 `UUIDField`). The path pattern `<aa>/<uuid4>.<ext>` check in MOD-013 then runs on the canonical text form, with `aa` the first two hex characters.

12. **Follow-up pass checked (software-design.md Design issues 14 and 17).** `restore_detected` is in `ck_audit_action` and in `audit.0001_initial`; actor type `system` is in `ck_audit_actor_type` and `ck_audit_actor_shape` (no user ID, no address, no target). The item-change events of SD-01 / SEC-099 use existing codes (`item_create`, `item_edit`, `status_change`, `priority_change`, `rank_change`, `assignee_change`) and the `detail` field-name list, so no column, constraint or migration changes. The 409 path (`ConflictMiddleware`: stale `version`, already submitted, used or expired confirmation token) writes no audit row: the `version` column and `ck_item_version` carry the stale check, and the single-use tokens are rows of `action_token` (DAT-014, consumed by an atomic `DELETE`; challenge round 1, DC-001). No other data change is needed for that pass.
13. **Challenge round 1 (DC-001, DC-009, DC-012, DC-013, DC-014).** Added `action_token` (DAT-014) and `upload_attempt` (DAT-015), dropped `ix_attachment_uploader_time`, added the control-character term to the `REGEXP` checks, added `ck_state_value` and the absent-row rules of DAT-012. What this needs from the software design, for the software designer to apply (this file does not change `software-design.md`): (a) MOD-011 `post_restore` sets `restore_reason` = `none` together with `restore_state` = `clear`, `begin_restore` and the detector set `manual` or `detected`, MOD-010 sets `ledger_review` to `reviewed` or `unreviewed` using exactly those two values; (b) MOD-001 treats an absent or unknown `restore_reason` or `ledger_review` as closing the gate and logs `unknown` as the reason; (c) `restore_detector.check()` inserts an absent `max_updated_seen` only when `restore_state` is present and `clear`, skips the insert when both maxima are NULL, stores the timestamp as `YYYY-MM-DD HH:MM:SS.ffffff` UTC text and logs a WARNING line when it inserts; (d) `prune_ops` deletes `action_token` rows past `expires_at` and `upload_attempt` rows older than one hour; (e) the per-purpose `issue_token` replaces a live token (the unique key makes a second insert fail, so it deletes first, in one transaction). Consistency fix: `ledger` is removed from the allowed `restore_reason` values in `ck_state_value`, matching MOD-011 (`none`, `manual`, `detected`); the ledger case sets `ledger_review` = `unreviewed`, so (a) stands as written. Residual risk, accepted: a `maint` compromise can delete `max_updated_seen` just before a restore and so re-baseline the detector; closing it would need the detector to run in `tracker`-side code that `maint` cannot touch, which the account split already forbids.

14. **Challenge round 2 (DC-015, DC-019, DC-020).** (a) `upload_attempt` is written outside any atomic block (API-018 is `non_atomic_requests`), DAT-015. (b) `rate_minute` and `rate_count` are written by a separate single-statement `UPDATE` from `RateLimitMiddleware`, never by the session payload save, DAT-008. (c) `updated_at` of `user_account` and `ops_state` gets its `ON UPDATE` from `RunSQL`; the ORM field is not `auto_now`. (d) **Isolation level.** The app connection uses READ COMMITTED (MOD-001, DC-015), set per connection in the Django `DATABASES` options. MariaDB with statement-based binary logging refuses InnoDB writes under READ COMMITTED ("Binary logging not possible ... BINLOG_FORMAT = STATEMENT"). The data design does not enable binary logging: the `db` service sets no `log_bin`, backups are logical dumps (ADR-009) and there is no replica or point-in-time recovery, so the server default (off) applies. If an operator turns it on, `binlog_format` must be `ROW` or `MIXED`, never `STATEMENT`; MOD-015 should leave `log_bin` unset and say so in the `db` configuration. Under READ COMMITTED the unique key and FK checks and the `SELECT ... FOR UPDATE` lock-then-read rule (DC-015) are unchanged; the item ranks rely on the unique `(priority_id, level_rank)` and the `priority_level` lock, not on repeatable reads. `migrate` and the other accounts may keep the server default; only `app` is set.

Assumptions marked in this file (not user decisions): priority id order (Critical = 1), failure and throttle rows kept 24 hours, `system` as actor of `account_lock` (and `restore_detected`, as the software designer asked), `MAX_USER_CONNECTIONS` values, the account host pattern, and `contrib.auth` being installed, `prune_ops` running daily (upload attempt rows kept up to about 25 hours), the `ops_state` value sets (`none`, `reviewed`, `unreviewed`). No choice here needs a user decision.
