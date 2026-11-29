# Deployment report

The release-engineer fills this report from what the person ran on the target and pasted back.
No agent runs a command on the target. G6 reads the tables below, so keep their columns and
their headings.

## Release

Status 2026-11-30: plans written ([deployment-plan.md](deployment-plan.md), [rollback-plan.md](rollback-plan.md)).
No command has been run on the target and no output has been pasted, so every table below is empty on
purpose. The procedure for each `deployment` case is in section 7 of the deployment plan.

- Release commit and CI run of the evidence build: commit `a37fbe1`, CI run 46162763455 (2026-11-28), every job success (G5). Not yet deployed.
- Image digests deployed (one line per image): not yet. Upstream by registry digest (compose.yaml): `mariadb:11.4.14@sha256:3142de550b6cd60c30636e2b260eb2f923fe10a5675e88dc86a8ea09eacda8c5`, `caddy:2.11.9@sha256:4851e54a46b206517c574821bb5cc67f170d2156041e9fbc4c9193b45e84a75b`. The image IDs of `tracker-app:ci`, `tracker-imgworker:ci` and `tracker-backup:ci` are recorded nowhere (DD-01).
- Target and date: the user's Synology DS916+ (DSM 7.4, Container Manager 24.0.2); window 2026-11-29 to 2026-12-06; no deployment date yet.

## Runs on the target

One row per command or action the person ran on the target, in the order they ran it. The Output
column names the file in `reports/` that holds the output the person pasted, with every secret,
password, token and session value removed.

| # | Date (UTC) | Who | Step | Command or action | Result | Output |
| --- | --- | --- | --- | --- | --- | --- |

## Deployment test results

One row for every `deployment` test case in `03-solution-design/test-cases.md`.

The Result column holds `pass`, `fail` or `accepted-risk`.

The Evidence column holds one of these:
- `report: <file in reports/>`: the output of a command run on the target proves the case;
- `manual: <who>, <date>, <what was done>`: the person checked it on the target.

| TC | Result | Evidence | Notes |
| --- | --- | --- | --- |

## Smoke test

The checks of "Verification after deployment" in `deployment-plan.md`, run on the target after the
release. The Result column holds `pass` or `fail`.

| Check | Result | Evidence |
| --- | --- | --- |

## Rollback rehearsal

The rollback plan run on the target (or a copy of it) before go-live, to the point where the
previous release answers its smoke test again. One row per attempt, in the order they ran; the
last row counts, so an earlier failed attempt may stay. The Result column holds `pass` or `fail`.

| Date (UTC) | Where | Who | Result | Evidence |
| --- | --- | --- | --- | --- |

## Defects

One row per failure found in deployment. The Status column holds `open`, `fixed` or `accepted-risk`.

| ID | Test case | Severity | Description | Fix | Status |
| --- | --- | --- | --- | --- | --- |
| DD-01 | TC-195 (SEC-096) | high | Found while writing the plan, before any run on the target. The three project images approved at G5 (run 46162763455, a37fbe1) cannot be deployed as approved: the `release-images` artifact has `retention-days: 1` and has expired, `release.json` (image IDs and tar hashes) was never uploaded or printed, and no evidence file records an image ID of tracker-app, tracker-imgworker or tracker-backup. A rebuild gives other image IDs and has not been scanned. The workstation has no Docker (CD-01), and the CI artifact holds no tar of the upstream mariadb and caddy images. | None in phase 6 without a user decision: the options (re-run CI on the release commit, make CI keep the images, build elsewhere) are Q-2 and Q-3 of the report to the user. Option B needs a change to `.github/workflows/ci.yml`, which goes back to the user. | open |

## Accepted risks

One row per requirement whose `verified` value became `accepted-risk` in this phase. The Decision
column names the user's decision that accepts it, recorded in a `user-decisions.md`.

| Requirement | Decision | Reason | Expires |
| --- | --- | --- | --- |
