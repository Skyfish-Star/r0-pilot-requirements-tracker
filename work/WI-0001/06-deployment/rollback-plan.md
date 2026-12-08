# Rollback plan

Work item: WI-0001 Pilot requirements tracker. First written 2026-11-30, revised 2026-12-08 for RD-01 to RD-13.
Status: plan only. Nothing has been run on the target; the rehearsal result is not recorded.

Conventions are those of `deployment-plan.md`: P-NAS is an SSH session to `SSHrestrictedUser@192.168.1.252` in `/volume1/tracker`;
NAS docker commands carry the `sudo` prefix unless S-01 of the deployment plan showed docker works without it; **[tool]**
marks a command that is not in the repository's files; the person runs everything and pastes output without secrets.

## 1. What rollback means for this release (RD-03)

This is the first release. Nothing of the tracker ran on the NAS before it, so there is no previous release to start. The
"previous release" is the **clean host state**:

- no container, volume or network of the compose project `tracker`;
- the project images (`tracker-*:ci`, mariadb, caddy) present or absent as the person decides (R-A keeps them, R-B removes them);
- ports 8080 and 8443 free; DSM, Web Station (`www.visalia.ch`, `ds.visalia.ch`) and the other packages unchanged;
- `/volume1/RequirementsAppBackup` exists (a DSM shared folder with its quota) but holds no backup set of this project;
- the router rule (external 8443 to NAS 8443) and the DSM reverse proxy rule (`http://tracker.visalia.ch:80` to `http://localhost:8080`)
  belong to the user and are removed at R-8 when the release is abandoned; the CNAME at Infomaniak stays unless the user removes it.

| Level | What it removes | Used for |
| --- | --- | --- |
| R-A, stack removal | containers, networks and volumes of the project and the test data in them (accounts, items, attachment files, the load-test data of `tools/seed_load_data.py`), the project's backup sets | Before go-live: the rehearsal and any failed deployment. Keeps the images, tars, the secrets folder and the tar folder so the install can be repeated |
| R-B, clean host | R-A plus the five images, the secrets folder, the tar folder, the project folder, the load files, the two rules at the router and in DSM | The release is abandoned |

After go-live there is real data, and "roll back" never deletes volumes by itself: part 4 applies. From the second release the
previous release is the set of images running before the upgrade, started again by image ID: part 5 (not rehearsable now).

## 2. Trigger

The user (or the person, who then tells the user at once) starts a rollback when any of these holds:

1. The smoke test V-1 to V-10 fails and cannot be fixed by configuration alone.
2. The ACME path check (S-13 or S-23) fails: the DSM rule does not carry the challenge to Caddy, or Let's Encrypt refuses. RD-11: the release stops and the user decides again.
3. `verify_release.py tars` or `images` prints `FAIL`, a tar hash differs from the workstation's, or an image differs from the record.
4. The CI re-run (T-02) fails or shows a new finding: nothing was installed, so only the files of the transfer are removed.
5. A defect needs a code change (phase 6 may not change code): the user decides whether to reject G5.
6. D-20 recurs on the NAS and the user does not accept it.
7. A `deployment` case that must pass before go-live fails and the user records no accepted risk.
8. An exception or accepted risk has expired (not the case in the window, see the deployment plan section 2).
9. After go-live: the app serves wrong data, a high security defect is found, or the stack cannot be made healthy: part 4.

## 3. Steps for the first release, level R-A (before go-live), and its rehearsal (RD-03)

R-1 to R-9 are both the rollback and its rehearsal. The rehearsal runs on the NAS at the end of Stage A, after the `deployment` cases
and the NAS acceptance re-run, and before go-live (S-21 of the deployment plan). The person follows only this text; a step they need that is not here is a defect of the plan.

| Step | Who | Command or action | Check after |
| --- | --- | --- | --- |
| R-1 | USER | Decide and record the time and the reason (rehearsal: "planned"). Rehearsal: confirm all Stage A evidence has been pasted and filed, because this step deletes the test data | a dated line in `reports/R-1-decision.txt` |
| R-2 | P-NAS | State before: `sudo docker compose ps -a`; `sudo docker compose images`; `sudo docker volume ls`; `sudo docker network ls`; `sudo docker image ls`; `ls -la /volume1/RequirementsAppBackup`; `df -h /volume1` | `R-2-before.txt`: the five images and the `tracker_*` volumes are listed |
| R-3 | P-NAS | Stop: `sudo docker compose stop` (the `db` service has a 60 s grace period) | no running service; from outside `curl -sI https://tracker.visalia.ch:8443/login` **[tool]** fails or times out |
| R-4 | P-NAS | Remove containers, networks and volumes (the command the CI uses to tear its stack down): `sudo docker compose down --volumes --remove-orphans` | ends without error |
| R-5 | P-NAS | Prove the state: `sudo docker compose ps -a`; `sudo docker volume ls`; `sudo docker network ls`; `sudo docker ps -a` | no container of the project; no volume whose name starts with `tracker_` (`dbdata`, `attachments`, `ledger`, `backup_status`, `imgsock`, `proxy_logs`, `caddy_data`, `caddy_config`); no network `tracker_edge` or `tracker_backend`; the other containers and networks of the NAS as at R-2; `df -h /volume1` shows the load-test space returned. Output `R-5-after.txt` |
| R-6 | P-NAS, P-WS | (a) Remove the project's backup sets from the store, keeping the folder: first `ls -la /volume1/RequirementsAppBackup`, then the person deletes exactly the listed files of the project (`db-*`, `att-*`, `manifest-*`, the catalogs) with `sudo rm` **[tool]** or File Station; the quota, owner and shared-folder settings are not touched (the chain is signed with this install's key, so a new install starts with an empty store, `configuration.md` section 9). (b) Delete the load-test seed files `/volume1/tracker/loadtest/seed-*.txt` on the NAS and on the workstation (they hold a generated password) | `ls -la` shows the folder empty; the seed files are gone |
| R-7 | P-NAS, P-EXT | Host unharmed: `netstat -tln` **[tool]** (nothing on 8080 or 8443); DSM sign-in works; the other packages answer; `curl -sI http://www.visalia.ch/` and `curl -sI https://www.visalia.ch/` equal the S-05 baseline | `R-7-host.txt`; the person writes "DSM, Web Station and other packages unaffected" with the date |
| R-8 | USER | Only for an abandoned release: remove the router rule (external 8443) and the DSM reverse proxy rule for `tracker.visalia.ch`. For the rehearsal both stay | an outside scan `nmap -Pn -p 8443 tracker.visalia.ch` **[tool]** shows 8443 closed; port 80 for the tracker's host name no longer reaches Caddy |
| R-9 | P-NAS | Clean state against part 1: each line is compared with the R-5 and R-7 outputs | every line of part 1 ticked |

Level R-B continues after R-9:

| Step | Who | Command or action | Check after |
| --- | --- | --- | --- |
| R-10 | P-NAS | `sudo docker rmi` of each project image by the ID recorded in `release.json` and, for the two upstream images, by the digest of `compose.yaml` | `sudo docker image ls` shows none of them |
| R-11 | USER | Delete `/volume1/@tracker-secrets`, `/volume1/tracker/tars`, `/volume1/tracker/loadtest` and `/volume1/tracker` after confirming that the offline copy of the secrets and the age identity exists (AD-12) | the folders are gone |

### What the rehearsal must prove before go-live

1. The teardown leaves **no object of the project** on the NAS (R-5, R-9) and frees ports 8080 and 8443 (R-7).
2. **No test data remains** that could reach go-live: the database volume, the attachments, the ledger, the UAT and load-test accounts, the load-test files and the backup sets are gone (R-5, R-6).
3. **The host is unharmed**: DSM and the Web Station sites behave as at S-05 (R-7).
4. **The install is repeatable from the kept artifacts**: after R-9 the person runs S-09 to S-15 of the deployment plan again (the tars are still checked by the fallback of T-09: `sha256sum` and `sudo docker image inspect`; the secrets directory `/volume1/@tracker-secrets` is kept, so `make_secrets.sh` prints `kept (exists)` for each file; the certificate is requested again, so the DSM rule and the router rule are proved a second time at S-13) and the smoke test V-1 to V-10 passes. The result of this second install is the go-live state; the rehearsal counts as passed only when that smoke test passes.
5. The **time** of the removal and of the reinstall is written down.
6. The plan was **followable as written**: each place where the person had to guess is a defect in the report.

It does not prove, and the report does not claim: the second-release path (part 5) and the restore of real data (that is TC-176).

Certificate note: R-4 removes `caddy_data`, which holds the Let's Encrypt account and certificate; the reinstall requests a new one through
the DSM rule (Let's Encrypt limits duplicate certificates; one rehearsal is far below them, but repeated failed validations are limited per hour, so
the stop rule of S-13 applies: no repeated tries). The report states what was done.

Evidence for the rehearsal in the report: one row per attempt, with date, "NAS", who, result and the files `R-2-before.txt`, `R-5-after.txt`, `R-7-host.txt`, `R-reinstall-smoke.txt`.

## 4. After go-live (real data exists)

The removal of part 3 is **not** run. Instead:

| Step | Who | Command or action | Check after |
| --- | --- | --- | --- |
| P-1 | USER | Decide in writing: take the service offline and keep the data (default), restore a night (`configuration.md` section 8), or abandon and delete (the user's explicit words) | recorded |
| P-2 | P-NAS | If the stack still runs: `sudo docker compose exec backup python3 /deploy/backup_job.py run --on-demand`; Admin Status screen; the new manifest in the store | exit 0; the manifest and its `.minisig` exist |
| P-3 | P-NAS | `sudo docker compose stop proxy` (users get nothing); optionally `sudo docker compose stop` | `sudo docker compose ps -a`: proxy not running; volumes untouched (`sudo docker volume ls`) |
| P-4 | USER | If the service must not be reachable at all: remove the router rule for 8443 | outside scan shows 8443 closed |
| P-5 | P-NAS | Restore of a night, if decided: `configuration.md` section 8, steps 1 to 6 (TC-176) | per that document |

## 5. Rollback from the second release on (not rehearsable now)

Written now because ADR-014 and the document describe it; the plan of release 2 must rehearse it on the NAS before that release goes live.

Before the upgrade (deployment plan 4.1 and 4.2): on-demand backup checked; running images and IDs recorded (`sudo docker compose images`; `sudo docker inspect --format '{{.Name}} {{.Image}}' $(sudo docker compose ps -aq)`); the previous tars and `release.json` kept; the previous project images tagged `tracker-app:<label>`, `tracker-imgworker:<label>`, `tracker-backup:<label>` (`sudo docker tag`, **[tool]**), because loading the new tars moves the tag `ci`.

| Step | Who | Command or action | Check after |
| --- | --- | --- | --- |
| B-1 | USER | Decide the rollback; note time and reason | recorded |
| B-2 | P-NAS | `sudo docker compose stop` | no service running |
| B-3 | P-NAS | Data: if the new release applied a migration, either **reverse it with the new image** (warning below): `sudo docker compose run --rm migrate python manage.py migrate <app_label> <migration before>` with the new `TRACKER_RELEASE`, or restore the pre-upgrade backup (`configuration.md` section 8, TC-176); if no migration was applied, no data step | the schema is that of the previous release (`sudo docker compose run --rm migrate python manage.py showmigrations`) or the restore record says restored |
| B-4 | P-NAS | Start the previous images: set `TRACKER_RELEASE=<label>` in `.env`, use the `compose.yaml`, `Caddyfile` and `src/deploy` files of the previous commit, `sudo docker compose up -d` | `sudo docker inspect --format '{{.Name}} {{.Image}}' $(sudo docker compose ps -aq)` equals the IDs recorded before the upgrade |
| B-5 | P-NAS | The NAS python is 3.8.15, so the fallback of T-09: `sudo docker image inspect --format '{{.Id}}' tracker-app:<label>` (and the other two) against the IDs of the previous release record | every ID equals the record |
| B-6 | P-BROWSER | Smoke test V-1 to V-10 | pass |

Warning for the second release: `configuration.md` section 5 and ADR-014 say the reverse migration is run "with the old image and the `migrate` account". Django unapplies a migration from the migration file of the code that runs the command, and the old image does not hold the file of a migration the new release added. The reverse therefore has to run with the **new** image, before the old images start. This is an inconsistency of the document, for release 2 and phase 7.

## 6. Open questions that concern rollback

None open: RD-03 decided the meaning and the rehearsal. Open items that the rehearsal depends on are in the deployment plan under "Facts still needed" (`/volume1/tracker`, `/volume1/tracker/tars`, `/volume1/@tracker-secrets`, `/volume1/tracker/loadtest`).
