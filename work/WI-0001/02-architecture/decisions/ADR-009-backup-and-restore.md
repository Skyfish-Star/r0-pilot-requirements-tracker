# ADR-009: Backup, retention and restore

- Status: accepted. Confirmed by the user: location and 30-day retention (AD-02), full nightly database dump with incremental attachment backups (AD-08), a new full attachment set every 30 days with up to about 60 days until removed attachments leave the backups (AD-15), and the store `/volume1/RequirementsAppBackup` with a 50 GB DSM shared-folder quota (AD-17). The signing, the 20-to-12 GB attachment quota derived from the 50 GB, and the replay rules are the architect's, flagged for G2.
- Date: 2026-11-22

## Context

SEC-055, SEC-056, SEC-057, SEC-058, SEC-066, SEC-081, SEC-085, SEC-090 to SEC-093, REQ-070, NFR-005, NFR-006, UD-03, AD-02, AD-08, AD-09, AD-15, AD-17. Findings TM-005, TM-006, TM-007, TM-011, TM-018, TM-025, PF-005, PF-006, PF-012, PF-018, PF-022.

## Decision

**Job.** Service `backup` (own small image: mariadb client, `age`, `minisign`, `supercronic`), no published ports, `backend` network only, UID 10003, read-only root, `cap_drop ALL`. Runs at 01:30 UTC (ADR-014), and at start if the last success is older than 26 hours. Its entrypoint first waits for `db` to be ready (retry loop, as the app does), so a catch-up after a NAS reboot never starts against a recovering InnoDB (PF-022). It mounts `attachments`, `ledger` read-only, `backup_status` read-write, the backup store read-write, and secrets `db_backup_password`, `backup_age_recipient` (public key) and `backup_signing_key`.

**Each night (AD-08):**
1. **Free-space check against the 50 GB quota (SEC-092, AD-17).** The job reads the remaining space of the shared-folder quota. If it is below the need, the job stops, writes the failure to `backup.json` and the log, and the app shows the REQ-070 warning. Need = 3 GB on an incremental night; the current attachment total plus 3 GB on a night when a new full set is due.
2. **Database: full dump** of `tracker` and `tracker_audit` (`mariadb-dump --single-transaction --routines`, account `backup`), gzip, age, written as `db-YYYYMMDD.sql.gz.age.part` and renamed when finished. (`tracker_ops` holds sessions and counters and is not backed up.)
3. **Attachments: incremental.** Attachment files are immutable (generated name, written once, ADR-006), so "new or changed" is decided from the previous set's catalog (file name, size, modification time). The job tars only files not in the catalog and age-encrypts to `att-YYYYMMDD-inc.tar.age`. When the current chain's base is **30 days old (AD-15)** or no catalog exists, it writes a new **full** set (`att-YYYYMMDD-full.tar.age`) of the live files and starts a new chain. The dump is taken before the file copy, so every file a dump refers to is either in the set or already in an earlier one (removed files are purged only after 48 hours, ADR-005).
4. **Ledger:** copy of `anonymisations.jsonl` into the set.
5. **Manifest and signature (TM-006):** a manifest lists this night's files with sha256 sums, counts of items and attachments, the chain base, the sequence number, and the sha256 of the previous manifest. It is signed with `minisign` (secret key in the backup service only; the public verification key and its fingerprint are kept by the user off the NAS, ADR-007) and written as `manifest-YYYYMMDD.json` and `.minisig`, **last**. Every file is also signed. A night is complete only when its manifest exists; files without a manifest are an incomplete set, are ignored by restore, and are removed by the next run, so a stop in the middle of a catch-up never leaves a usable partial set (PF-022).
6. **Status:** `backup.json` (time, result, counts, sha256 of the manifest) written to `backup_status`; failures also to the log.
7. **Retention (SEC-066, AD-15):** database dumps and manifests older than 30 days are deleted. An attachment chain is deleted only after a newer chain exists whose base is at least 30 days old **and** the newer chain's current full set has been written and verified, so any day in the last 30 days stays restorable and no chain is cut. Up to three full sets exist at once during the switch. Files of attachments removed by users can stay in backups for up to about 60 days; the user accepts this deviation from the 30-day retention in SEC-066 (AD-15).

**Store, path and permissions (PF-006, AD-02, AD-09, AD-17).** The store is the DSM shared folder `RequirementsAppBackup` on Volume 1, path **`/volume1/RequirementsAppBackup`** (AD-17), bind-mounted into the backup service only. DSM shared-folder quota **50 GB**. Owner UID 10003 (the backup job), mode 0750, group the DSM `administrators`. The user's existing DSM admin account runs the off-site job (AD-09) and can read, change and delete the backups; accepted as residual risk RR-17. DSM settings for this folder (checklist): Recycle Bin off, no snapshot schedule that keeps deleted files longer than 30 days (or the folder excluded), no SMB/NFS access for other users, quota set to 50 GB. The free space of Volume 1 itself has not been given and is a phase 6 check (below).

**Sizing from the 50 GB quota (PF-018, TM-025, AD-15, AD-17).** At peak the store holds 3 full sets, the increments of those chains, and 30 dumps. With attachment quota Q (SEC-092): 3 full sets of at most Q each; increments of at most 0.25 Q per chain (assumption: monthly new or changed bytes are a quarter of the quota or less), three chains, so 0.75 Q; 30 dumps at up to 50 MB (10,000 items, NFR-003), about 1.5 GB; margin 3 GB for the manifests and the set being written. Peak is 3.75 Q + 4.5 GB. For 50 GB: Q is at most (50 - 4.5) / 3.75 = 12.1 GB. **The attachment quota is therefore set to 12 GB** (previously 20 GB, which would need 79.5 GB), which is above the NFR-003 volume of 5 GB (at 5 GB the store peaks at about 23 GB). If the actual growth is higher than the assumption, the free-space check stops the backup with the REQ-070 warning rather than filling the quota (RR-27). Live-volume need: Volume 1 must hold the live data (up to 12 GB attachments plus the database) and the 50 GB store; the phase 6 check requires at least 70 GB free beyond DSM's own use and lowers Q if less is free.

**Duration (PF-005).** Under 15 minutes on a night with a full set (reading 12 GB at about 100 MB/s plus ChaCha20 on a Pentium N3710), under a minute on an incremental night; measured in phase 5. The 01:30 UTC window has no other job.

**Restore chain (AD-08, TM-005, TM-007, TM-018, SEC-057).** To restore day D (within the last 30 days):
1. Run `manage.py begin_restore` while the app is still up: it sets a restore-pending flag in `tracker_ops` (not restored, so it survives the restore); the app answers 503 on every route except `/healthz` while the flag is set. Then stop `proxy`, `app`, `maintenance`.
2. On a trusted machine (not the NAS) holding the age identity and the minisign public key (SEC-098): compare the minisign public key fingerprint with the one in the offline copy and record it; copy the needed files from the store: the `db-D` dump, the chain of attachment sets from its base up to D, the manifests. Verify the manifest signature, the manifest chain (sequence numbers and previous-manifest hashes) and every file's sha256 before using anything. Refuse unsigned or altered sets (SEC-090).
3. Decrypt on the trusted machine and stream the plaintext to the NAS over SSH straight into `mariadb` (scratch database first, counts compared with the manifest, then the live `tracker` schema) and straight into `tar -x` for the attachment volume, base first, then each increment in order. No decrypted file and no private identity is left on the NAS; scratch databases are dropped afterwards (SEC-091).
4. Normal case: `tracker_audit` and the ledger stay as they are. Disaster case (database volume lost): restore both schemas and merge the ledger copy by union.
5. Run `manage.py post_restore` as operator (SEC-085, SEC-058, SEC-093). It deletes all sessions, clears the attachment purge queue and then **prints every audit event and every ledger entry newer than the backup time**, with the internal user IDs, the current role and state of each account, and whether the audit log holds a matching entry (this match is information only; the app account can insert audit rows, so it is not trusted as authority, TM-018). It then replays **only events that take rights away**: disable, role demotion, MFA reset (applied as removal of TOTP and recovery codes, forcing re-enrolment), password reset (applied as a forced reset), and recovery-code use (mark used). It **never replays a role promotion or a re-enable**. Each replay and each ledger anonymisation (re-applied per SEC-058) is applied only after the operator types a confirmation for the printed list; unconfirmed items are skipped and recorded. An audit entry records what was applied and skipped.
   - **Skip-replay mode** (`post_restore --skip-replay`), for a restore after a suspected app compromise: nothing from the audit log or the ledger is applied automatically; sessions and the purge queue are cleared; the list is printed for manual review; the operator then decides per account (for example apply a confirmed anonymisation by hand) before the flag is cleared.
6. The restore-pending flag is cleared only by `post_restore`. The app also answers 503 when a ledger line names an account that is not anonymised in the database (a probable restore or an injected line), until the operator has reviewed it with `post_restore`; no line is applied without confirmation (SEC-093). Start the app.
7. The Admin reviews the user list; the restore record (date, source set, counts, the fingerprint check, what was applied and skipped) is written to the procedure document before go-live (SEC-057), including the test of a restore of a chain with increments, a forged promotion row and a forged anonymisation row (they must not be applied without confirmation).

**Not in the backup:** Docker secrets, proxy certificates, images, `tracker_ops`.

## Options rejected

- Full nightly copy of attachments (the earlier design): about 150 GB at 30 days for 5 GB; replaced by AD-08.
- Increments forever with no new base: removed files stay in backups indefinitely.
- Full set every 15 days (proposal): replaced by the user's 30 days (AD-15).
- Automatically replaying all audit events and ledger lines (earlier design): a compromised app could insert rows to promote itself or anonymise real Admins (TM-018).
- Symmetric key on the NAS: contradicts SEC-056. gpg: heavier than age.
- Copying `dbdata` live: not consistent.
- Trusting the age file alone: age does not prove who wrote a file (TM-006).
- Rewriting backups on anonymisation: out of scope (A7).
- Decrypting on the NAS: puts the identity and plaintext on the NAS (TM-005).

## Consequences

- One disk or volume failure loses live data and backups together until the user's off-site copy exists (AD-02; RR-01). The off-site copy is out of scope (UD-03).
- The signature stops a planted or altered set written by anyone who cannot use the signing key, but the DSM admin account is root-equivalent on the NAS and can read the signing key (AD-09, RR-17).
- After a restore following an app compromise, rights that the attacker granted vanish with the restore (not replayed), but legitimate rights removals made after the backup are only replayed if the operator confirms; what the operator does not confirm is lost (RR-28).
- If the 50 GB quota is exhausted the backups stop and only the REQ-070 warning tells the Admin (RR-27).
- Restore of an old day needs the whole chain (at most 30 days of increments); restore time is checked in phase 5 against the 4-hour target (NFR-006).
- RPO is up to 24 hours (NFR-005).
