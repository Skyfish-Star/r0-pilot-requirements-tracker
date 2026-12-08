# Deployment report

The release-engineer fills this report from what the person ran on the target and pasted back.
No agent runs a command on the target. G6 reads the tables below, so keep their columns and
their headings.

## Release

Status 2026-12-08: plans revised for RD-01 to RD-13 ([deployment-plan.md](deployment-plan.md), [rollback-plan.md](rollback-plan.md),
[port-options.md](port-options.md), [sbom-additions.md](sbom-additions.md), tools in `tools/`).
No command has been run on the target and no output has been pasted, so every table below is empty on
purpose. The procedure for each `deployment` case is in section 7 of the deployment plan.

- Release commit and CI run of the evidence build: commit `a37fbe1`. CI run 46162763455: attempt 1 (2026-11-28, G5 evidence, artifacts expired); the release evidence is **attempt 2**, started by `gh run rerun 46162763455` on the transfer day (RD-01). Not yet started.
- Image digests deployed (one line per image): not yet. Upstream by registry digest (compose.yaml, pulled once on the NAS, RD-02): `mariadb:11.4.14@sha256:3142de550b6cd60c30636e2b260eb2f923fe10a5675e88dc86a8ea09eacda8c5`, `caddy:2.11.9@sha256:4851e54a46b206517c574821bb5cc67f170d2156041e9fbc4c9193b45e84a75b`. The tar hashes and image IDs of `tracker-app:ci`, `tracker-imgworker:ci` and `tracker-backup:ci` of attempt 2 are filled in at T-04 and T-07.
- Target and date: the user's Synology DS916+ at `192.168.1.252` (DSM 7.4.1 build 90080, kernel 3.10.108, Docker Engine 24.0.2, Compose v2.20.1, RD-16/RD-17; the project in `/volume1/tracker`, the secrets in `/volume1/@tracker-secrets`), public name `tracker.visalia.ch`, URL `https://tracker.visalia.ch:8443` (RD-10, RD-11); window 2026-12-08 to 2026-12-20 (RD-09); no deployment date yet.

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
| DD-01 | TC-195 (SEC-096) | high | Found while writing the plan, before any run on the target. The three project images approved at G5 (run 46162763455, a37fbe1) cannot be deployed as approved: the `release-images` artifact has `retention-days: 1` and has expired, `release.json` was never uploaded or printed, and no evidence file records an image ID. A rebuild gives other image IDs. | RD-01: attempt 2 of the same run is the release evidence (transfer-day steps T-01 to T-09, stop rule at T-02 and T-06). Status stays `open` until those steps have run and passed. | open |
| DD-02 | TC-195 (SEC-096), NFR-011 | medium | Found while writing the SBOM additions (RD-08). `verify_release.py sbom` requires SortableJS, Lucide (with `LICENSE-lucide`) and mascot components, but the product does not ship them: `VENDORED.txt` says "not yet vendored" and `src/static_client/static` holds only htmx, the Bootstrap CSS, `app.css`, `app.js` and six `bs-*.svg` files. An SBOM that listed them would be false. With the real additions the check is expected to print exactly four `FAIL` lines (`sbom-additions.md`). Design elements SD-15 (mascot) and SD-17 (Lucide icons) are also not in the static folder. | RD-14: release without them and record the gap. The four `FAIL` lines (SortableJS, Lucide, mascot, `LICENSE-lucide`) are expected for this release; every other line of the check must pass (T-10). SD-15 and SD-17 become a phase 7 follow-up work item; phases 4 and 5 did not catch the gap (for the phase 7 review). | accepted-risk |

## Accepted risks

One row per requirement whose `verified` value became `accepted-risk` in this phase. The Decision
column names the user's decision that accepts it, recorded in a `user-decisions.md`.

| Requirement | Decision | Reason | Expires |
| --- | --- | --- | --- |
