# User decisions recorded in phase 4

Work item: WI-0001 Pilot requirements tracker

Phases 0 to 3 are read-only after their gates. These are the answers the user gave during phase 4. The build plan, the build report and the code cite them by ID (CD-nn). Earlier decisions stay in the earlier phase folders (UD, AD, SD).

## Build environment (2026-11-22)

| ID | Topic | User decision |
| --- | --- | --- |
| CD-01 | Where MariaDB-backed tests and Linux-only tools run | **GitHub Actions CI.** The development PC has no WSL, Docker or MariaDB. Integration tests run in a GitHub Actions workflow with a `mariadb:11.4` service container. The Linux-only scans (semgrep, hadolint, trivy, syft, gitleaks) run in CI as pinned tools. The repository is private, so code and test output stay within the user's GitHub account. Phase 4 work is pushed to a working branch, not `main`, so CI runs on every increment. |
| CD-02 | Local Python environment | **Claude creates a project virtual environment** (`.venv`, git-ignored, Python 3.13) and installs the pinned dependencies and dev tools from PyPI. It runs lint, format, type checks and the tests that need no database locally. Python 3.15 on the PC is too new for Django 5.x. |

## Answers to the build plan's open questions (2026-11-22)

| ID | Topic | User decision |
| --- | --- | --- |
| CD-03 | Where deployment files go (build plan Q-01) | **Under `src/deploy/`, with one multi-stage `Dockerfile`.** The Caddy configuration, the backup job and the deploy scripts (`verify_release`, `restore_verify`) live under `src/deploy/`, which `code_paths` already guards. The three images (app, image worker, backup) are separate targets of one `Dockerfile`. `ssdlc.json` is unchanged. |
| CD-04 | Compose-stack tests in phase 4 (build plan Q-02) | **On the GitHub Actions runner.** A separate CI job builds the images and runs the compose stack on the runner's Docker for TC-197 and TC-202, then tears it down. Nothing is deployed to the NAS or anywhere else. |

## Answers during INC-03 (2026-11-23)

| ID | Topic | User decision |
| --- | --- | --- |
| CD-05 | Wrong current password on change password (API-006) | **It counts toward the account lockout and the per-address throttle, like a failed login.** The design counts only login, TOTP and recovery-code failures, which would let someone holding a stolen session guess the current password at up to 300 requests a minute. Five wrong current passwords in a row lock the account for 15 minutes (SEC-004), and each one also feeds the per-address throttle (SEC-005). While the account is locked, API-006 refuses without verifying the password. This adds to the design; it removes nothing. |

## Answers during INC-07 (2026-11-24)

| ID | Topic | User decision |
| --- | --- | --- |
| CD-06 | Expired session on a form submit (REQ-057, UC-013) | **Redirect to the login page, as REQ-057 describes.** The CSRF secret lives in the session (SD-04), so after the session expires Django's CSRF check refuses a form POST with 403 before the app can redirect. The CSRF failure handler now does this: when no user is signed in and the route is not one of the public routes (login, login code, logout, static, health), it answers like the policy does for an expired session, 302 to `/login?reason=session_expired&next=<validated path>` for a normal request and 401 for an HTMX request. The POST is still refused and nothing is stored. A signed-in user with a missing or wrong token still gets 403, and so do the public login forms (SEC-022). TC-069 is tightened to run with CSRF checks on. |

## Answers during INC-08 (2026-11-24)

| ID | Topic | User decision |
| --- | --- | --- |
| CD-07 | A stale status move (two people move the same item with the same version) | **The second request gets 409 stale, not 403.** On the locked item row the version is checked before the transition table, so a request based on an old state gets 409 `msg.stale` and writes no `access_denied` entry. A forbidden move sent with the current version still gets 403 `msg.transition_refused`, a role with no right to change status at all still gets the policy 403 first, and an invalid `to` value is still 400. This departs from the design's general status order (403 before 409) for this case only. |

## Answers during INC-09 (2026-11-24)

| ID | Topic | User decision |
| --- | --- | --- |
| CD-08 | A session revoked by another request while its own request is still running (TC-338, SD-04) | **The request's own answer stands.** Sessions are saved on every request, so when another Admin disables or resets an account, that account's in-flight request found its session row gone at the final save, and Django replaced the answer with a generic 400. The session store now treats a session deleted during the request as already ended: it skips the save and never re-creates the row, so the revocation holds and the next request from that browser goes to the login page. The request keeps its own response, for example 400 `msg.last_admin` in TC-338. Authentication, policy and the guards ran while the session was still valid, so nothing is shown that the user could not see a moment earlier. TC-338 stays as written. |

## Answers during INC-10 (2026-11-24)

| ID | Topic | User decision |
| --- | --- | --- |
| CD-09 | Where the CSRF check of the upload view runs (API-018, TC-247, SEC-022) | **Inside the view, after the rate check.** A multipart form carries its token in the body, so Django's CSRF middleware would read the whole body before the 429 that TC-247 requires before the body is read. The upload view alone is exempt from the middleware check and applies the same Django check (`csrf_protect`, same token, origin and failure view) after authentication, the item rights check and the attempt row. A same-site request with a missing or wrong token gets 403, stores nothing and still counts one upload attempt. Cross-site requests carry no session cookie (SameSite=Lax) and are refused before they count. The CI semgrep scan (p/python, p/django) raised no finding on `csrf_exempt`, so no suppression marker is used; the exemption is listed under Remaining findings for the reviewers. |
| CD-10 | How the upload body is held (ADR-006) | **Stream to a temporary file, as ADR-006 says.** The body is not kept in memory. The capped upload handler writes the chunks to a temporary file while it counts them, stops at the first chunk over 10,000,000 bytes, and the file is deleted on every path, success or failure. Memory per upload stays small no matter how many users upload at once. |

## Answers during INC-12 (2026-11-24)

| ID | Topic | User decision |
| --- | --- | --- |
| CD-11 | What `rotate_totp_keys` does when it fails partway (API-037, SEC-052) | **All or nothing, in one database transaction.** The command locks every account that holds a TOTP secret or a pending secret, and opens every token with the configured keys before it writes anything. It re-encrypts each token under the new primary key with `MultiFernet`, and checks each new token under the primary key alone. It then writes the tokens, reads them back and writes the `totp_key_rotate` audit entry. Any failure rolls the whole transaction back and exits 1, so no mix of old and new tokens is ever left and the old key keeps working. A second run re-encrypts 0 tokens, which tells the operator that the previous key can be removed from the secrets. Logins with a TOTP code wait for the lock while the rotation runs. |

## Answers during INC-13 (2026-11-25)

| ID | Topic | User decision |
| --- | --- | --- |
| CD-12 | Replaying role demotions after a restore (SEC-085, ADR-009, SD-01) | **Record the new role in the `role_change` audit entry.** The audit detail of `role_change` may carry the new role, one of the fixed roles Reporter, Triager and Admin (assignee is a per-item relation, not a role). It is recorded as exactly one of the detail names `role_reporter`, `role_triager` and `role_admin`, and the writer refuses any other value. That is an enumeration, not personal data. This is a narrow exception to SD-01's field-names-only rule, for this one field of this one action. With it, `post_restore` can tell a demotion from a promotion, and it re-applies demotions made after the backup automatically, as SEC-085 intends. A promotion made after the backup is listed for the operator but not applied. |
| CD-13 | A ledger line the operator declines in `post_restore` | **Keep the gate fail-closed.** A declined or unresolved anonymisation-ledger line is not remembered. The restore gate closes again at the next app start until `post_restore` resolves it, so an anonymised person's data can never silently stay restored. |
| CD-14 | Static files while the restore gate is closed | **Serve static files.** The restore gate sits after WhiteNoise, so `/static/` keeps answering while every other route answers 503, and the 503 page is styled. Static files are public build assets and hold no data. |

## Answers during INC-14 (2026-11-25)

| ID | Topic | User decision |
| --- | --- | --- |
| CD-15 | How strict the CI image scan is (CD-01, profile command) | **`trivy image --exit-code 1 --severity HIGH,CRITICAL --ignore-unfixed`.** CI fails on every HIGH or CRITICAL finding that a newer package version fixes. Findings with no fix yet, typically in the Debian, MariaDB or Caddy base images, do not block the build. They stay in the trivy output for the security reviewer and the G4 summary. |
| CD-16 | Root `.gitignore` and gitleaks configuration (ADR-007), files outside `code_paths` | **Claude adds them now on the working branch, for the user to review.** The root `.gitignore` lists `secrets/`, key files, the local environment, caches and build output. `.gitleaks.toml` keeps every default gitleaks rule and allows only a bare sha256 checksum (image digests, download checksums, lock-file hashes), which is public. Neither file is in `code_paths`, so neither is gate-guarded. |
| CD-17 | SBOM entries for vendored front-end files (`verify_release sbom`) | **Produced in phase 6, with the release packaging.** syft does not list hand-copied files such as HTMX, the Bootstrap CSS and the Lucide icons. INC-14 keeps the `sbom` check of `verify_release` but does not run it in CI, and lists it under Remaining findings for G4. |
| CD-18 | Scan findings in the two upstream images used as published (mariadb for `db`, caddy for `proxy`) | **The CI gate covers the three images this project builds; the upstream images are reported, not gated.** The app, imgworker and backup images must pass the CD-15 gate. The backup image therefore drops the `gosu` it inherits from the MariaDB base (nothing in it runs as root), and gets `age` built from a Go toolchain without the reported stdlib findings. `mariadb:11.4.13` and `caddy:2.11.9` are scanned on every run with the same flags. Their findings are printed but do not fail CI. On 2026-11-25, `gosu` in mariadb had 1 CRITICAL and 25 HIGH Go stdlib findings, and the db container starts as a non-root user so `gosu` never runs. `caddy` had 1 HIGH finding in `golang.org/x/net`. Each finding goes into Remaining findings and the G4 risks for the user to accept or reject, and the digests are bumped when upstream publishes fixed releases. |

## Answers during the challenge rounds (2026-11-25)

| ID | Topic | User decision |
| --- | --- | --- |
| CD-19 | A restore check that crashes with an error other than a database error (CR-001, SEC-085, SD-03) | **Fail closed.** When the restore detector or the ledger reconcile raises any exception, the restore gate closes. The app answers 503 with the generic text and writes one ERROR log line. It stays closed until the fault is fixed or an operator runs `post_restore`. No restored data is served unchecked, even though a bug in the detector takes the app offline. |
| CD-20 | Replaying a password reset in `post_restore` (SR-002, THR-042, THR-074) | **The old password is refused after the replay.** A replayed reset invalidates the restored password, and the account cannot sign in until an Admin resets its password again (API-027, or the operator path). `post_restore` prints that consequence for each account it lists. |
| CD-21 | Expiry of the recorded exceptions for the upstream image findings (SR-007, SEC-063, CD-18) | **30 days: the exceptions expire on 2026-12-25.** Before then, the `mariadb` and `caddy` digests are bumped to releases without the findings, or the exceptions are renewed at a gate. Each exception records the image, binary, package, CVE IDs, severity, fixed version, why the path is not reached in this deployment (`gosu` never runs because the db container starts non-root; the Caddyfile uses no handler that parses HTML through `x/net/html`), the expiry date and the rebuild or bump that removes it. |
