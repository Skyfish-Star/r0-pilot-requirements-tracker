# Rollback plan

Work item: WI-0001 Pilot requirements tracker. Written 2026-11-30 by the release-engineer.
Status: plan only. Nothing has been run on the target; the rehearsal result is not recorded.

Conventions are those of `deployment-plan.md` (P-NAS, P-WS, USER; **[tool]** marks a command that is
not in the repository's files; the person runs everything and pastes the output; no secret is pasted).
All commands run in `<PROJECT_DIR>` with the same `.env` as the deployment.

## 1. What rollback means for this release

This is the first release. Nothing of the tracker runs on the NAS before it, so there is no previous
release to start. The "previous release" is the **clean host state**:

- no container, volume or network of the compose project `tracker`;
- no project image on the NAS (the three `tracker-*:ci` images; the mariadb and caddy images) unless the
  person decides to keep them for a second install;
- ports 8080 and 8443 free, DSM and its other packages unchanged;
- the folder `/volume1/RequirementsAppBackup` exists (it is a DSM shared folder with its quota) but holds no
  backup set of this project;
- the router forwards for 80 and 443 and the DNS name are the user's; they are reversed by the user.

Two levels:

| Level | What it removes | Used for |
| --- | --- | --- |
| R-A, stack removal | containers, networks and volumes of the project, and the test data in them; the backup sets of the project in the store | Before go-live: the rehearsal, and any failed deployment. Keeps the images, the tars, the secrets folder and the tar folder so the install can be repeated |
| R-B, clean host | R-A, plus the five images, the secrets folder, the tar folder, the project folder, the router forwards | The release is abandoned, or the NAS is handed back to its earlier state |

After go-live there is real data. Then "roll back" never means deleting volumes by itself: the stack is
stopped and the data and the backup store are kept (part 4). Deleting them needs the user's written decision.

From the second release the previous release is the set of images running before the upgrade, started again
by image ID (`docker tag` names recorded in part 5). Part 5 is the plan for that; it cannot be rehearsed
before release 2 exists.

## 2. Trigger

The user (or the person, who then tells the user at once) starts a rollback when any of these is true:

1. The smoke test (V-1 to V-9 of the deployment plan) fails and cannot be fixed by configuration (a value of
   `.env`, the router, DNS) alone.
2. `verify_release.py tars` or `images` prints `FAIL`, or an image differs from the release record (the build is
   not the one approved: a defect, stop).
3. A defect needs a code change (phase 6 may not change code): the fix goes to the user, who decides whether to
   reject G5, and the stack stays down or in Stage A until then.
4. D-20 recurs on the NAS (the product defect is reopened) and the user does not accept it.
5. A `deployment` case that must pass before go-live fails and the user records no accepted risk.
6. An exception or accepted risk has expired (not the case in the window; see the deployment plan, section 2).
7. After go-live: the app is wrongly serving data, a high security defect is found, or the stack cannot be made
   healthy. Part 4 applies, not part 3.

## 3. Steps for the first release, level R-A (before go-live), and its rehearsal

The steps R-1 to R-9 are both the rollback and its rehearsal. The rehearsal runs on the NAS, in Stage A, after
the `deployment` cases and the NAS acceptance re-run, and before go-live (S-19 of the deployment plan). The
person follows only this text; a step they need that is not here is recorded as a defect of the plan.

| Step | Who | Command or action | Check after |
| --- | --- | --- | --- |
| R-1 | USER | Decide and record the time and the reason (rehearsal: "planned"). Rehearsal: confirm all `deployment` evidence of Stage A has been pasted and filed first, because this step deletes the test data | A line with date and time in `reports/R-1-decision.txt` |
| R-2 | P-NAS | Record the state before: `docker compose ps -a`; `docker compose images`; `docker volume ls`; `docker network ls`; `docker image ls`; `ls -la /volume1/RequirementsAppBackup` | Output `R-2-before.txt`; the five images and the `tracker_*` volumes are listed |
| R-3 | P-NAS | Stop: `docker compose stop` (the `db` service has a 60 s grace period) | `docker compose ps -a` shows no running service; the proxy no longer answers (P-EXT `curl -sI https://<TRACKER_PUBLIC_HOST>/login` fails or times out) |
| R-4 | P-NAS | Remove containers, networks and volumes (the command the CI uses to tear its stack down): `docker compose down --volumes --remove-orphans` | The command ends without error |
| R-5 | P-NAS | Prove the state: `docker compose ps -a`; `docker volume ls`; `docker network ls`; `docker ps -a` | No container of the project; no volume whose name starts with `tracker_` (the eight volumes `dbdata`, `attachments`, `ledger`, `backup_status`, `imgsock`, `proxy_logs`, `caddy_data`, `caddy_config`); no network `tracker_edge` or `tracker_backend`; other containers and networks of the NAS unchanged compared with R-2 |
| R-6 | P-NAS | Remove the backup sets of the project from the store, keeping the folder: first `ls -la /volume1/RequirementsAppBackup`, then the person deletes exactly the listed files of the project (`db-*`, `att-*`, `manifest-*`, the catalogs) with `rm` **[tool]** or File Station. The store's quota, owner and the shared-folder settings are not touched. The backup chain is signed with the key of this install, so a new install starts with an empty store (`configuration.md` section 9) | `ls -la` shows the folder empty (apart from DSM's own entries); `df` of the volume shows the space returned |
| R-7 | P-NAS | Check the host is unharmed: `netstat -tln` **[tool]** (nothing on 8080 or 8443); `docker ps -a` and `docker network ls` as at R-2 apart from the project; DSM sign-in works; the other DSM packages answer | Output `R-7-host.txt`; the person writes "DSM and other packages unaffected" with the date |
| R-8 | USER | Router: remove the two forwards (external 80 to 8080, external 443 to 8443) if the release is abandoned; for the rehearsal the forwards stay | Only for an abandoned release: an outside scan (`nmap -Pn -p 80,443 <public name>` **[tool]**) shows both closed |
| R-9 | P-NAS | Clean state check against part 1: the list of what must be absent is compared line by line with the R-5 and R-7 outputs | Every line of part 1 is ticked |

Level R-B (the release is abandoned) continues after R-9:

| Step | Who | Command or action | Check after |
| --- | --- | --- | --- |
| R-10 | P-NAS | `docker rmi` of each project image by the ID recorded in `release.json` (the three `tracker-*:ci`, `mariadb:11.4.14`, `caddy:2.11.9`) | `docker image ls` shows none of them |
| R-11 | USER | Delete `<SECRETS_DIR>`, `<TAR_DIR>` and `<PROJECT_DIR>` after the user has confirmed there is no wish to keep the offline copy of the secrets and the age identity (those are held off the NAS, AD-12) | The folders are gone; the offline copy exists |

### What the rehearsal must prove before go-live

1. The teardown leaves **no object of the project** on the NAS (R-5, R-9) and frees ports 8080 and 8443 (R-7).
2. **No test data remains** that could reach go-live: the database volume, the attachments, the ledger, the
   accounts of the UAT and the backup sets are gone (R-5, R-6). This is why the rehearsal sits before go-live.
3. **The host is unharmed**: DSM and the other packages behave as before (R-7).
4. **The install is repeatable from the kept artifacts**: after R-9 the person runs steps S-07 to S-14 of the
   deployment plan again (the tars and the record are still checked by `verify_release.py tars` and `images`;
   the secrets folder is kept, `make_secrets.sh` prints `kept (exists)` for each file, the proxy gets its
   certificate again) and the smoke test V-1 to V-9 passes. The result of this second install is the go-live state.
   The rehearsal counts as passed only when that smoke test passes.
5. The **time** the removal and the reinstall take is written down (the start and end of R-3 to R-9, and of the
   reinstall).
6. The plan was **followable as written**: each place where the person had to guess is a defect in the report.

What it does not prove, and so is not claimed: the second-release path (part 5, previous images by ID and a
backward migration); and the restore of real data (that is TC-176, which has its own evidence).

Certificate note: R-4 removes `caddy_data`, which holds the Let's Encrypt account and certificate. The reinstall
asks for a new certificate (Let's Encrypt limits duplicate certificates; one rehearsal is far below them). To
keep the certificate, the person removes the other seven volumes by name (`docker volume rm tracker_<name>`
**[tool]**) and leaves `tracker_caddy_data` and `tracker_caddy_config`; the report says which was used.

Evidence for the rehearsal in the report: one row per attempt with date, "NAS", who, result and the files
`R-2-before.txt`, `R-5-after.txt`, `R-7-host.txt`, `R-reinstall-smoke.txt`.

## 4. After go-live (real data exists)

If a roll back is needed after go-live, the removal of part 3 is **not** run. Instead:

| Step | Who | Command or action | Check after |
| --- | --- | --- | --- |
| P-1 | USER | Decide in writing: take the service offline and keep the data (default), restore a night (`configuration.md` section 8), or abandon and delete (needs the user's explicit words) | A recorded decision |
| P-2 | P-NAS | If the stack still runs: `docker compose exec backup python3 /deploy/backup_job.py run --on-demand`; check the Admin Status screen and the new manifest in the store | exit status 0; the manifest and its `.minisig` exist |
| P-3 | P-NAS | `docker compose stop proxy` (users get nothing); optionally `docker compose stop` | `docker compose ps -a`: proxy not running; data volumes untouched (`docker volume ls`) |
| P-4 | USER | Remove the router forwards if the service must not be reachable at all | outside scan closed |
| P-5 | P-NAS | Restore of a night, if decided: `configuration.md` section 8, steps 1 to 6 (TC-176) | per that document |

## 5. Rollback from the second release on (not rehearsable now)

Written now because ADR-014 and the document describe it; the plan of release 2 must rehearse it on the NAS before
that release goes live.

Before the upgrade (deployment plan 4.1 and 4.2): on-demand backup checked; running images and their IDs
recorded (`docker compose images`; `docker inspect --format '{{.Name}} {{.Image}}' $(docker compose ps -aq)`); the
previous tars and `release.json` kept; the previous project images tagged `tracker-app:<label>`,
`tracker-imgworker:<label>`, `tracker-backup:<label>` (`docker tag`, **[tool]**), because `docker load` of the new
tars moves the tag `ci`.

| Step | Who | Command or action | Check after |
| --- | --- | --- | --- |
| B-1 | USER | Decide the rollback; note time and reason | recorded |
| B-2 | P-NAS | Stop: `docker compose stop` | no service running |
| B-3 | P-NAS | Data: if the new release applied a migration, either **reverse it with the new image** (see the warning below): `docker compose run --rm migrate python manage.py migrate <app_label> <migration before>` with the new `TRACKER_RELEASE`, or restore the pre-upgrade backup (`configuration.md` section 8, TC-176); if no migration was applied, no data step | the database is at the schema of the previous release (`docker compose run --rm migrate python manage.py showmigrations` **[tool use of manage.py]**) or the restore record says restored |
| B-4 | P-NAS | Start the previous images by identity: set `TRACKER_RELEASE=<label>` and run `docker compose up -d` (compose names the images `tracker-app:<label>` etc.); for `db` and `proxy` the digests in `compose.yaml` of the previous commit; use the previous commit's `compose.yaml`, `Caddyfile` and `src/deploy` files | `docker inspect --format '{{.Name}} {{.Image}}' $(docker compose ps -aq)` equals the IDs recorded before the upgrade |
| B-5 | P-NAS | `python3 src/deploy/verify_release.py images --record <previous release.json>` | `OK` |
| B-6 | P-BROWSER | Smoke test V-1 to V-9 | pass |

Warning recorded for the second release: `configuration.md` section 5 and ADR-014 say the reverse migration is
run "with the old image and the `migrate` account". Django unapplies a migration from the migration file of the
code that runs the command, and the old image does not hold the file of a migration the new release added. The
reverse therefore has to run with the **new** image, before the old images start. This is an inconsistency of
the document, not a deployment defect now; it is for release 2 and phase 7.

## 6. Open questions that concern rollback (numbers as in the report to the user)

- **Q-1**: Is "rollback of the first release is removal to the clean host state (R-A), with the rehearsal
  at the end of Stage A and the reinstall as go-live" what you want? Options: (a) as written (recommended); (b) rollback of release 1 is only
  "stop the stack and keep the volumes", the rehearsal then proves stop and start but not clean removal;
  (c) no rehearsal for a first release, accepted as a risk by recorded decision.
- **Q-7**: Is it acceptable that Stage A uses test data and is wiped by the rehearsal, so go-live starts empty?
  If real accounts must exist at the first start, the order has to change and the rehearsal can no longer be
  the reset.
