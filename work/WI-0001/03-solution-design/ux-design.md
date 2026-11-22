# UX design

WI-0001 Pilot requirements tracker. Inputs: requirements (REQ, NFR), `software-design.md` (MOD-001 to MOD-016, API-001 to API-047, SEC-099, SEC-100), `data-design.md` (DAT-001 to DAT-015), decision logs UD-01 to UD-12, AD-01 to AD-18, SD-01 to SD-18, and the stack profile `python-mariadb-docker` (Django server-rendered templates, HTMX for fragments, vendored scripts served from `'self'`, no inline script, CSP enforced).

Conventions used in all screens:

- Every screen is a normal server-rendered page that works without JavaScript. HTMX (MOD-016) only swaps fragments of the same pages (ADR-001, software-design "HTMX requests get a fragment"). Every state-changing control is a `<form method="post">` with the CSRF token; a button never needs script to work.
- Controls the role may not use are **not rendered** (not merely disabled). Hiding is a convenience; the endpoint named in each screen's "Roles" cell enforces the rule through `can()` (MOD-002) and answers 403 (or 404 for objects that do not exist). A disabled control is never the only protection.
- The user accepted the message wording beyond the texts the requirements fix, the single login-failure message, no "forgot password" link, no preselected type, priority or role, hidden (not greyed) controls and the Move column hidden under a filter (SD-07). The texts fixed by a requirement are marked "fixed by REQ" in the Messages table.
- Visual decisions by the user: Bootstrap 5 CSS only, no Bootstrap JavaScript (SD-09 as amended by SD-16), Lucide line icons (SD-17, replacing the IconScout Unicons of SD-08), colour plus icon plus text on priority and status (SD-10), app name "Requirements Tracker" as text (SD-11). See "Visual design".
- No template, fragment, SVG or `app.css` override uses a `style=` attribute or a `<style>` block (SEC-034 CSP). Sizes, colours and spacing come from Bootstrap classes, `app.css` classes and SVG presentation attributes. No screen uses a Bootstrap JavaScript component (dropdown, modal, tooltip, collapse); see "Bootstrap 5 components per screen".
- Destructive Admin actions (Disable, Reset password, Reset MFA, Anonymise) go through a confirmation screen, SCR-017 (SD-05, API-047).
- After login the user returns to the validated `next` page (SD-06, `safe_next()` in API-003 and API-004).
- Desktop browsers only (requirements, out of scope: mobile layouts). The layout must still reflow at 320 CSS px width without two-dimensional scrolling for text pages (WCAG 1.4.10), which is met by a single column design for forms and a table that scrolls inside its own container for the list.

## User flows

### F1 Login, MFA and forced states (UC-001 to UC-004)

```mermaid
flowchart TD
  A[SCR-001 Login: name and password] -->|wrong, unknown, locked, disabled, temp password expired| A1[Same generic message msg.login_failed]
  A -->|throttled or hash slots busy| A2[429 msg.too_many]
  A -->|password ok| B{Account state}
  B -->|TOTP enrolled| C[SCR-002 Login code]
  C -->|valid TOTP or unused recovery code| D
  C -->|wrong code| C1[msg.code_failed, stays on SCR-002]
  C -->|pending record older than 5 min| A3[SCR-001 via /login?reason=login_timeout]
  B -->|no TOTP| D{Forced state?}
  D -->|temporary password| E[SCR-003 Change password: only screen besides logout]
  E -->|saved, Admin without TOTP| F[SCR-004 Enrol authenticator: only screen besides logout]
  E -->|saved, other roles| G[SCR-006 Item list]
  D -->|Admin without TOTP, password already set| F
  F -->|valid code, recovery codes shown once| G
  D -->|none| G
```

Numbered steps for the first login of a new Admin (REQ-040, REQ-049, REQ-050):

1. The operator gives the Admin the temporary password printed by `create_first_admin` (UC-029). The Admin opens the site and submits SCR-001.
2. The Admin is sent to SCR-003 with `msg.must_change`. Every other URL redirects back to SCR-003 (ForcedStateMiddleware, MOD-004). The header shows only "Log out".
3. The Admin sets a new password twice. On success the app sends the Admin to SCR-004 with `msg.must_enrol`.
4. SCR-004 first shows the button "Start enrolment" (POST `step=start`); after it the page shows the secret and QR code and asks for a six digit code (POST `step=confirm`) and, on a valid code, shows the 10 recovery codes once on the response page with `msg.recovery_once` and a "I have saved these codes" link to SCR-006.
5. An Admin who already has TOTP enrolled skips step 3 and 4 after the password change and goes through SCR-002 at the next login as usual.

### F2 Capture to completion (UC-008, UC-018, UC-009)

```mermaid
flowchart LR
  R[Any role: SCR-007 Capture] -->|status New, last rank in level| L[SCR-008 Item view]
  L -->|Triager or Admin: Start work| IP[In progress]
  IP -->|Triager, Admin or assignee: Ready for testing| RT[Ready for testing]
  RT -->|Triager or Admin: Complete| CO[Completed]
  RT -->|Triager or Admin: Back to In progress| IP
  CO -->|Triager or Admin: Reopen| N[New: priority and rank kept]
```

The buttons on SCR-008 are exactly the arrows allowed to the viewing user in the transition table; no other target is offered. A request for any other pair is refused by API-013 (403, REQ-025, SEC-029).

### F3 Session expires during an edit (UC-013, REQ-057)

1. The user opens SCR-009 and is idle for more than 30 minutes (or 12 hours after login).
2. The user presses "Save". The browser sends API-012. The server finds no valid session, saves nothing and answers 302 to `/login` (full page request) or 401 with `HX-Redirect: /login` (HTMX request).
3. SCR-001 opens at `/login?reason=session_expired&next=<path of SCR-009>` and shows `msg.session_expired`.
4. After login (and the code step, where `next` travels along) the user returns to the validated `next` page, here the item's edit page or item view (SD-06). The unsaved input is lost; when the user opens the item it shows the stored values. A `next` that fails `safe_next()` is dropped and the user lands on SCR-006.

### F4 Edit conflict (UC-012, REQ-029)

1. Two users open SCR-009 of the same item. The first saves (version increases).
2. The second saves the old version. API-012 stores nothing and answers 200 with the form re-rendered (the view itself, not the 409 page; DC-005).
3. SCR-009 shows `msg.stale` above the form, the second user's submitted values kept in the fields, the fresh server values shown next to them (a "Current value" line under each field that differs, plus the new hidden `version`), and a link "Reload the latest version" to SCR-008. The user decides what to keep and presses "Save changes" again (assumption: no automatic merge).
4. Only API-013 to API-017 (status, priority, assignee, rank) can end in a 409 for a stale version; under HTMX the notice area of the fragment target shows `msg.stale` (see "Notice area"), otherwise the 409 page of SCR-016 does.

### F5 Attachment upload (UC-019)

1. On SCR-008 a user with upload rights sees the upload control in SCR-010. Without rights the control is not rendered.
2. The user picks one file and presses "Upload". A progress indicator is shown by the browser (native request) and by a text status "Uploading, please wait" while the request runs.
3. Success: the panel shows the new attachment with a thumbnail (API-019) and the item's updated date changes. Failure: the panel shows the fixed message (Messages table) and the existing attachments stay.

### F6 Account administration (UC-022 to UC-026)

```mermaid
flowchart TD
  U[SCR-011 User list] -->|New user| N[SCR-012 Create account]
  N -->|valid| T[SCR-013 Temporary password shown once]
  U -->|Disable / Reset password / Reset MFA / Anonymise| K[SCR-017 Confirmation naming the user]
  K -->|Cancel| U
  K -->|Confirm: reset password| T
  K -->|Confirm: disable, reset MFA, anonymise| U2[SCR-011 with msg.user_updated]
  U -->|Enable / Role / Unlock| U2
  T -->|link| U
```

SCR-017 is a GET page (API-047) that issues a single-use `confirm_token`; its Confirm button posts to the action endpoint. SCR-013 is a response to a POST: a reload or second POST carries a consumed token (API-023 `form_token`, API-027 `confirm_token`) and gets 409 "This form was already submitted or has expired" (`msg.already_submitted`); the password is never shown again.

## Use cases

| ID | Actor | Goal | Main flow | Alternatives and errors | Covers |
| --- | --- | --- | --- | --- | --- |
| UC-001 | Any user (Reporter, Triager, Admin) | Log in with login name and password | 1. Open any page, get SCR-001 (a page opened without a session carries its own path as `next`). 2. Enter login name and password. 3. Submit (API-003). 4. Reach the validated `next` page, or SCR-006 when there is none (SD-06). | Wrong password, unknown, locked, disabled account or expired temporary password: the same message `msg.login_failed` for all (SEC-006). Address throttled or hash slots busy: `msg.too_many` (429). Account has TOTP: go to UC-002. Temporary password: go to UC-003. | REQ-001, REQ-064, SEC-006 |
| UC-002 | User with TOTP enrolled | Complete login with a TOTP code or a recovery code | 1. After the password step SCR-002 opens. 2. Enter the 6 digit code or a recovery code in the one field "Code". 3. Submit (API-004). 4. Reach the validated `next` page or SCR-006. | Wrong or reused code, of either kind: the same `msg.code_failed`, counts toward lockout. Pending record older than 5 minutes: `/login?reason=login_timeout` shows `msg.login_timeout`. Throttled: `msg.too_many`. | REQ-048, SEC-070 |
| UC-003 | User with a temporary password | Set a personal password at first login | 1. Log in (UC-001). 2. SCR-003 opens with `msg.must_change`. 3. Enter the temporary password as current password and a new password twice. 4. Submit (API-006). 5. Reach SCR-006, or SCR-004 for an Admin without TOTP. | Password shorter than 12 or longer than 128 characters, or found in the breach list: field message. Breach service down: `msg.pw_check_down` and the password is not changed. Mismatch: `msg.pw_mismatch`. Any other URL redirects to SCR-003; only "Log out" is offered. | REQ-040, REQ-064, REQ-041, SEC-001, SEC-002, SEC-008 |
| UC-004 | Admin without TOTP | Enrol an authenticator before using any other function | 1. After the password change SCR-004 opens with `msg.must_enrol`. 2. Press "Start enrolment" (API-007 POST `step=start`), then scan the QR code or type the secret. 3. Enter a valid code (API-007 POST `step=confirm`). 4. Save the 10 recovery codes shown once. 5. Continue to SCR-006. | Wrong code: `msg.enrol_code_wrong`, secret stays the same. Already enrolled: `msg.already_enrolled`. Leaving the screen before saving the codes: the codes are not shown again; the Admin must ask another Admin or the operator to reset MFA (REQ-051, UC-025). | REQ-049, REQ-050, REQ-040, SEC-007, SEC-008 |
| UC-005 | Reporter or Triager | Optionally enrol TOTP | 1. Choose "Authenticator app" in the account menu (SCR-005). 2. As UC-004 steps 2 to 4. 3. Return to SCR-006. | A user who never enrols logs in with the password only. Wrong code or already enrolled: as UC-004. | REQ-045, REQ-050, SEC-009 |
| UC-006 | Any logged-in user | Change own password | 1. Choose "Change password" in SCR-005. 2. Enter the current password and the new one twice. 3. Submit (API-006). 4. See `msg.pw_changed` on SCR-006. | Wrong current password: `msg.pw_current_wrong`, nothing changes. Length, breach, mismatch and service-down messages as UC-003. Other sessions of the user end (SEC-020). Admins use this flow for their own password (SD-02). | REQ-041, SEC-014, SEC-100 |
| UC-007 | Any logged-in user | Log out, or end all other sessions | 1. Open the account menu and press the "Log out" button (POST form with CSRF token, API-005), or the "Log out other sessions" button (POST form with CSRF token, API-008) in SCR-005. 2. See SCR-001 at `/login?reason=logged_out` with `msg.logged_out`, or SCR-006 at `/?notice=others_ended` with `msg.others_ended`. | After logout the back button shows no item data because every authenticated response is `no-store` (SEC-073). A session ended elsewhere is refused at its next request and gets `msg.session_expired`. | REQ-002, REQ-071 |
| UC-008 | Reporter, Triager, Admin | Capture a requirement or bug | 1. Choose "Capture item" (SCR-006 link). 2. Fill title, description, type, priority; for a bug optionally the three bug details. 3. Submit (API-010). 4. SCR-008 opens with the item in status New at the last rank of its level. | Empty or invalid field: the form returns with an error summary and field messages, input kept. Bug details with type requirement: refused, fields named. Over-length: field named. Server error: `msg.save_failed`, input kept. The form offers no status, rank, reporter or date field. | REQ-003, REQ-004, REQ-005, REQ-006, REQ-007, REQ-008, REQ-052, REQ-058 |
| UC-009 | Any logged-in user | Scan the list and filter by status or type | 1. Open SCR-006. 2. Read items ordered by priority then rank. 3. Choose a status and/or type and press "Apply filter". 4. See the filtered list in the same order. | No items at all: `msg.list_empty`. Filter matches nothing: `msg.filter_empty`, filter controls stay. Invalid filter value in the URL: 400 page (SCR-016). Times show in the browser's zone (NFR-012). | REQ-011, REQ-012, REQ-013, REQ-054, REQ-055, NFR-001, NFR-012 |
| UC-010 | Any logged-in user | Read one item | 1. Select the title in SCR-006. 2. SCR-008 shows type, priority, status, rank position, reporter, assignee, created, updated, description, bug details and attachments. | No assignee: "No assignee". No attachments: "No attachments". Disabled or anonymised assignee: name followed by "disabled". Anonymised reporter: the placeholder. Item id unknown: 404 page. Viewing is open to every logged-in user (UD-01); controls shown depend on role. | REQ-009, REQ-010, REQ-033, REQ-044, REQ-056, REQ-059, NFR-012 |
| UC-011 | Reporter (own item, New), assignee (own item, not Completed), Triager, Admin | Edit the text of an item | 1. Choose "Edit" on SCR-008. 2. Change the fields offered for the role. 3. Submit (API-012). 4. SCR-008 shows the new values and updated date. | Reporter on a non-New item, assignee on a Completed item: no "Edit" link and API-012 answers 403 (SCR-016). Invalid fields: errors, input kept. Server error: `msg.save_failed`. Stale version: UC-012. Session expired: UC-013. The assignee sees title and type as read-only text. | REQ-007, REQ-008, REQ-026, REQ-027, REQ-028, REQ-058, SEC-025, SEC-026 |
| UC-012 | Any user able to edit | Recover from a conflicting save | 1. Save an old version (UC-011, API-012). 2. See the form again (HTTP 200, not a 409 page) with `msg.stale`, the own submitted values kept and the current server values shown. 3. Re-apply the change and save again with the new version, or open the latest version through the link. | Nothing is saved by the refused request; the first user's change is kept. For status, priority, assignee, rank and move requests (API-013 to API-017) the conflict is a 409: `msg.stale` appears in the notice area of the fragment (HTMX) or on the 409 page of SCR-016 (no HTMX). | REQ-029 |
| UC-013 | Any user editing | Not lose data silently when the session expires | 1. Press "Save" after the session expired. 2. Nothing is saved; SCR-001 opens at `/login?reason=session_expired&next=...` with `msg.session_expired`. 3. Log in; the user returns to the page they were on (SD-06) and sees the stored values. | The text typed on the expired form is not kept. HTMX requests get 401 and `HX-Redirect` to the same login URL. A `next` that fails validation is dropped and the user lands on SCR-006. | REQ-057 |
| UC-014 | Triager, Admin | Change an item's priority | 1. On SCR-008 choose a priority in "Priority" and press "Change priority" (API-014). 2. The item shows the new level and is last in it. | Reporter or assignee without the role: control not rendered; API-014 answers 403. Stale: UC-012. Unknown level: 400 page. | REQ-014, REQ-015, REQ-062, SEC-024 |
| UC-015 | Triager, Admin | Reorder an item within its level by dragging | 1. On SCR-006 with no filter set, grab the drag handle of a row. 2. Drop it above or below another row of the same level. 3. The list swaps the level (API-016); reload shows the same order. | Dropping into another level is not possible (each level is its own table body). Request fails: the fragment is reloaded from the server and `msg.rank_failed` is shown. Stale: UC-012. Other roles: no handle; API-016 answers 403. | REQ-016, REQ-062, SEC-024 |
| UC-016 | Triager, Admin | Reorder an item within its level by keyboard | 1. Tab to the "Move up" or "Move down" button of a row. 2. Press Enter or Space, or press the Up or Down arrow key while the button has focus (API-017). 3. The row moves one place; focus stays on the same row's button. | At the top or bottom the key changes nothing and the status text says so (`msg.rank_edge`). Works without JavaScript through the buttons. Other roles: no buttons; API-017 answers 403. | REQ-061, REQ-062, SEC-024 |
| UC-017 | Triager, Admin | Set or clear an assignee | 1. On SCR-008 choose a user or "No assignee" in "Assignee" and press "Set assignee" (API-015). 2. The item shows the new assignee. | The list holds enabled users only; a disabled or unknown id sent by hand gets 400 (`msg.assignee_invalid`). An item whose assignee is disabled keeps the name and "disabled" until reassigned. Other roles: control not rendered; API-015 answers 403. | REQ-017, REQ-018, REQ-059, SEC-024 |
| UC-018 | Triager, Admin; the assignee for one move | Move an item along its status | 1. On SCR-008 press the button for an allowed move (API-013). 2. The status and buttons update. | Buttons offered: New to In progress (Triager, Admin); In progress to Ready for testing (Triager, Admin, assignee); Ready for testing to Completed or back to In progress (Triager, Admin); Completed to New (Triager, Admin). A hand-made request for another pair: 403, item unchanged (`msg.transition_refused`). Reporters see no buttons. Stale: UC-012. | REQ-019, REQ-020, REQ-021, REQ-022, REQ-023, REQ-024, REQ-025, SEC-024, SEC-029, SEC-030 |
| UC-019 | Reporter (own item, New), assignee (own item, not Completed), Triager, Admin | Attach an image | 1. On SCR-008 choose a file in the attachments panel. 2. Press "Upload" (API-018). 3. The panel lists the attachment with a thumbnail. | Not PNG, JPEG, WebP or GIF: `msg.upload_type`. Sixth file: `msg.upload_count`. Over 10,000,000 bytes: `msg.upload_size`. Too many uploads in an hour: `msg.too_many`. Quota or free space: `msg.upload_quota`. Worker down: `msg.upload_down`. No rights: control not rendered; API-018 answers 403. Right lost while the file was being checked (phase B): 403 `msg.err_403` in the panel's notice area, nothing stored. | REQ-030, REQ-031, REQ-032, REQ-060, NFR-013 |
| UC-020 | Any logged-in user | View or download an attachment | 1. Read the thumbnail on SCR-008 (API-019, `GET /items/<item_id>/attachments/<att_id>/inline`). 2. Select "Download" (API-020, `GET /items/<item_id>/attachments/<att_id>/download`). | Unknown or removed attachment, or a committed row whose file is missing: 404 page (`msg.err_404`); a missing file shows a broken thumbnail (alt text) until removed. Not logged in: SCR-001. | REQ-033 |
| UC-021 | Triager, Admin (any); uploader while still holding edit rights | Remove an attachment | 1. On SCR-010 press "Remove" next to the attachment (API-021, `POST /items/<item_id>/attachments/<att_id>/remove`). 2. The attachment is no longer listed. | Reporter after the item left New, assignee after Completed: the button is not rendered and API-021 answers 403. | REQ-034, REQ-053, SEC-068 |
| UC-022 | Admin | Create an account | 1. In SCR-011 choose "New user". 2. Enter login name, display name and role (SCR-012). 3. Submit (API-023). 4. SCR-013 shows the generated temporary password once. | Reload or second POST of the result page: 409 `msg.already_submitted`, no second account, no password shown. Login name in use (ignoring case): `msg.login_used`. Invalid fields: named (`msg.loginname_invalid`, `msg.displayname_invalid`, `msg.role_invalid`). Both come back as a 200 form with the same `form_token`, so the corrected resubmit works. There is no password field. Other roles: the menu link is not rendered; `/manage/` answers 403 (SCR-016). | REQ-035, REQ-063, REQ-064, REQ-065, REQ-066, SEC-027 |
| UC-023 | Admin | Change role, disable or re-enable an account | 1. In SCR-011 choose a role and press "Change role" (API-024), or press "Enable" (API-026). 2. To disable, press "Disable": SCR-017 names the user; "Confirm disable" posts API-025, "Cancel" returns to SCR-011. 3. The row shows the new state and `msg.user_updated`. | Last enabled Admin: `msg.last_admin` (also at the confirmation step, before a token is issued), nothing changes. Used, expired (5 min) or wrong token: 409 `msg.confirm_expired`. Re-enable of an anonymised account: `msg.enable_anonymised`. Disabling ends the user's sessions; items stay. The list always shows at least one enabled Admin. | REQ-036, REQ-037, REQ-038, REQ-047, REQ-067 |
| UC-024 | Admin | Reset another user's password | 1. In SCR-011 press "Reset password" on another user's row. 2. SCR-017 (API-047) names the user; the Admin presses "Confirm reset password" (API-027). 3. SCR-013 shows the temporary password once. | Own row: no button, a hint "Use Change password"; a forged request gets 403 and an access-denied audit entry (SD-02, SEC-100); API-047 refuses it as well. Reload of SCR-013, or a used, expired or unknown token: 409 `msg.already_submitted` and no password. Slots busy: `msg.too_many`. | REQ-039, REQ-063, REQ-064, SEC-100 |
| UC-025 | Admin | Reset another user's MFA, or unlock an account | 1. In SCR-011 press "Reset MFA": SCR-017 names the user and "Confirm reset MFA" posts API-028; or press "Unlock" (API-029, no confirmation). 2. The row shows `msg.user_updated`. | Expired or used token: `msg.confirm_expired`. Own row: no "Reset MFA" button; forged request 403. The last Admin who lost MFA uses the operator command (no screen). Reset user is asked to enrol at the next login (required for an Admin). | REQ-051, REQ-042, SEC-012 |
| UC-026 | Admin | Anonymise a disabled account | 1. In SCR-011 press "Anonymise" on a disabled row. 2. SCR-017 names the user, asks to tick "I confirm" and "Confirm anonymise" posts API-030. 3. The row shows the placeholder name and "Disabled, anonymised". | Box not ticked: 400 `msg.confirm_tick`, nothing changes, the confirmation page is shown again with the same `confirm_token` so the Admin can tick the box and confirm (DC-016). Enabled or already anonymised row: no control, and API-030 answers 400 (`msg.anon_refused`). Items keep the placeholder as reporter and "placeholder (disabled)" as assignee. | REQ-043, REQ-044 |
| UC-027 | Admin | Read the audit log | 1. Choose "Audit log" in the admin menu. 2. Read entries newest first, optionally narrow by date range and action. | No entries: `msg.audit_empty`. Invalid date or action: 400 page. Other roles: 403 (SCR-016). Times are local with the UTC value shown. | REQ-046, REQ-067, NFR-012, SEC-027 |
| UC-028 | Admin | Learn that the nightly backup failed or is overdue | 1. Open "Status" (SCR-015) or any Admin page. 2. Read the warning with the last success time, and the last restore and last automatic detection times. | Never succeeded: `msg.backup_none`. Warning also shows as a banner on Admin pages (SD-04). | REQ-070 |
| UC-029 | Operator (console, no screen) | Create the first Admin account | 1. Run `create_first_admin` in the container. 2. Read the temporary password printed once. 3. Hand it to the Admin (UC-003, UC-004). | An enabled Admin exists: the command prints an error and exits 1. The console text is the operator's tool output, not a web screen (software design API-033). | REQ-068, REQ-069 |

## Screens

Every screen carries the page shell of SCR-005. "Loading" means the HTMX request in flight (the target gets `aria-busy="true"` and a visible text "Loading"); without JavaScript the browser's own page load is the loading state. "Refused" means the response for a user without permission (SCR-016) and the same rule applies in all rows: the endpoint answers 403, the page does not render the control.

| ID | Screen or fragment | Endpoints | Roles | States (loading, empty, error, refused) | Covers |
| --- | --- | --- | --- | --- | --- |
| SCR-001 | Login | API-003, API-002 | Unauthenticated | Loading: button text changes to "Logging in" (HTMX not used; plain submit). Empty: not applicable. Error: `msg.login_failed`, `msg.too_many`. Notices from `?reason=` (session_expired, logged_out, login_timeout). Refused: not applicable; a logged-in user opening it is sent to SCR-006. | REQ-001, REQ-057, REQ-064, SEC-006 |
| SCR-002 | Login code (TOTP or recovery code) | API-004 | Holder of a pending-login record | Loading: plain submit. Empty: not applicable. Error: `msg.code_failed`, `msg.too_many`, `msg.login_timeout`. Refused: without a pending record, redirect to SCR-001. | REQ-048, SEC-006, SEC-070 |
| SCR-003 | Change password (voluntary and forced) | API-006, API-005 | Any logged-in user; the only screen besides logout while the must-change flag is set | Loading: plain submit. Empty: not applicable. Error: `msg.pw_length`, `msg.pw_breached`, `msg.pw_mismatch`, `msg.pw_current_wrong`, `msg.pw_check_down`, `msg.too_many`. Read-only: not applicable. Refused: unauthenticated goes to SCR-001. | REQ-040, REQ-041, SEC-001, SEC-002, SEC-008, SEC-014 |
| SCR-004 | Authenticator enrolment and one-time recovery codes | API-007 (GET shows, POST `step=start`, POST `step=confirm`), API-005 | Any logged-in user; forced for an Admin without TOTP after the password change | Loading: plain submit. Empty: before "Start enrolment" no secret is shown. Notice: `?notice=pw_changed` after a forced password change. Error: `msg.enrol_code_wrong`, `msg.already_enrolled`. After success the recovery-code page is a POST response that cannot be reloaded or reopened (`msg.recovery_once`). Refused: an Admin whose password is not yet changed is sent to SCR-003. | REQ-045, REQ-049, REQ-050, SEC-007, SEC-008, SEC-009, SEC-011 |
| SCR-005 | Page shell: header, navigation, account menu, notices | API-005, API-008, API-032 (banner), API-006, API-007 | All roles; the "Admin" menu entries only for Admin | Loading: not applicable. Empty: not applicable. Error: notice area uses `role="status"` for confirmations and `role="alert"` for errors; it exists at the top of `<main>` on every landing page and inside every fragment target (see "Notice area"), and shows the `notice` codes and `msg.request_failed`. Refused: Admin links are not rendered for Reporter and Triager; `/manage/` answers 403. | REQ-002, REQ-070, REQ-071, SEC-027 |
| SCR-006 | Item list with filters and rank controls (page and table fragment) | API-009, API-016, API-017, API-010 (link only) | All roles read; drag handle and Up and Down buttons for Triager and Admin | Loading: table fragment `aria-busy` and "Loading". Empty: `msg.list_empty` with the "Capture item" link. Filter empty: `msg.filter_empty`, filters stay. Error: invalid filter value gives 400 (SCR-016); a failed rank request reloads the level and shows `msg.rank_failed` in the level's notice area (also for HTMX 4xx and 5xx responses); stale gives `msg.stale`. Notice: `?notice=others_ended` and `?notice=pw_changed`. Refused: rank endpoints answer 403 for Reporter; the controls are not rendered. | REQ-009, REQ-011, REQ-012, REQ-013, REQ-016, REQ-044, REQ-052, REQ-054, REQ-055, REQ-061, REQ-062, NFR-001, NFR-012 |
| SCR-007 | Capture item | API-010 | Reporter, Triager, Admin | Loading: plain submit. Empty: initial form. Error: error summary and field messages, input kept (`msg.field_required`, `msg.field_too_long`, `msg.bug_only`, `msg.save_failed`). Refused: not applicable (every role may capture). | REQ-003, REQ-004, REQ-005, REQ-006, REQ-007, REQ-008, REQ-052, REQ-058 |
| SCR-008 | Item view with action panels | API-011, API-013, API-014, API-015, API-012 (link), API-019, API-020 | All roles read; action panels per role | Loading: action fragment `aria-busy`. Empty: "No assignee", "No attachments", "Not provided" for empty bug details. Error (shown in the action area's notice area, also under HTMX for 400, 403 and 409): `msg.stale`, `msg.transition_refused`, `msg.assignee_invalid`, `msg.request_failed`. Notice: `?notice=item_created`, `item_saved`, `status_changed`, `attachment_uploaded`, `attachment_removed`. Read-only: Reporter on other's or non-New item, and assignee without rights, see data only and a note `msg.read_only`. Refused: forged action requests give SCR-016 (403); unknown item gives 404. | REQ-009, REQ-010, REQ-014, REQ-015, REQ-017, REQ-018, REQ-019, REQ-020, REQ-021, REQ-022, REQ-023, REQ-024, REQ-025, REQ-033, REQ-044, REQ-056, REQ-059, NFR-012, SEC-024, SEC-026 |
| SCR-009 | Edit item | API-012 | Reporter (own, New), assignee (own, not Completed: description and bug details only), Triager, Admin | Loading: plain submit. Empty: not applicable. Error: field errors, `msg.stale` (HTTP 200, form re-rendered with submitted values kept and fresh server values shown), `msg.save_failed`, `msg.session_expired` (via SCR-001). Read-only: fields the role may not change are shown as plain text. Refused: 403 page. | REQ-007, REQ-008, REQ-026, REQ-027, REQ-028, REQ-029, REQ-057, REQ-058, SEC-025, SEC-026 |
| SCR-010 | Attachments panel (fragment inside SCR-008) | API-018, API-019, API-020, API-021 | All roles read; upload and remove per rights table | Loading: "Uploading, please wait" while the request runs. Empty: "No attachments". Error (the panel's notice area shows each, also under HTMX for 400, 413, 429 and 503): `msg.upload_type`, `msg.upload_count`, `msg.upload_size`, `msg.too_many` (rate, or a second parallel upload), `msg.upload_quota`, `msg.upload_down` (worker busy or dead), `msg.err_403` (403 from the phase B re-check when the right was lost during the worker call; nothing stored), `msg.request_failed`. Missing file: a committed attachment row whose file is missing (the rename in `transaction.on_commit` failed, DC-018) stays listed; its thumbnail shows the alt text instead of an image and "Download" gives the generic 404 (`msg.err_404`, error ID, SCR-016; fragment form in "Notice area"); no special message is added, "Remove" still works (API-021). Read-only: rights lost (for example item left New) hides upload and remove. Refused: 403 page. | REQ-030, REQ-031, REQ-032, REQ-033, REQ-034, REQ-053, REQ-056, REQ-060, NFR-013, SEC-068 |
| SCR-011 | Admin user list and account actions | API-022, API-024, API-026, API-029, API-047 (links to SCR-017) | Admin only | Loading: plain submits. Empty: never empty (REQ-038, REQ-067). Error: `msg.last_admin`, `msg.enable_anonymised`, `msg.too_many`, shown in the list's notice area. Notice: `?notice=user_updated`. Refused: 403 for other roles, for a forged reset of the caller's own password or MFA (SD-02). | REQ-036, REQ-037, REQ-038, REQ-039, REQ-042, REQ-043, REQ-047, REQ-051, REQ-066, REQ-067, SEC-012, SEC-027, SEC-100 |
| SCR-012 | Create account | API-023 | Admin only | Loading: plain submit. Empty: initial form. Error: `msg.login_used`, `msg.loginname_invalid`, `msg.displayname_invalid`, `msg.role_invalid`, each as a 200 re-render of the form with input kept (no 4xx page) and the same hidden `form_token`, because the token is consumed only after validation (DC-016, API-023): the corrected resubmit succeeds and does not get 409; replayed POST of the result page: 409 `msg.already_submitted` (form token consumed). Refused: 403. | REQ-035, REQ-065, REQ-066, SEC-027 |
| SCR-013 | Temporary password shown once (response of create and reset) | API-023, API-027 | Admin only | Loading: not applicable. Empty: not applicable. Error: `msg.too_many` on reset. Not retrievable: a reload or second POST gets 409 `msg.already_submitted` and no password, no second account (`msg.temp_once` warns beforehand). Refused: 403. | REQ-039, REQ-063, REQ-064, SEC-013 |
| SCR-014 | Audit log | API-031 | Admin only | Loading: plain submit of the filter. Empty: `msg.audit_empty`. Error: 400 page for a bad date or action. Refused: 403. | REQ-046, REQ-067, NFR-012, SEC-027 |
| SCR-015 | Admin status (backup warning, last restore, last automatic detection) | API-032 | Admin only | Loading: plain page. Empty: "none recorded" for a restore or detection that never happened. Error: `msg.backup_warning`, `msg.backup_none`. Refused: 403. While the restore gate is closed no Admin can open this page; every route except `/healthz` answers the 503 page `msg.err_503_restore`. | REQ-070, SEC-027 |
| SCR-016 | Error and refusal pages (400, 403, 404, 409, 429, 500, 503) | MOD-001 handlers and ConflictMiddleware (all endpoints) | All, including unauthenticated | Each page shows one generic message and an error ID only (SEC-035). The 409 page renders one of four messages: `msg.already_enrolled` (API-007, ConflictError("already_enrolled")), `msg.already_submitted` (API-023, API-027: used, expired or unknown token), `msg.confirm_expired` (API-025, API-028, API-030) or `msg.stale` (ConflictMiddleware, version conflict on API-013 to API-017 only; API-012 never gives a 409 page, it answers 200 with the form re-rendered, DC-005). Under HTMX the same texts arrive as a notice fragment (see "Notice area"). The 503 page for the restore gate says `msg.err_503_restore`. | REQ-025, REQ-058, SEC-035 |
| SCR-017 | Confirmation of a destructive Admin action (Disable, Reset password, Reset MFA, Anonymise) | API-047, then API-025, API-027, API-028 or API-030 | Admin only | Loading: plain submit. Empty: not applicable. Error: 400 or 403 at the GET when a precondition fails (own account for reset password or reset MFA, last enabled Admin for disable, account not disabled or already anonymised for anonymise), with no token issued; 409 for a used, expired (5 minutes) or mismatched token: `msg.confirm_expired` for API-025, API-028 and API-030, `msg.already_submitted` for API-027; 400 `msg.confirm_tick` when the Anonymise box is not ticked: the page is re-rendered with the same `confirm_token` still valid (token consumed only after validation, DC-016, API-030), so unticking then ticking and confirming again works; likewise `msg.last_admin` (API-025) and `msg.anon_refused` leave the token intact. Refused: 403 for other roles; 404 unknown account. | REQ-037, REQ-039, REQ-043, REQ-051, SEC-012, SEC-027, SEC-100 |

### Fields and controls per screen

**SCR-001 Login.** Heading "Log in". A hidden `next` carries the validated same-origin path (SD-06). The notice above the form comes from `?reason=`: `session_expired` gives `msg.session_expired`, `logged_out` gives `msg.logged_out`, `login_timeout` gives `msg.login_timeout`; any other value shows nothing. Fields: "Login name" (`autocomplete="username"`, required, max 64), "Password" (`type="password"`, `autocomplete="current-password"`, required, max 128). Button "Log in". Notice area above the form for the messages. The page never says which of the two fields was wrong. No "forgot password" link: there is no e-mail reset; the page text says "Ask an Admin to reset your password." (assumption).

**SCR-002 Login code.** Heading "Enter your code". One field named `code`, label "Code" (`autocomplete="one-time-code"`, no `inputmode="numeric"` because a recovery code may contain letters; spaces and hyphens are accepted and ignored), a hidden `next`, help text "Enter the 6 digit code from your authenticator app, or one of your recovery codes." Button "Continue". Link "Back to login" goes to SCR-001 and drops the pending record by timeout only (assumption).

**SCR-003 Change password.** Fields: "Current password" (`current-password`), "New password" (`new-password`, hint "12 to 128 characters. No other rules."), "Repeat new password" (`new-password`). Button "Change password". When forced, the heading is "Set a new password" with `msg.must_change`, and the shell shows only "Log out". Under the form: the voluntary version has no further links.

**SCR-004 Authenticator enrolment.** A GET changes nothing (DC-010). Step 0 (GET, no pending secret yet): short text "Set up an authenticator app for a second login step." and a form with the CSRF token, hidden `step=start` and the button "Start enrolment" (API-007 POST creates the pending secret only if none exists, never overwrites one, then redirects to the GET). Step 1 (GET, pending secret exists): "Secret" text field read-only (monospace, groups of 4) with a "Copy" hint, and beside it the QR code as an inline `<svg>` (DC-003, `totp.qr_svg`): `role="img"`, `aria-labelledby` pointing to its `<title>` whose text is "QR code for the authenticator app. The same secret is shown as text beside it.", size from `width` and `height` attributes, presentation attributes only, no `style`, no `<style>`, no script, no `data:` URI and no image route; the response is `no-store`. Then a form with hidden `step=confirm`, field "Code from the app" (`one-time-code`) and the button "Confirm". Reloading step 1 shows the same secret. Step 2 (POST response of `step=confirm`): heading "Recovery codes", `msg.recovery_once`, the 10 codes in an ordered list (monospace), a note "Each code works once.", link "I have saved these codes, continue". No print or copy script. The page has `no-store`.

**SCR-005 Page shell.** Skip link "Skip to main content" first in tab order. Header: product name (link to SCR-006), nav links "Items", "Capture item", and for an Admin "Users", "Audit log", "Status". Account menu: a native `<details>` element whose `<summary>` shows the display name; it works without script and is not a Bootstrap dropdown (no `.dropdown-menu`, no `data-bs-*`; styled with `list-group`). Entries: link "Change password" (GET API-006), link "Authenticator app" (GET API-007), and two small `<form method="post">` elements, each with the CSRF token and one `<button>`: "Log out other sessions" (API-008) and "Log out" (API-005). These two are buttons in forms, never links, so a GET cannot log anyone out. The forced-state shell (must change password, must enrol) renders only the "Log out" form. The Admin backup banner (`msg.backup_warning`) is a `role="status"` strip under the header on Admin pages.

**SCR-006 Item list.**
- Filter form (GET): "Status" select (All, New, In progress, Ready for testing, Completed), "Type" select (All, Requirement, Bug), button "Apply filter", link "Clear filters". The form is above the table and stays when the result is empty.
- Table with a visible caption "Items, ordered by priority and rank". Columns: "Priority", "Rank" (1-based position in the level), "Title" (link to SCR-008), "Type", "Status", "Assignee", "Updated" (local time, UTC tooltip), and for Triager and Admin "Move". One table body per priority level so that drag stays inside a level. Priority and status are always text, never colour alone.
- "Move" column (Triager, Admin, only when no filter is set; assumption, design issue 6): drag handle (a button with `aria-label="Drag to reorder: {title}"`, pointer only) and two buttons "Up" and "Down" each with visually hidden text " {title}". Buttons are real `<button>` elements in a POST form to API-017 with hidden `version`. With JavaScript, pressing ArrowUp or ArrowDown on a focused button triggers the same POST; focus returns to the same button after the swap. A visually hidden live region (`aria-live="polite"`) announces `msg.rank_moved` or `msg.rank_edge`.
- With 2,000 items the list has no pagination (out of scope). The page is built from one query (NFR-001).

**SCR-007 Capture item.** Heading "Capture item". Fields: "Title" (text, required, max 200), "Description" (textarea, required, max 10,000), "Type" (radio group "Requirement", "Bug", none preselected), "Priority" (select with the first option "Choose a priority", then Critical, High, Medium, Low; no default is chosen for the user, assumption), fieldset "Bug details (only for type Bug, all optional)" with "Steps to reproduce", "Expected behaviour", "Actual behaviour" (textarea, max 5,000 each). Each field shows its limit as text ("Up to 200 characters"). Buttons "Capture item" and link "Cancel". There is no status, rank, reporter or date field. On error: an error summary at the top (focus moves to it, each entry links to its field) and each field shows its own message; input kept.

**SCR-008 Item view.** Heading is the title. Definition list: Type, Priority, Status, Rank position (for example "3"), Reporter, Assignee, Created, Updated (each date: local time, and "UTC: yyyy-mm-dd hh:mm:ss" as visible text), Description (pre-wrapped text), Bug details (only for type bug: three labelled blocks, "Not provided" when empty). Action panels, each a separate form with hidden `version`:
- "Edit" link to SCR-009: shown when the user may edit (Reporter own New, assignee own not Completed, Triager, Admin). API-012 enforces.
- "Status" panel: only the buttons for allowed moves (labels "Start work", "Ready for testing", "Complete", "Back to In progress", "Reopen"). API-013 enforces the pair and the role.
- "Priority" panel (Triager, Admin): select of four levels and button "Change priority". API-014 enforces.
- "Assignee" panel (Triager, Admin): select with "No assignee" and every enabled user, button "Set assignee". API-015 enforces. A current disabled or anonymised assignee is shown above the select as text "{name} (disabled)".
- Attachments: SCR-010.
- A user with no panel sees `msg.read_only`.
Each panel response returns the whole action area with the new `version`, so a second action in a row does not trip over a stale version (design issue 3).

**SCR-009 Edit item.** Same fields as SCR-007 except status, priority, rank. Fields the role may not edit render as plain text (the assignee sees title and type as text). Hidden `version`. Buttons "Save changes" and link "Cancel" to SCR-008. A user who may not edit receives 403 (SCR-016).

**SCR-010 Attachments panel.** Heading "Attachments (n of 5)". Each attachment: thumbnail (`<img>` from API-019, `GET /items/<item_id>/attachments/<att_id>/inline`, with alt text "Attachment {n} of {title}"), link "Download" (API-020, `GET /items/<item_id>/attachments/<att_id>/download`), and for those with rights button "Remove" (form `POST /items/<item_id>/attachments/<att_id>/remove`, API-021, which enforces the right). File names are never shown (names are generated, SEC-040). Upload form (only with rights): "Image file" (file input, `accept="image/png,image/jpeg,image/webp,image/gif"`, which is a hint only; the server decides), help text "PNG, JPEG, WebP or GIF, up to 10 MB (10,000,000 bytes). At most 5 attachments.", button "Upload". With five attachments the upload form is replaced by `msg.upload_count` (the server still refuses).

**SCR-011 User list.** Table "Accounts", columns "Display name", "Login name", "Role", "State" (text: Enabled, Disabled, Locked, Disabled and anonymised), "MFA" (Enrolled, Not enrolled), "Actions". Link "New user" above the table. Row actions: role select plus "Change role" (POST API-024); "Enable" (POST API-026, disabled and not anonymised rows); "Unlock" (POST API-029, locked rows); and four links styled as buttons to SCR-017 (GET API-047): "Disable" (enabled rows), "Reset password" and "Reset MFA" (not on the caller's own row, where the cell reads "Use Change password" and "Not available for your own account"), "Anonymise" (disabled rows that are not anonymised only). The result of an action returns to the list with `msg.user_updated`.

**SCR-017 Confirmation.** Heading "Confirm: {action}" (for example "Confirm: Disable account"). Text names the target: display name and login name, and the effect in one sentence ("This ends all sessions of {name}.", "A new temporary password will be shown once.", "The authenticator and recovery codes of {name} will be removed.", "The personal data of {name} will be removed. This cannot be undone."). A form posts to the action URL with the hidden `confirm_token`. Anonymise adds the checkbox "I confirm" (`confirmation=yes`). Buttons: "Confirm {action}" (the destructive one is styled danger) and "Cancel" (link back to SCR-011). Focus starts on the heading. The page is `no-store`; the token expires after 5 minutes and a new visit to the page replaces it.

**SCR-012 Create account.** Fields "Login name" (3 to 64, letters, digits, dot, underscore, hyphen), "Display name" (1 to 100), "Role" (radio Reporter, Triager, Admin, none preselected, assumption). Button "Create account". No password field (the system generates it).

**SCR-013 Temporary password.** Heading "Temporary password". It is a POST response; a reload or second POST gets the 409 page `msg.already_submitted` and never shows the password again. Shows account display name, the password in monospace text, `msg.temp_once`, and the expiry "Valid for 24 hours." Link "Back to the user list". There is no copy script; the user selects and copies the text.

**SCR-014 Audit log.** Filter form (GET): "From (UTC date)", "To (UTC date)", "Action" select from the allowlist, button "Apply filter". Table "Audit log, newest first" with columns "Time" (local and UTC), "Actor", "Action", "Target", "Outcome". Pagination by date range and page link "Older entries" (assumption). Empty: `msg.audit_empty`.

**SCR-015 Admin status.** "Backup": last success time and result, or the warning (`msg.backup_warning`, `msg.backup_none`). Next to the warning, two lines: `msg.restore_last` ("Last restore": time of the latest `restore_post` audit entry, local and UTC, or "none recorded") and `msg.detect_last` ("Last automatic detection": time of the latest `restore_detected` entry, or "none recorded"). No live restore state is shown (DC-008: the page is unreachable while the gate is closed). Read-only.

**SCR-016 Error and refusal pages.** One heading per code and one fixed sentence, the error ID and a link "Back to the item list" (SCR-006) or "Log in" when unauthenticated. No stack trace, path or setting.

## Messages

Message keys are not requirement IDs. "Source" is the requirement or design that fixes the text; "proposed" wording is an assumption for the user to confirm. `{x}` is filled by the server. No message reveals whether an account exists, is locked or is disabled (SEC-006), and no message contains internal detail (SEC-035).

| Message key | Where | Text | Source |
| --- | --- | --- | --- |
| `msg.login_failed` | SCR-001 | Login failed. Check your login name and password and try again. | proposed; one text for wrong password, unknown, locked, disabled and expired temporary password (SEC-006, API-003) |
| `msg.code_failed` | SCR-002 | The code was not accepted. Try again. | proposed (API-004 generic failure) |
| `msg.login_timeout` | SCR-001 | The login took too long. Log in again. | proposed (5 minute pending record) |
| `msg.too_many` | SCR-001, SCR-002, SCR-003, SCR-010, SCR-011, SCR-016 | Too many requests. Wait a moment and try again. | proposed; one text for throttle, busy hash slots, upload rate (31st attempt in an hour) and a second parallel upload by the same user (429) |
| `msg.session_expired` | SCR-001 | Your session has expired. Log in again. Changes you had not saved were not stored. | proposed (REQ-057) |
| `msg.logged_out` | SCR-001 | You have been logged out. | proposed |
| `msg.others_ended` | SCR-006 | Your other sessions have been logged out. | proposed (REQ-071) |
| `msg.must_change` | SCR-003 | You must set a new password before you continue. | proposed (REQ-040) |
| `msg.must_enrol` | SCR-004 | Admin accounts must set up an authenticator app before you continue. | proposed (REQ-049) |
| `msg.pw_length` | SCR-003 | The new password must be 12 to 128 characters long. | proposed (SEC-001) |
| `msg.pw_breached` | SCR-003 | This password appears in a list of leaked passwords. Choose a different password. | proposed (SEC-002) |
| `msg.pw_check_down` | SCR-003 | The password check is unavailable, try again later | fixed by software-design (ADR-012, API-006) |
| `msg.pw_mismatch` | SCR-003 | The two new passwords do not match. | proposed |
| `msg.pw_current_wrong` | SCR-003 | The current password is not correct. | proposed (REQ-041) |
| `msg.pw_changed` | SCR-006, SCR-004 | Your password has been changed. | proposed |
| `msg.enrol_code_wrong` | SCR-004 | The code is not correct. Check your authenticator app and try again. | proposed |
| `msg.already_enrolled` | SCR-004, SCR-016 (409 page) | An authenticator app is already set up for your account. | proposed (API-007 409) |
| `msg.recovery_once` | SCR-004 | Save these recovery codes now. They are shown only once and each works once. | proposed (REQ-050) |
| `msg.list_empty` | SCR-006 | No items yet. | fixed by REQ-054 |
| `msg.filter_empty` | SCR-006 | No items match this filter. | fixed by REQ-055 |
| `msg.no_assignee` | SCR-008 | No assignee | fixed by REQ-056 |
| `msg.no_attachments` | SCR-008, SCR-010 | No attachments | fixed by REQ-056 |
| `msg.assignee_disabled` | SCR-006, SCR-008 | {name} (disabled) | fixed by REQ-059, REQ-044 (placeholder for an anonymised user followed by "disabled") |
| `msg.read_only` | SCR-008 | You can view this item but not change it. | proposed |
| `msg.field_required` | SCR-007, SCR-009 | {Field} is required. | proposed (REQ-004) |
| `msg.field_too_long` | SCR-007, SCR-009 | {Field} must be at most {n} characters. | proposed (REQ-008) |
| `msg.bug_only` | SCR-007, SCR-009 | Bug details apply to type Bug only. Clear {fields} or change the type. | proposed (REQ-007) |
| `msg.save_failed` | SCR-007, SCR-009 | The item could not be saved because of a server error. Your input is still in the form. Try again. Error ID: {id} | proposed (REQ-058) |
| `msg.stale` | SCR-009 (API-012, 200 with the form re-rendered), SCR-008 and SCR-006 notice areas, SCR-016 (409 via ConflictMiddleware, API-013 to API-017 only) | Someone else changed this item. Reload to see the latest version. Your changes were not saved. | proposed (REQ-029) |
| `msg.transition_refused` | SCR-008, SCR-016 | That status change is not allowed. | proposed (REQ-025) |
| `msg.assignee_invalid` | SCR-008 | Choose an enabled user as assignee. | proposed (REQ-018) |
| `msg.rank_moved` | SCR-006 (live region) | Moved to position {n} of {m} in {priority}. | proposed |
| `msg.rank_edge` | SCR-006 (live region) | Already at the {top or bottom} of {priority}. | proposed (REQ-061) |
| `msg.rank_failed` | SCR-006 | The order could not be changed. The list shows the current order. | proposed |
| `msg.upload_type` | SCR-010 | File type not allowed. Allowed types: PNG, JPEG, WebP, GIF. | fixed by REQ-032 |
| `msg.upload_count` | SCR-010 | An item can have at most 5 attachments. | proposed (REQ-031) |
| `msg.upload_size` | SCR-010 | The file is larger than 10 MB (10,000,000 bytes). | proposed (REQ-060) |
| `msg.upload_quota` | SCR-010 | Uploads are not possible right now. Ask an Admin. | proposed, fixed message (SD-04, API-018) |
| `msg.upload_down` | SCR-010 | Upload temporarily unavailable | fixed by software-design (error handling); worker busy or dead (503) |
| `msg.login_used` | SCR-012 | Login name already in use. | fixed by REQ-065 |
| `msg.loginname_invalid` | SCR-012 | Login name must be 3 to 64 characters: letters, digits, dot, underscore or hyphen. | proposed (REQ-066) |
| `msg.displayname_invalid` | SCR-012 | Display name must be 1 to 100 characters with no control characters. | proposed (REQ-066) |
| `msg.role_invalid` | SCR-012 | Choose a role: Reporter, Triager or Admin. | proposed (REQ-066) |
| `msg.temp_once` | SCR-013 | This temporary password is shown only once. Copy it now and do not reload this page. It stops working 24 hours after it was created. | proposed (REQ-039, REQ-064) |
| `msg.user_updated` | SCR-011 | The account has been updated. | proposed |
| `msg.already_submitted` | SCR-016 (409 for API-023, API-027; rendered with `msg.confirm_expired` and `msg.stale` by the one 409 page) | This form was already submitted or has expired. Check the user list before trying again. | fixed by software-design (API-023) |
| `msg.confirm_expired` | SCR-016 (409 for API-025, API-028, API-030) | This confirmation has expired or was already used. Open the confirmation again. | proposed (SD-05, API-047) |
| `msg.confirm_tick` | SCR-017 | Tick "I confirm" to anonymise this account. | proposed (API-030) |
| `msg.last_admin` | SCR-011, SCR-017 | This would leave no enabled Admin. At least one enabled Admin is required. | proposed (REQ-038) |
| `msg.enable_anonymised` | SCR-011 | An anonymised account cannot be enabled again. | proposed (REQ-047) |
| `msg.anon_refused` | SCR-011 | Only a disabled account that is not yet anonymised can be anonymised. | proposed (REQ-043) |
| `msg.audit_empty` | SCR-014 | No audit entries. | fixed by REQ-067 |
| `msg.backup_warning` | SCR-015, SCR-005 banner | Warning: the last successful backup was on {local time} (UTC {utc time}). | proposed (REQ-070) |
| `msg.backup_none` | SCR-015, SCR-005 banner | Warning: no successful backup has been recorded. | proposed (REQ-070) |
| `msg.err_400` | SCR-016, notice area (generic 400 fragment) | The request could not be processed. Error ID: {id} | proposed (SEC-035) |
| `msg.err_403` | SCR-016, notice area (generic 403 fragment, and an upload refused in phase B, SCR-010) | You do not have permission to do this. Error ID: {id} | proposed (SEC-035) |
| `msg.err_404` | SCR-016, notice area (generic 404 fragment), download of an attachment whose file is missing | This page or item does not exist. Error ID: {id} | proposed (SEC-035) |
| `msg.err_429` | SCR-016 | Too many requests. Wait a moment and try again. | proposed; same text as `msg.too_many` |
| `msg.err_500` | SCR-016, notice area (generic 500 fragment) | Something went wrong on the server. Error ID: {id} | proposed (SEC-035) |
| `msg.err_503` | SCR-016 | The service is not available right now. Try again later. | proposed; generic 503 other than the restore gate |
| `msg.item_created` | SCR-008 | Item captured. | proposed (DC-006, API-010) |
| `msg.item_saved` | SCR-008 | Item saved. | proposed (DC-006, API-012) |
| `msg.status_changed` | SCR-008 | Status changed. | proposed (DC-006, API-013 non-HTMX; fixed text, takes no value from the request) |
| `msg.attachment_uploaded` | SCR-008 | Attachment uploaded. | proposed (DC-006, API-018 non-HTMX) |
| `msg.attachment_removed` | SCR-008 | Attachment removed. | proposed (DC-006, API-021 non-HTMX) |
| `msg.request_failed` | every notice area (fallback) | The request failed, reload the page | fixed by software-design (DC-004); shown when an HTMX response is not a notice fragment |
| `msg.restore_last` | SCR-015 | Last restore: {local time} (UTC {utc time}) / Last restore: none recorded | proposed (DC-008) |
| `msg.detect_last` | SCR-015 | Last automatic detection: {local time} (UTC {utc time}) / Last automatic detection: none recorded | proposed (DC-008) |
| `msg.err_503_restore` | SCR-016 (503 while the restore gate is closed) | The service is unavailable while it is being restored. Contact the operator. | fixed by software-design (DC-008) |

Fragment confirmations (HTMX, no redirect) are one line in the fragment's notice area: "Status changed to {status}." (API-013), "Priority changed to {priority}." (API-014), "Assignee set to {name}." / "Assignee cleared." (API-015), "Attachment uploaded." (API-018), "Attachment removed." (API-021) (proposed). A redirect-based notice (table below) has fixed text and takes nothing from the request. A temporary password never travels in a notice (API-023, API-027).

### Fixed query values

The login page, the item list and the other landing pages read one fixed query value and show the mapped message; any other value is ignored and shows nothing (API-003, API-005, API-006, API-008, API-010 to API-030). The `reason` values go to SCR-001; the eight `notice` codes are the allowlist of "Confirmation notice codes" in the software design.

| Query value | Page | Message key |
| --- | --- | --- |
| `/login?reason=session_expired` | SCR-001 | `msg.session_expired` |
| `/login?reason=logged_out` | SCR-001 | `msg.logged_out` |
| `/login?reason=login_timeout` | SCR-001 | `msg.login_timeout` |
| `/?notice=others_ended` | SCR-006 | `msg.others_ended` |
| `/?notice=pw_changed` (or `/account/mfa/enrol?notice=pw_changed`, the API-007 page, for an Admin without TOTP) | SCR-006, SCR-004 | `msg.pw_changed` |
| `/items/<id>/?notice=item_created` | SCR-008 | `msg.item_created` |
| `/items/<id>/?notice=item_saved` | SCR-008 | `msg.item_saved` |
| `/items/<id>/?notice=status_changed` | SCR-008 | `msg.status_changed` |
| `/items/<id>/?notice=attachment_uploaded` | SCR-008 | `msg.attachment_uploaded` |
| `/items/<id>/?notice=attachment_removed` | SCR-008 | `msg.attachment_removed` |
| `/manage/users/?notice=user_updated` | SCR-011 | `msg.user_updated` |

Each landing page (SCR-001, SCR-004, SCR-006, SCR-008, SCR-011) has a notice area (`role="status"`) at the top of `<main>` that renders the mapped text once. The `msg.*` texts above that name SCR-006 for `msg.pw_changed` also apply on SCR-004. Optionally `app.js` removes `?notice=` from the address bar after display (not required; without script a reload shows the notice again, which is harmless).

### Notice area (HTMX targets, DC-004)

Every fragment target has a notice area, a `role="alert"` element for errors and `role="status"` for confirmations, placed above the fragment content inside the swapped region: the action area of SCR-008 (API-013 to API-015), the attachments panel SCR-010 (API-018, API-021), the level table body of SCR-006 (API-016, API-017) and the row area of SCR-011. Under HTMX every refusal (400, 403, 409, 413, 429, 503) returns the notice fragment with the header `X-Error-Fragment: 1`; `app.js` swaps it into the notice area (`htmx:beforeSwap`). Without HTMX the status code and the full error page of SCR-016 apply. The area shows:

| Message | Status | Where it appears |
| --- | --- | --- |
| `msg.upload_type`, `msg.upload_count`, `msg.upload_size`, `msg.upload_quota` | 400, 413 | SCR-010 |
| `msg.too_many` | 429 | SCR-010 (also a second parallel upload by the same user, and the 31st upload attempt in an hour; refused attempts count), SCR-011 |
| `msg.upload_down` | 503 | SCR-010 (worker busy or dead) |
| `msg.assignee_invalid` | 400 | SCR-008 action area |
| `msg.transition_refused` | 403 | SCR-008 action area |
| `msg.last_admin` | 400 | SCR-011 |
| `msg.rank_failed` | 400, 403, 500 | SCR-006 level table |
| `msg.stale`, `msg.already_submitted`, `msg.already_enrolled`, `msg.confirm_expired` | 409 | the target of the request |
| `msg.err_403` | 403 | SCR-010 when phase B of an upload finds the right gone (item left New, completed or reassigned during the worker call; API-018 answers 403 and stores nothing; DC-017); also the generic 403 row below |
| `msg.err_400` | 400 | any fragment target, for a 400 that has no more specific message above (for example an invalid `direction` on API-017, an unknown priority on API-014) |
| `msg.err_403` | 403 | any fragment target, for a 403 that has no more specific message above (for example API-021 refused, API-016 or API-017 forged by a Reporter) |
| `msg.err_404` | 404 | any fragment target, for an unknown item, attachment or account |
| `msg.err_500` | 500 | any fragment target, for a server error; carries the error ID only |
| `msg.request_failed` ("The request failed, reload the page") | any response without `X-Error-Fragment`, or a network error | every notice area |

The texts are the ones in the Messages table; the fragment never shows more than the full page would (SEC-035).

## Visual design

Decisions by the user: SD-17 (Lucide icons, replaces SD-08), SD-09 and SD-16 (Bootstrap 5, CSS only), SD-10 (colour, icon, text), SD-11 (app name), SD-12 (theme colour), SD-13 (inactive grey), SD-14 (rounded shapes), SD-15 (mascot). All assets are local files served from `'self'` (SEC-034). There is no inline script, no inline `style` attribute and no `<style>` element in templates or SVG; all styling is in `static/css/app.css` and Bootstrap classes. Contrast ratios below are computed from the WCAG 2.1 relative-luminance formula and are rounded; the automated checker in NFR-008 is the final test.

### Bootstrap 5 components per screen (SD-09, SD-16)

Bootstrap CSS is bundled locally. The Bootstrap JavaScript bundle is not shipped (SD-16): menus use `<details>`, confirmations are full pages (SD-05), and the page works without script. Classes used: `navbar`, `table`, `badge`, `alert`, `form-control`, `form-select`, `form-check`, `btn`, `card`, `list-group`. `breadcrumb` is not used.

Bootstrap JavaScript components and what replaces them. No template carries a `data-bs-*` attribute (phase 4 test: search the templates and fail on `data-bs-`, and check that no Bootstrap script is in the static files list).

| Bootstrap JS component | Used? | What the design does instead |
| --- | --- | --- |
| Dropdown | No | Account menu is a native `<details>` (SCR-005); no `.dropdown-menu`, no `.dropdown-toggle` |
| Modal | No | Confirmations are the page SCR-017 |
| Tooltip and popover | No | Icon-only buttons have `aria-label` and a native `title`; UTC times are visible text or a native `title` on `<time>` (NFR-012); no `.tooltip` |
| Collapse, accordion, navbar toggler | No | The navbar is always expanded (desktop only); no `.navbar-toggler`, no `.collapse`; the optional bug details are a `<fieldset>` that is always visible |
| Dismissible alert (`.btn-close`) | No | Alerts are not dismissible; they leave with the next page |
| Toast, offcanvas, carousel, scrollspy, tab | No | Not needed |

| Screen | Bootstrap components |
| --- | --- |
| Login and Login code (SCR-001, SCR-002) | card, form-control, btn btn-primary, alert for notices and errors, no navbar menu (brand text only) |
| Change password, Enrolment (SCR-003, SCR-004) | card, form-control, form-text for hints, btn, alert; recovery codes in a list-group |
| Page shell (SCR-005) | navbar with `navbar-expand` (always expanded, desktop only), nav-link items, account menu as `<details>` styled with list-group, alert for the Admin backup banner |
| Item list (SCR-006) | table (`table table-hover align-middle`) inside `table-responsive`, form-select and btn for the filter, badge for priority and status, btn btn-sm for Up and Down, round icon-only btn for the drag handle, alert for the empty states |
| Capture and Edit (SCR-007, SCR-009) | card, form-control, form-select, form-check (type radios), fieldset, btn, alert for the error summary, invalid-feedback for field messages |
| Item view (SCR-008) | card, dl row layout, badge, btn per action, form-select, alert |
| Attachments panel (SCR-010) | card, list-group, img-thumbnail, btn, form-control (file), alert |
| User list (SCR-011) | table, badge for State and MFA, btn btn-sm, form-select, alert |
| Create account (SCR-012) | card, form-control, form-check, btn, alert |
| Temporary password (SCR-013) | card with the password in `font-monospace`, alert |
| Audit log (SCR-014) | table, form-control (date), form-select, btn, alert |
| Admin status (SCR-015) | card, alert (warning) |
| Error pages (SCR-016) | card, alert |
| Confirmation (SCR-017) | card, alert (warning), form-check (Anonymise), btn btn-danger and btn btn-outline-secondary |

### App name (SD-11)

"Requirements Tracker" appears as text only, with no logo: as the `navbar-brand` link to SCR-006 (on login pages the brand is plain text) and in every `<title>` as "{Page name} - Requirements Tracker" (for example "Items - Requirements Tracker", "Log in - Requirements Tracker"). The mascot below is a page illustration and is not a logo or a brand mark.

### Theme colour palette (SD-12)

The primary colour is #00A2E8. It is too light for text or controls on white: white on #00A2E8 is about 2.9:1 (fails 4.5:1 for text and 3:1 for controls). So #00A2E8 is used for large fills, the navbar background and decoration only, with dark text on it. Links, primary buttons, focus rings and any coloured text use darker shades. The palette is set in `app.css` by overriding Bootstrap custom properties (`--bs-primary`, `--bs-primary-rgb`, `--bs-link-color`, `--bs-link-hover-color`, `--bs-focus-ring-color`) and the Sass-free button variables (`--bs-btn-bg`, `--bs-btn-hover-bg`, `--bs-btn-active-bg`).

| Shade | Hex | Custom property | Use |
| --- | --- | --- | --- |
| 100 (lightest) | #E6F6FD | `--tr-100` | Page sections, card header, table hover and mascot body fill |
| 300 | #80D0F4 | `--tr-300` | Decoration only: dividers on tinted areas, mascot highlights |
| 500 (brand) | #00A2E8 | `--tr-500` | Navbar background, large fills, mascot accents and shoes; never with white text |
| 600 | #0077AA | `--tr-600` (also `--bs-primary`, `--bs-link-color`) | Primary buttons with white text, links on white, `text-bg-primary` badges |
| 800 (darkest text shade) | #00608A | `--tr-800` | Links and text on tinted backgrounds, button hover, focus ring |
| 900 | #003F5C | `--tr-900` | Active button, focus ring on the navbar, mascot outline |

Contrast of every pairing in use (ratio of the lighter to the darker luminance, rounded):

| Pairing | Ratio | Meets |
| --- | --- | --- |
| #00A2E8 against white | 2.9:1 | fails text and control use; so only large fills and decoration, with the pairing below |
| Dark text #212529 on #00A2E8 (navbar) | 5.7:1 | 4.5:1 text |
| White on #0077AA (primary button, badge) | 5.0:1 | 4.5:1 text |
| #0077AA link on white | 5.0:1 | 4.5:1 text |
| #0077AA link on #E6F6FD | 4.5:1 or just below | not used for text on tint; use #00608A there |
| White on #00608A (button hover) | 7.0:1 | 4.5:1 text |
| #00608A link or text on #E6F6FD | 6.3:1 | 4.5:1 text |
| White on #003F5C (button active) | 11.3:1 | 4.5:1 text |
| Focus ring #00608A on white | 7.0:1 | 3:1 non-text |
| Focus ring #00608A on #E6F6FD | 6.3:1 | 3:1 non-text |
| Focus ring #003F5C on the #00A2E8 navbar | 3.9:1 | 3:1 non-text |
| Input border #6C757D on white | 4.7:1 | 3:1 non-text (form fields must keep a 3:1 border, so the light grey of SD-13 is not used for borders of enabled fields) |
| Body text #212529 on white | 16:1 | 4.5:1 text |

### Inactive elements (SD-13)

#C3C3C3 is used only for disabled or inactive controls and decorative lines, never for text or a state the user must read. Against white it is 1.7:1, and WCAG exempts only disabled controls. Controls a role cannot use are hidden, not disabled (SD-07), so "inactive" applies to these cases only:

| Case | Styling |
| --- | --- |
| Upload button while an upload request runs (set by `app.js`, removed on the response) | Background #C3C3C3, text #212529 (8.7:1, still readable), label changes to "Uploading" |
| Submit buttons of a form while its HTMX request is running | Same as above |
| Horizontal rules, table row separators and card borders (decorative lines) | Border colour #C3C3C3 |

Completed items are not dimmed: their text stays full contrast; Completed is shown by the status badge only. An item in Completed with no allowed action for the user simply shows no buttons.

### Rounded shapes (SD-14)

Bootstrap rounded options are on (`$enable-rounded`) and the radii are set in `app.css` through custom properties:

| Element | Setting |
| --- | --- |
| Default radius | `--bs-border-radius: 0.5rem` |
| Small controls (`btn-sm`, badges inside tables) | `--bs-border-radius-sm: 0.375rem` |
| Cards, alerts, tables | `--bs-border-radius-lg: 0.75rem`; tables sit in a `table-responsive rounded-3 border` wrapper with `overflow: hidden` set in `app.css` so the corners show |
| Modals (none used now; kept for later) | `--bs-modal-border-radius: 1rem` (`--bs-border-radius-xl`) |
| Buttons and inputs | `.btn` and `.form-control` use `--bs-border-radius` (0.5rem) |
| Badges | `rounded-pill` (`--bs-border-radius-pill: 50rem`) |
| Icon-only buttons (drag handle, remove, copy) | `btn rounded-circle`, at least 2.5rem by 2.5rem (set in `app.css`), with `aria-label` and a native `title` with the same text (no Bootstrap tooltip, SD-16) |

### Badges for priority and status (SD-10)

Every priority and every status is shown as a pill badge with colour, an icon and the text value together. The Bootstrap colour class is the first signal, never the only one. Bootstrap's `text-bg-*` classes choose black or white text; the pairing below was computed against the Bootstrap 5.3 default colours, with `primary` overridden to #0077AA (SD-12).

| Value | Bootstrap class | Text colour | Contrast | Meets 4.5:1 |
| --- | --- | --- | --- | --- |
| Critical | `text-bg-danger` (#DC3545) | white | 4.5:1 (4.53) | yes, close to the limit |
| High | `text-bg-warning` (#FFC107) | black | 8.8:1 | yes |
| Medium | `text-bg-primary` (#0077AA) | white | 5.0:1 | yes |
| Low | `text-bg-secondary` (#6C757D) | white | 4.7:1 | yes |
| New | `text-bg-light border` (#F8F9FA) | black | 19:1 | yes |
| In progress | `text-bg-info` (#0DCAF0) | black | 10.7:1 | yes |
| Ready for testing | `text-bg-dark` (#212529) | white | 15:1 | yes |
| Completed | `text-bg-success` (#198754) | white | 4.5:1 (4.53) | yes, close to the limit |

Two values are close to the 4.5:1 limit (Critical, Completed). Phase 4 must not lighten them; if the checker disagrees, use `text-bg-danger` with the darker `--bs-danger` #B02A37 (white 6.8:1) and `--bs-success` #146C43 (white 6.5:1). Icons inherit the badge text colour, so their contrast equals the text contrast.

### Icons (SD-17, replaces SD-08)

Lucide line icons (ISC licence; icons derived from Feather are MIT), bundled locally as SVG files from one pinned Lucide version, never loaded from a CDN (SEC-034). The licence notice file ships with the app (SD-17). IconScout Unicons are no longer used anywhere. Lucide icons are 24 by 24 stroke SVGs (`viewBox="0 0 24 24"`, `fill="none"`, `stroke="currentColor"`, `stroke-width="2"`, round caps and joins). Because they use `currentColor`, they take the text colour of their badge or button, so their contrast equals the text contrast (see "Badges"). To keep that, the icons are emitted as inline `<svg>` elements by one template tag (assumption, see design issue 21), not as `<img>`, which cannot inherit the colour. The icon files carry no `style` attribute and no `<style>` element; the size is set by an `app.css` class (1.25em) or the `width` and `height` attributes. The icon names below are the designer's best match from memory of the Lucide set and **must be verified against the pinned Lucide version in phase 4** (Lucide renames icons and keeps old names as aliases; for example `triangle-alert` was `alert-triangle`, `circle-check` was `check-circle`). If a name is missing, phase 4 picks the closest Lucide icon and updates this table; the visible text is the same.

Rule: an icon next to visible text is `aria-hidden="true"` (the text is the label); an icon-only control has an `aria-label` and a native `title` with the same text. Icons never carry meaning alone.

| Use | Lucide name (verify in phase 4) | Accessible label or text |
| --- | --- | --- |
| Priority Critical | `octagon-alert` | aria-hidden, visible text "Critical" |
| Priority High | `arrow-up` | aria-hidden, visible text "High" |
| Priority Medium | `minus` | aria-hidden, visible text "Medium" |
| Priority Low | `arrow-down` | aria-hidden, visible text "Low" |
| Status New | `circle-plus` | aria-hidden, visible text "New" |
| Status In progress | `refresh-cw` | aria-hidden, visible text "In progress" |
| Status Ready for testing | `clipboard-check` | aria-hidden, visible text "Ready for testing" |
| Status Completed | `circle-check` | aria-hidden, visible text "Completed" |
| Edit item | `pencil` | aria-hidden, visible text "Edit" |
| Remove attachment | `trash-2` | aria-hidden, visible text "Remove" |
| Upload | `upload` | aria-hidden, visible text "Upload" |
| Download | `download` | aria-hidden, visible text "Download" |
| Move up | `chevron-up` | aria-hidden, visible text "Up" plus hidden item title |
| Move down | `chevron-down` | aria-hidden, visible text "Down" plus hidden item title |
| Drag handle | `grip-vertical` | icon-only round button, `aria-label="Drag to reorder: {title}"` |
| Capture item | `plus` | aria-hidden, visible text "Capture item" |
| Item list | `list` | aria-hidden, visible text "Items" |
| Filter | `filter` (newer name `funnel`) | aria-hidden, visible text "Apply filter" |
| Account menu | `user` | aria-hidden, visible text is the display name |
| Change password | `lock` | aria-hidden, visible text "Change password" |
| Authenticator app | `shield-check` | aria-hidden, visible text "Authenticator app" |
| Log out other sessions | `log-out` | aria-hidden, visible text "Log out other sessions" |
| Logout | `log-out` | aria-hidden, visible text "Log out" |
| User management | `users` | aria-hidden, visible text "Users" |
| Audit log | `file-search` | aria-hidden, visible text "Audit log" |
| Admin status | `activity` | aria-hidden, visible text "Status" |
| Disable account | `ban` | aria-hidden, visible text "Disable" |
| Enable account | `check` | aria-hidden, visible text "Enable" |
| Unlock | `lock-open` (older name `unlock`) | aria-hidden, visible text "Unlock" |
| Reset password | `key-round` | aria-hidden, visible text "Reset password" |
| Reset MFA | `shield-alert` | aria-hidden, visible text "Reset MFA" |
| Anonymise | `eye-off` | aria-hidden, visible text "Anonymise" |
| Warning (backup banner, confirmation) | `triangle-alert` | aria-hidden, the alert text says "Warning:" |
| Error | `circle-x` | aria-hidden, the alert text states the error |
| Success notice | `circle-check` | aria-hidden, the notice text states the result |
| Information | `info` | aria-hidden, the text is next to it |
| Back or cancel | `arrow-left` | aria-hidden, visible text "Cancel" or "Back" |

### Bootstrap built-in `data:` images replaced by local files

The prebuilt `bootstrap.min.css` embeds icons as `data:image/svg+xml` URIs in CSS. SEC-034's CSP allows images from `'self'` only, so these would be blocked and the controls would show without their arrow or check. The design does not rely on any of them. `app.css` overrides each one with a `url()` to a local SVG file, drawn from Lucide where an icon exists (a CSS background image cannot use `currentColor`, so each file has a fixed colour in its `stroke` attribute):

| Bootstrap use | Bootstrap property | Local replacement file |
| --- | --- | --- |
| Select arrow (`.form-select`) | `--bs-form-select-bg-img` | `chevron-down` in #212529 (16 by 16 display) |
| Checkbox check mark (`.form-check-input:checked`) | `--bs-form-check-bg-image` (checked rule) | `check` in white, on the #0077AA checked fill |
| Radio dot (`.form-check-input[type=radio]:checked`) | checked rule | a filled circle in white (small `circle` file, drawn by phase 4) |
| Valid and invalid field icons (`.is-valid`, `.is-invalid`) | `--bs-form-valid-border-color` rule images | `circle-check` in #146C43 and `circle-x` in #B02A37; the field message text stays the primary signal |
| Navbar toggler, close button, accordion arrow, form-switch knob | not used (SD-16, no collapse, no dismissible alert, no switch) | none; the classes are not used |

Phase 4 checks: the browser console shows no CSP violation for `img-src` on any screen, and a search of the built `app.css` and of the served `bootstrap.min.css` for `data:` lists only rules that `app.css` overrides or classes the templates do not use. If the unused rules remain in the vendored file, they are harmless; the used ones must be overridden.

### Mascot (SD-15)

An original, whimsical rounded five-point star drawn in stroke outlines, for phase 4 to draw as SVG. It is decorative only: bundled SVG files shown with `<img src="..." alt="" aria-hidden="true">` (or `role="presentation"`), never the only carrier of meaning, always with the message text visible next to it. SVG rules: no `<style>` element, no `style` attribute, no script, no external reference; use presentation attributes (`stroke`, `fill`, `stroke-width`, `stroke-linecap`, `stroke-linejoin`) or the local stylesheet. Size: `viewBox="0 0 160 160"`, shown at 120 to 160 CSS px through the `width` and `height` attributes (no inline style).

| Part | Specification |
| --- | --- |
| Style match with Lucide (SD-17) | The mascot is drawn in the same language as the Lucide icons: stroke outlines, `stroke-linecap="round"`, `stroke-linejoin="round"`, no gradients or shadows, one outline colour. Weight: Lucide's 2 px at 24 px is about 8 % of the icon size. The mascot is shown at 140 px, where a stroke of 4 units is about 3.5 px (2.5 % of its size, so it reads as a larger drawing, not as a giant icon). Outline widths below (4, 3, 2) stay as they are and are checked by eye next to a Lucide icon at 24 px in phase 4; if the mascot looks thin or heavy beside the icons, change the body stroke to 3.5 or 4.5 and keep the ratio. Phase 4 may start from Lucide's `star` path for the body shape, rounded further. |
| Body | Five-point star with strongly rounded points (`stroke-linejoin="round"`, corner radius about 14 units), centred, about 100 units across; stroke #003F5C (11.3:1 on white), stroke width 4, fill #E6F6FD |
| Eyes | Two dots ("points"), radius 4, fill #003F5C, 16 units apart, no outline |
| Mouth | A short open curve, stroke #003F5C, width 3, round caps; shape changes per pose |
| Hands and shoes | Small rounded shapes outside the body: hands are circles radius 6, stroke #003F5C width 3, fill white; shoes are rounded ovals about 16 by 9, stroke #003F5C width 3, fill #00A2E8 |
| Joins | Hands and shoes connect to the body with thin lines (arms and legs), stroke #003F5C, width 2, round caps; no joint circles |
| Accent colours | Props (box, magnifier) use stroke #003F5C width 3 with fill #80D0F4 or #00A2E8; nothing uses the grey of SD-13 |
| Background | Transparent; the page background is white or #E6F6FD |

| Pose | File name | Where it appears |
| --- | --- | --- |
| Waving (one hand raised, smile) | `mascot-wave.svg` | Login page (SCR-001), beside the form; also the logged-out notice |
| Holding an empty box (open box, hands underneath) | `mascot-empty-box.svg` | Empty list "No items yet." (SCR-006); empty audit log "No audit entries." (SCR-014) |
| Holding a magnifier (looking through a lens) | `mascot-magnifier.svg` | Filter with no result "No items match this filter." (SCR-006) |
| Worried (small frown, hands raised near the face) | `mascot-worried.svg` | Error and refusal pages 400, 403, 404, 409, 429, 500 (SCR-016); the 409 page "already submitted" |
| Sleeping (eyes as short lines, three small "z" strokes) | `mascot-sleeping.svg` | The 503 page and the restore state (SCR-016) |

The mascot is not shown on forms during work (capture, edit, item view) so it never takes space from data. It does not appear in the navbar and is not a logo (SD-11).

## Accessibility

Target: WCAG 2.1 level AA for login, capture, list and item pages (NFR-008), applied to every screen. Checks: an automated checker (zero failures) and a manual keyboard pass per NFR-008, listed here as the test of the design.

| Topic | Design rule | Screens |
| --- | --- | --- |
| Keyboard path | Every control is a native link, button, input, select or `<details>`; tab order follows the visual order; Enter or Space operates buttons and links; no keyboard trap (the account menu `<details>` opens and closes with Enter or Space on its summary and Tab leaves it; Escape also closes it through `app.js`, an enhancement, because a native `<details>` does not close on Escape and no Bootstrap dropdown script is shipped, SD-16). A "Skip to main content" link is the first stop. | all |
| Visible focus | A 3 px outline (#00608A, 7.0:1 on white; #003F5C on the navbar, 3.9:1) on every focusable element, so the 3:1 non-text contrast holds; `:focus-visible` with a fallback to `:focus` for older Safari. The outline is never removed. | all |
| Drag alternative | Dragging (pointer only) is never the only way: Up and Down buttons do the same through API-017 (REQ-061). Arrow keys on a focused move button also work. Focus returns to the same row's button after the swap. | SCR-006 |
| Labels and instructions | Every field has a visible `<label for>`; limits and formats are in text in the label hint, linked by `aria-describedby`; groups (type, role, bug details) use `<fieldset>` and `<legend>`; `autocomplete` values on login, password and code fields (WCAG 1.3.5). | SCR-001 to SCR-004, SCR-007, SCR-009, SCR-012 |
| Errors | After a failed submit, an error summary (`role="alert"`, focus moved to it by the external script, still visible without script) lists each error as a link to its field; each field shows its message next to it and `aria-invalid="true"`. Error text names the field and the fix (3.3.1, 3.3.3). | SCR-003, SCR-007, SCR-009, SCR-012 |
| Status messages | Confirmations use `role="status"`, errors `role="alert"`, the rank result a polite live region (4.1.3); swapped fragments set `aria-busy` while loading. | SCR-005, SCR-006, SCR-008 |
| Not colour only | Priority and status badges show colour, icon and text (SD-10); State and warnings always have text; link text is distinguishable by underline. The mascot and icons are decorative (`aria-hidden`). | SCR-006, SCR-008, SCR-011 |
| Contrast | Body text at least 4.5:1, large text and interface boundaries at least 3:1 (1.4.3, 1.4.11); the palette, the ratios and the badge pairings are in "Visual design". #00A2E8 never carries white text or text on white; #C3C3C3 only on disabled controls and decorative lines. No image of text. | all |
| Structure | One `<h1>` per page, ordered headings, `<main>`, `<nav aria-label="Main">`, tables with `<caption>` and `<th scope>`, `lang="en"` on `<html>`, unique page `<title>` ("Items - Requirements Tracker", "Capture item - Requirements Tracker", ...). | all |
| Reflow and zoom | Single column forms; the list table scrolls inside its container at narrow widths; text can be resized to 200 % without loss (1.4.4, 1.4.10). | all |
| Timeouts | The 30 minute idle and 12 hour limits are fixed by the security requirements; the login page explains an expiry (`msg.session_expired`). No countdown or script timer is used (2.2.1 is met by the session note, as the limit is a security requirement). | SCR-001 |
| Images | Thumbnails carry alt text; the QR code is an inline SVG with `role="img"` and a `<title>` as accessible name, and the secret is also given as text beside it (1.1.1). | SCR-004, SCR-010 |
| No change of context | Selecting a filter value or a status does not submit anything; the user presses "Apply filter" (3.2.2). | SCR-006, SCR-014 |

Keyboard pass script (manual): on each of SCR-001, SCR-003, SCR-006, SCR-007, SCR-008, SCR-009 press Tab from the top of the page; every interactive control is reached, operated with Enter or Space, shows focus, and Shift+Tab can leave every control. On SCR-006 as a Triager move one item up and down with the buttons and with the arrow keys and reload.

Safari note: Safari is untested under SD-19 (no Safari device available; the Safari cases are expected to end as `accepted-risk` at G5). SD-18 applies if a Safari device becomes available: by default Safari does not tab to buttons or links unless "Press Tab to highlight each item on a webpage" is on (Safari Settings, Advanced) or the Option key is held (Option+Tab). The manual keyboard pass in Safari is done with "Press Tab to highlight each item on a webpage" turned **on**. The test steps also record Safari's default behaviour: with the setting off, links are reached with Option+Tab and form fields with Tab; this is a browser setting, not an app defect, and is noted in the test record.

**Browser support (NFR-007).** Desktop Chrome, Firefox, Edge and Safari, current and previous major version each. Design rules that follow: only HTML forms, ordinary CSS (flexbox, grid, custom properties, `:focus-visible` with fallback) and vendored scripts written for ES2017; no `<dialog>`, no `popover`, no inline script or style (CSP); dates through `Intl.DateTimeFormat`; every function works without script, so a failed script load cannot block a user. Safari is untested under SD-19. Each of UC-001 to UC-028 is one scripted test in the tested browsers; drag-and-drop is tested with pointer events in all four.

**Time zones (NFR-012).** The server renders every time as `<time datetime="2026-11-22T14:03:00Z">2026-11-22 14:03 UTC</time>`. The external script (MOD-016, design issue 1) replaces the text with the browser-zone value (for example "22 Nov 2026, 15:03") and sets `title="2026-11-22 14:03:00 UTC"` as a tooltip. Without script the UTC text stays. SCR-008 and SCR-014 also print the UTC value as visible text next to the local one, so the UTC value does not depend on a tooltip (a tooltip is not reachable by keyboard). SCR-006 relies on the tooltip and on the item view for the UTC value. The test shows the same instant with different local times in two browser zones.

## Design issues

Items that need a change in `software-design.md` or `data-design.md`, or a decision. This file did not change either of them.

**Status after the follow-up pass.** Resolved by the software designer (design issues 15 and 16) and the user decisions SD-05 to SD-07: issue 2 (`reason`, `notice` and `next`, SD-06), 3 (action area fragments), 4 (assignee list), 5 (API-023 form token and API-027 confirm token with 409), 6 (Move column hidden under a filter, SD-07), 7 (API-030 `confirmation=yes`, confirmation screen API-047), 11 (one `code` field). Issues 1, 8, 9, 10 and 12 stand as written below. The open choices in issue 13 are now decided by SD-05 to SD-07 and SD-18 (Safari setting). New issues from the visual decisions are numbered 14 and up at the end. Second follow-up (SD-16 to SD-18): issue 14 is amended (Bootstrap CSS only), issue 17 is replaced (Lucide, no licence question), and issues 18 to 22 are new.

1. **Software designer: time localisation in MOD-016.** MOD-016 lists the script duties as CSRF header, drag wiring, arrow keys and focus restore. Add: replace `<time>` text with the browser-zone value and set the UTC tooltip (NFR-012). Every API that renders a date must emit `<time datetime=... >` with the UTC text as fallback.
2. **Software designer: where the user lands after an expired session (REQ-057).** API-003 always redirects to `/`. REQ-057 says "after login, the item shows its stored values". The UX lands the user on SCR-006 and the user opens the item again. If the user wants to return straight to the item, API-003 needs a validated `next` (same-origin path only). Also, `msg.session_expired` needs a way to reach SCR-001: a fixed value such as `?reason=expired` (allowlist, no free text) on the 302 and `HX-Redirect`. The same applies to `msg.logged_out`, `msg.login_timeout` (API-004 redirect) and `msg.others_ended` (flash text on API-005 and API-008; they must not be stored in the session on an unauthenticated response, so use the fixed `reason` value or a one-time redirect parameter).
3. **Software designer: responses of API-013 to API-017 must return the whole action area of the item with the new `version`** (status, priority, assignee panels), not only the changed field. Otherwise a second action in a row sends a stale `version` and gets a false 409. API-017 and API-016 fragments should also carry the position text for `msg.rank_moved` and `msg.rank_edge`.
4. **Software designer: the assignee picker needs the list of enabled users on API-011 for Triager and Admin only.** No endpoint lists users except `/manage/users/` (Admin). API-011 or the fragment of API-015 must render the options for Triager and Admin. The list holds display names only; Reporters and assignees must not receive it (the page is rendered only for those roles).
5. **Software designer: temporary password pages (API-023, API-027) are POST responses.** A browser reload resubmits the form, which would create another account request (refused as a duplicate) or reset the password again. Confirm that API-027 is idempotent enough, or add a "this form was already submitted" refusal; the UX text `msg.temp_once` warns the Admin not to reload.
6. **Software designer: rank controls with an active filter.** API-016 takes `position` within the item's own level (1..n) and API-017 moves one place within the level, but a filtered list shows only some of the level's items, so a drag target or a one step move would not match what the user sees. The UX shows the Move column only when no filter is set (assumption). If the user wants ranking under a filter, API-016 and API-017 need the visible neighbour as input.
7. **Software designer: API-030 "confirmation field".** The UX uses a checkbox "I confirm ..." posted as `confirmation=yes`. Confirm the field name and value. Other destructive Admin actions (disable, reset password, reset MFA) are single-step in this design; a confirmation step would need a GET page that no API entry provides (assumption, flagged for the user).
8. **Software designer: API-031 date range.** The UX labels the dates "UTC date" and sends them as UTC dates. Confirm that the server reads them as UTC and which format (`YYYY-MM-DD`).
9. **Software designer: no account page.** There is no GET endpoint for an account page. The UX puts "Change password", "Authenticator app" and "Log out other sessions" in the header account menu of SCR-005. Nothing to add if that is accepted.
10. **Software designer: bug detail fields on edit.** The "type" change from Bug to Requirement with bug details still filled is refused by REQ-007. The UX shows `msg.bug_only` and does not clear the fields on the user's behalf. Confirm that API-012 returns the form with the input kept for this error.
11. **Software designer: API-004 and recovery codes.** The recovery code and the TOTP code share one field in SCR-002; API-004 must accept either value in the same field and apply the same generic failure text. If the design wants two fields, SCR-002 changes.
12. **Data designer: nothing to change.** The fields shown on SCR-011 (role, enabled, locked, MFA enrolled, anonymised) and on SCR-008 (reporter, assignee with disabled and anonymised state, created, updated, version) all exist in DAT-001 and DAT-004. The user list needs a "locked" indicator derived from `locked_until` being in the future at the time of the request; this is a query rule, not a column.
13. **Open choices (assumptions, not decisions; all now decided by SD-05 to SD-07 and SD-18):** the wording in the Messages table, the single login failure message, no preselected type, priority or role on the forms, no "forgot password" link, single-step disable and reset actions, the confirmation checkbox for anonymise, hidden rather than disabled controls, the Move column hidden under a filter, landing on the list after an expired session, and the Safari setting for the manual keyboard pass.
14. **Software designer: CSP and Bootstrap (SD-09).** SEC-034's CSP has no inline script or style. Bootstrap CSS and the SortableJS drag script set `element.style` from script, which the CSP allows (only `style` attributes in markup and `<style>` elements are blocked), but this must be tested with the real CSP. MOD-016 lists vendored HTMX and SortableJS only; add the local Bootstrap CSS only (SD-16: the Bootstrap JavaScript bundle is not shipped and no screen needs it) and the Lucide SVG files with their licence notice (SD-17; replaces Unicons) to the vendored list, the SBOM and `verify_release` (SEC-096, API-045). Static files are served from `/static` by WhiteNoise (API-002) with `img-src 'self'` for the mascot SVGs and thumbnails.
15. **Software designer: client script duties.** `app.js` must also disable a submit button while its request runs (SD-13 styling) and, for the `<time>` replacement of issue 1, no inline script is needed. The 409 page for API-023 and API-027 and the `msg.confirm_expired` 409 for API-025, API-028 and API-030 must be rendered by the custom 409 handler (MOD-001 lists 400, 403, 404, 429, 500 and 503 only): add `handler409` with the generic page and the error ID, or render the message in the view.
16. **Data designer: nothing to change** for the visual decisions. Both `confirm_token` and `form_token` are in the server-side session (DAT-008), as the software design states; the data design needs no new column unless the session payload is meant to be listed there.
17. **Icon set is Lucide (SD-17), replacing the Unicons (SD-08).** The Lucide names in the icon table are to be verified against the pinned version in phase 4. The licence question is closed by SD-17 (ISC, Feather-derived icons MIT); the notice file ships with the app.
18. **Software designer: replace Unicons with Lucide in `software-design.md` (SD-17).** API-002 (static files, remove the `font/woff2` icon-font note), API-045 (`verify_release` checks the Lucide files and the licence notice), SEC-096 (SBOM entry), MOD-016 and Design issue 20 (licence unconfirmed, now closed) still name Unicons. Also SD-09 "CSS and JavaScript" is amended by SD-16: no Bootstrap JavaScript in the vendored list, the SBOM or `verify_release`.
19. **Software designer: 409 page and `msg.stale`.** SCR-016 renders three 409 messages: `msg.already_submitted`, `msg.confirm_expired` and `msg.stale` (ConflictMiddleware). For API-012 the UX wants the form re-rendered with the user's input kept (F4, UC-012), which only the view can do; ConflictMiddleware's 409 page is the fallback for API-013 to API-017 and for any other conflict. Confirm that API-012 renders the form itself, and that the three texts come from one message table so the wording matches this file.
20. **Software designer: account menu markup.** SCR-005 needs, in the context of every authenticated page, the CSRF token for the two small POST forms (API-005, API-008) and links to the GET pages of API-006 and API-007. Escape-to-close for the `<details>` menu is one more `app.js` duty (add to MOD-016); the menu still works without it.
21. **Software designer: icon delivery and Bootstrap `data:` images.** Add an `icon` template tag (inline `<svg>` from the local Lucide files, `stroke="currentColor"`, no `style` attribute) and list in MOD-016 and the CSP test that `app.css` overrides every Bootstrap `data:` SVG that a used class needs (select arrow, check mark, radio dot, validation icons; see "Bootstrap built-in `data:` images replaced by local files"). A semgrep or test rule fails on `style=` and `<style` in templates and SVG files. If inline SVG is not wanted, icons become `<img>` and take a fixed colour per use, which changes the badge contrast rule.
22. **Data designer: nothing to change** for SD-16 to SD-18.
23. **Challenge round 1 (DC-003 to DC-010), UX changes made; for the software designer to confirm.** (a) API-012 re-renders the form with the fresh server values, so its response must carry the current values and the new `version` as well as the submitted values (DC-005; issue 19 is settled). (b) Issue 5 and 16 are superseded: tokens are in table `action_token`, not the session (DC-001). (c) The notice area and the `X-Error-Fragment: 1` swap rule apply to every fragment target in the "Notice area" table; each of those fragments needs a notice element in its template. (d) `msg.pw_changed` also lands on `/account/mfa/enrol` (SCR-004) for an Admin without TOTP; that page must read `notice`. (e) The 503 page for the restore gate needs its own text (`msg.err_503_restore`), different from the generic `msg.err_503`; the handler must know which case it is. (f) `msg.status_changed` has no status in its text because a notice takes no value from the request; the fragment text for API-013 keeps "Status changed to {status}.". The data designer has nothing to change.
