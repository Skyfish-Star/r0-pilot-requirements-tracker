# Requirements

WI-0001 Pilot requirements tracker. Sources: `../00-intake/work-item.md` (user answers, assumptions A1 to A12) and `user-decisions.md` (UD-01 to UD-12, answers given in phase 1). Each requirement has an ID, is testable, and appears as a row in `../traceability.csv`. Security requirements are in `security-requirements.md`; where a rule is both functional and a security control, the functional behaviour is here and the negative or abuse test is there.

Terms. Roles: Reporter, Triager, Admin. Assignee: the user set as assignee of one item. Priority levels, highest first: Critical, High, Medium, Low. Statuses: New, In progress, Ready for testing, Completed. Types: requirement, bug. "Enabled user": an account that is not disabled.

Source marking. A requirement rests on the intake (answers or A1 to A12), on a user decision (UD-nn), or on an analyst assumption. Values marked (proposed) were proposed by the analyst and accepted in UD-05 unless another source is named. The one exception is the 30-day backup retention (SEC-066): the user has not stated a period, so it is proposed and to be confirmed at G1. Anything labelled "assumption" is neither in the intake nor in a UD entry; the user is asked to confirm the assumptions at G1 (see the list at the end).

## Status transitions

Copied from the intake (answered, with A3 for the backward moves). This table is the one SEC-029 tests against.

| From | To | Allowed roles | Requirement |
| --- | --- | --- | --- |
| New | In progress | Triager, Admin | REQ-019 |
| In progress | Ready for testing | Triager, Admin, assignee of that item | REQ-020, REQ-021 |
| Ready for testing | Completed | Triager, Admin | REQ-022 |
| Ready for testing | In progress | Triager, Admin | REQ-023 |
| Completed | New (reopen) | Triager, Admin | REQ-024 |
| any other move | n/a | nobody | REQ-025 |

Reporters cannot move status in any case.

## Attachment rights (UD-10)

| Action | Reporter | Assignee (own item) | Triager | Admin |
| --- | --- | --- | --- | --- |
| Upload | own item, only while New | own item, while not Completed (REQ-028) | any item | any item |
| Remove | own upload, only while it still has edit rights on the item | own upload, only while it still has edit rights | any attachment | any attachment |

"Edit rights" means the rights in REQ-026 to REQ-028. Viewing is open to every logged-in user (UD-01).

## Functional requirements

| ID | Requirement | Acceptance criteria | Priority |
| --- | --- | --- | --- |
| REQ-001 | A user logs in with login name and password. | Given an enabled account with a valid password and no MFA enrolled, when the user submits the login form, then the user reaches the item list. Given a wrong password, then login is refused and no session is created. Accounts with MFA enrolled: see REQ-048. | must |
| REQ-002 | A logged-in user can log out. | Given a logged-in user, when the user selects log out, then the session ends and the next request to any item page returns the login page. | must |
| REQ-003 | A logged-in Reporter, Triager or Admin captures an item with title, description, type and priority. | Given a logged-in user, when the user submits title, description, type (requirement or bug) and a priority (Low, Medium, High or Critical), then the item is stored and appears in the list. | must |
| REQ-004 | Capture is refused when a required field is missing or invalid. | Given the capture form with an empty title, empty description, missing type or missing or unknown priority, when the user submits, then no item is stored and the form names the invalid field. | must |
| REQ-005 | A new item gets status New automatically. | Given a captured item, when it is stored, then its status is New and the capture form offers no status choice. | must |
| REQ-006 | The reporter and the created date are set by the system. | Given a user captures an item, when it is stored, then the reporter is the logged-in user and the created date is the server time. Given a request that supplies a different reporter or created date, then the request still succeeds and the stored reporter and created date are the logged-in user and the server time. | must |
| REQ-007 | Bug details (steps to reproduce, expected behaviour, actual behaviour) apply to type bug only and are optional (UD-05). | Given type bug, when the user fills the three fields, then they are stored and shown on the item. Given type bug with the three fields empty, then the item is stored. Given type requirement, when a request includes bug details, then the request is refused with an error naming the fields and nothing is stored. | must |
| REQ-008 | Text fields have maximum lengths (UD-05): title 200 characters, description 10,000, each bug detail field 5,000. | Given a value one character over the limit, when the user submits, then the item is not saved and the field is named. Given a value exactly at the limit, then it is saved. | must |
| REQ-009 | The item view shows type, priority, status, rank position, reporter, assignee, created date and updated date. "Rank position" is the 1-based position of the item within its priority level. | Given the third item of the High level, when a logged-in user opens it, then the rank position shows 3 and all other listed values are shown. | must |
| REQ-010 | The updated date changes on every change to the item. | Given an item, when its text, priority, rank, status, assignee or attachments change, then the updated date equals the time of that change. Given no change, then it is unchanged. Given an item whose rank changes only because another item was moved, then its updated date is unchanged (assumption). | must |
| REQ-011 | The list is ordered by priority (Critical, High, Medium, Low) and by rank within a priority level. | Given items at several levels with ranks, when a user opens the list, then every Critical item precedes every High item, and so on, and items of one level appear in ascending rank. | must |
| REQ-012 | The list can be filtered by status. | Given items in several statuses, when the user picks a status, then only items of that status are listed, in the order of REQ-011. | must |
| REQ-013 | The list can be filtered by type. | Given items of both types, when the user picks a type, then only items of that type are listed, in the order of REQ-011. | must |
| REQ-014 | A Triager or Admin changes the priority of an item. | Given a Triager or Admin and an item, when the user selects another priority level, then the item shows the new level. | must |
| REQ-015 | An item whose priority changes is placed last within its new level (UD-05). | Given an item moved from Low to High, when the list is shown, then the item is after every other High item. | should |
| REQ-016 | A Triager or Admin sets the manual rank of an item by dragging it within its priority level. | Given two items at the same level, when the user drags the lower one above the other and releases, then the list shows the new order after a page reload. Keyboard operation: REQ-061. Rank rule: REQ-062. | must |
| REQ-017 | A Triager or Admin sets or clears the assignee of an item. | Given a Triager or Admin, when the user picks an assignee, then the item shows that assignee. When the user clears it, then the item shows no assignee. | must |
| REQ-018 | The assignee set by a Triager or Admin must be an enabled user of any role (UD-05). | Given a disabled user, when a Triager or Admin tries to set that user as assignee, then the change is refused. | must |
| REQ-019 | A Triager or Admin moves an item from New to In progress. | Given an item in New, when a Triager or Admin selects In progress, then the status is In progress. | must |
| REQ-020 | A Triager or Admin moves an item from In progress to Ready for testing. | Given an item in In progress, when a Triager or Admin selects Ready for testing, then the status is Ready for testing. | must |
| REQ-021 | The assignee of an item moves that item from In progress to Ready for testing. | Given a user who is the assignee of an item in In progress, when the user selects Ready for testing, then the status changes. Given a user who is not the assignee and not Triager or Admin, then the move is refused. | must |
| REQ-022 | A Triager or Admin moves an item from Ready for testing to Completed. | Given an item in Ready for testing, when a Triager or Admin selects Completed, then the status is Completed. | must |
| REQ-023 | A Triager or Admin moves an item from Ready for testing back to In progress. | Given an item in Ready for testing, when a Triager or Admin selects In progress, then the status is In progress. | must |
| REQ-024 | A Triager or Admin reopens a Completed item to New, keeping priority and rank. | Given a Completed item with priority High and rank 3, when a Triager or Admin reopens it, then the status is New and priority and rank are unchanged. | must |
| REQ-025 | Any other status move is refused and leaves the item unchanged. | Given an item in New, when any user requests Completed or Ready for testing, then the request is refused with an error and the status is unchanged. The same holds for every move not in the transition table. | must |
| REQ-026 | A Reporter edits own items only while they are New. | Given an item the Reporter captured, in New, when the Reporter edits title, description, type or bug details, then the change is saved. Given the item is In progress or later, then the edit is refused. | must |
| REQ-027 | A Triager or Admin edits title, description, type and bug details of any item (intake A1, confirmed). | Given an item in any status, when a Triager or Admin saves a change to those fields, then the change is saved. | must |
| REQ-028 | The assignee edits description and bug details of their own item while it is not Completed (intake answers, A4). | Given the assignee of an item in In progress, when the user edits the description, then the change is saved. Given the item is Completed, then the edit is refused. | must |
| REQ-029 | A save based on an out-of-date version of an item is refused (UD-12). | Given two users open the same item and the first saves, when the second saves the old version, then the save is refused with a message to reload and the first change is kept. | should |
| REQ-030 | A user with upload rights (attachment rights table, UD-10) attaches an image to an item. | Given a Reporter on own New item, the assignee on own item, or a Triager or Admin on any item, and a valid PNG, when the user uploads it, then the attachment is listed on the item. | must |
| REQ-031 | An item holds at most 5 attachments (UD-05). | Given an item with 5 attachments, when a sixth is uploaded, then it is refused. Given 4 attachments, a fifth is accepted. | must |
| REQ-032 | A file that is not an allowed image is refused with a fixed message. | Given a PDF, an HTML file or an SVG, when the user uploads it, then it is refused and the message reads "File type not allowed. Allowed types: PNG, JPEG, WebP, GIF." | must |
| REQ-033 | A logged-in user views the attachments of any item (UD-01). | Given an item with an attachment, when any logged-in user opens the item and selects the attachment, then the image is delivered. | must |
| REQ-034 | A Triager or Admin removes any attachment from an item (UD-10). | Given an item with an attachment uploaded by someone else, when a Triager or Admin removes it, then it is no longer listed and its URL no longer returns the file. | must |
| REQ-035 | An Admin creates an account with login name, display name and role. | Given an Admin, when the Admin submits valid values (REQ-066) with an unused login name (REQ-065), then the account exists and is enabled. | must |
| REQ-036 | An Admin changes the role of an account. | Given an Admin and a Reporter account, when the Admin sets the role to Triager, then the user has Triager rights at the next request. | must |
| REQ-037 | An Admin disables an account. | Given an enabled account, when an Admin disables it, then the account shows as disabled and its items remain. | must |
| REQ-038 | The last enabled Admin cannot be disabled or demoted (assumption). | Given exactly one enabled Admin, when any Admin disables or demotes that account, then the change is refused. | must |
| REQ-039 | An Admin resets the password of an account and sees the temporary password once. | Given an Admin, when the Admin resets an account, then a generated temporary password is shown once on screen and is not retrievable afterwards. | must |
| REQ-040 | A user with a temporary password must set a new password at first login, and this comes before any MFA enrolment. The order for an Admin who has not yet enrolled is: password change, then TOTP enrolment (REQ-049), then other functions. The ordering is an assumption derived from A6 and A11. | Given a user who logs in with a temporary password, when login succeeds, then the only function allowed is setting a new password (and logout). Given an Admin who has not yet enrolled TOTP and has set the new password, then only TOTP enrolment (and logout) is allowed until enrolment is complete. Given an Admin who already has TOTP enrolled and has set the new password, then all Admin functions are allowed after the TOTP step of REQ-048. Given a Reporter or Triager who has set the new password, then all functions of the role are allowed. | must |
| REQ-041 | A logged-in user changes their own password by giving the current password. | Given a logged-in user, when the user submits the correct current password and a new password that meets SEC-001 and SEC-002, then the password changes. Given a wrong current password, then it does not. | must |
| REQ-042 | An Admin unlocks a locked account. | Given an account locked after failed logins, when an Admin unlocks it, then the user can log in at once with the correct password. | must |
| REQ-043 | An Admin anonymises the personal data of a disabled account on request. | Given a disabled account, when an Admin runs anonymise, then display name and login name are replaced by a placeholder of the form "Anonymised user N", credentials are deleted, and the role and the disabled state are unchanged. Given an enabled account, then the action is refused. | must |
| REQ-044 | Items keep their reporter and assignee references after anonymisation. | Given an item reported by a user who is then anonymised, when any user opens the item, then the reporter shows the placeholder. Given an item assigned to a user who is then anonymised, then the assignee shows the placeholder followed by the text "disabled", because an anonymised account is disabled (REQ-059). In both cases the item is otherwise unchanged. | must |
| REQ-045 | A Reporter or Triager optionally enrols TOTP MFA. | Given a Reporter, when the user completes TOTP enrolment, then later logins require a valid TOTP code (REQ-048). Given a Reporter who never enrols, then login needs only the password. | should |
| REQ-046 | An Admin reads the audit log. | Given an Admin, when the Admin opens the audit log, then entries are listed newest first with time, actor, action, target and outcome. | must |
| REQ-047 | An Admin re-enables a disabled account (UD-06). | Given a disabled account that has not been anonymised, when an Admin re-enables it, then the user can log in again with the existing credentials and the account's items are unchanged. Given an anonymised account, then re-enabling is refused (assumption). | must |
| REQ-048 | When an account has TOTP enrolled, login needs a valid TOTP code or an unused recovery code after the correct password. | Given an account with TOTP, when the user gives the correct password and then a valid code, then a session is created. Given the correct password and no code, or a wrong code, then no session is created. Given an unused recovery code instead of a TOTP code, then a session is created. | must |
| REQ-049 | An Admin without enrolled TOTP enrols at first login before any other function (intake A11). | Given an Admin who has not enrolled, when the Admin logs in with a valid password, then the app shows the enrolment step, and after a valid code the Admin reaches the item list. | must |
| REQ-050 | At TOTP enrolment the user is shown 10 recovery codes once (UD-05). | Given a user who completes enrolment, then 10 codes are shown once and are not shown again on any later page. Given a used code, then it is marked used and is refused on a second use. | must |
| REQ-051 | An Admin resets the MFA of any other account in the web app, never their own (UD-09). | Given Admin A and any other account with TOTP, when A resets its MFA, then the account's TOTP and recovery codes are removed and the user is asked to enrol again at the next login (required for an Admin account, optional for the other roles). Given A resets own MFA in the web app, then it is refused. | must |
| REQ-052 | A new item gets the last rank in its priority level (assumption). | Given a level with 3 items, when a new item is captured at that level, then its rank position is 4. | must |
| REQ-053 | An uploader removes their own attachment while they still have edit rights on the item (UD-10). | Given a Reporter who uploaded an attachment to own New item, when the Reporter removes it, then it is removed. Given the item has moved to In progress, then the removal is refused. | must |
| REQ-054 | An empty list shows a message (assumption). | Given no items exist, when a user opens the list, then the page shows the text "No items yet." and no error. | should |
| REQ-055 | A filter that matches nothing shows a message (assumption). | Given a filter with no matching item, when the user applies it, then the page shows "No items match this filter." and the filter stays visible. | should |
| REQ-056 | An item with no assignee or no attachments says so (assumption). | Given an item with no assignee and no attachments, when a user opens it, then it shows "No assignee" and "No attachments". | should |
| REQ-057 | A session that expires during an edit does not save the edit (assumption). | Given a user editing an item whose session has expired, when the user saves, then nothing is saved, the login page is shown and, after login, the item shows its stored values. | should |
| REQ-058 | A save that fails on the server keeps the user's input on the form (assumption). | Given a forced server error on save, when the user submits, then an error message is shown, the input in the form is unchanged and no partial change is stored. | should |
| REQ-059 | A disabled user who is the assignee of an item stays on the item, shown as disabled, and a Triager or Admin can reassign it (UD-11). | Given an item whose assignee is disabled, when a user opens the item, then the assignee shows with the text "disabled" after the name; for an anonymised user it shows the placeholder followed by "disabled". Given a Triager or Admin picks another enabled assignee, then the item shows the new assignee. | must |
| REQ-060 | An attachment is at most 10,000,000 bytes (UD-05 sets "10 MB"; the byte value is an assumption). | Given a file of 10,000,000 bytes, when uploaded, then it is accepted. Given a file of 10,000,001 bytes, then it is refused. | must |
| REQ-061 | A Triager or Admin moves an item up or down within its level by keyboard (UD-12). The keys, Up and Down arrow, are an assumption. | Given an item with focus on its move control, when the user presses the Up arrow key, then the item moves one position up in its level, and the Down arrow key moves it one down. At the top or bottom of the level the key changes nothing. The result is kept after a reload. | must |
| REQ-062 | Ranks within a priority level stay unique and run from 1 to n without gaps. | Given a level with 5 items, when any item is moved, captured into or out of the level, or its priority changes, then the ranks in each affected level are exactly 1 to n with no repeat. | must |
| REQ-063 | When an Admin creates an account, the system generates the temporary password and shows it once. | Given an Admin creates an account, then a generated temporary password is shown once, was not typed by the Admin, and is not retrievable afterwards. | must |
| REQ-064 | A temporary password, from account creation or reset, expires after 24 hours (A6). | Given an unused temporary password that is 24 hours and 1 minute old, when the user logs in with it, then login is refused. Given one that is 23 hours old, then login succeeds. | must |
| REQ-065 | A login name that is already in use is refused, ignoring case (assumption). | Given an account "Alice", when an Admin creates "alice", then creation is refused with the message "Login name already in use." | must |
| REQ-066 | Account fields are validated (assumption). Login name: 3 to 64 characters from letters, digits, dot, underscore and hyphen. Display name: 1 to 100 characters, no control characters. Role: one of Reporter, Triager, Admin. | Given an empty, too short, too long or disallowed-character login name, or an empty or over-length display name, or an unknown role, when an Admin submits, then no account is created and the message names the field. Given values at the limits, then the account is created. | must |
| REQ-067 | An audit log with no entries shows a message, and the user list is never empty (assumption). | Given an audit log with no entries, when an Admin opens it, then the page shows "No audit entries." Given any running system, when an Admin opens the user list, then at least one enabled Admin is listed (REQ-038). | should |
| REQ-068 | The first Admin account is created by an operator command run inside the container on the NAS, which generates a temporary password shown once on the console and valid 24 hours (assumption derived from UD-02). | Given a fresh system with no accounts, when the operator runs the command, then one Admin account exists, the temporary password is printed once, and the Admin must follow REQ-040 and REQ-049 at first login. | must |
| REQ-069 | The first-Admin command is refused when an enabled Admin already exists (assumption). | Given an enabled Admin exists, when the operator runs the command, then it exits with an error and creates nothing. | must |
| REQ-070 | A failed or missed nightly backup is recorded and shown to an Admin (assumption). | Given a forced backup failure, or no successful backup in the last 26 hours, when an Admin opens the Admin screen, then a warning with the time of the last success is shown, and the failure is written to the log. | must |
| REQ-071 | A logged-in user can end all of their own other sessions in one action (assumption, ASVS V3.3.4). | Given a user with two sessions, when the user selects "log out other sessions" in one, then the other session is refused at its next request and the first stays valid. | should |

## Non-functional requirements

NFR-009 is not used; the keyboard rank move is REQ-061.

| ID | Requirement | Measure |
| --- | --- | --- |
| NFR-001 | List page speed (UD-05). | With 2,000 items, the list loads in at most 2 s at the 95th percentile, measured from request to first complete render over a 50 Mbit/s connection. |
| NFR-002 | API response time (UD-05). | With 20 concurrent users, all non-upload requests answer in at most 500 ms at the 95th percentile. |
| NFR-003 | Capacity (UD-05). | With 50 accounts, 20 concurrent sessions, 10,000 items and 5 GB of attachments, the NFR-001 and NFR-002 measures still hold and a scripted run of capture, list, edit and upload (REQ-003, REQ-011, REQ-026, REQ-030) has zero failures. |
| NFR-004 | Availability (UD-05). | At least 99 % per calendar month, measured by an external uptime check every 5 minutes. Planned maintenance is excluded up to 4 hours per month if announced at least 24 hours before (the maintenance rule is an assumption). |
| NFR-005 | Recovery point objective. | After a restore, no more than 24 hours of data is lost, provided the nightly backup succeeded; a failed or missed backup is reported by REQ-070. |
| NFR-006 | Recovery time objective (UD-05). | A restore from the latest backup completes in at most 4 hours when following the written procedure. |
| NFR-007 | Browser support (UD-12). | All functions work in the current and previous major version of Chrome, Firefox, Edge and Safari on desktop; each function passes a scripted test in each. |
| NFR-008 | Accessibility (UD-12). | Login, capture, list and item pages meet WCAG 2.1 level AA: zero failures from an automated checker, and a manual keyboard pass in which every interactive control is reachable with Tab, operable with Enter or Space, shows a visible focus, and no keyboard trap occurs. |
| NFR-010 | Data persistence. | After the containers are stopped, removed and recreated from the same compose file, all items, accounts and attachments are present. |
| NFR-011 | Deployment. | The full stack starts from one compose file with one command, and the configuration required is listed in a document; a fresh start on a clean host succeeds following only that document. |
| NFR-012 | Time handling (UD-12). | Times are stored in UTC and shown in the browser's time zone; a tooltip or detail view shows the UTC value. A test with two browser zones shows the same instant with different local times. |
| NFR-013 | Upload time (UD-05). | A 10,000,000-byte image uploads and is listed in at most 30 s over a 10 Mbit/s connection. |

## Out of scope

- Public sign-up, e-mail of any kind (no e-mail field, no e-mail password reset, no notifications).
- Deleting items (not required; items are kept indefinitely).
- Search, pagination controls and sorting other than REQ-011; only filters by status and type.
- Tracking more than one application (UD-05: one).
- Comments, history view of item changes for ordinary users, attachment types other than PNG, JPEG, WebP and GIF.
- SSO, OAuth and any login method other than password with optional or required TOTP.
- Automatic scrubbing of personal data inside free text or screenshots (A7).
- Rewriting backups on anonymisation (A7).
- Mobile apps and mobile-specific layouts; desktop browsers only.
- Provisioning the NAS, port forwarding, DNS and the reverse proxy itself; the app only relies on TLS being terminated in front of it. The publishing method is decided in phase 2 (UD-04).
- Copying backups off site: the user owns a separate schedule outside this project (UD-03).
- Running any deploy command against the NAS by a pipeline agent (SC-015; patterns widened, UD-07).

## Assumptions to confirm at G1

These are analyst assumptions, not user decisions: REQ-010 (rank shifts do not change the updated date of other items), REQ-038 (last Admin protected), REQ-040 (Admin ordering, derived from A6 and A11), REQ-047 (anonymised account cannot be re-enabled), REQ-052 (new item gets last rank), REQ-054 to REQ-058 (empty states, expiry during edit, failed save), REQ-060 (10 MB means 10,000,000 bytes), REQ-061 (Up and Down arrow keys), REQ-065 and REQ-066 (login name and account field rules), REQ-067 (audit and user list empty states), REQ-068 and REQ-069 (first-Admin command, derived from UD-02), REQ-070 (backup failure warning, 26-hour limit), REQ-071 (log out other sessions), and the NFR-004 maintenance rule. Further assumptions are in `security-requirements.md`.

## Open questions

None beyond the assumptions above. The 30-day backup retention is proposed and to be confirmed at G1 (SEC-066); the user has not stated a period.
