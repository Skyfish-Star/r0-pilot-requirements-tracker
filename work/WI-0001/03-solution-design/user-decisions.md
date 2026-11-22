# User decisions recorded in phase 3

Work item: WI-0001 Pilot requirements tracker

Phases 0 to 2 are read-only after their gates. These are the answers the user gave during phase 3. The design documents cite them by ID (SD-nn). Earlier decisions stay in `01-requirements/user-decisions.md` (UD-nn) and `02-architecture/user-decisions.md` (AD-nn).

## Answers to the software designer's open questions (2026-11-22)

| ID | Topic | User decision |
| --- | --- | --- |
| SD-01 | Audit of item changes | **Yes, audit item changes.** Item create, edit, priority, rank and status changes are written to the audit log: who, when, and which fields changed. They are kept for 12 months like the rest of the audit log. SEC-046 does not list these events, so the design adds a design-derived requirement for them. |
| SD-02 | An Admin resetting their own password from the Admin user screen | **No.** The Admin screen refuses a password reset for the Admin's own account, the same rule SEC-012 sets for MFA. An Admin changes their own password through the normal change-password flow, which asks for the current password. |
| SD-03 | Automatic restore detector (design issue 5, SEC-085) | **Accepted.** If the restored `tracker` database is older than the timestamp kept in `tracker_ops`, the app sets the restore flag and answers 503 until `post_restore` has run, even if the operator did not run `begin_restore` first. |
| SD-04 | The software designer's other readings and assumptions | **All accepted.** (1) SEC-034's fixed CSP applies to HTML pages, and the inline attachment route uses its own stricter `sandbox` CSP. (4) Unauthenticated login pages create short-lived sessions that are pruned, and the flood risk is accepted under RR-04. Quota and free-space refusals return 400 with a fixed message. The backup warning also shows as a banner on Admin pages. |

## Answers to the UX designer's open questions (2026-11-22)

| ID | Topic | User decision |
| --- | --- | --- |
| SD-05 | Confirmation of destructive Admin actions | **Confirm all four.** Disable, Reset password, Reset MFA and Anonymise each show a confirmation that names the target user before acting. |
| SD-06 | Where the user lands after a session expires (REQ-057) | **Back where they were.** Login carries a validated same-origin `next` path (only paths on this site), so the user returns to the page they were on. Unsaved form input is still lost. |
| SD-07 | Other UX assumptions (see SD-08 to SD-11 for the visual design) | **All accepted:** the message wording beyond the texts the requirements fix; one identical login-failure message for every cause, with no "forgot password" link; no preselected type, priority or role on the forms; controls a role may not use are hidden, not greyed out; the Move column is hidden while a filter is active. |

## Visual design (2026-11-22)

| ID | Topic | User decision |
| --- | --- | --- |
| SD-08 | Icon set | User's words: "use https://iconscout.com/unicons/free-line-icons". **IconScout Unicons, free line icons**, bundled with the app as local files (SVG or the icon font), not loaded from IconScout's CDN, because SEC-034's CSP allows only the app's own sources. The licence is to be confirmed and its notice shipped with the app when the files are added in phase 4. |
| SD-09 | Look and CSS approach | **Bootstrap 5**, bundled locally (CSS and JavaScript). It must work under SEC-034's CSP, with no inline scripts or inline styles. |
| SD-10 | Priority and status display | **Colour + icon + text** on every priority and status badge, so colour is never the only signal (NFR-008, WCAG 2.1 AA). |
| SD-11 | App name | **"Requirements Tracker"** in the header and the browser tab, as text only, with no logo. |
| SD-12 | Theme colour | User's words: "the general theme color should be #00A2E8, with shadings". **#00A2E8 is the primary theme colour**, with lighter and darker shades derived from it. Where it carries text or must stand out against white, a darker shade is used to meet WCAG 2.1 AA (NFR-008): #00A2E8 on white is about 2.9:1, below the 4.5:1 that text needs and the 3:1 that controls need. |
| SD-13 | Inactive elements | User's words: "Inactive elements should be #C3C3C3". **#C3C3C3 for inactive elements.** WCAG exempts inactive (disabled) controls from contrast, but #C3C3C3 is not used for any text or state the user needs to read. |
| SD-14 | Shapes | User's words: "Make the design elements round or rounded". **Rounded corners** on buttons, badges (pill shape), cards, inputs and modals, and round icon buttons. |
| SD-15 | Whimsical illustrations | User's words: "Use whimiscal visual design elements, with stroke outlines, such as a rounded star character with point eyes and little hands and shoes connected via a line to the body." **An original mascot**: a rounded star character drawn in stroke outlines, with dot eyes, and little hands and shoes joined to the body by lines. It is used in friendly places such as empty states, the login page and error pages, as decorative, locally bundled SVG files. |

## Answers to the follow-up questions (2026-11-22)

| ID | Topic | User decision |
| --- | --- | --- |
| SD-16 | Bootstrap JavaScript (amends SD-09) | **CSS only.** Bootstrap 5 CSS is bundled locally; the Bootstrap JavaScript bundle is not shipped, because no screen needs it (menus use `<details>`, confirmations are full pages). |
| SD-17 | Icon set (replaces SD-08) | User's words: "use lucide instead". **Lucide** line icons (ISC licence; icons derived from Feather are MIT), bundled locally as SVG files, not loaded from a CDN. The licence notice ships with the app. IconScout Unicons are no longer used. |
| SD-18 | Safari keyboard test | **Turn on "Press Tab to highlight each item"** for the manual keyboard pass in Safari. The test steps also note Safari's default behaviour (links reached with Option+Tab). Superseded by SD-19 for as long as no Safari device is available. |

## Answers to the test designer's open questions (2026-11-22)

| ID | Topic | User decision |
| --- | --- | --- |
| SD-19 | Safari testing (NFR-007) | **Drop Safari.** No Mac, iOS device or cloud browser service is available. The Safari targets of NFR-007 are not tested; the Safari test cases stay in `test-cases.md` but are expected to end as `accepted-risk` at G5, recorded as a risk for the approver. NFR-007's text is unchanged (phase 1 is read-only). |
| SD-20 | Breached-password test samples (SEC-002) | **The tester may swap a sample.** If a sample password is no longer in the Pwned Passwords dataset at test time, the tester replaces it with another password confirmed in the dataset and records the swap in the test result. |
| SD-21 | Uptime (NFR-004, at least 99 % per month) | **In-service check.** The test cannot pass before a month of operation, so it is marked `accepted-risk` at G5, with a follow-up check one month after go-live in phase 6. |
| SD-22 | NAS-only performance measures (NFR-001, NFR-002, NFR-003, NFR-013) | **Accepted-risk at G5, measured on the NAS in phase 6.** These can only be measured on the DS916+, so they are marked `accepted-risk` at G5. The deployment test cases run on the NAS in phase 6 before go-live, and go-live waits for them to pass. |
