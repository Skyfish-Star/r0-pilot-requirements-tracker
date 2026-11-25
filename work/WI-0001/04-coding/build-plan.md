# Build plan

Increments in build order. Each one is built, tested and checked before the next starts.
Only `unit` and `integration` test cases are automated in phase 4; the rest follow in phases 5 and 6.

Build environment (CD-01, CD-02): the development PC has no Docker, WSL or MariaDB. Tests that need MariaDB, and the Linux-only scans, run in GitHub Actions (`.github/workflows/ci.yml`, `mariadb:11.4` service) on the working branch after every increment. Locally a Python 3.13 `.venv` runs ruff, ruff format, mypy and the tests that need no database. The Needs column names the increment that must exist first and where the tests run.

| Increment | Design elements | Test cases | Needs | Status |
| --- | --- | --- | --- | --- |
| INC-01 Project skeleton | MOD-001 (settings, middleware, error pages, logging, gunicorn config, ConflictMiddleware); MOD-016 (base template, static layout, vendored assets); DAT-013; API-001; API-002 | 2: TC-208, TC-340 | nothing. TC-208 runs locally. TC-340 needs MariaDB (CI). The skeleton also gets untagged smoke tests (settings load from *_FILE secrets, `check --deploy` passes); they are extra and map to no TC. | done (CI run 45080635480 on dfbd447, 2026-11-23: 41 passed, all checks green) |
| INC-02 Sessions, action tokens, audit writer, policy | MOD-003; MOD-009 (writer, model); MOD-002; DAT-007; DAT-008; DAT-014 | 7: TC-074, TC-210, TC-212, TC-285, TC-286, TC-292, TC-293 | INC-01. TC-074, 210, 212, 285 and 286 run locally (no database). TC-292 and TC-293 need MariaDB (CI). | done (CI run 45242546475 on 2dc74e9, 2026-11-23: 113 passed, all checks green) |
| INC-03 Accounts: login, logout, password, sessions | MOD-004 (password side); API-003; API-005; API-006; API-008; DAT-001; DAT-010; DAT-011 | 9: TC-001, TC-002, TC-003, TC-005, TC-008, TC-038, TC-274, TC-275, TC-291 | INC-02. All need MariaDB (CI). | done (CI run 45249526142 on c786a5f, 2026-11-23: 194 passed, all checks green) |
| INC-04 Accounts: TOTP, recovery codes, enrolment | MOD-004 (MFA side); API-004; API-007; DAT-002; DAT-009 | 14: TC-018, TC-019, TC-020, TC-022, TC-025, TC-213, TC-214, TC-217, TC-251, TC-252, TC-253, TC-269, TC-324, TC-325 | INC-03. TC-213 and TC-214 run locally (pure functions). The rest need MariaDB (CI). | done (CI run 45342935105 on 456fe47, 2026-11-24: 254 passed, all checks green) |
| INC-05 Admin: user list, create, role | MOD-005 (list, create, role); API-022; API-023; API-024 | 14: TC-033, TC-034, TC-046, TC-055, TC-056, TC-127, TC-228, TC-229, TC-237, TC-260, TC-263, TC-268, TC-322, TC-334 | INC-04. All need MariaDB (CI). | done (CI run 45352537841 on e2e7e8e, 2026-11-24: 320 passed, all checks green) |
| INC-06 Admin: confirmation actions and anonymise | MOD-005 (disable, enable, password reset, MFA reset, unlock); MOD-010 (anonymise, ledger); API-025; API-026; API-027; API-028; API-029; API-030; API-047 | 20: TC-029, TC-035, TC-037, TC-043, TC-045, TC-048, TC-050, TC-128, TC-238, TC-239, TC-240, TC-241, TC-242, TC-243, TC-270, TC-281, TC-335, TC-336, TC-337, TC-338 | INC-05. All need MariaDB (CI). | done (CI run 45360159051 on 0f22927, 2026-11-24: 371 passed, all checks green) |
| INC-07 Items: capture, view, list, edit | MOD-006 (forms, capture, list, view, edit, version compare); API-009; API-010; API-011; API-012; DAT-003; DAT-004 | 22: TC-049, TC-069, TC-093, TC-094, TC-095, TC-096, TC-097, TC-098, TC-099, TC-101, TC-102, TC-103, TC-104, TC-105, TC-122, TC-123, TC-124, TC-125, TC-129, TC-130, TC-276, TC-277 | INC-06. All need MariaDB (CI). | done (CI run 45369423019 on 218bebe, 2026-11-24: 494 passed, all checks green) |
| INC-08 Items: status, priority, assignee | MOD-006 (status machine, priority, assignee); API-013; API-014; API-015 | 23: TC-044, TC-052, TC-053, TC-054, TC-106, TC-107, TC-115, TC-116, TC-117, TC-118, TC-119, TC-120, TC-121, TC-261, TC-262, TC-267, TC-278, TC-310, TC-311, TC-315, TC-345, TC-347, TC-348 | INC-07. All need MariaDB (CI). | done (CI run 45372510408 on ab20a4c, 2026-11-24: 599 passed, all checks green) |
| INC-09 Items: ranking | MOD-006 (rank service); API-016; API-017; DAT-003 (level lock row) | 14: TC-108, TC-110, TC-112, TC-113, TC-114, TC-126, TC-211, TC-264, TC-265, TC-266, TC-312, TC-313, TC-314, TC-339 | INC-08. TC-211 runs locally only if the rank service can be separated from the ORM; otherwise it needs MariaDB (CI). The rest need MariaDB (CI). | done (CI run 45379826531 on d4b3fa8, 2026-11-24: 689 passed, all checks green) |
| INC-10 Attachments: upload pipeline and image worker | MOD-007 (upload); MOD-008; API-018; API-044; DAT-005; DAT-006; DAT-015 | 21: TC-131, TC-132, TC-133, TC-136, TC-244, TC-245, TC-247, TC-248, TC-249, TC-254, TC-255, TC-256, TC-257, TC-258, TC-259, TC-279, TC-318, TC-329, TC-330, TC-331, TC-332 | INC-09. All need MariaDB (CI). The image worker itself can be run in the local .venv. | done (CI run 45484761968 on e2fa077, 2026-11-24: 825 passed, all checks green) |
| INC-11 Attachments: serve, remove, panel | MOD-007 (serve, remove); API-019; API-020; API-021 | 8: TC-100, TC-144, TC-145, TC-146, TC-280, TC-284, TC-333, TC-346 | INC-10. TC-284 runs locally (template rendering). The rest need MariaDB (CI). | done (CI run 45488628933 on f8ec60e, 2026-11-24: 892 passed, all checks green) |
| INC-12 Audit viewer, maintenance jobs, first operator commands | MOD-009 (viewer); MOD-011 (create_first_admin, reset_mfa, rotate_totp_keys); MOD-013; API-031; API-033; API-034; API-037; API-038; API-039; API-040; API-041 | 10: TC-057, TC-058, TC-059, TC-060, TC-246, TC-306, TC-307, TC-308, TC-326, TC-327 | INC-11. All need MariaDB (CI). | done (CI run 45497351040 on f3cf470, 2026-11-24: 1002 passed, all checks green) |
| INC-13 Ops state and restore | MOD-011 (restore state, detector, begin_restore, post_restore); MOD-010 (ledger reconcile); API-032; API-035; API-036; DAT-012 | 18: TC-172, TC-271, TC-273, TC-294, TC-295, TC-296, TC-297, TC-298, TC-299, TC-300, TC-301, TC-302, TC-303, TC-304, TC-305, TC-323, TC-343, TC-344 | INC-12. All need MariaDB (CI). | done (CI run 45559501762 on 2ef3960, 2026-11-25: 1079 passed, all checks green) |
| INC-14 Proxy, compose, Dockerfile, backup, deploy scripts | MOD-012; MOD-014; MOD-015; API-001 (container health check); API-042; API-043; API-045; API-046 | 3: TC-197, TC-202, TC-328 | INC-13. TC-328 needs MariaDB (CI). TC-197 and TC-202 need the compose stack: a CI job on the runner's Docker (cannot run locally, CD-01); see open question Q-02. | done (CI run 45639147988 on c2c00d4, 2026-11-25: 1162 passed, 4 compose tests passed, all checks green; upstream mariadb and caddy findings reported per CD-18) |

Status is one of: planned, in progress, done.

## What each increment builds

- **INC-01 Project skeleton**: pyproject.toml, requirements.txt, CI workflow, settings split (base, prod, test, maintenance), security-header middleware, WSGI wrapper answering /healthz, database settings with READ COMMITTED, error pages, base templates and static layout, vendored HTMX and icons.
- **INC-02 Sessions, action tokens, audit writer, policy**: server-side session store on `tracker_ops.session`, CSRF handling, per-session rate counters, `safe_next`, `client_address`, `issue_token` and `consume_token`, `audit.record` and `record_after_refusal`, pure `can()` policy.
- **INC-03 Accounts: login, logout, password, sessions**: user model, Argon2id hashing and hash slots, breach check (stubbed in tests), login with lockout and throttle, logout, password change, end other sessions, temporary-password forced state.
- **INC-04 Accounts: TOTP, recovery codes, enrolment**: pending-login record, `/login/code`, TOTP verify with replay guard, recovery codes (keyed HMAC), enrolment page with its step and CSRF handling, forced enrolment for Admin.
- **INC-05 Admin: user list, create, role**: Admin user list, create form with generated temporary password and the action-token flow, role change with the last-Admin guard.
- **INC-06 Admin: confirmation actions and anonymise**: confirmation pages, single-use tokens, disable and enable, password and MFA reset, unlock, anonymise with ledger entry.
- **INC-07 Items: capture, view, list, edit**: item and priority_level tables, capture form with bug details, list with filters and order, item page, edit with version check and role allowlists.
- **INC-08 Items: status, priority, assignee**: status transitions per role, priority change with level move, assignee set and clear, input allowlists and 400/404 handling.
- **INC-09 Items: ranking**: drag rank, Up and Down buttons, per-level lock row, rank compaction, concurrency behaviour.
- **INC-10 Attachments: upload pipeline and image worker**: upload view (non_atomic_requests, phases A and B), staging and rename on commit, image worker with limits and socket protocol, attempt log and rate limit.
- **INC-11 Attachments: serve, remove, panel**: inline and download routes with their own CSP, removal and purge queue, attachments panel fragment.
- **INC-12 Audit viewer, maintenance jobs, first operator commands**: Admin audit viewer with date range, `create_first_admin`, `reset_mfa`, `rotate_totp_keys`, `prune_audit`, `prune_ops`, `purge_removed_attachments`, `purge_proxy_logs`, `settings_maint`.
- **INC-13 Ops state and restore**: `ops_state` table, restore detector, restore gate middleware and 503 page, `begin_restore`, `post_restore`, Admin status screen, `ON UPDATE` RunSQL checks.
- **INC-14 Proxy, compose, Dockerfile, backup, deploy scripts**: multi-stage Dockerfile (app, worker, backup targets), compose.yaml, Caddy configuration, backup job, verify_release and restore_verify scripts, hadolint and image scan in CI.

## Rules that apply to every increment

- Code goes only in `src/`, `tests/`, `migrations/`, `Dockerfile`, `compose.yaml`, `requirements.txt` and `pyproject.toml` (`ssdlc.json`). Django apps live under `src/` and keep their own `migrations` packages inside the app; every migration is reversible (profile, TC-328).
- Every test carries `@pytest.mark.tc("TC-nnn")` (marker registered in `pyproject.toml` in INC-01). Tests that need MariaDB also carry a `db` marker so that the local run can deselect them (`pytest -m "not db"`); CI runs all of them.
- Every dependency is pinned to an exact version in `requirements.txt`, and every third-party CI action to a commit SHA.
- Test data is generated; no secret or real personal data in code, tests or fixtures.
- A design gap is recorded in the build report under Deviations. A gap that touches a security control, a status code, a stored value or a fixed message stops the work and is reported.

## CI workflow (built in INC-01, extended in INC-14)

`.github/workflows/ci.yml`: top-level `permissions: contents: read`; third-party actions pinned by commit SHA; no secrets; Python 3.13; `mariadb:11.4` service container with a throw-away generated password defined in the workflow; steps: install pinned requirements, `ruff check .`, `ruff format --check .`, `mypy src`, `pytest --cov=src --cov-report=term-missing`, `bandit -r src -q`, `semgrep scan --config p/python --config p/django --error`, `pip-audit`, `syft dir:. -o cyclonedx-json=sbom.json` (kept as an artifact), `gitleaks detect --no-banner`, `python manage.py check --deploy --fail-level WARNING`. `hadolint Dockerfile` and `trivy image` are added in INC-14 once the Dockerfile exists, with a compose job for TC-197 and TC-202. It runs on push to the working branch and on pull requests.

## Coverage summary

- Increments: 14.
- Automated test cases planned: 185 (10 unit, 175 integration), equal to the count in `test-cases.md` (185). Each appears in exactly one increment.
- Security, e2e, uat and deployment cases, built in phases 5 and 6 and not planned here: 163.
- MOD, API and DAT IDs not placed: none. Every ID of the design is named in at least one increment. Some have no unit or integration case and are covered by phase 5 or 6 cases only: MOD-012, MOD-014, API-042, API-043 (apart from the proxy health in TC-202), API-045, API-046, API-034, API-037, API-041.
- Tests that run locally without a database: TC-074, 208, 210, 212, 213, 214, 284, 285, 286, and TC-211 if the rank service can be separated from the ORM. All others need MariaDB (CI).

## Open questions

- Q-01 (resolved by CD-03): the Caddy configuration, backup job, `verify_release` and `restore_verify` go under `src/deploy/`, and the three images are targets of one multi-stage `Dockerfile`. `ssdlc.json` is unchanged. The gunicorn configuration already lives in `src/deploy/gunicorn.conf.py` (INC-01).
- Q-02 (resolved by CD-04): TC-197 and TC-202 run in a separate CI job that builds the images and runs the compose stack on the runner's Docker, then tears it down. Nothing is deployed anywhere else.
