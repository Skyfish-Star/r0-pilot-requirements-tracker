# Deployment plan

Work item: WI-0001 Pilot requirements tracker. First written 2026-11-30, revised 2026-12-08 for RD-01 to RD-13
(`06-deployment/user-decisions.md`). Written by the release-engineer.
Status: **plan only. No command has been run on the target, and no result is recorded.**

How this plan is used:

- The person (Ralf) runs every command and pastes the output back. The release-engineer never runs anything on
  the NAS and never asks for remote access.
- Who runs a step: **P-WS** (the person at the Windows workstation), **P-NAS** (the person in an SSH session to
  `SSHrestrictedUser@192.168.1.252`, in `/volume1/tracker`), **P-EXT** (the person on the outside laptop, which is on
  another network and not on the home LAN, RD-20; the workstation stays on the LAN), **P-PHONE** (the person with the phone
  on mobile data, running a port-scanner app, for TC-184), **P-BROWSER** (the person as tester, in Edge), **USER** (the user decides, or acts at the router,
  at DNS or in DSM).
- Every command comes from `compose.yaml`, `src/deploy/configuration.md`, `src/deploy/*`, `.github/workflows/ci.yml`,
  `.github/scripts`, or the tools in `06-deployment/tools/`. A standard tool the repository does not name is marked
  **[tool]**. No flag of a repository tool is invented.
- **NAS docker commands are written with the prefix `sudo`** (`sudo docker ...`, `sudo docker compose ...`,
  `sudo bash ...`). RD-13: `SSHrestrictedUser` is in `administrators`, `sudo` asks for the password (it stays that
  way; the person types it, it is never pasted or written down), and `sudo docker` works (Docker Engine 24.0.2,
  Compose v2.20.1). `~/.docker/config.json` is not readable by that account: harmless with `sudo`. S-01 is run
  again at the start of every NAS session as a short check. NAS `python3` is 3.8.15 (RD-18): no repository
  Python tool runs on the NAS (see T-09); `seed_load_data.py` runs inside the app container and `timing.py` on the workstation.
  `sudo` does not pass the shell's environment, so the values of section 3 live in `/volume1/tracker/.env`, which
  `docker compose` reads (`configuration.md` section 2); `docker compose` is always run from `/volume1/tracker`.
- A secret is named by its file, never by its value. The person removes every password, token, session value and
  personal value (a client IP address, the first Admin's temporary password) from the output before pasting it.
- `src/deploy/configuration.md` is the document TC-198 calls `docs/configuration.md`; there is no `docs/` folder.

## Facts (all given; RD-13 to RD-19)

| Item | Value | Source |
| --- | --- | --- |
| NAS and SSH | `192.168.1.252`, user `SSHrestrictedUser` (in `administrators`, `sudo` with password) | RD-13, S-01 result |
| Docker | Engine 24.0.2, Compose v2.20.1 (Container Manager); DSM 7.4.1 (build 90080), kernel 3.10.108, cgroup v1 | RD-16, RD-17 |
| Project folder | `/volume1/tracker`: a new shared folder `tracker` (Recycle Bin off; no SMB, AFP or NFS except for administrators; hidden from network places; not used by Web Station) | RD-16 |
| Tar folder | `/volume1/tracker/tars` | RD-16 |
| Load-test folder | `/volume1/tracker/loadtest` (mode 0700; holds a generated password) | RD-16 |
| Secrets folder | `/volume1/@tracker-secrets`: a directory the person creates over SSH (S-08), not a shared folder, so File Station and SMB never list it | RD-16 |
| Backup store | the shared folder `RequirementsAppBackup` as designed | AD-17 |
| NAS python | 3.8.15 (the 3.9 package is also installed): `verify_release.py` (needs 3.12) is not run on the NAS; the fallback is used | RD-18 |
| VPN client subnet | `10.2.0.0/24`: no overlap with the LAN `192.168.1.0/24` or the Docker networks `10.231.10.0/24`, `10.231.20.0/24` | RD-18 |
| P-EXT | an outside laptop on another network, without a port scanner; `openssl` and `curl` are checked at S-07b. TC-181 by `openssl s_client`, TC-218 by `curl` from it; TC-184's scan by a scanner app on the phone on mobile data. The workstation stays on the LAN (RD-20, which amends RD-19) | RD-19, RD-20 |
| Uptime monitor | UptimeRobot free plan, 5-minute HTTPS check of `https://tracker.visalia.ch:8443`, from go-live | RD-15 |
| `<WS_RELEASE_DIR>` | a folder on the workstation for the downloaded artifacts | the person's choice |
| Still unknown | router make and model, and whether it does hairpin NAT for LAN clients that use the public name (checked at S-10). Without hairpin NAT the workstation on the LAN reaches the tracker through a hosts-file line `192.168.1.252 tracker.visalia.ch` **[tool]** (removed afterwards); the certificate is for the name, so TLS still verifies | |

## Decisions applied

| ID | Effect on this plan |
| --- | --- |
| RD-01 | The images are those of `gh run rerun 46162763455` (attempt 2): transfer-day steps T-01 to T-10 and their stop rules |
| RD-02 | The NAS pulls only `mariadb` and `caddy`, once, by the digests in `compose.yaml` (T-08); TC-195 is read accordingly |
| RD-03 | Rollback of the first release is removal to the clean host, rehearsed at the end of Stage A (`rollback-plan.md`) |
| RD-04 | Stage A uses test data; UAT steps 1 to 59 re-run in Edge on the NAS, with the D-20 watch (section 8) |
| RD-05 | `tools/seed_load_data.py` and `tools/timing.py` for TC-148, TC-199, TC-200, TC-201; reviewed by the person before use |
| RD-06 | TC-203 and NFR-004 are `accepted-risk` at G6; the 5-minute external check starts at go-live (S-27) |
| RD-07 | TC-173 asserts mode 0750, group `administrators` |
| RD-08 | `sbom-additions.md`, `tools/sbom-additions.json`, `tools/merge_sbom.py` feed the SBOM check (T-10); forged-row restore: CI evidence stands |
| RD-09 | Window 2026-12-08 to 2026-12-20 |
| RD-10 | `TRACKER_PUBLIC_HOST=tracker.visalia.ch`; the CNAME is added at Infomaniak (S-02) |
| RD-11 | Option B: router keeps 80 and 443 for Web Station and adds external 8443 to NAS 8443; a DSM reverse proxy rule `http://tracker.visalia.ch:80` to `http://localhost:8080` carries the ACME path; every URL is `https://tracker.visalia.ch:8443` |
| RD-12 | LAN `192.168.1.0/24` (router 192.168.1.1); Docker networks must overlap neither it nor the VPN client subnet (S-06) |
| RD-13 | NAS `192.168.1.252`, SSH user `SSHrestrictedUser`; S-01 checks sudo and docker (result recorded in the Facts table) |
| RD-14 | DD-02 decided: the four `FAIL` lines of the SBOM check are expected; every other line must pass; SD-15 and SD-17 are a phase 7 follow-up |
| RD-15 | UptimeRobot free plan is the 5-minute monitor (S-27) |
| RD-16 | Folders on the NAS as in the Facts table; S-07 and S-08 create and check them |
| RD-17 | Kernel 3.10.108 ignores `cpus:` and `pids_limit:`; S-01 records `docker info` limits and stops if `MemoryLimit` or `SwapLimit` is false; the accepted risk is noted at the load tests (S-17, TC-200, TC-201) |
| RD-18 | NAS python 3.8.15: fallback checks on the NAS (T-09); VPN subnet `10.2.0.0/24` has no overlap (S-06) |
| RD-19, RD-20 | The outside machine is a laptop on another network (RD-20 amends RD-19: not the workstation on a hotspot); TC-181 `openssl s_client` and TC-218 `curl` from it; TC-184's scan by a scanner app on the phone on mobile data; S-07b checks `openssl` and `curl` with a stop rule for TC-181 |

## Blockers and open findings

| # | Item | State |
| --- | --- | --- |
| DD-01 | The evidence images are gone; RD-01 replaces them by a re-run | open until T-02 to T-09 pass |
| DD-02 | `verify_release.py sbom` requires SortableJS, Lucide (with `LICENSE-lucide`) and mascot components that the product does not ship; with the real additions it prints exactly four `FAIL` lines (`sbom-additions.md`) | **accepted-risk by RD-14**: the four lines are expected, every other line must pass; follow-up in phase 7 |
| F-1 | S-01: docker through `sudo` | checked in RD-13 (works); repeated at S-01 as a session check |
| F-2 | Kernel limits (RD-17): `cpus:` and `pids_limit:` ignored | accepted-risk by RD-17, expires at the first phase 7 review; S-01 stops if `MemoryLimit` or `SwapLimit` is false |
| F-3 | The ACME path through DSM (RD-11) is unverified | checked at S-13, stop rule |
| F-4 | DNS checks of S-02 (AAAA of `roic.dscloud.biz`, CAA at Infomaniak) | checked at S-02 |
| F-5 | The directory `/volume1/@tracker-secrets` might be removed or rewritten by DSM | checked at S-08 |
| F-6 | Router hairpin NAT unknown | checked at S-10 |

## 1. Release

| Item | Value |
| --- | --- |
| Work item | WI-0001 |
| Release commit | `a37fbe1` on branch `wi-0001-coding` (not merged to `main`). The commits after it change only `work/` files (G5); S-03 proves it for the deployment files |
| CI run of the evidence build | run 46162763455 on a37fbe1: attempt 1 of 2026-11-28 (G5 evidence, artifacts expired); **attempt 2** (RD-01) is the release evidence |
| Target | the user's Synology DS916+ (DSM 7.4, Container Manager 24.0.2, AD-07) at `192.168.1.252`; backup store `/volume1/RequirementsAppBackup`, quota 50 GB (AD-17) |
| Window | 2026-12-08 to 2026-12-20 (RD-09) |
| Compose project | `tracker`; the one start command is `sudo docker compose up -d` |
| Release tag | `TRACKER_RELEASE=ci` (the CI images are tagged `tracker-app:ci`, `tracker-imgworker:ci`, `tracker-backup:ci`) |
| Public name and URL | `tracker.visalia.ch`; users open `https://tracker.visalia.ch:8443` |

### Images

A loaded image has no registry digest; its identity is the image ID (`docker image inspect --format '{{.Id}}'`) and
the sha256 of its tar. The two upstream images are pinned by registry digest.

| Image | Reference | Identity to deploy |
| --- | --- | --- |
| tracker-app | `tracker-app:ci` | tar sha256 (T-04) and image ID (T-07) of attempt 2 |
| tracker-imgworker | `tracker-imgworker:ci` | same |
| tracker-backup | `tracker-backup:ci` | same |
| db | `mariadb:11.4.14@sha256:3142de550b6cd60c30636e2b260eb2f923fe10a5675e88dc86a8ea09eacda8c5` | the digest in `compose.yaml`; pulled once (T-08) |
| proxy | `caddy:2.11.9@sha256:4851e54a46b206517c574821bb5cc67f170d2156041e9fbc4c9193b45e84a75b` | same |

Why the bytes are the scanned ones (`ci.yml`): the `images` job builds the three images once, scans them, saves them
and uploads them as `release-images` (kept 1 day); the `stack` job loads those same tars for the stack tests, e2e and
DAST. Within attempt 2 the built, scanned, tested and downloaded bytes are the same; the tar hash on the workstation
and on the NAS carries that across the transfer. The attempt-2 images are not those of attempt 1 (a rebuild differs,
DD-01); RD-01 makes attempt 2 the evidence.

## 2. Window check (2026-12-08 to 2026-12-20)

| Item | Expires | Against the window | Action |
| --- | --- | --- | --- |
| E-1 (26 findings in `gosu` of mariadb 11.4.14), E-2 (two in caddy 2.11.9), E-3 (41 with no fix in tracker-app and tracker-imgworker), TC-193 and SEC-063 accepted risk | 2026-12-25 (VD-23, CD-21) | Valid for the whole window; it ends five days before them | At T-02 compare the attempt-2 report-only scan with the G5 counts (41, 41, 0, 26, 2): a new finding stops the release. They expire before the one-month check of TC-203: renewal or the monthly rebuild is due before 2026-12-25 (phase 7) |
| Browser coverage (VD-03, VD-16, VD-20) | first phase 7 review | not dated | NAS keyboard run in Edge only |
| D-20 (VD-25) | the NAS acceptance re-run | the watch is in section 8 | a recurrence reopens D-20 and stops the release |
| TC-203 and NFR-004 accepted risk (RD-06) | first phase 7 review | not dated | the 5-minute check starts at go-live (S-27) |
| Let's Encrypt certificate | 90 days | renews by itself through the DSM rule | the DSM rule must stay; no external monitor before S-27 (THR-047) |

Nothing expires inside or before the window.

## 3. Values for this host

`/volume1/tracker/.env` (no secret in it):

```
TRACKER_PUBLIC_HOST=tracker.visalia.ch
TRACKER_RELEASE=ci
TRACKER_SECRETS_DIR=/volume1/@tracker-secrets
TRACKER_EDGE_NET=10.231.10.0
TRACKER_BACKEND_NET=10.231.20.0
TRACKER_PROXY_ADDRESS=10.231.10.10
```

`TRACKER_BACKUP_DIR` and `TRACKER_BACKUP_QUOTA_BYTES` keep their defaults. The two networks are the defaults of
`compose.yaml`: they avoid the LAN `192.168.1.0/24`; S-06 confirms against the VPN client subnet and Docker's own
networks, and if there is an overlap the person chooses two other unused /24 ranges, keeps the proxy address inside the
`edge` range, and records the values.

## 4. Before

### 4.1 Backup of the data

First release: no tracker data on the NAS, so nothing to back up. The person proves it with the "before" state (S-05):
no project container, volume or network, an empty `RequirementsAppBackup`, ports 8080 and 8443 free, and the state
of the Web Station sites (`http://www.visalia.ch/` and `https://www.visalia.ch/` headers from outside), which must
be the same afterwards.

Later releases: `sudo docker compose exec backup python3 /deploy/backup_job.py run --on-demand`, checked by exit
status 0, the Admin Status screen without a warning, and the new `manifest-YYYYMMDD.json` and `.minisig` in
`/volume1/RequirementsAppBackup`.

### 4.2 What the person records for rollback

Release 1: the "before" state of S-05 and the host facts. There are no running images. Later releases: the running
images and their IDs (`sudo docker compose images`; `sudo docker inspect --format '{{.Name}} {{.Image}}' $(sudo docker compose ps -aq)`),
the previous tars and `release.json`, and a `docker tag` of the running images to a label (`rollback-plan.md` part 5).

## 5. Steps

"Check" must hold before the next step. If it does not, the person stops and pastes what they saw; the
release-engineer records a defect and does not propose a code change. Output files go to `06-deployment/reports/`.

### Preparation (before the transfer day)

| Step | Who | Action or command | Check after |
| --- | --- | --- | --- |
| S-01 | P-NAS | Can this account run docker, and which limits does the kernel enforce? `id`; `sudo docker version`; `sudo docker compose version`; `sudo docker info --format 'PidsLimit={{.PidsLimit}} MemoryLimit={{.MemoryLimit}} SwapLimit={{.SwapLimit}} CPUCfsQuota={{.CPUCfsQuota}}'` (sudo asks for the password; do not use `sudo -n`, the password prompt stays, RD-13) | `id` lists `administrators`; both docker commands print client and server versions (RD-13 result: Engine 24.0.2, Compose v2.20.1). **Stop rules:** `sudo docker` cannot be run: stop all NAS steps, the user decides which account runs them; **`MemoryLimit=false` or `SwapLimit=false`: stop**, the memory limits of ADR-014 would not hold. Expected on this host (RD-17): `MemoryLimit=true`, `SwapLimit=true`, `PidsLimit=false`, `CPUCfsQuota=false`; the last two mean `cpus:` and `pids_limit:` of `compose.yaml` are ignored: an accepted risk (RD-17, expires at the first phase 7 review), noted again where the load tests run. Any other result than the expected four values is reported to the user before going on. Output: `S-01-account-and-limits.txt` |
| S-02 | USER, P-WS | DNS (RD-10): at Infomaniak add `tracker 3600 IN CNAME roic.dscloud.biz.`. Then **[tool]**: `nslookup tracker.visalia.ch`; `nslookup -type=AAAA roic.dscloud.biz`; `nslookup -type=CAA tracker.visalia.ch`; `nslookup -type=CAA visalia.ch` | `tracker.visalia.ch` resolves to the same address as `www.visalia.ch`. **Stop rules:** an AAAA record for `roic.dscloud.biz` (Let's Encrypt may validate over IPv6, straight to Web Station; the user decides); a CAA record that does not allow `letsencrypt.org`. Output: `S-02-dns.txt` |
| S-03 | P-WS | `git rev-parse HEAD` and `git diff --stat a37fbe1 HEAD -- compose.yaml Dockerfile src .github` **[tool]**; `gh auth status` **[tool]** | The diff is empty; `gh` is signed in to the repository's account. Output: `S-03-release-commit.txt` |
| S-04 | P-WS | Backup keys (`configuration.md` section 4): `age-keygen -o identity.txt`; `minisign -G -W -p backup.pub -s backup.key`; `python3 restore_verify.py fingerprint --public-key backup.pub` (in `src/deploy`; `python` on Windows). The recipient (`age1...`) goes into `recipient.txt`. The identity gets a passphrase or goes to a password manager (SEC-098); the fingerprint is kept offline | Files exist; the identity is not on the NAS or in the repository. Never paste the identity, a key file or the passphrase |
| S-05 | P-NAS | Host facts and "before" state: `sudo docker version`; `sudo docker compose version`; `uname -r`; `sudo docker info` (the warnings about PID and CPU limit support are the ones of RD-17); `df -h /volume1` (at least 70 GB free beyond DSM's use); `python3 --version` (expected 3.8.15, RD-18); `sudo docker ps -a`; `sudo docker volume ls`; `sudo docker network ls`; `sudo docker image ls`; `ls -la /volume1/RequirementsAppBackup`; `netstat -tln` **[tool]** (nothing on 8080 or 8443). P-EXT (after S-07b): `curl -sI http://www.visalia.ch/` and `curl -sI https://www.visalia.ch/` **[tool]** | Facts in `S-05-host-facts.txt`. The limits are those of S-01. `python3` is older than 3.12, so `verify_release.py` is not run on the NAS and the fallback of T-09 is used (RD-18); no Python is installed or upgraded on the host |
| S-06 | USER, P-NAS | Docker networks (RD-12): the person reads the VPN server's **client subnet** in DSM's VPN Server settings (RD-18 says `10.2.0.0/24`; the person confirms it) and writes it down; `sudo docker network ls` and `sudo docker network inspect` of each existing network (none of the project's expected: RD-12) | The two ranges of section 3 (`10.231.10.0/24`, `10.231.20.0/24`) overlap none of: `192.168.1.0/24`, `10.2.0.0/24`, any Docker network. If one does, the ranges are changed in `.env` first. Output: `S-06-networks.txt` |
| S-07 | USER | DSM checklist of `configuration.md` section 7 (shared folder `RequirementsAppBackup` on Volume 1 with the 50 GB quota, Recycle Bin off, no SMB or NFS for other users, no snapshot schedule keeping deleted files over 30 days, DSM and Container Manager updated, NTP on), plus the shared folder `tracker` of RD-16 (`/volume1/tracker`: Recycle Bin off; no SMB, AFP or NFS access except for administrators; hidden from network places; not used by Web Station) and the folders `/volume1/tracker/tars` and `/volume1/tracker/loadtest` (mode 0700, created over SSH: `mkdir -m 700`), ticked with dates (also TC-192) | `S-07-dsm-checklist.txt`; `ls -ld /volume1/tracker /volume1/tracker/tars /volume1/tracker/loadtest` **[tool]** shows the owner and modes |
| S-07b | P-EXT | On the outside laptop (RD-20), on its other network, not on the home LAN: `openssl version`; `curl --version`; `curl -sI https://www.visalia.ch/` shows it reaches the public site | both tools print a version. **Stop rule for TC-181:** if `openssl` is missing, TC-181 cannot be run with the specified tool; the person stops that case and the user decides (another machine or a tool). Without `curl` TC-183, TC-218 and the V-3 to V-5 checks stop in the same way. TC-184's scan uses the phone on mobile data (S-18), and no tool is installed on the laptop. Output: `S-07b-ext-tools.txt` |

### Transfer day (RD-01, RD-02): the artifact lives 24 hours, so T-01 to T-06 are done in one sitting

| Step | Who | Action or command | Check after |
| --- | --- | --- | --- |
| T-01 | P-WS | `gh run rerun 46162763455`; note the time | attempt 2 starts |
| T-02 | P-WS | `gh run watch 46162763455`, then `gh run view 46162763455` | **Every job success.** Also the counts equal those of G5: regression `1337 passed, 46 skipped`, compose tests `4 passed`, stack `1 passed` and `25 passed, 1 deselected`, e2e `32 passed`, DAST 0 FAIL, image gate 0 for the three project images, and the report-only scan 41, 41, 0, 26, 2. **Stop rule:** any failed job, above all the HIGH or CRITICAL gate, or any new finding: the release stops; a fix needs code, so the user decides whether to reject G5. No second re-run without the user. Output: `T-02-ci-attempt-2.txt` |
| T-03 | P-WS | Within 24 hours of the upload: `gh run download 46162763455 --name release-images --dir <WS_RELEASE_DIR>` and `gh run download 46162763455 --name sbom --dir <WS_RELEASE_DIR>` | `tracker-app.tar`, `tracker-imgworker.tar`, `tracker-backup.tar` and `sbom.json` exist |
| T-04 | P-WS | `Get-FileHash -Algorithm SHA256 <each tar>` **[tool, PowerShell]** | Three hashes in `T-04-tar-hashes.txt` |
| T-05 | P-WS | `scp` **[tool]** the three tars and `sbom.json` to `/volume1/tracker/tars` on `192.168.1.252`; the files `compose.yaml`, the folders `src/deploy` and `src/static_client/static` of commit a37fbe1 and the folder `06-deployment/tools` to `/volume1/tracker`; `backup.key` and `recipient.txt` to a temporary folder | files arrive |
| T-06 | P-NAS | `sha256sum /volume1/tracker/tars/*.tar` **[tool]** | Each hash equals T-04. **Stop rule:** any difference: delete the files and copy again; a second difference stops the release. Also `sha256sum` of `compose.yaml` and `src/deploy/Caddyfile` equals the workstation's. Output: `T-06-nas-hashes.txt` |
| T-07 | P-NAS | `sudo docker load -i /volume1/tracker/tars/tracker-app.tar`, the same for `tracker-imgworker.tar` and `tracker-backup.tar`; then `sudo docker image inspect --format '{{.Id}}' tracker-app:ci` and the same for the other two | The three IDs are written in `T-07-image-ids.txt`; `sudo docker image ls` shows the three project images |
| T-08 | P-NAS | The two upstream images, once, by the digest of `compose.yaml` (RD-02): `sudo docker pull mariadb:11.4.14@sha256:3142de550b6cd60c30636e2b260eb2f923fe10a5675e88dc86a8ea09eacda8c5`; `sudo docker pull caddy:2.11.9@sha256:4851e54a46b206517c574821bb5cc67f170d2156041e9fbc4c9193b45e84a75b`; `sudo docker image ls --digests`; `grep -n 'sha256:' compose.yaml` **[tool]** | The two digests listed equal those of `compose.yaml`. No project image was pulled: the project images came from `docker load` only (the "before" list of S-05 had none, and nothing is pulled by tag). Output: `T-08-upstream-pull.txt` |
| T-09 | P-NAS | In `/volume1/tracker`: `sudo python3 src/deploy/verify_release.py record --out /volume1/tracker/tars/release.json --tar-dir /volume1/tracker/tars --image tracker-app=tracker-app:ci --image tracker-imgworker=tracker-imgworker:ci --image tracker-backup=tracker-backup:ci` (the command of ci.yml), then `... verify_release.py tars --record /volume1/tracker/tars/release.json --tar-dir /volume1/tracker/tars`, `... images --record /volume1/tracker/tars/release.json`, `... compose --file compose.yaml` | `tars`, `images` and `compose` print `OK`. The record is made on the NAS, so it protects the later steps (reboot, the next release); the link to the CI is the hash of T-06. Output: `T-09-verify-release.txt`. **On this NAS `python3` is 3.8.15 (RD-18), so the `sudo python3 src/deploy/verify_release.py ...` commands of this row are not run; the fallback is the procedure**: `sha256sum /volume1/tracker/tars/*.tar` equal to T-04 (T-06); `sudo docker image inspect --format '{{.Id}}' tracker-app:ci` (and the other two) equal to T-07; the two upstream images by digest (T-08); `sudo docker compose config` showing `pull_policy: never` on all eight services (volinit, db, migrate, app, imgworker, proxy, maintenance, backup). The record is written by hand into `T-09-release-record.txt` (name, reference, image ID, tar sha256), and the report says the script could not run (RD-18) |
| T-10 | P-WS | SBOM (RD-08, RD-14). The NAS cannot run `verify_release.py` (Python 3.8), so this step is run on the **workstation**, which has Python 3.13 and the repository: `python work/WI-0001/06-deployment/tools/merge_sbom.py --ci <WS_RELEASE_DIR>/sbom.json --additions work/WI-0001/06-deployment/tools/sbom-additions.json --out sbom-release.json` (the person has reviewed `sbom-additions.md` and both files), then `python src/deploy/verify_release.py sbom --sbom sbom-release.json --static-dir src/static_client/static` (no `--record`: the NAS record is not on the workstation; this check of the record is only about Bootstrap JavaScript files, which the static folder check already covers) | Expected (RD-14), as written in `sbom-additions.md`: exactly four `FAIL` lines (SortableJS, Lucide, mascot, `LICENSE-lucide`) and **every other line passes** (nothing about HTMX, segno, the Bootstrap CSS or a Bootstrap JavaScript file). Anything else is a new defect. Output: `T-10-sbom.txt` |

### Stage A: install, test, rehearse (test data only)

| Step | Who | Action or command | Check after |
| --- | --- | --- | --- |
| S-08 | P-NAS | The secrets directory (RD-16), created over SSH, not a shared folder: `sudo mkdir /volume1/@tracker-secrets` **[tool]**; **check that DSM leaves it alone**: `sudo ls -ld /volume1/@tracker-secrets`, and again after the DSM checks of S-07 and at the reboot test (S-20); then `sudo bash src/deploy/make_secrets.sh /volume1/@tracker-secrets --age-recipient <tmp>/recipient.txt --signing-key <tmp>/backup.key`; delete `backup.key` and `recipient.txt` from the NAS | `created:` for all 11 names and `ownership set: folder root:root 0711, files root:<group> 0440`; `sudo ls -ln /volume1/@tracker-secrets` **[tool]**; File Station and the DSM shared-folder list do not show it. **Stop rule:** if DSM removes or rewrites the directory or its contents, stop; the user decides where the secrets live. Output: `S-08-secrets.txt` |
| S-09 | P-NAS | Write `.env` of section 3; `sudo docker compose config --quiet` | no error |
| S-10 | USER | Router (RD-11): keep external 80 and 443 for Web Station and add **one** rule, external 8443 to `192.168.1.252:8443` (TCP). Note whether the router does hairpin NAT: from the workstation on the LAN, `curl -sI https://www.visalia.ch/` **[tool]** (the public name of the other site) shows whether the public address answers from inside | The user states the rule list; the person sees exactly that one new rule (TC-184). Without hairpin NAT the workstation uses the hosts-file line of the Facts table for the tracker's name (removed at the end) |
| S-11 | USER | DSM reverse proxy rule (RD-11): source HTTP, host name `tracker.visalia.ch`, port 80; destination HTTP, `localhost`, port 8080. The rule is made **before** the stack starts, so Caddy's first certificate request already has its path (failed validations are limited by Let's Encrypt) | The rule exists; `www.visalia.ch` still answers as in S-05 (P-EXT `curl -sI http://www.visalia.ch/`, same as before) |
| S-12 | P-NAS | `sudo docker compose up -d`, then `sudo docker compose ps -a` until stable, then `sudo docker compose logs --no-color proxy` | `volinit` and `migrate` exited with code 0; `db`, `app`, `imgworker`, `proxy`, `maintenance`, `backup` healthy (CI waits up to 420 s). No line of `up` says "Pulling". Output: `S-12-up.txt` |
| S-13 | P-EXT, P-NAS | **ACME path check, with a stop rule.** (a) P-EXT: `curl -sI http://tracker.visalia.ch/`; (b) P-NAS: the proxy log of S-12 for the certificate of `tracker.visalia.ch`; (c) P-EXT: `curl -sI https://tracker.visalia.ch:8443/login` | (a) a permanent redirect to `https://tracker.visalia.ch/` **carrying Caddy's headers** (`x-content-type-options: nosniff`, `referrer-policy: same-origin`, `content-security-policy`), not Web Station's page: this proves the DSM rule reaches Caddy; (b) a certificate obtained for `tracker.visalia.ch`; (c) status 200 and no certificate error. **Stop rule:** if (a) shows anything else, or (b) shows an ACME error, the person runs `sudo docker compose stop proxy` once, pastes the output and waits: no repeated tries, and the release stops; DSM cannot do the rule, so the user decides again (RD-11). Output: `S-13-acme-path.txt` |
| S-14 | P-NAS | `sudo docker compose exec app python manage.py create_first_admin` | Prints the login name and a one-time password (valid 24 hours); the person pastes it with the password replaced by `<removed>` |
| S-15 | P-BROWSER | Smoke test (section 6) | all checks pass |
| S-16 | P-NAS | Tool review and load data (RD-05, TC-199 to TC-201): the person has read `tools/seed_load_data.py` and `tools/timing.py` (each docstring says what it creates and how it is removed). `umask 077`, then `sudo docker compose exec -T -e LOAD_USERS=50 -e LOAD_ITEMS=2000 -e LOAD_ATTACH_BYTES=0 app python manage.py shell < tools/seed_load_data.py > /volume1/tracker/loadtest/seed-1.txt 2> /volume1/tracker/loadtest/seed-1-progress.txt` | `seed-1-progress.txt` ends "done"; it holds no secret and is pasted. `seed-1.txt` holds a password and is **not** pasted |
| S-17 | P-WS | `scp` `/volume1/tracker/loadtest/seed-1.txt` to the workstation (mode 0600). TC-199, TC-200 as in section 7. Then the second seeding for TC-201: `sudo docker compose exec -T -e LOAD_EXTEND=1 -e LOAD_ITEMS=8000 -e LOAD_ATTACH_BYTES=5000000000 app python manage.py shell < tools/seed_load_data.py > /volume1/tracker/loadtest/seed-2.txt 2> /volume1/tracker/loadtest/seed-2-progress.txt`; copy `seed-2.txt`; TC-201 and TC-148 as in section 7 | Results in the report; free space on Volume 1 checked before (5 GB of files, and 10 GB must stay free on the attachment volume, SEC-092). **Accepted risk noted with these results (RD-17):** this host ignores `cpus:` and `pids_limit:`, so the timings are those of a stack without CPU fairness and without a process cap; NFR-002 must still pass, and the report states the `S-01` values next to the figures. The workstation is on the LAN; the timings are LAN timings, and the link of TC-199 (50 Mbit/s) is stated by the person |
| S-18 | P-NAS, P-EXT, P-PHONE, P-WS, USER | The other `deployment` cases of section 7, in the order given there | each case has its evidence |
| S-19 | P-BROWSER | NAS acceptance re-run (section 8): UAT steps 1 to 59 in Edge, with the D-20 watch | all steps `pass`, no recurrence |
| S-20 | P-NAS, USER | Reboot test (ADR-014): restart the NAS from DSM; then `sudo docker compose ps -a`; Admin Status screen | every service healthy, app serving, the catch-up backup done if the last success was over 26 hours old, no partial set accepted, **and the DSM rule and the router rule still work** (S-13 (a) and (c) again). Output: `S-20-reboot.txt` |
| S-21 | P-NAS | Rollback rehearsal: `rollback-plan.md` part 3, ending with the second install | Stage A removed; the second install passes S-12 to S-15 |

### Stage B: go-live state

| Step | Who | Action or command | Check after |
| --- | --- | --- | --- |
| S-22 | P-NAS | The second install of S-21 is the go-live state: no test account, item or file; a first Admin from `create_first_admin` | Smoke test of section 6 passes; `sudo docker compose ps -a` healthy |
| S-23 | P-EXT, P-NAS | S-13 again for the new certificate | (a), (b), (c) as before |
| S-24 | USER | Go-live decision against section 6.2 | recorded in the report |
| S-25 | USER, P-BROWSER | The first real accounts are made by the Admin in the app | |
| S-26 | P-NAS | After the first nightly run: Admin Status screen shows a successful backup without a warning | recorded |
| S-27 | USER | UptimeRobot, free plan (RD-15): the person creates the account and an HTTPS monitor of `https://tracker.visalia.ch:8443` with a 5-minute interval; it starts at go-live | the first successful checks are seen in UptimeRobot; phase 7 records the month's uptime report |

## 6. Verification after deployment

### 6.1 Smoke test (S-15 and again S-22)

| # | Check | Command or action | Passes when |
| --- | --- | --- | --- |
| V-1 | Every service is up | `sudo docker compose ps -a` | `volinit` and `migrate` exited (0); six services running and healthy |
| V-2 | Limits are enforced | `sudo docker stats --no-stream` **[tool]** | LIMIT shows 1 GiB for db and app, 1.25 GiB for imgworker, 256 MiB for proxy and maintenance, 512 MiB for backup (ADR-014) |
| V-3 | HTTP on the tracker's name redirects (RD-11) | P-EXT: `curl -sI http://tracker.visalia.ch/` **[tool]** | a permanent redirect to `https://tracker.visalia.ch/` with Caddy's headers. **Known limitation (RD-11):** the redirect carries no port, so a browser that follows it lands on Web Station; phase 7 records it |
| V-4 | HTTPS answers with a valid certificate | P-EXT: `curl -sI https://tracker.visalia.ch:8443/login` **[tool]** | 200, no certificate error, issuer Let's Encrypt, headers `strict-transport-security: max-age=31536000`, `content-security-policy`, `x-content-type-options: nosniff`, `referrer-policy: same-origin` |
| V-5 | `/healthz` is not routed | P-EXT: `curl -s -o /dev/null -w '%{http_code}' https://tracker.visalia.ch:8443/healthz` **[tool]** | `404` |
| V-6 | First Admin signs in and enrols | P-BROWSER: UAT steps 1 to 8 at `https://tracker.visalia.ch:8443` | the item list opens |
| V-7 | A file upload works | P-BROWSER: create an item and attach a small PNG | the attachment is listed |
| V-8 | A backup runs | `sudo docker compose exec backup python3 /deploy/backup_job.py run --on-demand` | exit 0; the Admin Status screen shows the time and no warning |
| V-9 | The logs hold no error | `sudo docker compose logs --no-color --tail 200` | no ERROR line or traceback; no secret in what is pasted |
| V-10 | Web Station is unharmed | P-EXT: `curl -sI http://www.visalia.ch/` and `curl -sI https://www.visalia.ch/` **[tool]** | same status and headers as at S-05 |

### 6.2 Keep or roll back

Keep (go-live) only when all hold:

1. V-1 to V-10 pass at S-15 and S-22.
2. Every `deployment` case of section 7 is `pass`, except TC-203 (`accepted-risk`, RD-06); TC-148, TC-199, TC-200
   and TC-201 pass (SD-22).
3. TC-216, TC-215 and TC-206 pass on the NAS and D-20 did not recur.
4. The rollback rehearsal passed.
5. No open defect of high severity (DD-01 resolved by T-02 to T-09; DD-02 decided by the user); no expired exception.

Roll back (`rollback-plan.md`) when: V-1 to V-10 fail and configuration alone cannot fix it; the ACME path does not
work (S-13); an image or tar differs from the record; a defect needs code (the user decides about G5); D-20 recurs and
the user does not accept it; a case fails and the user records no accepted risk.

## 7. Procedures for the 20 `deployment` test cases

URL of the app everywhere: `https://tracker.visalia.ch:8443`. Order: TC-195 and TC-198 come with the install (T-06
to T-09, S-12, S-14). TC-191, TC-192, TC-234, TC-184, TC-181, TC-183, TC-174, TC-218 follow the smoke test.
TC-199 and TC-200 (after S-16), then TC-201 and TC-148 (after S-17). TC-173, TC-178, TC-176, TC-177 share the first
nightly cycle (item X in the evening of day 1, the 01:30 UTC backup, item Y after it, then the restore). TC-180 is on the
workstation. TC-203 is an accepted risk (RD-06).

Helper for the NAS shell (the pattern of `configuration.md` section 8.3, with the query as an argument; it prints no secret):

```
dbq() { sudo docker compose exec -T db sh -c 'exec mariadb -uroot -p"$(cat /run/secrets/db_root_password)" -N -B -e "$0"' "$1"; }
```

### TC-148 (NFR-013): upload of 10,000,000 bytes in 30 s over 10 Mbit/s

- Where: a client machine on a link shaped to 10 Mbit/s (router rule or the operating system's shaping; the person's
  setup), the file `<IMAGE_10MB>`: a valid image of exactly 10,000,000 bytes that the person makes with any image tool.
- Command (after S-17, seed 2 copied): `python timing.py upload --base https://tracker.visalia.ch:8443 --creds seed-1.txt seed-2.txt --file <IMAGE_10MB> --count 10`
- Expected: All 10 times are at most 30 s. The script prints each time and `all at most 30 s: yes`. The app allows
  30 uploads an hour per user: do not repeat more than twice an hour. The person also confirms one upload in the browser.
- Evidence: `report: TC-148-upload-times.txt`; `manual:` for the link setting (name the shaping method and the measured rate).

### TC-173 (SEC-055): the nightly backup set (read under RD-07)

- Where: the NAS, after the first nightly run (01:30 UTC).
- Commands:
  ```
  ls -ln /volume1/RequirementsAppBackup
  ls -ldn /volume1/RequirementsAppBackup
  head -c 40 /volume1/RequirementsAppBackup/<newest db-YYYYMMDD.sql.gz.age> | od -c
  sudo docker volume ls
  ```
  In DSM, Shared Folder, `RequirementsAppBackup`: the person reports whether it is exported by SMB or NFS, and lists the
  permissions of every other DSM user on it.
- Expected (RD-07): a set from the last 24 hours exists; the dump is unreadable without the key (`od -c` shows
  `age-encryption.org/v1`, no SQL text); it is in its own folder, not on the live data folders; **mode 0750, owner UID 10003, group
  `administrators`**; it is not exported as an SMB share and no other NAS user (outside `administrators`) has any permission on it.
- Evidence: `report: TC-173-backup-folder.txt`; `manual:` for the DSM checks.

### TC-174 (SEC-056): the age private identity is not on the NAS

- Commands (names only): `grep -rl 'AGE-SECRET-KEY-' /volume1/RequirementsAppBackup /volume1/tracker /volume1/@tracker-secrets /volume1/tracker/tars /volume1/tracker/loadtest <home of SSHrestrictedUser>`; `sudo grep -rl '^age1' /volume1/@tracker-secrets`; and the same first `grep` over Docker's root folder (`sudo docker info --format '{{.DockerRootDir}}'`, run with `sudo`).
- Expected: Only the public recipient is found on the NAS; the private identity is not found anywhere on it: the first
  command prints nothing; the second lists exactly `/volume1/@tracker-secrets/backup_age_recipient`.
- Evidence: `report: TC-174-identity-search.txt`.

### TC-176 (SEC-057, NFR-006, SEC-058, SEC-085): restore with a stopwatch

- Where: the NAS stack with the Stage A data (including the load data, so the time is realistic), the workstation with the age
  identity, `backup.pub` and the offline fingerprint, a stopwatch.
- Before: `dbq "SELECT (SELECT COUNT(*) FROM tracker.item), (SELECT COUNT(*) FROM tracker.attachment), (SELECT COUNT(*) FROM tracker.user_account)"` and `sudo docker compose exec -T app sh -c 'find /data/attachments -path /data/attachments/incoming -prune -o -type f -print | wc -l'`.
- Start the stopwatch; follow `configuration.md` section 8 "Restore of night D", steps 1 to 6:
  1. `sudo docker compose exec app python manage.py begin_restore`, then `sudo docker compose stop proxy app maintenance`.
  2. Workstation: copy the chain from the store, then `python3 restore_verify.py verify --store <folder> --label D --public-key backup.pub --expected-fingerprint <offline value> --record-out record.json`.
  3. Scratch MariaDB first (the document describes it; **the repository holds no command for it**, so the person writes down the
     exact command used and the release-engineer records the gap), counts compared with the manifest, then `python3 restore_verify.py restore --store <folder> --label D --public-key backup.pub --expected-fingerprint <offline value> --age-identity identity.txt --db-sink "<command>" --att-sink "<command>" --record-out record.json` with the two sinks as in the document (over `ssh SSHrestrictedUser@192.168.1.252`, with `sudo docker compose ...` in them).
  4. Normal case: audit tables and ledger stay.
  5. `sudo docker compose run --rm --no-deps app python manage.py post_restore`, then `sudo docker compose up -d`.
  6. The wipe steps of `record.json`; keep the record.
- After: stop the stopwatch when the app opens; repeat the count commands.
- Expected: The restore completes in at most 4 hours, item and attachment counts match the source, and the procedure holds a dated
  successful restore record (`reports/TC-176-restore-record.txt`). The forged-row part of the restore (promotion and
  anonymisation rows) stands on the CI evidence TC-169 to TC-171 and TC-303 (RD-08).
- Evidence: `report:` for the commands, `manual:` for the stopwatch time.

### TC-177 (SEC-091): nothing plain remains after the restore

- Commands: `find /volume1 -xdev \( -name '*.sql' -o -name '*.sql.gz' -o -name '*.tar' -o -name '*.tar.gz' -o -name 'identity*' \) -not -path '*/@docker/*' 2>/dev/null` (repeat for each mounted volume); `grep -rl 'AGE-SECRET-KEY-' /volume1/tracker /volume1/@tracker-secrets /volume1/tracker/tars /volume1/tracker/loadtest /tmp <home of SSHrestrictedUser>`; `dbq "SHOW DATABASES"`. The release tars in `/volume1/tracker/tars` (`tracker-*.tar`) are image files, not backup data; the person lists them separately.
- Expected: None remain (no plain dump, no decrypted attachment tar, no identity), scratch databases are dropped (`SHOW DATABASES`
  lists system schemas, `tracker`, `tracker_audit`, `tracker_ops`), and the restore record lists the wipe steps.
- Evidence: `report: TC-177-leftovers.txt`.

### TC-178 (NFR-005): RPO of 24 hours

- Commands: evening of day 1, as Triager create item "X before backup". After the 01:30 UTC run has finished read its time T on
  the Admin Status screen; create item "Y after backup"; restore that night (TC-176) and look for both items in the app.
- Expected: X is present and Y is missing, and the loss is at most 24 hours.
- Evidence: `manual:` with T and the times of X and Y; `report:` of the restore.

### TC-180 (SEC-098): keys protected on the workstation, fingerprint checked

- Commands (PowerShell, workstation; never print the identity):
  ```
  ssh-keygen -y -P "" -f <SSH private key used for SSHrestrictedUser>
  (Select-String -Path <identity file> -Pattern 'AGE-SECRET-KEY-' -SimpleMatch).Count
  python3 restore_verify.py verify --store <folder> --label D --public-key backup.pub --expected-fingerprint <a WRONG value> --record-out wrong.json
  python3 restore_verify.py verify --store <folder> --label D --public-key backup.pub --expected-fingerprint <the offline value> --record-out right.json
  ```
  (`ssh-keygen`, `Select-String`: **[tool]**). If the NAS login uses a password and no key, the person says so and the SSH part is `manual:`.
- Expected: The keys are protected (the SSH command fails with an "incorrect passphrase" message and prints no key; the count is 0
  because the identity is passphrase-encrypted, or the person reports it is in a password manager); the wrong fingerprint is refused
  (`restore_verify: REFUSED:` and exit status 1) and the right one is recorded (`restore_verify: verified: night D`).
- Evidence: `report: TC-180-keys.txt`; `manual:` for the password manager.

### TC-181 (SEC-042): TLS (read under RD-11: the tracker's TLS is on port 8443, port 80 is the ACME path)

- Where: the outside laptop (P-EXT, RD-20) with `curl` and `openssl s_client` **[tool]**, after S-07b. No scanner is installed (RD-19, RD-20).
  **Stop rule:** if S-07b showed `openssl` missing, this case is not run and the user decides.
- Commands:
  ```
  curl -sI http://tracker.visalia.ch/
  openssl s_client -connect tracker.visalia.ch:8443 -servername tracker.visalia.ch -tls1
  openssl s_client -connect tracker.visalia.ch:8443 -servername tracker.visalia.ch -tls1_1
  openssl s_client -connect tracker.visalia.ch:8443 -servername tracker.visalia.ch -tls1_2
  openssl s_client -connect tracker.visalia.ch:8443 -servername tracker.visalia.ch -tls1_3
  openssl s_client -connect tracker.visalia.ch:8443 -servername tracker.visalia.ch -tls1_2 -cipher 'AES128-SHA:AES256-SHA:ECDHE-RSA-AES128-SHA:ECDHE-RSA-AES256-SHA:DHE-RSA-AES256-GCM-SHA384'
  ```
  (each `s_client` ends with Ctrl-D or `</dev/null`; the person pastes the "Protocol" and "Cipher" lines and any "handshake failure" or "no protocols available" line.)
  Limits of the tool, stated so the result is not over-read: a modern `openssl` may refuse `-tls1` and `-tls1_1` itself (then the output says the
  option or the protocol is unavailable, which proves nothing about the server), and `s_client` shows the one suite it negotiates, not the list the server
  accepts, so a full cipher scan is **not possible with this tool**. The CI stack test of TC-181 (`tests/test_security_stack.py::test_the_running_proxy_refuses_old_tls_and_weak_suites_and_offers_tls_13`)
  ran the same Caddyfile suites against the CI proxy. If the person's `openssl` cannot show a server refusal for TLS 1.0 and 1.1, that part of the case and the cipher
  list stay `not shown by this tool` and the user decides (for example a one-time online TLS test of `tracker.visalia.ch:8443`, which sends only the public name to an outside service, or another machine with a scanner); the plan does not assume it.
- Expected: Port 80 redirects to HTTPS (a permanent redirect to `https://tracker.visalia.ch/`; it carries no port, RD-11 limitation);
  TLS 1.0 and 1.1 fail (a handshake failure from the server, not a client-side refusal); TLS 1.2 and TLS 1.3 handshakes succeed and the negotiated TLS 1.2 suite is ECDHE with AES-GCM or ChaCha20-Poly1305
  (`ECDHE-ECDSA-AES256-GCM-SHA384` or another of the six in the Caddyfile `ciphers` line); the CBC and non-ECDHE offer is refused (handshake failure); and the full list of TLS 1.2 suites is shown only as far as the tool allows, as said above.
- Evidence: `report: TC-181-tls.txt`, naming the laptop and its `openssl version`.

### TC-183 (SEC-043): HSTS through the real proxy

- Where: P-EXT. Command: `curl -sI https://tracker.visalia.ch:8443/login` **[tool]**.
- Expected: The header has max-age at least 31536000 (`strict-transport-security: max-age=31536000`).
- Evidence: `report: TC-183-hsts.txt`.

### TC-184 (SEC-044, SEC-082): exposure (read under RD-11)

- Where: P-PHONE (RD-20): a port-scanner app on the phone **on mobile data, not on the home Wi-Fi**, scans the public address `tracker.visalia.ch`; the workstation on the LAN checks the NAS LAN address with PowerShell `Test-NetConnection` per port **[tool]**; the person reads the router. No scanner is installed.
- Commands:
  ```
  phone app, target tracker.visalia.ch: ports 22, 80, 443, 3306, 5000, 5001, 8080, 8443 (and the app's common-ports list)
  Test-NetConnection 192.168.1.252 -Port 3306    (workstation, PowerShell; also 22, 5000, 5001, 8080, 8443)
  sudo docker compose ps
  sudo docker compose config
  ```
  A phone app scans a list of ports, not all 65,535: the report says which ports were scanned and with which app. The result then holds for those ports only, and the person says so.
- Expected (RD-11): for the tracker, exactly external 8443 reaches Caddy, plus the ACME path on port 80 through DSM; no other tracker
  port is reachable from outside: 8080, 3306 (database), 5000, 5001 (DSM) and 22 (SSH) are closed from outside; the database has no
  published port (`PORTS` empty for `db`); the router adds exactly one rule for the tracker, external 8443. Ports 80 and 443 stay open for
  Web Station and the person confirms they serve the Web Station site and not the tracker (apart from the ACME path for the tracker's host name). Any
  other open port found (for example mail ports, the MX points to the NAS) is listed and named as existing and not part of the tracker.
- Note: on the LAN address 8080 and 8443 are open by design (compose.yaml); the LAN scan is recorded as it is.
- Evidence: `report: TC-184-scan-outside.txt`, `TC-184-scan-lan.txt`, `TC-184-compose.txt`; `manual:` for the router.

### TC-191 (SEC-083): secret files

- Commands:
  ```
  sudo ls -ldn /volume1/@tracker-secrets
  sudo ls -ln /volume1/@tracker-secrets
  cat /volume1/@tracker-secrets/django_secret_key > /dev/null
  sudo docker run --rm --user 10001:10001 --network none -e CHECK_SECRETS=/run/secrets/django_secret_key -v /volume1/@tracker-secrets/django_secret_key:/run/secrets/django_secret_key:ro --entrypoint /deploy/entrypoint.sh tracker-app:ci true
  ```
  The `cat` is run as `SSHrestrictedUser` without sudo, or as another non-root DSM user (expected `Permission denied`). The `docker run` starts the
  app image as the app user without its group `10101` (compose.yaml gives it through `group_add`). The person reports whether `/volume1/@tracker-secrets`
  appears as a DSM shared folder or SMB share.
- Expected: Files are root-owned 0440 with one group each (11 names, groups 10101 to 10111; folder `root:root` 0711), are unreadable by
  other users, are not shared, and the service refuses to start with a message (`entrypoint: the secret file /run/secrets/django_secret_key is
  missing or this service may not read it (owner, group, group_add)`, exit status 78).
- Evidence: `report: TC-191-secrets.txt`; `manual:` for SMB.

### TC-192 (SEC-097): DSM checklist

- Commands: only `grep '^docker:' /etc/group` **[tool]**.
- Items to tick with a date: admin two-step verification on; DSM and package auto-update on; Docker group members listed and each known;
  third-party packages listed and each needed; the SSH setting recorded (the account `SSHrestrictedUser`); DSM ports 5000 and 5001 and SSH
  not forwarded at the router; the section 7 items of `configuration.md`.
- Expected: Every checklist item is ticked with a dated record and none fails.
- Evidence: `manual: Ralf, <date>, checklist ticked item by item`, with `report: TC-192-docker-group.txt`.

### TC-195 (SEC-096): `verify_release` and no pulled image (read under RD-02)

- Commands: T-06 to T-09: `sha256sum`, `sudo docker load`, `verify_release.py record`, `tars`, `images`, `compose`, `sudo docker image ls` before and after.
- Expected: It passes (`tars`, `images`, `compose` print `OK`) and no image was pulled: the project images came only from `docker load`;
  the only pulls are the two upstream images, once, by the digest of `compose.yaml` (RD-02); `sudo docker compose up -d` printed no "Pulling".
- Evidence: `report: T-06-nas-hashes.txt`, `T-08-upstream-pull.txt`, `T-09-verify-release.txt`, `S-12-up.txt`.

### TC-198 (NFR-011): the document and the one start command

- Where: the NAS, clean host (the "before" state).
- Commands: follow `src/deploy/configuration.md` and run `sudo docker compose up -d` and `sudo docker compose exec app python manage.py create_first_admin`.
  The person lists every step needed that the document lacks. Known deviations from the document under RD-11 and RD-02, to be listed as
  such and not as failures of the case: section 6 says forward 80 to 8080 and 443 to 8443 (here: one rule, external 8443 to 8443, plus the
  DSM rule); section 5 says the upstream images come in the tar (here: pulled once by digest). Settings: `grep -o '\${TRACKER_[A-Z_]*' compose.yaml | sort -u` **[tool]** lists eight variables
  (`TRACKER_BACKEND_NET`, `TRACKER_BACKUP_DIR`, `TRACKER_BACKUP_QUOTA_BYTES`, `TRACKER_EDGE_NET`, `TRACKER_PROXY_ADDRESS`,
  `TRACKER_PUBLIC_HOST`, `TRACKER_RELEASE`, `TRACKER_SECRETS_DIR`), each a row of the table in section 2 of the document.
- Expected: All services are healthy, the document lists every setting, the first Admin can log in (UAT steps 1 to 8).
- Evidence: `report: S-12-up.txt`, `TC-198-settings.txt`; `manual:` for the login and the list of missing steps.

### TC-199 (NFR-001): list render time (RD-05)

- Where: the workstation on a 50 Mbit/s link (or faster; the person states the link), against the stack seeded by S-16 (2,000 items).
- Command: `python timing.py list --base https://tracker.visalia.ch:8443 --creds seed-1.txt --count 200`; and the person times the
  same page 10 times in Edge developer tools (Network, "Finish" of the first load) as the check of the figure.
- Expected: The 95th percentile of time to first complete render is at most 2 s: the p95 of "document plus static files" is the figure
  used (an upper bound), and the 10 browser times do not contradict it.
- Evidence: `report: TC-199-list.txt`; `manual:` for the browser sample.

### TC-200 (NFR-002): response time with 20 users (RD-05)

- Command: `python timing.py mixed --base https://tracker.visalia.ch:8443 --creds seed-1.txt --users 20 --minutes 10`
- Expected: The 95th percentile of response time is at most 500 ms: the line "all requests except uploads" shows p95 at most 500 ms and
  failures 0 (SEC-045: each session is limited to 300 requests a minute; the script pauses 0.5 to 1.5 s).
- Evidence: `report: TC-200-mixed.txt`.

### TC-201 (NFR-003): volume and sessions (RD-05)

- Where: after the second seeding (S-17: 50 accounts, 10,000 items, 5 GB of attachment files).
- Commands: `python timing.py list --base ... --creds seed-1.txt seed-2.txt --count 200` and `python timing.py mixed --base ... --creds seed-1.txt seed-2.txt --users 20 --minutes 10 --upload-file <IMAGE_10MB>` (the 10,000,000-byte image of TC-148; the mixed run uploads now and then).
- Expected: Zero failures, p95 list at most 2 s, p95 other at most 500 ms.
- Evidence: `report: TC-201-list.txt`, `TC-201-mixed.txt`. The seed counts are in `seed-1-progress.txt` and `seed-2-progress.txt`.

### TC-203 (NFR-004): uptime for one month (RD-06)

- Status: `accepted-risk` at G6 by RD-06; it cannot finish in the window. The person starts the UptimeRobot check (RD-15) at S-27, and phase 7 records the month
  (uptime at least 99 %, maintenance up to 4 hours excluded). Evidence at G6: `manual:` the decision RD-06 and the first checks.

### TC-218 (SEC-067, SEC-005): the real client address behind the router and proxy

- Where: client X is the outside laptop (P-EXT, a real outside address through the router rule 8443, which keeps the source address by NAT); client Y is the
  workstation on the LAN, in Edge, with another address (if the router does no hairpin NAT, the hosts-file line of the Facts table; Y's address is then its LAN address).
- Commands: from X, with `curl` (Git Bash or any shell with `grep` and `sed`), 11 failed logins in a row, the first ten each against a **different** login name of an existing account (the throw-away
  accounts of Stage A; create Reporters as Admin if fewer than 10 exist), the 11th against any of them:
  ```
  for name in <name1> <name2> <name3> <name4> <name5> <name6> <name7> <name8> <name9> <name10> <name11>; do
    rm -f jar.txt
    token=$(curl -s -c jar.txt https://tracker.visalia.ch:8443/login | grep -o 'name="csrf-token" content="[^"]*"' | sed 's/.*content="//;s/"$//')
    curl -s -b jar.txt -c jar.txt -o /dev/null -w "$name %{http_code}\n" -H 'Origin: https://tracker.visalia.ch:8443' --data-urlencode "login_name=$name" --data-urlencode 'password=not the password 1' --data-urlencode "csrfmiddlewaretoken=$token" https://tracker.visalia.ch:8443/login
  done
  ```
  (the login form fields are `login_name`, `password` and `csrfmiddlewaretoken`, as in `tests/stack_client.py`; `rm -f jar.txt` removes the cookie jar; the wrong password is a throw-away phrase; the person pastes the eleven `name status` lines).
  From Y, one login with the correct password of a Stage A account, in Edge. Then, with the person writing X's address into the queries (the address is not pasted):
  ```
  dbq "SELECT COUNT(*) FROM tracker_ops.login_failure WHERE address = INET6_ATON('<X>')"
  dbq "SELECT COUNT(*) FROM tracker_ops.login_throttle WHERE address = INET6_ATON('<X>')"
  dbq "SELECT action, COUNT(*) FROM tracker_audit.audit_log WHERE actor_address = INET6_ATON('<X>') GROUP BY action"
  dbq "SELECT COUNT(*) FROM tracker_ops.login_failure WHERE address IN (INET6_ATON('10.231.10.10'), INET6_ATON('10.231.10.1'))"
  dbq "SELECT COUNT(*) FROM tracker_audit.audit_log WHERE actor_address IN (INET6_ATON('10.231.10.10'), INET6_ATON('10.231.10.1'))"
  ```
  The two addresses are `TRACKER_PROXY_ADDRESS` and the gateway of `TRACKER_EDGE_NET` (the first address; from `docker network inspect` at S-06). Use X's IPv4 address if it has one.
- Expected: The stored throttle key and audit address of X's failures equal X's real address (the first count at least 10, the second 1, the audit
  count of `login_failure` at least 10) and not the Docker gateway or proxy container address (the last two counts are 0); X's 11th attempt
  answers 429 `msg.too_many` and Y's login succeeds.
- Evidence: `report: TC-218-addresses.txt` with addresses replaced by `X`, `proxy`, `gateway`; `manual:` for the 429 and Y's login.

### TC-234 (SEC-087, SEC-086, SEC-054, SEC-094, NFR-010): the running stack

- Commands:
  ```
  sudo docker inspect --format '{{.HostConfig.NetworkMode}}' $(sudo docker compose ps -q imgworker)
  sudo docker compose exec -T app id
  sudo docker compose exec -T db id
  sudo docker compose exec -T proxy id
  sudo docker compose exec -T maintenance id
  sudo docker compose exec -T backup id
  sudo docker compose exec -T imgworker id
  sudo docker compose top
  sudo docker compose exec -T db bash -c 'exec 3<>/dev/tcp/api.pwnedpasswords.com/443'
  sudo docker compose exec -T app python -c "import socket; socket.create_connection(('api.pwnedpasswords.com', 443), 5)"
  ```
  then the three counts of TC-176 ("Before"), `sudo docker compose exec -T app sh -c 'mount | grep /data/attachments'` **[tool]**,
  `sudo docker compose down`, `sudo docker compose up -d`, the counts again, `sudo docker volume inspect tracker_attachments`.
- Expected: (a) network mode is `none`; (b) no process runs as UID 0 except the one-shot volinit job; (c) the connection from `db` fails and from
  `app` succeeds; (d) the three counts equal the counts before and the attachment mount is the NAS volume path named in the compose file.
- Evidence: `report: TC-234-stack.txt`. Do not run `down --volumes`.

## 8. NAS acceptance re-run (RD-04; carried over from G5, not a `deployment` case)

In Stage A the person re-runs, in Edge, at `https://tracker.visalia.ch:8443`: TC-216 (steps 1 to 28 of `05-validation/uat-script.md`), TC-215 (29 to 45)
and TC-206 (46 to 59). TC-207 (steps 60 to 63, Safari) is not run (VD-16). `uat-script.md` is read-only: the person writes the Result of each step
into a copy and pastes the table, filed as `reports/uat-nas-steps-1-59.txt`. The first Admin is the one of S-14.
The workstation on the LAN runs the browser; if the router does no hairpin NAT for the public name, the hosts-file line of the Facts table is used for the run and removed afterwards.

D-20 watch (VD-25): at the first login with a TOTP code (step 11) and every fresh window after, the person notes whether "Your session has expired"
appears right after the code login: `recurred` or `did not recur`. A recurrence reopens D-20 as a product defect and stops the release.

## 9. After the release (phase 7 must know)

- The three image exceptions expire on 2026-12-25; the monthly rebuild (SEC-063) is the user's. Browser decisions VD-03, VD-16, VD-20 expire at the first phase 7 review.
- RD-06: the month of TC-203 is recorded in phase 7.
- RD-11 limitation: `http://tracker.visalia.ch` redirects to `https://tracker.visalia.ch/` without the port and lands on Web Station; HSTS has the same effect after a first visit.
- The DSM reverse proxy rule is part of the release: if it is removed, the certificate cannot renew (THR-047).
- DD-02 (RD-14): the SBOM check prints four expected `FAIL` lines; SD-15 (mascot) and SD-17 (Lucide icons) are not delivered; a follow-up work item is opened in phase 7, and phases 4 and 5 did not catch the gap (for the phase 7 review).
- RD-17: this kernel ignores `cpus:` and `pids_limit:`; the follow-up work item adds `cpu_shares` and a process cap that works here; the risk expires at the first phase 7 review; `sudo docker info` is checked before every release on this host.
- RD-15: UptimeRobot's month report for TC-203 is recorded in phase 7.
- The release commit is on `wi-0001-coding`, not on `main`; PR #8 of the pipeline repository (rule of VD-19) is not merged.
- The UAT Codespace is to be deleted (G5 risk 9).
- The reverse-migration wording of `configuration.md` ("with the old image") is wrong for release 2 (`rollback-plan.md` part 5).
