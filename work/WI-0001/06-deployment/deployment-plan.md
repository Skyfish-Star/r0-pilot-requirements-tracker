# Deployment plan

Work item: WI-0001 Pilot requirements tracker. Written 2026-11-30 by the release-engineer.
Status: **plan only. No command has been run on the target, and no result is recorded yet.**
Open questions that block the first step are in "Blockers" below; the user answers them first.

How this plan is used:

- The person (Ralf, the user's deploying DSM administrator) runs every command and pastes the
  output back. The release-engineer never runs anything on the NAS and never asks for remote access.
- Who runs a step is one of: **P-WS** (the person, at the Windows workstation), **P-NAS** (the person,
  in an SSH root shell on the NAS, in the project folder), **P-EXT** (the person, on a machine outside
  the home network, for example a phone hotspot or a rented server), **P-BROWSER** (the person as
  tester, in Edge), **USER** (the user decides or does something at the router, DNS or DSM).
- Every command below is taken from `compose.yaml`, `src/deploy/configuration.md`, `src/deploy/*`,
  `.github/workflows/ci.yml` or `.github/scripts`. Where a command is **not** in the repository's
  files (a standard tool such as `scp`, `nmap`, `ls`) it is marked **[tool]**, so the reviewers can
  see it is not repository material. Nothing here is a new flag of a repository tool.
- Values are placeholders in angle brackets. A secret is named by its file, never by its value. The
  person removes every password, token, session value and personal value (for example a client IP
  address) from the output before pasting it.
- `src/deploy/configuration.md` is the document that TC-198 calls `docs/configuration.md`; there is
  no `docs/` folder in the repository.

## Blockers (answers needed before step S-01)

| # | Blocker | Why it blocks | Question |
| --- | --- | --- | --- |
| BL-1 | The images of the evidence build cannot be deployed as they are | The `release-images` artifact of run 46162763455 has `retention-days: 1` (ci.yml, job `images`), so it is gone. `release.json` (image IDs and tar hashes) is written in the job but never uploaded or printed, and no evidence file holds an image ID of tracker-app, tracker-imgworker or tracker-backup. A local rebuild gives other image IDs (Dockerfile has unpinned `apt-get install` of `libmariadb3`, `python3`, `build-essential`, no `SOURCE_DATE_EPOCH`, and `compileall` writes mtimes). Rule: a build that differs from the one G5 approved is a defect; recorded as DD-01 in the report. | Q-2 |
| BL-2 | No public DNS name | `TRACKER_PUBLIC_HOST` is required by `compose.yaml`; ADR-008, AD-01 and AD-10 left the name open for phase 6 | Q-4 |
| BL-3 | No LAN address ranges | ADR-014 requires the two Docker networks not to overlap the LAN, a VPN or other Docker networks; the values 10.231.10.0/24 and 10.231.20.0/24 are examples only | Q-5 |
| BL-4 | Upstream images have no source for the NAS | The CI artifact holds only the three project images. `mariadb` and `caddy` must reach the NAS as tars by digest (ADR-014), and the workstation has no Docker (CD-01) | Q-3 |
| BL-5 | Meaning of rollback for a first release | Needed for the rollback plan and its rehearsal | Q-1 |

The questions are numbered in the report to the user (also repeated at the end of
`rollback-plan.md` where they concern rollback).

## 1. Release

| Item | Value |
| --- | --- |
| Work item | WI-0001 |
| Release commit | `a37fbe1` on branch `wi-0001-coding` (not merged to `main`). The commits after it change only `work/` files (G5); S-01 proves it for the deployment files |
| CI run of the evidence build | 46162763455 on a37fbe1, 2026-11-28, every job success (G5) |
| G5 | approved 2026-11-28; phase 6 opened by commit cbdcc2b |
| Target | The user's Synology DS916+, 4 cores, 8 GB RAM, DSM 7.4, Container Manager 24.0.2 (AD-07), Volume 1, backup store `/volume1/RequirementsAppBackup` with a 50 GB quota (AD-17). NAS host name, LAN address and project folder: not given (Q-6) |
| Window | 2026-11-29 to 2026-12-06 (the user's plan) |
| Compose project | `tracker` (`name:` in compose.yaml); one command to start: `docker compose up -d` |
| Release tag | `TRACKER_RELEASE=ci`, because the CI images are tagged `tracker-app:ci`, `tracker-imgworker:ci`, `tracker-backup:ci`; no extra step is needed, so TC-198 follows the document alone |
| Public name | `TRACKER_PUBLIC_HOST`: not given (Q-4) |

### Images

A locally built or loaded image has no registry digest. Its identity is the image ID
(`docker image inspect --format '{{.Id}}'`, the sha256 of its configuration) and the sha256 of its tar
file (ADR-014, `verify_release.py`). The two upstream images are pinned by registry digest.

| Image | Reference | Identity to deploy | Recorded in the evidence |
| --- | --- | --- | --- |
| tracker-app | `tracker-app:ci` | image ID and tar sha256: to be recorded at S-03 | no (BL-1) |
| tracker-imgworker | `tracker-imgworker:ci` | same | no (BL-1) |
| tracker-backup | `tracker-backup:ci` | same | no (BL-1) |
| db | `mariadb:11.4.14@sha256:3142de550b6cd60c30636e2b260eb2f923fe10a5675e88dc86a8ea09eacda8c5` | the registry digest (compose.yaml, Dockerfile, ci.yml); image ID to be recorded | digest yes, scanned in run 46162763455 |
| proxy | `caddy:2.11.9@sha256:4851e54a46b206517c574821bb5cc67f170d2156041e9fbc4c9193b45e84a75b` | same | digest yes, scanned in run 46162763455 |

What the CI shows about how the images relate (read from `.github/workflows/ci.yml`): the `images`
job builds the three project images once, scans them (trivy, `image_scan.txt`), saves them with
`docker save`, and uploads the tars as artifact `release-images`; the `stack` job loads those same
tars for the stack tests, e2e and DAST. So within one CI run the built, scanned and tested bytes are
the same. The CI has no registry, no `docker push`, no `workflow_dispatch` trigger (it runs on a push
to `wi-*` and on pull requests) and keeps the tars one day.

### Options for deploying exactly the scanned images (Q-2)

| Option | What happens | Needs a code or CI change | Result |
| --- | --- | --- | --- |
| A. Re-run CI on the release commit and take that run's tars | The person presses "Re-run all jobs" on run 46162763455 (or any push of the same commit). The `images` job builds again; the person downloads `release-images` from that run within 24 hours, computes sha256 of each tar, and the run's own scans and tests are the evidence for those bytes. The image IDs are not printed, so they are first recorded on the NAS after `docker load` (the record then protects later steps, not the link to CI) | none | Works now. The deployed images are not those of run 46162763455, so the user must record a decision that run N on a37fbe1 replaces it as the evidence build. A re-run may also fail the HIGH or CRITICAL gate if Debian published a fix since 2026-11-28 (as in D-13 and D-18); that needs a Dockerfile change, which goes back to the user |
| B. Make CI keep the images and print their identity | Developer changes `ci.yml`: upload `release.json` with the tars, print the image IDs and tar sha256 in the log, keep the artifact 30 days. A new run then gives a release whose IDs are in the evidence | yes (`.github/workflows/ci.yml`, a developer change after the freeze; the user decides whether to reject G5) | Best traceability: the person checks the NAS against `release.json`, and `verify_release.py tars` and `images` compare with the CI's own record |
| C. Build on a Docker-capable machine of the user (a Codespace) | A new build, scan with the pinned trivy, save, record | no | A new build that no gate has approved; it needs the whole phase 5 evidence again. Not recommended |
| D. Build locally on the NAS or workstation without scanning | | | Not acceptable: unscanned, unapproved images |

Recommendation: B, then A's steps with B's record. If the user wants to keep to the window without
touching CI, A with the recorded decision.

Upstream images (Q-3): the NAS never pulls (ADR-014, `pull_policy: never` on every service, and
TC-195 expects "no image was pulled"). The person therefore needs one Docker-capable machine to run
`docker pull <name>@sha256:<digest>` for the two upstream images and `docker save` them (the CI does
the pull by digest in the same way). The workstation has no Docker (CD-01); a new Codespace works.
The alternative, a one-time `docker pull` by digest on the NAS, is safe by content addressing but
contradicts ADR-014 and TC-195 as written, so it needs the user's decision.

## 2. Window check: exceptions and accepted risks against 2026-11-29 to 2026-12-06

| Item | Expires | Against the window | Action |
| --- | --- | --- | --- |
| E-1 (26 findings in `gosu` of mariadb 11.4.14, VD-22, VD-23, CD-21) | 2026-12-25 | Valid for the whole window (19 days after its end). Not expired | None in the window. Expires before the one-month check of TC-203 (about 2026-12-30 if go-live is in the window): the monthly rebuild (SEC-063) or a renewal at a gate is due before 2026-12-25 (phase 7) |
| E-2 (two findings in caddy 2.11.9, CVE-2026-78661 and CVE-2026-116587) | 2026-12-25 | same | same |
| E-3 (41 findings with no fix in tracker-app and tracker-imgworker, VD-23) | 2026-12-25 | same | same. If option A rebuilds the images, the report-only scan of that run must be compared with the 41: a new finding is a new exception or a fix |
| TC-193 and SEC-063 `accepted-risk` | 2026-12-25 (VD-23) | same | same |
| Browser coverage (VD-03, VD-16, VD-20; NFR-007, NFR-008, TC-204, TC-206, TC-207) | the first phase 7 review (no date) | Not a dated expiry | The NAS keyboard run (TC-206) is in Edge only |
| D-20 closed on an inference (VD-25) | the NAS acceptance re-run | The watch runs in S-17 | A recurrence on the NAS reopens D-20 as a product defect, which goes to the developer |
| D-02 (VD-06), D-22 (VD-23) | no date | n/a | n/a |
| Let's Encrypt certificate | 90 days from issue | Caddy renews on its own | TC-181 and the smoke test check the certificate is valid |

Nothing expires inside or before the window. If the window moves past 2026-12-25 the three image
exceptions block the release until renewed or fixed.

## 3. Values for this host

Set once in `<PROJECT_DIR>/.env` (it holds no secret, `configuration.md` section 2) or in the shell.
Names are the ones of `compose.yaml`.

| Variable | Value |
| --- | --- |
| `TRACKER_PUBLIC_HOST` | the public DNS name (Q-4) |
| `TRACKER_RELEASE` | `ci` |
| `TRACKER_SECRETS_DIR` | `<SECRETS_DIR>`, a folder outside Git, outside every volume, not shared (default `./secrets`) |
| `TRACKER_BACKUP_DIR` | default `/volume1/RequirementsAppBackup` (leave unset) |
| `TRACKER_EDGE_NET`, `TRACKER_BACKEND_NET`, `TRACKER_PROXY_ADDRESS` | chosen from the LAN (Q-5); the proxy address lies inside the `edge` /24 |
| `TRACKER_BACKUP_QUOTA_BYTES` | default 50000000000 |

Folders on the NAS: `<PROJECT_DIR>` (the repository files at the release commit: `compose.yaml` and
`src/deploy/`), `<TAR_DIR>` (the image tars and `release.json`, writable only by the deploying
user), `<SECRETS_DIR>`. All three are named by the person at S-05 and written into the report.

## 4. Before

### 4.1 Backup of the data and how the person checks it

This is the first release: no tracker data exists on the NAS, so there is nothing to back up. The
person proves that with the "before" state (S-05): no `tracker_*` volume, no project container, no
project network, an empty or absent `RequirementsAppBackup` content, ports 8080 and 8443 free. The
output is the baseline the rollback is compared with.

For every later release the person first runs the backup on demand and checks it:

```
docker compose exec backup python3 /deploy/backup_job.py run --on-demand
```

Check: exit status 0, the Admin "Status" screen shows the new time and no backup warning (REQ-070),
and the newest `manifest-YYYYMMDD.json` and `.minisig` exist in `/volume1/RequirementsAppBackup`
(`ls -l` **[tool]**). Without a manifest the night does not count (ADR-009).

### 4.2 What the person records for rollback

Release 1: the "before" state of 4.1, plus the host facts (S-05). There are no running images.

Release 2 and later (written here so the rollback plan can use it): before loading anything the
person records, for every service, the running image and its identity:

```
docker compose images
docker inspect --format '{{.Name}} {{.Image}}' $(docker compose ps -aq)
```

The second command prints the image ID of each container. For `db` and `proxy` the registry digest
is in `compose.yaml`. The person also keeps the previous `release.json` and the previous tars in
`<TAR_DIR>`, and tags the running project images with a name that survives the next `docker load`
(`docker tag tracker-app:ci tracker-app:<previous label>`, **[tool]**, the same for the other two),
because a new load of `tracker-app:ci` moves the tag `ci` to the new image.

## 5. Steps

"Check" is what the output must show before the next step. If it does not, the person stops and
pastes what was shown; the release-engineer records a defect and does not suggest a code change.
Output file names are for `06-deployment/reports/`.

### Stage A: install, test, rehearse (test data only)

The first install is a full deployment with test data. Real users and real data arrive only in
Stage B, after the rollback rehearsal has torn Stage A down and installed again from the same files.
So no test data, no 10,000 items and no throw-away account reach go-live (Q-7 asks the user to
confirm this).

| Step | Who | Action or command | Check after |
| --- | --- | --- | --- |
| S-01 | P-WS | In the repository on the workstation: `git rev-parse HEAD` and `git diff --stat a37fbe1 HEAD -- compose.yaml Dockerfile src .github` **[tool]** | The diff is empty: the deployment files at HEAD equal those of a37fbe1. Output: `S-01-release-commit.txt` |
| S-02 | P-WS | Make the backup keys (`configuration.md` 4.1): `age-keygen -o identity.txt`; `minisign -G -W -p backup.pub -s backup.key`; fingerprint `python3 restore_verify.py fingerprint --public-key backup.pub` (in `src/deploy`; `python` on Windows). Take the one-line recipient (`age1...`) from the "public key" comment of `identity.txt` into `recipient.txt`. Protect `identity.txt` with a passphrase or keep it in a password manager (`configuration.md` section 4, step 6, SEC-098); keep the fingerprint offline | Files exist; the identity is not on the NAS and not in the repository. TC-180 uses this. Do not paste the identity, the key files or the passphrase |
| S-03 | P-WS | Get the release tars per the answer to Q-2 and Q-3: `tracker-app.tar`, `tracker-imgworker.tar`, `tracker-backup.tar` and the two upstream tars. Compute `Get-FileHash -Algorithm SHA256 <tar>` **[tool, PowerShell]** for each. Write `release.json` (format of `verify_release.py record`: per image `name`, `reference`, `id`, `tar`, `tar_sha256`) from the CI record under option B, or on the NAS after loading under option A | One sha256 per tar written in `S-03-tar-hashes.txt`. Under option A the record has no CI counterpart; say so in the report |
| S-04 | P-WS | Copy to the NAS with `scp` **[tool]**: the tars and `release.json` into `<TAR_DIR>`; `compose.yaml` and the folder `src/deploy` of commit a37fbe1 into `<PROJECT_DIR>`; `backup.key` and `recipient.txt` into a temporary folder (deleted at S-11) | `sha256sum` **[tool]** of each tar on the NAS equals the workstation value (done again by `verify_release.py tars` at S-07); `compose.yaml`, `Caddyfile`, `entrypoint.sh`, `db/my.cnf` and `db/init/10-accounts.sh` hash the same on both sides |
| S-05 | P-NAS | Host facts and "before" state: `docker version`; `docker compose version`; `uname -r`; `docker info` (look for warnings about missing memory, PID or CPU limit support); `df -h /volume1` (at least 70 GB free beyond DSM's use, ADR-009); `python3 --version`; `docker ps -a`; `docker volume ls`; `docker network ls`; `docker network inspect` of each existing network (subnets, to confirm Q-5); `ls -la /volume1/RequirementsAppBackup`; `netstat -tln` **[tool]** (nothing listens on 8080 or 8443) | The facts are in `S-05-host-facts.txt`. Missing limit support: stop, ADR-014 says lower concurrency, which is a settings change, so it goes to the user. `python3` older than 3.12: `verify_release.py` needs 3.12; use the fallback of S-07 and record it |
| S-06 | USER | DSM checklist of `configuration.md` section 7 (the folder `RequirementsAppBackup` on Volume 1 with the 50 GB quota, Recycle Bin off, no SMB or NFS access for other users, no snapshot schedule that keeps deleted files over 30 days; DSM and Container Manager updated; NTP on; secrets folder not shared). The person ticks and dates each item (this is also TC-192) | Each item ticked with a date in `S-06-dsm-checklist.txt` |
| S-07 | P-NAS | In `<PROJECT_DIR>`: `python3 src/deploy/verify_release.py tars --record <TAR_DIR>/release.json --tar-dir <TAR_DIR>` (**before** `docker load`) | `OK`. Any `FAIL:` line stops the release (a changed tar). Output: `S-07-verify-tars.txt` |
| S-08 | P-NAS | `docker load -i <each tar>` (five); then `python3 src/deploy/verify_release.py images --record <TAR_DIR>/release.json`; `python3 src/deploy/verify_release.py compose --file compose.yaml`; `docker image ls` | Both print `OK`; the list holds exactly the five images (three project images tagged `ci`, mariadb and caddy by digest) and no other image appeared: no pull happened. Output: `S-08-load-and-verify.txt` |
| S-09 | P-NAS | SBOM check: `python3 src/deploy/verify_release.py sbom --sbom sbom.json --static-dir src/static_client/static --record <TAR_DIR>/release.json` | `OK`. It cannot pass on the CI SBOM alone: the vendored files are not in it (CD-17, build report) and the repository has no tool that adds them. Blocked until Q-8 is answered; if the user decides it is not run, record it as not run |
| S-10 | P-NAS | `docker compose config --quiet` in `<PROJECT_DIR>` | No error (the required variables are set) |
| S-11 | P-NAS | As root: `bash src/deploy/make_secrets.sh <SECRETS_DIR> --age-recipient <tmp>/recipient.txt --signing-key <tmp>/backup.key`; then delete `backup.key` and `recipient.txt` from the NAS | Output has `created:` for all 11 names and `ownership set: folder root:root 0711, files root:<group> 0440`. The script prints only names. `ls -ln <SECRETS_DIR>` **[tool]**. Output: `S-11-secrets.txt` |
| S-12 | USER | Create the DNS name pointing at the router's public address (Q-4). On the router forward **external 80 to NAS 8080** and **external 443 to NAS 8443**, nothing else; never 5000, 5001, SSH or the database | The user states, and the person reports having seen, exactly those two forwards (TC-184). The stack has no account until S-14, so it is not exposed with a login before the first Admin exists |
| S-13 | P-NAS | `docker compose up -d`, then until stable `docker compose ps -a`, then `docker compose logs --no-color proxy` | `volinit` and `migrate` exited with code 0; `db`, `app`, `imgworker`, `proxy`, `maintenance`, `backup` healthy (the CI waits up to 420 s). The proxy log shows a certificate obtained for `TRACKER_PUBLIC_HOST` (look for the Caddy message; a repeated ACME error means DNS or the router forwards are wrong). No line of `up` says "Pulling". Output: `S-13-up.txt` |
| S-14 | P-NAS | `docker compose exec app python manage.py create_first_admin` | It prints the login name and a temporary password once, valid 24 hours. The person pastes the output with the password replaced by `<removed>` |
| S-15 | P-BROWSER | Smoke test of section 6 | All checks pass |
| S-16 | P-NAS, P-EXT, P-WS, P-BROWSER, USER | The `deployment` cases of section 7, in the order given there | Each case has its evidence |
| S-17 | P-BROWSER | NAS acceptance re-run (section 8): TC-216, TC-215, TC-206 in Edge | All steps `pass`; no sign-out after the first code login (D-20 watch) |
| S-18 | P-NAS, USER | Reboot test (ADR-014): restart the NAS from DSM; then `docker compose ps -a`; the catch-up backup runs by itself at the start of `backup` when the last success is over 26 hours old; read its result on the Admin Status screen | Every service healthy again, the app serves, the catch-up backup completed if the last success was over 26 hours old, no partial set accepted. Output: `S-18-reboot.txt` |
| S-19 | P-NAS | Rollback rehearsal: `rollback-plan.md`, part 3 | The rehearsal ends with Stage A removed, the second install done and its smoke test passed |

### Stage B: go-live state

| Step | Who | Action or command | Check after |
| --- | --- | --- | --- |
| S-20 | P-NAS | The rehearsal (S-19) leaves a fresh install: images, secrets and folders as in Stage A, no data, and a first Admin from `create_first_admin` | The smoke test of section 6 passes again; `docker compose ps -a` healthy; the Admin Status screen shows no warning after the first nightly run |
| S-21 | USER | Go-live decision against the rule of section 6.2 | Recorded in the report |
| S-22 | USER | One month after go-live: TC-203 (section 7) | Phase 7 |

## 6. Verification after deployment

### 6.1 Smoke test (run at S-15 and again at S-20)

| # | Check | Command or action | Passes when |
| --- | --- | --- | --- |
| V-1 | Every service is up | `docker compose ps -a` | `volinit` and `migrate`: exited (0). Six services running and healthy |
| V-2 | Limits are enforced | `docker stats --no-stream` **[tool]** | LIMIT shows 1 GiB for db and app, 1.25 GiB for imgworker, 256 MiB for proxy and maintenance, 512 MiB for backup (ADR-014). A limit not shown is a residual risk for the user |
| V-3 | HTTP redirects to HTTPS | from P-EXT: `curl -sI http://<TRACKER_PUBLIC_HOST>/` **[tool]** | a permanent redirect to `https://<TRACKER_PUBLIC_HOST>/` |
| V-4 | HTTPS answers with a valid certificate | from P-EXT: `curl -sI https://<TRACKER_PUBLIC_HOST>/login` **[tool]** | status 200, no certificate error, headers include `strict-transport-security: max-age=31536000`, `content-security-policy`, `x-content-type-options: nosniff` and `referrer-policy: same-origin` |
| V-5 | `/healthz` is not routed | from P-EXT: `curl -s -o /dev/null -w '%{http_code}' https://<TRACKER_PUBLIC_HOST>/healthz` **[tool]** | `404` |
| V-6 | First Admin signs in and enrols | P-BROWSER: UAT steps 1 to 8 of `uat-script.md` | The item list opens |
| V-7 | A file upload works through the image worker | P-BROWSER: as Admin create an item and attach a small PNG | The attachment is listed |
| V-8 | A backup runs | `docker compose exec backup python3 /deploy/backup_job.py run --on-demand` | exit status 0; the Admin Status screen shows the time and no warning |
| V-9 | The logs hold no error | `docker compose logs --no-color --tail 200` | No line at ERROR or traceback; the pasted log has no secret (the design keeps none, TC-154) |

### 6.2 Keep or roll back

Keep the release (go-live) only when **all** hold:

1. V-1 to V-9 pass at S-15 and S-20.
2. Every `deployment` case of section 7 is `pass`, except TC-203, which needs a month in service
   and is `accepted-risk` only by a recorded user decision (Q-10). TC-148, TC-199, TC-200 and
   TC-201 must pass before go-live (SD-22), or the user records a decision that accepts them.
3. TC-215, TC-216 and the keyboard run pass on the NAS, and no D-20 recurrence happened.
4. The rollback rehearsal passed.
5. No open defect of high severity; no expired exception or accepted risk (section 2).

Roll back (rollback-plan.md) when: V-1 to V-9 fail and cannot be fixed by configuration alone; an
image differs from the release record; a high defect is found that needs code; D-20 recurs and the user
does not accept it; the certificate cannot be obtained; or a deployment case fails and the user does
not record an accepted risk. A fix that needs code is not made here: it goes back to the user, who
decides whether to reject G5.

## 7. Procedures for the 20 `deployment` test cases

Order, with the reasons: TC-195 and TC-198 come with the install (S-08, S-13, S-14). TC-191, TC-192,
TC-234, TC-184, TC-181, TC-183, TC-174 can run after the smoke test. TC-218 needs two client
addresses. TC-173, TC-178, TC-176, TC-177 share the first nightly cycle: create item X in the evening
of day 1, let the backup run at 01:30 UTC (day 2), create item Y after it, then restore. TC-180 is
on the workstation. TC-148, TC-199, TC-200, TC-201 need data and tools the repository does not have
(Q-9). TC-203 needs a month.

Helper for the NAS shell, used below (the pattern of `configuration.md` section 8.3, with the query as
an argument; it reads the root password file inside the `db` container and prints no secret):

```
dbq() { docker compose exec -T db sh -c 'exec mariadb -uroot -p"$(cat /run/secrets/db_root_password)" -N -B -e "$0"' "$1"; }
```

Each procedure ends with what the output must show. "Expected" is the case's text.

### TC-148 (NFR-013): upload of 10,000,000 bytes in 30 s over 10 Mbit/s

- Where: a client on a link shaped to 10 Mbit/s (router rule, or a browser's network throttle set to
  10 Mbit/s up) against the NAS stack; a valid image of exactly 10,000,000 bytes (the person makes it).
- Commands: no NAS command. As Triager, upload the image to an item 10 times; time each from
  pressing the button to the attachment being listed (browser developer tools, Network, "Finish").
- Expected: All 10 times are at most 30 s. Evidence: a table of the 10 times, `manual:`.
- Blocked by: the shaped link and the test image; tooling is not in the repository (Q-9).

### TC-173 (SEC-055): the nightly backup set

- Where: the NAS, after the first nightly run (01:30 UTC).
- Commands:
  ```
  ls -ln /volume1/RequirementsAppBackup
  ls -ldn /volume1/RequirementsAppBackup
  head -c 40 /volume1/RequirementsAppBackup/<newest db-YYYYMMDD.sql.gz.age> | od -c
  df /volume1/RequirementsAppBackup
  docker volume ls
  ```
  Then in DSM Control Panel, Shared Folder, the folder `RequirementsAppBackup`: the person reports
  whether it is exported by SMB or NFS and lists the permissions of every other DSM user on it.
- Expected: A set from the last 24 hours exists (`db-`, `att-` and `manifest-` files of the last
  night); the dump is unreadable without the key (the `od -c` output starts with `age-encryption.org/v1`
  and no SQL text); it is in its own folder, not on the live data folders (the folder is not under
  Docker's volume root); **its mode is 0700 owned by the backup user** (UID 10003); it is not exported as an SMB
  share and no other NAS user has any permission on it.
- Warning recorded in advance: the design sets 0750, group `administrators` (ADR-009, ADR-011 table,
  `volinit.sh`: `chmod 0750`; configuration 7). The case text says 0700. If the folder shows 0750 the
  case as written fails on the mode; it passes only if the user records a decision reading it as 0750
  (Q-11). The plan asserts the text as written.
- Evidence: `report: TC-173-backup-folder.txt` and `manual:` for the DSM checks.

### TC-174 (SEC-056): the age private identity is not on the NAS

- Where: the NAS.
- Commands (names only; no content is printed):
  ```
  grep -rl 'AGE-SECRET-KEY-' /volume1/RequirementsAppBackup <PROJECT_DIR> <SECRETS_DIR> <TAR_DIR> <home of the deploying user>
  grep -rl '^age1' <SECRETS_DIR>
  ```
  and the same `grep` over Docker's root folder (`docker info --format '{{.DockerRootDir}}'`).
- Expected: Only the public recipient is found on the NAS; the private identity is not found anywhere on
  it. The first command prints nothing; the second lists exactly `<SECRETS_DIR>/backup_age_recipient`.
- Evidence: `report: TC-174-identity-search.txt`.

### TC-176 (SEC-057, NFR-006, SEC-058, SEC-085): restore with a stopwatch

- Where: the NAS stack with the data of Stage A (items, attachments, accounts), the workstation with
  the age identity, `backup.pub` and the offline fingerprint, a stopwatch.
- Before:
  ```
  dbq "SELECT (SELECT COUNT(*) FROM tracker.item), (SELECT COUNT(*) FROM tracker.attachment), (SELECT COUNT(*) FROM tracker.user_account)"
  docker compose exec -T app sh -c 'find /data/attachments -path /data/attachments/incoming -prune -o -type f -print | wc -l'
  ```
- Start the stopwatch, then follow `configuration.md` section 8, "Restore of night D", steps 1 to 6,
  in order, for the night of the TC-173 set:
  1. `docker compose exec app python manage.py begin_restore`, then `docker compose stop proxy app maintenance`.
  2. Workstation: copy the chain from the store, then
     `python3 restore_verify.py verify --store <folder> --label D --public-key backup.pub --expected-fingerprint <offline value> --record-out record.json`.
  3. Scratch MariaDB first (the document describes it as "a container of the pinned image with its own
     empty volume and no published port"; **the repository holds no command for it**, so the person writes down
     the exact command used and the release-engineer records the gap), compare the counts with `counts`
     in the manifest, then
     `python3 restore_verify.py restore --store <folder> --label D --public-key backup.pub --expected-fingerprint <offline value> --age-identity identity.txt --db-sink "<command>" --att-sink "<command>" --record-out record.json`
     with the two sinks as written in the document.
  4. Normal case: audit tables and ledger stay.
  5. `docker compose run --rm --no-deps app python manage.py post_restore`, then `docker compose up -d`.
  6. The wipe steps of `record.json`; keep the record.
- After: stop the stopwatch when the app opens; repeat the two count commands.
- Expected: The restore completes in at most 4 hours, item and attachment counts match the source, and the
  procedure holds a dated successful restore record. The record of the restore (date, source set, counts,
  fingerprint check, what `post_restore` applied and skipped) is saved as `reports/TC-176-restore-record.txt`.
- The document also asks for one restore of a chain with increments, with a forged promotion row and a
  forged anonymisation row that must not be applied (ADR-009 step 7). The repository gives no command to
  plant those rows on the NAS; CI proved the behaviour (TC-169 to TC-171, TC-303). Q-12 asks whether that
  CI evidence stands for the forged-row part.
- Evidence: `report:` for the commands and `manual:` for the stopwatch time.

### TC-177 (SEC-091): nothing plain remains after the restore

- Where: the NAS, after TC-176.
- Commands:
  ```
  find /volume1 -xdev \( -name '*.sql' -o -name '*.sql.gz' -o -name '*.tar' -o -name '*.tar.gz' -o -name 'identity*' \) -not -path '*/@docker/*' 2>/dev/null
  grep -rl 'AGE-SECRET-KEY-' <PROJECT_DIR> <SECRETS_DIR> <TAR_DIR> /tmp <home of the deploying user>
  dbq "SHOW DATABASES"
  ```
  The `find` runs over every volume (repeat for each mounted volume; on this NAS Volume 1 holds the data).
  The release tars of `<TAR_DIR>` (`tracker-*.tar`, `mariadb`, `caddy`) are image files, not backup data;
  the person lists them separately and the report names them.
- Expected: None remain (no plain dump, no decrypted attachment tar, no identity), scratch databases are
  dropped (`SHOW DATABASES` lists the system schemas, `tracker`, `tracker_audit`, `tracker_ops` and no
  scratch schema), and the restore record lists the wipe steps (the `record.json` of TC-176).
- Evidence: `report: TC-177-leftovers.txt`.

### TC-178 (NFR-005): RPO of 24 hours

- Where: the NAS, in the same cycle as TC-173 and TC-176.
- Commands: evening of day 1: as Triager create item "X before backup" in the app. After the nightly run
  of 01:30 UTC has finished, read its time T from the Admin Status screen. Create item "Y after backup".
  Restore that night (TC-176 steps), then in the app search both items.
- Expected: X is present and Y is missing, and the loss is at most 24 hours (the gap between Y's creation
  and the restore point is under 24 hours).
- Evidence: `manual:` with T, the times of X and Y, and a screenshot description; `report:` of the restore.

### TC-180 (SEC-098): keys protected on the workstation, fingerprint checked

- Where: the Windows workstation.
- Commands:
  ```
  ssh-keygen -y -P "" -f <NAS SSH private key file>
  (Select-String -Path <identity file> -Pattern 'AGE-SECRET-KEY-' -SimpleMatch).Count
  python3 restore_verify.py verify --store <folder> --label D --public-key backup.pub --expected-fingerprint <a WRONG value> --record-out wrong.json
  python3 restore_verify.py verify --store <folder> --label D --public-key backup.pub --expected-fingerprint <the offline value> --record-out right.json
  ```
  (`ssh-keygen`, `Select-String`: **[tool]**). Never print the identity.
- Expected: The keys are protected (the SSH command fails with an "incorrect passphrase" style message
  and prints no key; the count of `AGE-SECRET-KEY-` is 0 because the identity file is passphrase-encrypted,
  or the person reports the identity is held in a password manager); the wrong fingerprint is refused
  (`restore_verify: REFUSED:` and exit status 1) and the right one is recorded (`restore_verify: verified:
  night D` and `right.json` holds the check).
- Evidence: `report: TC-180-keys.txt`, with the count and the two outputs; `manual:` for the password manager.

### TC-181 (SEC-042): TLS

- Where: a machine outside the network (P-EXT) with `curl`, `nmap` and `openssl` **[tool]**; the machine is named in the report.
- Commands:
  ```
  curl -sI http://<TRACKER_PUBLIC_HOST>/
  nmap -Pn -p 443 --script ssl-enum-ciphers <TRACKER_PUBLIC_HOST>
  openssl s_client -connect <TRACKER_PUBLIC_HOST>:443 -servername <TRACKER_PUBLIC_HOST> -tls1
  openssl s_client -connect <TRACKER_PUBLIC_HOST>:443 -servername <TRACKER_PUBLIC_HOST> -tls1_1
  openssl s_client -connect <TRACKER_PUBLIC_HOST>:443 -servername <TRACKER_PUBLIC_HOST> -tls1_3
  ```
  A modern `openssl` may refuse `-tls1` and `-tls1_1` itself; the `nmap` list is then the evidence for those two.
- Expected: Port 80 redirects to HTTPS (status 301 or 308, `Location: https://<host>/`); TLS 1.0 and 1.1
  fail (no handshake, and not listed by nmap); every TLS 1.2 suite is ECDHE with AES-GCM or ChaCha20-Poly1305
  (the nmap list holds only `TLS_ECDHE_*_WITH_AES_*_GCM_*` and `TLS_ECDHE_*_WITH_CHACHA20_POLY1305_SHA256`)
  and TLS 1.3 is offered.
- Evidence: `report: TC-181-tls.txt`.

### TC-183 (SEC-043): HSTS through the real proxy

- Where: P-EXT. Command: `curl -sI https://<TRACKER_PUBLIC_HOST>/login` **[tool]**.
- Expected: The header has max-age at least 31536000: a line `strict-transport-security: max-age=31536000`.
- Evidence: `report: TC-183-hsts.txt`.

### TC-184 (SEC-044, SEC-082): exposure

- Where: P-EXT scans the public address; a machine on the LAN scans the NAS LAN address; the router page is read by the person.
- Commands:
  ```
  nmap -Pn -p- <TRACKER_PUBLIC_HOST>          (P-EXT)
  nmap -Pn -p- <NAS LAN address>               (LAN)
  docker compose ps
  docker compose config
  ```
  and the person reads the router's forwarding rules.
- Expected: Only 80 and 443 are open from outside; database, 8080, 8443, DSM and SSH ports are closed;
  the database has no published port (the `PORTS` column of `docker compose ps` is empty for `db`); router
  forwards are exactly 80 and 443.
- Note: the published ports 8080 and 8443 are open on the NAS LAN address by design (compose.yaml); the DSM
  ports are open on the LAN. The case's "closed" applies to the view from outside, which the plan asserts. The
  LAN scan is recorded and its 8080, 8443, DSM and SSH result is reported as it is, with the database port 3306 closed.
- Evidence: `report: TC-184-scan-outside.txt`, `TC-184-scan-lan.txt`, `TC-184-compose.txt`; `manual:` for the router.

### TC-191 (SEC-083): secret files

- Where: the NAS.
- Commands:
  ```
  ls -ldn <SECRETS_DIR>
  ls -ln <SECRETS_DIR>
  cat <SECRETS_DIR>/django_secret_key > /dev/null
  docker run --rm --user 10001:10001 --network none -e CHECK_SECRETS=/run/secrets/django_secret_key -v <SECRETS_DIR>/django_secret_key:/run/secrets/django_secret_key:ro --entrypoint /deploy/entrypoint.sh tracker-app:ci true
  ```
  The `cat` is run as a second, non-root DSM user (output: `Permission denied`; nothing is printed on success
  either, since it goes to `/dev/null`). The `docker run` starts the app image as the app user without its
  group `10101` (compose.yaml gives the group through `group_add`), using the repository's entrypoint check.
  In DSM the person reports whether `<SECRETS_DIR>` appears as a shared folder or SMB share.
- Expected: Files are root-owned 0440 with one group each (the 11 names with groups 10101 to 10111; the
  folder is `root:root` 0711), are unreadable by other users, are not shared, and the service refuses to
  start with a message (`entrypoint: the secret file /run/secrets/django_secret_key is missing or this
  service may not read it (owner, group, group_add)`, exit status 78).
- Evidence: `report: TC-191-secrets.txt`; `manual:` for the SMB check.

### TC-192 (SEC-097): DSM checklist

- Where: DSM, by the person. The checklist is `configuration.md` section 7 plus the items of the case.
- Commands: only for the Docker group: `grep '^docker:' /etc/group` **[tool]**.
- Items to tick with a date: admin two-step verification on; DSM and package auto-update on; members of the
  Docker group listed and each known; third-party packages listed (Package Center) and each needed; SSH
  setting recorded (enabled only for the deploying user, or off); DSM ports 5000 and 5001 and SSH not
  forwarded on the router; the section 7 items (Recycle Bin off, quota 50 GB, no SMB or NFS for others,
  secrets folder not shared, no other package on 8080 or 8443, router forwards exactly 80 and 443).
- Expected: Every checklist item is ticked with a dated record and none fails.
- Evidence: `manual: Ralf, <date>, checklist ticked item by item`, with `report: TC-192-docker-group.txt`.

### TC-195 (SEC-096): `verify_release` and no pulled image

- Where: the NAS, with the real tars (S-07 and S-08).
- Commands: `python3 src/deploy/verify_release.py tars --record <TAR_DIR>/release.json --tar-dir <TAR_DIR>`, then
  `docker load -i <each tar>`, then `python3 src/deploy/verify_release.py images --record <TAR_DIR>/release.json`,
  `python3 src/deploy/verify_release.py compose --file compose.yaml`, then `docker image ls`; `docker image ls`
  is also run before the first `docker load` (the baseline of S-05).
- Expected: It passes (three `OK`) and no image was pulled (the list after the load holds only the images
  of the record; the `up` output has no "Pulling"). If `python3` is older than 3.12, the same checks are
  done with `sha256sum` and `docker image inspect --format '{{.Id}}' <reference>` against `release.json`
  (the commands the script itself runs), and the report says the script could not run.
- Evidence: `report: S-07-verify-tars.txt`, `S-08-load-and-verify.txt`.

### TC-198 (NFR-011): the document and the one start command

- Where: the NAS, on a clean host (the "before" state of S-05).
- Commands: follow only `src/deploy/configuration.md` (sections 2 to 6, 5 for the images and the start) and
  run `docker compose up -d`, then `docker compose exec app python manage.py create_first_admin`. The person
  writes down every step they needed that the document does not contain. To check that the document lists
  every setting: `grep -o '\${TRACKER_[A-Z_]*' compose.yaml | sort -u` **[tool]** lists eight variables
  (`TRACKER_BACKEND_NET`, `TRACKER_BACKUP_DIR`, `TRACKER_BACKUP_QUOTA_BYTES`, `TRACKER_EDGE_NET`,
  `TRACKER_PROXY_ADDRESS`, `TRACKER_PUBLIC_HOST`, `TRACKER_RELEASE`, `TRACKER_SECRETS_DIR`), each a row of the
  table in section 2 of the document.
- Expected: All services are healthy (`docker compose ps -a`), the document lists every setting (the eight
  variables above and the secret files), the first Admin can log in (UAT step 1 to 8 in the browser).
- Evidence: `report: S-13-up.txt`, `TC-198-settings.txt`; `manual:` for the first login and for any step missing from the document.

### TC-199 (NFR-001): list render time

- Where: the NAS with 2,000 items, a 50 Mbit/s client link.
- Commands: none in the repository. The person opens the item list 200 times and records the time to the first
  complete render (browser developer tools, or a load tool of the person's choice); the p95 is computed.
- Expected: The 95th percentile of time to first complete render is at most 2 s.
- Blocked by: no tool creates 2,000 items and no script measures; Q-9.

### TC-200 (NFR-002): response time with 20 users

- Where: the NAS, 20 concurrent users, a mixed non-upload script of 10 minutes.
- Expected: The 95th percentile of response time is at most 500 ms.
- Blocked by: the same (Q-9). Note the app limits a session to 300 requests a minute (SEC-045), which a
  load script must respect.

### TC-201 (NFR-003): volume and sessions

- Where: the NAS with 50 accounts, 10,000 items and 5 GB of attachments, 20 sessions.
- Expected: Zero failures, p95 list at most 2 s, p95 other at most 500 ms.
- Blocked by: the same (Q-9). 5 GB of attachments needs the 12 GB attachment quota and the free-space floor of
  10 GB (SEC-092) on the volume.

### TC-203 (NFR-004): uptime for one month

- Where: the NAS in service one calendar month, an external check every 5 minutes.
- Expected: Uptime is at least 99 % (maintenance up to 4 hours excluded).
- Status: cannot be run in the window (go-live inside it ends the month about 2026-12-30). AD-06 says no
  external monitor is part of the design, so the user also has to supply the five-minute check. Q-10.

### TC-218 (SEC-067, SEC-005): the real client address behind the router and proxy

- Where: the NAS, two clients X (outside, a different real address) and Y (another address, for example on
  the LAN), the app's login page.
- Commands: from X, 10 failed logins (wrong password) against 10 different login names, then an 11th. From Y, one login with a
  correct password. Then, with the person writing X's address into the query (the address is not pasted):
  ```
  dbq "SELECT COUNT(*) FROM tracker_ops.login_failure WHERE address = INET6_ATON('<X>')"
  dbq "SELECT COUNT(*) FROM tracker_ops.login_throttle WHERE address = INET6_ATON('<X>')"
  dbq "SELECT action, COUNT(*) FROM tracker_audit.audit_log WHERE actor_address = INET6_ATON('<X>') GROUP BY action"
  dbq "SELECT COUNT(*) FROM tracker_ops.login_failure WHERE address IN (INET6_ATON('<TRACKER_PROXY_ADDRESS>'), INET6_ATON('<gateway of the edge network>'))"
  dbq "SELECT COUNT(*) FROM tracker_audit.audit_log WHERE actor_address IN (INET6_ATON('<TRACKER_PROXY_ADDRESS>'), INET6_ATON('<gateway of the edge network>'))"
  ```
  The gateway is the first address of `TRACKER_EDGE_NET` (the `docker network inspect` of S-05 shows it).
  Use X's IPv4 address if it has one.
- Expected: The stored throttle key and audit address of X's failures equal X's real address (the first three
  counts are at least 10, 1 and 10 `login_failure` rows) and not the Docker gateway or proxy container
  address (the last two counts are 0); X's 11th attempt answers 429 `msg.too_many` and Y's login succeeds.
- Evidence: `report: TC-218-addresses.txt` with the addresses replaced by `X`, `proxy`, `gateway`; `manual:` for the 429 and Y's login.

### TC-234 (SEC-087, SEC-086, SEC-054, SEC-094, NFR-010): the running stack

- Where: the NAS with the stack running with data.
- Commands:
  ```
  docker inspect --format '{{.HostConfig.NetworkMode}}' $(docker compose ps -q imgworker)
  docker compose exec -T app id
  docker compose exec -T db id
  docker compose exec -T proxy id
  docker compose exec -T maintenance id
  docker compose exec -T backup id
  docker compose exec -T imgworker id
  docker compose top
  docker compose exec -T db bash -c 'exec 3<>/dev/tcp/api.pwnedpasswords.com/443'
  docker compose exec -T app python -c "import socket; socket.create_connection(('api.pwnedpasswords.com', 443), 5)"
  ```
  then the three counts of TC-176 ("Before"), `docker compose exec -T app sh -c 'mount | grep /data/attachments'`
  **[tool]**, `docker compose down`, `docker compose up -d` (from the same file), the counts again, and
  `docker volume inspect tracker_attachments`.
- Expected: (a) network mode is `none`; (b) no process runs as UID 0 except the one-shot volinit job (every
  `id` shows a non-zero uid; `docker compose top` shows no uid 0 for a running service); (c) the connection
  from `db` fails and from `app` succeeds; (d) the three counts equal the counts before and the attachment mount is the NAS
  volume path named in the compose file (the volume `attachments` of project `tracker` under Docker's volume root).
- Evidence: `report: TC-234-stack.txt`. Do not run `down --volumes`.

## 8. NAS acceptance re-run (carried over from G5, not a `deployment` case)

Carried over by VA-015, VD-25 and G5 risk 8: the person re-runs, on the NAS stack at its public name,
the Admin journey (TC-216, steps 1 to 28 of `05-validation/uat-script.md`), the Reporter and Triager
journey (TC-215, steps 29 to 45), and the keyboard-only run (TC-206, steps 46 to 59) in Edge. Safari (TC-207,
steps 60 to 63) is not run (VD-16). The `uat-script.md` is read-only; the person writes the Result
of each step into a copy and pastes the table, which is filed as `reports/uat-nas-tc216-tc215-tc206.txt`.
The first Admin is the one made at S-14 (its temporary password is shown once).

D-20 watch (VD-25): at the first login with a TOTP code (step 11) and at every later fresh window, note
whether "Your session has expired" appears right after the code login. The person writes `recurred` or
`did not recur`. If it recurs, D-20 is reopened as a product defect, goes to the developer through the
user, and the release stops.

The user decides (Q-7) whether this run on the NAS is required or whether the Codespace run stands as
the acceptance (VA-015 offered that).

## 9. After the release

- Phase 7 must know: the three image exceptions expire on 2026-12-25;
  the monthly rebuild (SEC-063) is the user's; VD-03, VD-16, VD-20 expire at the first phase 7 review; the
  one-month check of TC-203; the release identity (BL-1) and whether option B was done; the Codespace of
  UAT is to be deleted after G5 (G5 risk 9), unless it is used for the upstream tars (Q-3).
