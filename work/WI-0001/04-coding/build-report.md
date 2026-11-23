# Build report

## Changes

INC-01 Project skeleton (done, CI run 45080635480 green):

- `pyproject.toml`: ruff, mypy (strict), pytest (markers `tc` and `db` registered, `--strict-markers`), coverage. Project config for MOD-001.
- `requirements.txt`, `src/requirements-dev.txt`: exact pins (Django 5.2.19 LTS, gunicorn 27.0.1, mysqlclient 2.3.2, whitenoise 6.12.0, transitive packages; dev tools ruff, mypy, pytest, pytest-django, pytest-cov, bandit, pip-audit). Semgrep 1.186.0 is installed only in CI.
- `src/manage.py`, `src/tracker/__init__.py`: Django project `tracker` (MOD-001).
- `src/tracker/settings_base.py`, `settings.py`, `settings_test.py`, `settings_maint.py`: settings split; deploy settings of ADR-001, JSON logging, `ATOMIC_REQUESTS` (MOD-001). `settings_maint` has no `SECRET_KEY` and no app account (MOD-013 contract).
- `src/tracker/dbconfig.py`: app connection with `OPTIONS["isolation_level"] = "read committed"` (MOD-001, DAT-013, TC-340).
- `src/tracker/secretfile.py`: `*_FILE` secret reader that fails closed (MOD-001, ADR-007).
- `src/tracker/middleware.py`: `SecurityHeadersMiddleware` (CSP, nosniff, Referrer-Policy, X-Frame-Options set if absent, `no-store` when signed in) and `ConflictMiddleware` (MOD-001, SEC-034, SEC-073).
- `src/tracker/errors.py`, `templates/errors/*.html`: `ConflictError`, `conflict_messages`, handlers 400/403/404/409/429/500/503 with error ID, HTMX notice fragment with `X-Error-Fragment: 1`, 503 restore marker (MOD-001, SCR-016).
- Fix after CI run 45080395063: `is_htmx()` in `src/tracker/errors.py` no longer wraps the comparison in `bool()` (semgrep `python.django.security.nan-injection`). Removing `bool()` alone made mypy fail with `no-any-return`, so the header value is read into a `str | None` local and compared; no suppression comment.
- `src/tracker/healthz.py`, `wsgi.py`, `urls.py`: outermost `/healthz` wrapper (API-001); handler wiring.
- `src/tracker/jsonlog.py`: `JsonFormatter`, `RedactFilter` (MOD-001, SEC-035).
- `src/deploy/gunicorn.conf.py`: gthread 2x4, access log off, proxy-only forwarded IPs (MOD-001).
- `src/static_client/` (templates `base.html`, `static/css/app.css`, `static/js/app.js`, vendored `htmx.min.js` 2.0.11 and `bootstrap.min.css` 5.3.9, licences, `VENDORED.txt`): base template, static layout, theme, the one external script (MOD-016, API-002).
- `.github/workflows/ci.yml`: Python 3.13, `mariadb:11.4` service, ruff, format, mypy, pytest with coverage, deploy check, bandit, pip-audit, semgrep, syft SBOM, gitleaks; actions pinned by commit SHA; `permissions: contents: read`; no secrets; syft and gitleaks pinned by version and sha256.
- `src/.gitignore`, `tests/.gitignore`: ignore bytecode, coverage and `staticfiles/`.
- Tests: `tests/test_wcag_contrast.py` (TC-208), `tests/test_database_isolation.py` (TC-340, `db`, CI only), and untagged smoke tests `test_settings_smoke.py`, `test_errors_and_headers.py`, `test_jsonlog_and_secretfile.py`.

INC-02 Sessions, action tokens, audit writer, policy (in progress, CI result pending):

- `src/policy/rules.py`: pure `can(user, action, item=None, attachment=None)`, `allowed_transition()`, `editable_fields()`, `ACTIONS`, the status-transition table, the edit-rights and attachment-rights tables (MOD-002, SEC-024 to SEC-030, SEC-068).
- `src/policy/decorators.py`: `@policy(action, loader=None)` (401 or 302 login redirect through `safe_next`, loader 404 before `can()`, 403 marker for the audit entry) and `make_attachment_loader` (MOD-002, SEC-023, SEC-028).
- `src/policy/middleware.py`: `DenyByDefaultMiddleware` (an undeclared routed view answers 403 unless it is public) and `iter_views` for the enumeration test (MOD-002, SEC-023).
- `src/sessions_app/store.py`: `SessionStore` on `tracker_ops.session`; `save()` writes payload, expiry and `user_id` only; 15 minutes before login, 30 minutes sliding after (MOD-003, DAT-008, SEC-016, SEC-076, SEC-077).
- `src/sessions_app/middleware.py`: `AbsoluteTimeoutMiddleware` (12 h, SEC-017) and `RateLimitMiddleware` (300 a minute, one autocommit `UPDATE` outside the session save, then 429, SEC-045, DC-019).
- `src/sessions_app/service.py`: `begin_session` (cycle key, CSRF rotation, SEC-018), `revoke_all`, `revoke_others` (SEC-020, SEC-021, SEC-080).
- `src/sessions_app/tokens.py`: `issue_token` (delete then insert in one transaction) and `consume_token` (one `DELETE ... target_id <=> ? AND expires_at > now`, exactly one row or `ConflictError`) (MOD-003, DAT-014, DC-001, DC-016).
- `src/sessions_app/helpers.py`: `client_address` (ADR-013, SEC-067), `safe_next` (SD-06, SEC-031), `message_code` with the `reason` and `notice` allowlists, `pack_address` (MOD-003).
- `src/sessions_app/models.py`, `migrations/0001_initial.py`, `0002_action_token.py`: `Session` and `ActionToken` (DAT-008, DAT-014) with `ck_token_hash`, `ck_token_purpose`, `ck_token_target`, `ck_token_window`, unique `(user_id, purpose)`; all reversible.
- `src/audit/codes.py`, `writer.py`, `models.py`, `migrations/0001_initial.py`: `audit.record`, `audit.record_after_refusal`, `ACTION_CODES`, `AuditLog` and the `audit_log` table with every check of DAT-007 (MOD-009, SEC-046 to SEC-049, SEC-099).
- `src/tracker/settings_base.py`, `settings.py`: apps, middleware order, `SESSION_ENGINE`, `SESSION_COOKIE_AGE=1800`, `SESSION_SAVE_EVERY_REQUEST`, `CSRF_USE_SESSIONS`, `CSRF_FAILURE_VIEW`, `TRACKER_PROXY_ADDRESS`, `CSRF_TRUSTED_ORIGINS` (MOD-001, MOD-003).
- `src/tracker/errors.py`: `csrf_failure`; `handler403` writes `access_denied` through `record_after_refusal` after the transaction when `@policy` refused a signed-in user (RI-05).
- `pyproject.toml`: mypy `disallow_subclassing_any = false` for first-party modules that derive from Django classes.
- Tests: `tests/test_policy_matrix.py` (TC-074, TC-285, TC-286), `tests/test_safe_next_and_address.py` (TC-210, TC-212), `tests/test_ops_and_audit_constraints.py` (TC-292, TC-293; `db`, CI only); untagged extras `tests/test_policy_declarations_and_timeout.py` and `tests/test_sessions_tokens_audit_db.py` (`db`, CI only); `tests/conftest.py` creates and drops the `tracker_ops` and `tracker_audit` schemas around the test database. Guard (`tests/dbguard.py`, `tests/test_dbguard.py`): the fixture refuses with a clear message unless `TRACKER_TEST_DB_RESET=1` is set, whatever the host; a non-local `TEST_DB_HOST` is named in the refusal. `.github/workflows/ci.yml` sets the variable for the pytest step only.

INC-03 Accounts: login, logout, password, sessions (in progress, CI result pending):

- `requirements.txt`: `argon2-cffi==25.1.0`, `argon2-cffi-bindings==26.2.0`, `cffi==2.1.1`, `pycparser==3.12` (ADR-002; transitive packages pinned too).
- `src/accounts/models.py`: `User` on `user_account` (`AbstractBaseUser` only, `last_login = None`, column `password_hash` as field `password`, `updated_at` database-maintained and never written), `LoginFailure`, `LoginThrottle`, `AnonymousUser` (MOD-004, DAT-001, DAT-010, DAT-011, SEC-059).
- `src/accounts/migrations/0001_initial.py`, `0002_ops_login_tables.py`: reviewed `RunSQL` inside `SeparateDatabaseAndState`, every constraint and key of DAT-001, DAT-010 and DAT-011 (`ck_user_login_name` with the `[[:cntrl:]]` term, `ON UPDATE CURRENT_TIMESTAMP(6)`); reversible.
- `src/accounts/hashers.py`: `TrackerArgon2PasswordHasher`, 65,536 KiB, time 3, parallelism 1, the only entry of `PASSWORD_HASHERS` (SEC-003).
- `src/accounts/slots.py`: `hash_slot()`, two non-blocking `flock` slot files, busy raises `SlotsBusy` at once (SEC-088).
- `src/accounts/passwords.py`: NFKC, 12 to 128 length rule, `hash_password`, `verify_password` (one verification always, fixed dummy hash, hash upgrade on changed parameters), `BreachedPasswordValidator` on the range API (fixed host, `Add-Padding`, 3 s timeout, TLS verified, fails closed with `BreachCheckUnavailable`) (SEC-001, SEC-002, SEC-075, ADR-012).
- `src/accounts/backend.py`: `TrackerBackend.authenticate` (fixed order of checks, same work for unknown, locked, disabled, anonymised and expired-temporary accounts, lockout after 5 failures for 15 minutes, never extended, reset on success; refusal audit events `login_failure`, `account_lock`, `throttle`) (SEC-004, SEC-006, SEC-015).
- `src/accounts/throttle.py`: address failure rows, 10 in 5 minutes starts a 15-minute block, checked before any hashing, audited once per block (SEC-005, SEC-067).
- `src/accounts/views.py`, `forms.py`, `templates/accounts/login.html`, `password.html`: API-003 (password step, `safe_next`, session cycle through `begin_session`, `login_success` audit), API-005, API-006 (current password, length, breach check, new hash, other sessions revoked, key cycled, `password_change` audit, redirect with `pw_changed`), API-008 (`sessions_end_others` audit).
- `src/accounts/middleware.py`: `SessionUserMiddleware` (`request.user` read per request, session ended for a disabled or removed user) and `ForcedStateMiddleware` (must change password, then Admin enrolment, only those screens and logout) (SEC-008, REQ-040, REQ-049).
- `src/accounts/context.py`, `src/tracker/messages.py`, `src/static_client/templates/base.html`: `account_menu` and `notice` context processors, the fixed `msg.*` texts of INC-03, the account menu of SCR-005 and the notice text from the `notice` allowlist.
- `src/tracker/settings_base.py`, `urls.py`, `pyproject.toml`: app, middleware order (after the rate limiter), `AUTH_USER_MODEL`, `AUTHENTICATION_BACKENDS`, `PASSWORD_HASHERS`, `TRACKER_SLOT_DIR`, the four account routes, mypy override.
- Tests (all `db`, CI only, unless noted): `tests/test_accounts_login.py` (TC-001, TC-002, TC-003, TC-005, TC-274 and extras for lockout, throttle, slots, rotation, forced states), `tests/test_accounts_password.py` (TC-008, TC-038, TC-275 and extras), `tests/test_accounts_schema.py` (TC-291 and extras), `tests/test_accounts_units.py` (no TC, no database, runs locally), helpers `tests/accounts_support.py`, `tests/urls_accounts.py`, and `tests/conftest.py` (`clean_ops_tables`, `breach`, and an autouse guard so no test reaches the real breach service).

## Deviations

INC-01:

1. **No root `.gitignore`.** `code_paths` does not list it, so none was written. `src/.gitignore` and `tests/.gitignore` cover project artifacts. Needed at the root (not written): `.venv/` is covered by the venv's own `.gitignore`; `sbom.json`, local `secrets/` and any root `.coverage` are not. Coordinator or user: add `.gitignore` to `code_paths` or create it.
2. **Dev requirements at `src/requirements-dev.txt`**, not the root, because `code_paths` lists only `requirements.txt` at the root.
3. **`manage.py` at `src/manage.py`** (not in `code_paths` at the root). Run `python manage.py ...` from `src`.
4. **Vendored assets reduced.** Only HTMX and Bootstrap CSS are vendored now. SortableJS, Lucide icons with `LICENSE-lucide`, the `icon` tag, mascot and `bs-*.svg` files are added by the increments that first use them. The `data:` SVG overrides in `app.css` follow with them (design issue 19). The final `sourceMappingURL` comment line of `bootstrap.min.css` was removed (no map shipped); hash of the original is in `VENDORED.txt`.
5. **Not built in INC-01:** database accounts and init script (MOD-015, INC-14), `DenyByDefaultMiddleware` and sessions (INC-02), `RestoreGateMiddleware` (INC-13; the 503 handler already honours its marker), `hashed lockfile` (INC-14; exact pins only for now), `django-stubs` (not in the SBOM; mypy ignores Django's missing types).
6. **Module name `tracker.jsonlog`** instead of `logging.*` for `JsonFormatter` and `RedactFilter`, to avoid shadowing the standard library.
7. **Maintenance settings:** the design does not name the connections of `settings_maint`; assumed `default` = `maint` on `tracker_ops` and `audit` = `audit_retention` on `tracker_audit`. Refine in INC-12.
8. **CI test database account:** the CI service uses `root` with a throw-away password, because pytest-django must create `test_tracker`. TC-340 therefore checks the app connection's options, not the `app` account's grants.
9. `CsrfViewMiddleware` is installed now so `check --deploy` passes; `CSRF_USE_SESSIONS` and the session store follow in INC-02.
10. Local runs set `PYTHONDONTWRITEBYTECODE=1`.

INC-02:

1. **Tables are created by reviewed `RunSQL`**, wrapped in `SeparateDatabaseAndState` with the model in the migration state (`makemigrations --check` reports no changes), not by `CreateModel` plus `CheckConstraint`. Django cannot express `CHAR(64) CHARACTER SET ascii COLLATE ascii_bin` (it would emit an `ascii_bin` collation on a utf8mb4 column, which MariaDB refuses), `VARBINARY(16)` or the exact key layout. Every constraint name and expression is the one in DAT-007, DAT-008 and DAT-014. The DDL could not be run locally (no MariaDB, CD-01); the first run is the CI run.
2. **Schemas in tests.** `tracker_ops` and `tracker_audit` are fixed names, so `tests/conftest.py` drops and creates them as the test database account before the test database is built and drops them after. It runs only for `db` tests and must never point at a real server.
3. **`attachment.uploader_id`** (software design MOD-002, DC-007) is `uploaded_by_id` in DAT-005. The policy reads `uploaded_by_id`, so INC-10 must expose that attribute.
4. **`consume_token` has no conflict-code argument** in its design signature, so the code follows the purpose: `new_user` and `reset-password` give `already_submitted` (API-023, API-027); `disable`, `reset-mfa` and `anonymise` give `confirm_expired` (API-025, API-028, API-030), as the table `conflict_messages` assigns per endpoint. A new purpose needs a migration of `ck_token_purpose` and an entry in `PURPOSE_CONFLICT_CODES`.
5. **Rate counter** `UPDATE` uses `LEAST(rate_count + 1, 65535)` so a flood cannot overflow `SMALLINT UNSIGNED` (strict mode would raise a 500). Otherwise the statement is the one of DC-019.
6. **`session_key` collation** is `utf8mb4_bin` (the design gives none), so a cookie that differs only in case cannot match a row.
7. **Session payload keys** `uid` and `login_at`. The absolute limit reads `login_at` from the payload (design: "stored login time"), not `created_at`. A signed-in session without `login_at` is ended.
8. **`record_after_refusal` inside an atomic block** (the design calls it after the block ends) writes through a separate short-lived connection, so the row is committed even if the caller is still inside the transaction. Outside a block it uses the same connection, as designed. `record` uses a raw `INSERT` (naive UTC time) on the request connection.
9. **Audit detail allowlist** (`DETAIL_NAMES`): the design says MOD-009 checks names against "the field allowlist" without listing it. Used: `title`, `description`, `type`, `bug_steps`, `bug_expected`, `bug_actual` (the content columns of DAT-004) and `recovery`. INC-07 should confirm it.
10. **Message keys of the `reason` allowlist** (`msg.session_expired`, `msg.logged_out`, `msg.login_timeout`) are assumed by analogy with the notice table; only `msg.logged_out` is named in a test case (TC-003).
11. **New setting `TRACKER_PROXY_ADDRESS`** (environment variable; empty means trust no forwarded header). The design says "configured by setting" without a name. MOD-015 must set it to the fixed proxy address of the `edge` network. `CSRF_TRUSTED_ORIGINS` is the public host over https (SEC-022).
12. **`DenyByDefaultMiddleware`** exempts only the URL names `login`, `login_code`, `logout`, `static`, `healthz`. The forced-state screens are declared views (`change_own_password`, `enrol_mfa`), so they need no exemption. It is last in `MIDDLEWARE` because it needs the resolved view. No route exists yet, so TC-073 (security, phase 5) has nothing to enumerate; the enumeration helper and an extra test are in place.
13. **Policy semantics where the design is silent:** `set_priority`, `set_rank` and `set_assignee` need an item; `can(move_status, item)` is true when at least one move is allowed for the user; a user with `is_enabled` false or an unknown role has no rights; the `access_denied` target is the attachment if the loader found one, else the item.
14. **INC-01 test changed:** `tests/test_errors_and_headers.py` got an autouse fixture that removes `DenyByDefaultMiddleware`, because its smoke views carry no `@policy`. No assertion changed.
15. **Not built here:** user model, `request.user`, login and logout views (INC-03), `prune_ops` (INC-12; `SessionStore.clear_expired` exists), the Admin viewer (INC-12). The 15-minute login-page window is in the store; nothing uses it before INC-03.

INC-03:

1. **No `django.contrib.auth` in `INSTALLED_APPS`** (the design assumed it was installed, data design issue 8). `AbstractBaseUser` needs only the package, so no `auth_permission`, `auth_group` or content-type table exists; `AUTH_USER_MODEL` is `accounts.User`. The `contenttypes` and `auth` built-in migrations of the data design table are therefore not run. `AnonymousUser` is our own class because `django.contrib.auth.models` needs the app.
2. **Table DDL as in INC-02** (deviation 1 there): `RunSQL` inside `SeparateDatabaseAndState`. `updated_at` carries `ON UPDATE CURRENT_TIMESTAMP(6)` inside the `CREATE TABLE` instead of a separate `MODIFY` step; the column is the same.
3. **Migration split.** The data design puts `recovery_code` in `accounts.0001` and `pending_login` in `accounts.0002`. `recovery_code` (DAT-002) and `pending_login` (DAT-009) belong to INC-04, so `0001` creates `user_account` only and `0002` creates `login_failure` and `login_throttle`; INC-04 adds `0003` for the other two tables.
4. **Accounts with TOTP cannot sign in yet (fails closed).** The code step (`/login/code`, pending-login record, API-004) is INC-04. Until then a correct password of an account with TOTP answers the generic failure message, opens no session and no pending record, and leaves the failure counter alone. No account with TOTP can exist before INC-04 (no enrolment view, no `create_first_admin`), so nobody is locked out. INC-04 must replace this branch with the 302 to `/login/code`. For the same reason the counter reset on success is skipped for an account with TOTP and left to the code step (a known password must not clear the counter that guards the code).
5. **Lockout counter at the lock.** The design says 5 consecutive failures lock for 15 minutes. At the fifth failure the counter stays 5 and `locked_until` is set; failures while locked change nothing, so an attacker cannot extend a lock; the first failure after the lock has run out starts a new count from 0. A success resets both. An Admin unlock (INC-06) clears both.
6. **CD-05: a wrong current password at API-006 counts** like a failed login (account counter, lock after 5 for 15 minutes, address failure row and throttle, `login_failure` audit entry). A throttled address or a locked account is refused before any hashing with the existing API-006 refusal for a busy slot (429, `msg.too_many`); no new message. A successful change resets the counter and the lock. This adds to the design (user decision CD-05, replaces the earlier choice not to count). Tests: three `db` tests in `tests/test_accounts_password.py` (4 wrong then right; 5 wrong lock and refuse without verifying; the throttle counts them).
7. **`next` is lost for a user in a forced state.** After login the redirect goes to the validated `next`, and `ForcedStateMiddleware` then sends a user in a forced state to the password or enrolment screen; after the change the user lands on `/`.
8. **No echo of the login name** on a failed login page: the page must be identical for every failure (SEC-006), so the login form keeps nothing.
9. **Missing or over-long login fields** answer the generic failure message without hashing and without counting; a password longer than 128 characters is refused the same way.
10. **Request with no valid connection address** (`client_address` returns None) uses the fixed key `192.0.2.0` (RFC 5737 TEST-NET-1) for throttle rows and audit, so such requests share one limit instead of none.
11. **Hash upgrade** on changed parameters (ADR-002, "Django upgrades hashes on login") is done in the same slot as the verification and stored with one `UPDATE`; no TC covers it, one unit test does.
12. **Slot guard on Windows.** `hash_slot` uses `fcntl.flock` on Linux and `msvcrt.locking` on `win32`, so the guard's unit tests also run on the development PC. The container is Linux; the `win32` branch never runs there.
13. **Stand-in pages in tests.** The item list (`/` and `/items/`, INC-07) and the enrolment screen (INC-04) do not exist, so `tests/urls_accounts.py` adds declared stand-in views. TC-001 therefore checks "the next GET `/` returns 200" against a stand-in page, not "with the item list"; TC-003 and TC-005 use `/items/` the same way. In production the redirect to `/` after login answers 404 until INC-07, and the account menu link "Authenticator app" answers 404 until INC-04.
14. **TC-002 and the anonymous session.** The login page keeps the CSRF secret in a server-side session (`CSRF_USE_SESSIONS`, 15 minutes before login, SD-04), so a failed POST can leave an anonymous session row. The test asserts that no session row belongs to a user and that the cookie holds no user, which is the intent of "no authenticated cookie".
15. **Test housekeeping.** Django's flush after a transactional test skips the schema-qualified `tracker_ops` and `tracker_audit` tables, and refusal audit rows are written through a separate connection, so `tests/conftest.py` has a `clean_ops_tables` fixture that empties them around each account test. It runs as the test database account (root in CI, INC-01 deviation 8).
16. **`# nosemgrep` on two SHA-1 lines** (`src/accounts/passwords.py`, `tests/accounts_support.py`): the range API is keyed by SHA-1, a lookup key and not a credential hash. Added in advance; semgrep runs only in CI and is not yet confirmed for this increment.
17. **Not built here (later increments):** `recovery_code`, `pending_login`, TOTP, recovery codes, `/login/code`, enrolment (INC-04); `create_first_admin` and the Admin screens (INC-05, INC-06, INC-12); the `prune_ops` deletes for `login_failure` and `login_throttle` (INC-12, TC-327). The nav links of SCR-005 (Items, Capture item, Admin links) come with their screens.

INC-03 fixes after CI run 45246692899 (42 failed, 145 passed):

- **HTTPS test client.** `Client(**{"wsgi.url_scheme": "https"})` did not take effect, so 39 tests got `301` from `SECURE_SSL_REDIRECT` (and no Secure session cookie). `tests/accounts_support.py` now has `HttpsClient`, a `Client` subclass that sets `secure=True` on every request; `new_client` and `signed_in_client` use it. Production settings are untouched, no expected status or message changed; the CSRF tests already send `Origin: https://testserver`.
- **Schema tests.** MariaDB strict mode raises 1406 (data too long) before a CHECK runs. Removed the 65-character login name (`test_login_name_pattern_refuses_other_shapes`) and the 17-byte address (`test_address_columns_hold_four_or_sixteen_bytes`, both tables); the remaining values fit the column and violate the CHECK (2 characters, space, control character, 3, 5 and 15 bytes). The upper limits are tested separately through the 1406 refusal: `test_login_name_of_65_characters_is_refused_as_too_long` and `test_address_of_17_bytes_is_refused_as_too_long` (both tables) assert that error 1406 names the column and nothing is stored; the CHECK tests are unchanged.

## Tool results

Run by the skill with the profile's commands. Raw output is in `reports/`.

| Check | Command | Result | Report |
| --- | --- | --- | --- |
| Lint and format | (to be filled) | | |
| Types | | | |
| Unit and integration tests, coverage | | | |
| Django deploy checks | | | |
| SAST | | | |
| Dependencies (SCA) and SBOM | | | |
| Secrets | | | |
| Dockerfile | | | |

## Remaining findings

Two semgrep findings are suppressed as false positives (CI run 45246692899 and the run after it). Rule `python.django.security.django-no-csrf-token.django-no-csrf-token`, on the `<form>` line of `src/accounts/templates/accounts/login.html` and of `src/accounts/templates/accounts/password.html`. Both forms contain `{% csrf_token %}` on the next line; the generic-mode rule's ellipsis does not span the whole form. Each form carries `{# nosemgrep: python.django.security.django-no-csrf-token.django-no-csrf-token #}` on the `<form>` line itself, after the tag (in generic mode the marker must be on the first line of the match; a marker on the line above was ignored in CI run 45248395364, and the shortened ID `python.django.security.django-no-csrf-token` did not match because semgrep reports the name repeated, so the marker uses the full ID). The control is proved by `test_a_login_post_without_a_csrf_token_is_refused_and_changes_nothing` (`tests/test_accounts_login.py`: 403, no session, no failure count) and `test_a_password_post_without_a_csrf_token_is_refused_and_changes_nothing` (`tests/test_accounts_password.py`: 403, password unchanged), both with `enforce_csrf_checks=True` over the HTTPS client.
