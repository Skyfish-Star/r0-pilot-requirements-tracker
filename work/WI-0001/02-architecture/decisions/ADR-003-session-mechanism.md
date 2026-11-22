# ADR-003: Session mechanism and CSRF

- Status: accepted
- Date: 2026-11-22

## Context

SEC-016 to SEC-022, SEC-076, SEC-077, SEC-080, SEC-073, REQ-002, REQ-057, REQ-071. Sessions must be revocable on the server (password change, disable, MFA reset, "log out other sessions").

## Decision

- Server-side sessions in MariaDB (`django.contrib.sessions` with a custom session model that adds a `user_id` and `created_at` column, so all sessions of one user can be found and deleted). The cookie holds only the random key (Django keys carry well over 128 bits; SEC-077).
- Cookie name `__Host-sessionid`, attributes `Secure; HttpOnly; SameSite=Lax; Path=/`, no Domain (SEC-019). Lax is chosen over Strict so that following a link to the tracker from another site keeps the user logged in; CSRF protection (below) covers state changes.
- Idle timeout: `SESSION_COOKIE_AGE=1800` with `SESSION_SAVE_EVERY_REQUEST=True` (sliding, SEC-016). Absolute timeout: the login time is stored in the session and a middleware refuses any request after 12 hours (SEC-017); expired rows are removed by the maintenance job (`clearsessions`).
- A new key is issued after the password step for users without MFA and after the code step for users with MFA (`cycle_key`, SEC-018). Logout deletes the row (SEC-076).
- Revocation: password change or reset, disable, and any MFA reset delete all session rows of that user (SEC-020, SEC-021, SEC-080); "log out other sessions" deletes all rows of the user except the current one (REQ-071).
- Expired session on a POST: the request is refused before the handler runs, nothing is saved, the login page is shown (REQ-057).
- CSRF: Django middleware with `CSRF_USE_SESSIONS=True` (token in the server-side session, not a second cookie), `CSRF_COOKIE_SAMESITE` unused, `CSRF_TRUSTED_ORIGINS` set to the one public origin; Origin and Referer are checked by Django on HTTPS (SEC-022).
- Rate limit of 300 requests a minute per session is counted in the session row (ADR-013).

## Options rejected

- Signed-cookie sessions: cannot be revoked server-side, which SEC-020, SEC-021 and SEC-080 need.
- JWT: same problem, more moving parts.
- Cache-only sessions (memory): lost on restart, not shared across workers.
- SameSite=Strict: breaks links from chat or e-mail into the tracker with a confusing login redirect; no security gain beyond CSRF tokens plus Lax.

## Consequences

- Session reads and writes add database load on every request (about 2 queries); acceptable at 20 concurrent users (NFR-002).
- Session rows live in the schema `tracker_ops`, which is neither backed up nor restored (ADR-005), so a restore of `tracker` cannot bring back revoked sessions; `post_restore` also deletes every session row (ADR-009, SEC-085, THR-042).
