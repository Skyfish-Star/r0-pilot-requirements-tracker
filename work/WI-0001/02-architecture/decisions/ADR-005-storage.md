# ADR-005: Storage: MariaDB schemas and accounts, attachment volume, ledger

- Status: accepted
- Date: 2026-11-22

## Context

SEC-044, SEC-049, SEC-053, SEC-069, SEC-039, SEC-062, SEC-081, NFR-010. Profile: MariaDB, Django migrations (all reversible), `mariadb-dump --single-transaction`.

## Decision

**MariaDB** official image, 11.4 LTS (pinned by digest), one container, data on named volume `dbdata`. Not published to the host; attached only to the internal network `backend` (`internal: true`, no route out) (SEC-044). Character set utf8mb4, `sql_mode` strict.

**Three schemas, six accounts** (all passwords from Docker secrets, ADR-007; corrects the earlier count, PF-013):

| Schema | Content |
| --- | --- |
| `tracker` | users, credentials, TOTP (encrypted), recovery-code hashes, items, attachment metadata |
| `tracker_audit` | table `audit_log` only |
| `tracker_ops` | operational, disposable data: sessions, login-failure and rate counters, the attachment-purge queue (uuids of removed attachments, not paths). Not backed up and not restored |

| Account | Used by | Rights |
| --- | --- | --- |
| `app` | web app, operator commands | `tracker.*` and `tracker_ops.*`: SELECT, INSERT, UPDATE, DELETE. `tracker_audit.*`: SELECT, INSERT only (SEC-049, SEC-053) |
| `migrate` | one-shot migrate service only | ALL on the three schemas, no GRANT, no global rights; secret mounted only in that service |
| `audit_retention` | maintenance job only | SELECT, DELETE on `tracker_audit.*` (SEC-069) |
| `maint` | maintenance job only (TM-013) | SELECT, DELETE on `tracker_ops.*`; nothing on `tracker` or `tracker_audit` (SEC-095) |
| `backup` | backup job only | SELECT, SHOW VIEW, TRIGGER, LOCK TABLES on `tracker` and `tracker_audit` |
| `root` | restore and break-glass by the operator | all; secret mounted in `db` only (read at first initialisation; rotation by `ALTER USER`), in no other service |

Schema-level grants are used (not table-level) so the migrate step needs no later grant step and table-level exceptions are not needed; the audit table sits in its own schema so the app account can be limited to INSERT and SELECT there, and the disposable tables sit in their own schema so the maintenance job never needs rights on `tracker`. Because sessions are in `tracker_ops`, a restore of `tracker` does not bring back revoked sessions (ADR-003, SEC-085). Accounts are created by a script in `/docker-entrypoint-initdb.d` that reads the secret files; all database passwords are mounted in `db` permanently, since Compose cannot make a secret "init only" (PF-013).

The audit model uses `db_table = 'tracker_audit`.`audit_log`'` on the same connection, so an action and its audit row commit or roll back together (ADR-004).

**Attachments.** Named volume `attachments`, mounted read-write only in the app (and the maintenance job for purge), read-only in the backup job. Layout `/data/attachments/<aa>/<uuid4>.<ext>`; never under the static or template paths; never served by the proxy (SEC-039). Directory owned by the app UID, group a dedicated attachment group, mode 0770 (app and maintenance get the group through `group_add`; backup reads it through the same group, read-only mount). Removal (REQ-034, REQ-053) marks the row removed and inserts the file path into the purge queue in `tracker_ops`; the file is unreachable at once because every read goes through the row. The maintenance job deletes the file 48 hours later, so a restore of last night's backup never points at a missing file, and older backups still hold it in an earlier set of the chain (ADR-009). A restore clears the queue (`post_restore`).
- A total quota and a free-space check bound the volume (SEC-092): uploads are refused at 12 GB of attachments (assumption, derived from the 50 GB backup quota and 30-day full sets, ADR-009, AD-15, AD-17; above the NFR-003 volume of 5 GB) or below 10 GB free on the volume (TM-011). The purge queue holds only the attachment uuid; maintenance builds the path itself, accepts only the `<aa>/<uuid4>.<ext>` pattern and refuses any path that resolves outside `/data/attachments` (TM-027, SEC-095).
- The rank uniqueness (ADR-004) and every state change run in one transaction.

**Anonymisation ledger (SEC-081).** Named volume `ledger` holds an append-only text file `anonymisations.jsonl` with lines `{"user_id": N, "date": "..."}` and nothing personal. It is written by the app **after** the anonymisation transaction commits (`transaction.on_commit`), so a failed commit never leaves a ledger line (TM-008). At start-up the app reconciles: an anonymised account missing from the ledger is appended; a ledger line naming an account that is not anonymised in the database holds the app in 503 until the operator reviews it with `post_restore` (ADR-009). Nothing from the ledger is ever applied without the operator's confirmation, and the audit log is not trusted as proof, because the `app` account can insert audit rows (TM-018, SEC-093). A forged line can therefore cause a stop until the operator reviews it, but cannot anonymise an account. It is mounted read-write only in the app and read-only in the backup job, never touched by a database restore, kept indefinitely (it is a few bytes a year; this exceeds the "at least backup retention" the requirement sets). A copy goes into every backup set so that losing only the ledger volume is also recoverable (ADR-009).

**Migrations.** Run by the `migrate` service at `docker compose up` before the app starts (`depends_on: condition: service_completed_successfully`). The profile requires every migration to be reversible; the runtime app account cannot run DDL.

## Options rejected

- One account for everything (Django default): app compromise could alter the audit log and drop tables (SEC-049, SEC-053).
- Table-level grants after each migration: extra step that can be forgotten, and MariaDB cannot subtract a table-level privilege from a schema-level one.
- Audit log in a file: harder to query for the Admin screen (REQ-046) and to protect from the app; the app can append to a file it can also truncate.
- Anonymisation record as a table in `tracker`: would be rolled back by a restore, defeating SEC-081.
- SQLite or PostgreSQL: not the profile.
- Attachments as BLOBs in MariaDB: backup and dump size, memory use at 5 GB (NFR-003).

## Consequences

- A restore of only the `tracker` schema (the normal case) leaves the audit schema and the ledger intact; a full rebuild restores both schemas from the backup and the ledger copy (ADR-009).
- Audit entries in the window between a backup and a restore of `tracker` are kept in `tracker_audit` but refer to changes that were rolled back; the runbook records this.
