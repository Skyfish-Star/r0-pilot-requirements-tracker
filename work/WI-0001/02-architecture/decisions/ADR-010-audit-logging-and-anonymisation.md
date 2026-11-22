# ADR-010: Audit log, application logs and anonymisation

- Status: accepted
- Date: 2026-11-22

## Context

SEC-046 to SEC-050, SEC-061, SEC-065, SEC-069, SEC-071, SEC-060, SEC-081, REQ-043, REQ-044, REQ-046, REQ-067. Intake A7 and A9 left open: whether every download is logged, log retention, anonymisation details.

## Decision

**Audit log.** Table `tracker_audit.audit_log` (ADR-005): time (UTC), actor, action (fixed code list), target, outcome, plus the client address only on failed-login and throttle entries (SEC-047, SEC-067). Actor is the internal user ID; for a failed login the actor is the client address and the target the internal user ID if the account exists; for operator commands the actor is the fixed value `operator` (no per-person identity exists inside the container; this is a limit, see residual risks). The submitted login name is never stored (SEC-047, SEC-048).

- Written through one `audit.record()` function inside the request transaction (ADR-004). If the insert fails the action fails (fail closed).
- Events: exactly the SEC-046 list. Interpretations (decisions on A9 open points): "access denied" is recorded for **authenticated** users hitting a 403; unauthenticated requests redirected to login are not recorded (they would let anyone fill the log); throttle refusals are recorded once per address per window; **successful attachment downloads are not recorded**, only uploads, removals and denials.
- Append-only: the `app` account has INSERT and SELECT on the schema, no UPDATE or DELETE (SEC-049). Reading is Admin-only (SEC-027, REQ-046).
- Retention 365 days (SEC-050): the `maintenance` service runs `manage.py prune_audit` daily with the `audit_retention` account, the only identity with DELETE (SEC-069).
- No tamper-evident chaining in this release; a person with MariaDB root can alter entries (residual risk RR-02).
- An Admin can reset another Admin's password and MFA and then log in as that Admin; the audit entry names the resetting Admin as actor, but later actions appear under the impersonated identity. Accepted as residual risk RR-21 (TM-017); the operator command remains the path for the last Admin.

**Anonymisation (A7, SEC-060, SEC-061, SEC-081, REQ-043, REQ-044).** One transaction: requires a disabled, not yet anonymised account; replaces display name and login name with "Anonymised user N" (N is the internal ID, which also keeps case-insensitive login names unique), deletes password hash, TOTP secret, recovery code hashes and sessions; keeps role and the disabled flag; sets `anonymised=true` (REQ-047 then refuses re-enable); writes the audit entry with IDs only; after the commit appends the ledger line (ADR-005, SEC-093). Items keep their reporter and assignee foreign keys. Free text, screenshots and audit entries are not rewritten (A7); the audit log holds no names, so nothing in it needs rewriting except client addresses of failed logins, which stay for 365 days (accepted).

**Application and access logs (SEC-048, SEC-071).** Django logs JSON to stdout at WARNING and above with a filter that drops request bodies, query strings, cookies and headers, and a formatter that escapes control characters (log injection). The gunicorn access log is **disabled**, so the only access log with client addresses is the proxy's (ADR-008, 30 days). Docker's `json-file` driver for every service has `max-size` and `max-file` set, and container logs carry no client addresses or secrets.

## Options rejected

- Third-party audit packages (django-auditlog and similar): record model diffs including field contents, which SEC-048 forbids in logs.
- Audit log in the `tracker` schema with trigger protection: a restore would overwrite it, and the app account could still modify rows.
- Logging every download: rows grow with every page view of an item with thumbnails; low value for a closed team (UD-01 lets every logged-in user read everything).
- Hash-chained or externally shipped audit log: no requirement; disproportionate for the pilot; listed as residual risk.

## Consequences

- Audit rows contain only IDs, codes and addresses, so a leaked audit table reveals little, but addresses are personal data (kept 365 days, as stated in the baseline table).
