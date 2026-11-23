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

(to be filled) Tool findings not fixed, each with the reason it is accepted (false positive, risk accepted at G3, fixed in a later phase). Write "None" if there are none.
