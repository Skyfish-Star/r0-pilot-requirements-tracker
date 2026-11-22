# Build report

## Changes

INC-01 Project skeleton (in progress, CI result pending):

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
