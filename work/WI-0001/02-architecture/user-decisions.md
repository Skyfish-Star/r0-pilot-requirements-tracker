# User decisions recorded in phase 2

Work item: WI-0001 Pilot requirements tracker

Phases 0 and 1 are read-only after their gates. These are the answers the user gave during phase 2. The architecture cites them by ID (AD-nn). Phase 1 decisions stay in `01-requirements/user-decisions.md` (UD-nn).

## Answers to the architect's open questions (2026-11-22)

| ID | Topic | User decision |
| --- | --- | --- |
| AD-01 | Publishing method (ADR-008, UD-04) | **Caddy in the Compose project plus router forwarding**, as proposed. Caddy is the only service with published ports, and the router forwards external 80 and 443 to it and nothing else. The user has **not yet given** the public DNS name or confirmed that the ISP allows inbound 80/443. Both are carried forward as open items for deployment (phase 6). |
| AD-02 | Backup location and retention (ADR-009, SEC-055, SEC-066) | **Their own shared folder on the same NAS volume as the live data, kept for 30 days.** This confirms the 30-day retention that was proposed in phase 1 (SEC-066). The user chose this over a separate volume, so one disk or volume failure takes out the live data and the backups together, until the user's off-site copy exists (UD-03). |
| AD-03 | Breached-password check (ADR-012, SEC-002) | **Live Pwned Passwords range API** (k-anonymity: only the first 5 characters of the SHA-1 hash leave the app), as proposed. Password set and change need outbound HTTPS to that API. |
| AD-04 | App-to-database TLS | **Not required; accepted as residual risk.** User's reason: the link stays inside the Compose network on one host, and the risk is small. |
| AD-05 | Antivirus scanning of uploads (ASVS V12.4.2, SEC-041) | **Not required in the app; accepted as residual risk.** User's words: "Antivirus scanning of items on the NAS is already up and running." The design keeps the format allowlist and the re-encoding of images in a restricted process. |
| AD-06 | External uptime check (NFR-004) | **Not required.** User's words: "uptime monitoring is not required." No external monitor is part of the design. |

## Answers after challenge round 1 (2026-11-22)

| ID | Topic | User decision |
| --- | --- | --- |
| AD-07 | Target host (PF-004) | User's words: "Model is DS916+ 4 CPU Cores and 8192 MB RAM, DSM version 7.4. Container Manager is 24.0.2". |
| AD-08 | Backup size (PF-005, TM-011) | **Full database dump every night, incremental attachment backups** (only new or changed files are copied). This replaces the full nightly tar of the attachments in ADR-009. A restore needs the full chain of attachment increments. |
| AD-09 | Off-site job access to the backup store (PF-006) | **The user's existing DSM admin account** runs the off-site job. The user chose this over a dedicated read-only account, so the account that reads backups can also change or delete them. |
| AD-10 | Inbound reachability (PF-014) | **Public IP, and the ISP allows inbound 80 and 443.** The public DNS name is still not given (AD-01). |
| AD-11 | Encryption at rest of the live volumes (TM-002) | **Not encrypted; accepted as residual risk.** The user accepts that a stolen NAS or a returned or discarded disk exposes the live data. Disks are wiped before disposal. |
| AD-12 | Offline copy of keys (TM-017, THR-049) | **Yes.** The user keeps an offline copy, off the NAS, of the application secrets and the age private identity. This becomes a deployment checklist item. |
| AD-13 | Requirement gaps found by the threat model (TM-004) | **Add them as architecture-derived security requirements in phase 2.** They get new IDs from SEC-082 onward, in an "Architecture-derived requirements" section of `architecture.md`, and new rows in `traceability.csv`, and are shown for approval at G2. The phase 1 files are not edited. |
| AD-14 | Bulk download by an authenticated or hijacked account (TM-014) | **Accepted as residual risk.** No download-spike alert. The user base is small and trusted. |

## Answers during challenge round 2 (2026-11-22)

| ID | Topic | User decision |
| --- | --- | --- |
| AD-15 | Interval between full attachment sets (RI-14) | User's words: "30 days, accepting potentially having 60 days until all removed attachments are completely removed". A new full attachment set starts every 30 days, not 15. A removed attachment can stay in the backups for up to about 60 days. The user accepts this deviation from the 30-day retention in SEC-066. |
| AD-16 | Build location (ADR-014) | **Images are built on the user's workstation** and moved to the NAS with `docker save` and `docker load`. There is no registry. |
| AD-17 | Backup folder path and size | User's words: "The shared folder for backup is on Volume 1 and named "RequirementsAppBackup". Disk quota of the backup folder is 50 GB." So the store is the shared folder `RequirementsAppBackup` on Volume 1 (DSM path `/volume1/RequirementsAppBackup`), with a **DSM shared-folder quota of 50 GB**. The free space of Volume 1 itself was not given. |
| AD-18 | DNS or dynamic-DNS account takeover (TM-026, THR-071) | **Accepted as residual risk.** No requirement is added. The user secures the DNS account themselves. |

## Not asked yet (the architect's proposals stand, flagged at G2)

- The readings in RI-04 to RI-06 and RI-11, and annual key rotation (ADR-007).
- (The offline key copy was answered by AD-12.)
