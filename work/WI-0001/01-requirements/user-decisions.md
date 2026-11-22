# User decisions recorded in phase 1

Work item: WI-0001 Pilot requirements tracker

Phase 0 (`00-intake/`) became read-only when G0 was approved. These are the answers the user gave during phase 1. Requirements that rest on a user decision cite it here by its ID (UD-nn). Anything not listed here or in `00-intake/work-item.md` is an assumption, not a user decision.

## Answers to the analyst's open questions (2026-11-22)

| ID | Topic | User decision |
| --- | --- | --- |
| UD-01 | Item visibility | Every logged-in user can see every item and its attachments. |
| UD-02 | Recovery when the only Admin loses MFA | An operator CLI command run inside the container on the NAS (via SSH or console) resets that admin's MFA. Every use is audit-logged, and there is no web path for it. |
| UD-03 | Backup target | User's words: "a copy on the same NAS. I will move this copy off site in a separate schedule set up outside this project scope." The backup target is a separate location on the same NAS. Off-site copying is out of scope and the user owns it. Retention was **not** stated: 30 days is a proposal still to be confirmed. |
| UD-04 | NAS publishing method | Not decided. The intake answer stands: Docker Compose behind a TLS-terminating reverse proxy. The exact method moves to phase 2 (architecture). |
| UD-05 | Proposed values and small assumptions | Accepted as proposed: max 5 attachments per item; field lengths 200 / 10,000 / 5,000; lockout 5 failures for 15 minutes; per-address throttle 10 failures in 5 minutes for 15 minutes; rate limits 300 requests per minute per session and 30 uploads per hour per user; 10 recovery codes; a restore test before go-live; the NFR performance and availability targets; bug details optional; any enabled user can be assignee; one tracked application; a priority change puts the item last in its new level. |
| UD-06 | Re-enabling disabled accounts | Changed from the proposal: an Admin **may re-enable** a disabled account, and every re-enable is audit-logged. |
| UD-07 | Deploy guard (intake SC-015) | The user widened `deploy_command_patterns` in ssdlc.json (commit 2d73fd5). Resolved. |
| UD-08 | ASVS references | References marked "verify in design" may stay that way until phase 2 or 3. |

## Answers after requirements challenge round 1 (2026-11-22)

| ID | Topic | User decision |
| --- | --- | --- |
| UD-09 | Admin resets another user's MFA (SEC-012) | **Yes.** An Admin may reset the MFA of any other account in the web app, never their own. Each reset is audit-logged, and the user re-enrols at next login. The operator CLI (UD-02) stays for the case where the last Admin loses their own MFA. |
| UD-10 | Attachment rights (RC-005) | **Follow edit rights.** Anyone who may edit the item may upload: a Reporter while the item is New, the assignee for their own item, and Triagers and Admins for any item. Triagers and Admins may remove any attachment. An uploader may remove their own attachment while they still have edit rights on the item. |
| UD-11 | Assignee disabled after assignment (RC-016) | The assignee **stays on the item, shown as disabled**, and a Triager or Admin can reassign it. History is kept. |
| UD-12 | Scope extras (RC-013, RC-014) | **All kept:** edit conflict detection (REQ-029), the browser support matrix (NFR-007), WCAG 2.1 AA accessibility including keyboard rank moves (NFR-008, NFR-009; NFR-009 was later withdrawn and is now REQ-061) and local time zone display (NFR-012). Re-enable (REQ-047, SEC-065) is covered by UD-06. |
