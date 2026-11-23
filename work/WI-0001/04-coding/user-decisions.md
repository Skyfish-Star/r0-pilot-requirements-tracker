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
