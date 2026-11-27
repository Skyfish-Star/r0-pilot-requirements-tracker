# User decisions recorded in phase 5

Work item: WI-0001 Pilot requirements tracker

Phases 0 to 4 are read-only after their gates. These are the answers the user gave during phase 5. The validation report and the G5 summary cite them by ID (VD-nn). An `accepted-risk` requirement must name one of these decisions, or an earlier one, under "Accepted risks" in `validation-report.md`.

## Validation environment (2026-11-25)

| ID | Topic | User decision |
| --- | --- | --- |
| VD-01 | Where the validation stack runs for the user's UAT session (step 8) | **GitHub Codespaces.** The development PC has no Docker (CD-01), and deploying to the NAS is blocked until phase 6. A private Codespace for the app repository builds the three images and runs the compose stack with throw-away secrets (`make_secrets.sh`). The user opens the forwarded port in a browser; it is private to the user's GitHub account and never public. Nothing is installed on the PC. The Codespace and its volumes are deleted after the UAT. The automated checks (regression, e2e, system tests, DAST, image scan) keep running in GitHub Actions on the runner (CD-01, CD-04). |

## Answers to the validation plan (2026-11-25)

| ID | Topic | User decision |
| --- | --- | --- |
| VD-02 | HTTPS for the validation stack in CI (e2e, DAST, TC-067, TC-086, TC-287 to TC-290) | **A CI-only copy of the Caddyfile with Caddy's internal CA.** The test harness generates the copy from `src/deploy/Caddyfile`, replacing only the `issuer acme { ... }` block with Caddy's internal issuer, and sets `TRACKER_PUBLIC_HOST=localhost`. A test proves that the copy differs from the real file in that block alone. The production configuration is unchanged. The real ACME certificate path is proved on the NAS in phase 6, by the deployment cases. Browser tests trust the internal CA, or ignore its certificate errors, in CI only. |
| VD-03 | Browser targets of TC-204 that CI cannot run | **Accepted risk.** Current Chromium and current Firefox, run by the e2e suite in CI, count as the evidence. Microsoft Edge (Chromium-based) and the previous major versions of Chrome, Firefox and Edge are not tested before release, and are accepted as a risk. Safari stays under SD-19. This decision expires at the first phase 7 review, which re-checks browser support. |
| VD-04 | TC-039 against CD-05 | **The test follows CD-05.** After 5 wrong current passwords on Change password, the test asserts three things: the password hash is unchanged, the account is locked for 15 minutes (SEC-004), and the old password signs in again once the lock has lapsed. The Expected result in `test-cases.md` (phase 3, read-only) says only "old password still logs in". CD-05 made the behaviour stricter, and the test asserts the stricter behaviour. |
| VD-05 | Depth of the DAST scan | **Two passive ZAP baseline runs against the CI stack.** One unauthenticated, and one authenticated with the session cookie of a seeded test account, covering the item list, item pages and the admin pages. Both are passive, with no attack traffic. Each alert is fixed or triaged in the validation report. |

## Answers during the security test batches (2026-11-25)

| ID | Topic | User decision |
| --- | --- | --- |
| VD-06 | D-02: a status change with a malformed version and a forbidden move (TC-316 step 4) | **The malformed version answers 400.** Input validation comes before the state checks, following the design's general status order: authentication, lookup, policy, input, version, state. A Triager posting `to=Completed` with `version="abc"` gets 400 and no `access_denied` entry. CD-07 only puts the stale-version 409 before the transition 403; a malformed version is not stale, it is invalid input. TC-316 step 4 (phase 3, read-only) says 403; under this decision it is read as 400. The status view is unchanged. |
| VD-07 | D-06: browsers cannot submit any form, because `Referrer-Policy: no-referrer` makes them send `Origin: null` and the CSRF check refuses it (SEC-034, TC-086) | **`Referrer-Policy: same-origin`, on the app's responses and the proxy's own responses alike.** A browser then sends the full URL as `Referer` only to this site's own pages, and never to another site. That keeps SEC-034's privacy goal: no URL, path or query string leaks to a third party. Same-origin POSTs carry the real `Origin`, so the CSRF origin check (SEC-022) works unchanged. `null` is never accepted as a trusted origin. TC-086's expected value is read as `same-origin` under this decision; SEC-034 and TC-086 (phases 1 and 3) are read-only. |
| VD-08 | The CI stack's public host name (amends VD-02) | **`tracker.localhost` instead of `localhost`.** ZAP's Java TLS client sends no SNI for a host name without a dot. With no name, Caddy has no certificate to choose, and it aborts the handshake ("fatal alert: internal_error"). Browsers send SNI, which is why they worked. In CI, `TRACKER_PUBLIC_HOST` is `tracker.localhost`: the runner gets a hosts entry for it, and so does each container that needs one, including ZAP's. Caddy's internal CA issues the certificate for that name. The CI Caddyfile copy still differs from the real file only in the issuer block, as VD-02 requires. Production is untouched. |

## Answers to the DAST findings (2026-11-26)

| ID | Topic | User decision |
| --- | --- | --- |
| VD-09 | ZAP 10055: the CSP has no `form-action` directive (SEC-034, DAST run 45880922932) | **Add `form-action 'self'` to the CSP.** `form-action` does not fall back to `default-src`, so until now an injected `<form>` could post to another site. The policy becomes `default-src 'self'; script-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'` in the app's middleware and in the proxy's security-headers snippet, which stay identical. Every form in the app posts to its own site. TC-086 and TC-087 expect the new exact value. The attachment responses keep their own sandbox CSP. |
| VD-10 | ZAP 10098: static files are sent with `Access-Control-Allow-Origin: *` (WhiteNoise's default) | **Turn it off: `WHITENOISE_ALLOW_ALL_ORIGINS = False`.** Static files no longer carry the CORS header, so another website can no longer read them from a script. The app loads them from its own site, so nothing breaks. A test asserts that the header is absent. |

## Answers during the UAT setup (2026-11-26)

| ID | Topic | User decision |
| --- | --- | --- |
| VD-11 | GitHub's port forwarder cannot reach the UAT stack (502) | **A UAT-only copy of the Caddyfile for the Codespace.** GitHub's forwarder connects to `localhost:8443` over TLS, and its SNI (`localhost`, or none) differs from the Host header it sends (the Codespace's forwarded name). Caddy had no certificate for that and refused the handshake. For the Codespace only, a UAT copy of the Caddyfile is generated outside the repository. It is the CI copy (internal issuer, VD-02) plus three changes: the site also serves `localhost:8443`, from the internal CA; `default_sni` is the Codespace's host name; and `strict_sni_host` is off. A test proves that the UAT copy differs from the CI copy in those lines only. Production and the CI copy are unchanged, and SNI matching stays covered by the CI stack tests (TC-092). The UAT stack is reachable only through GitHub's forwarder, which is private to the user's account. |
| VD-12 | CVE-2025-6020 (HIGH, linux-pam) fails the image scan gate (CD-15, D-13); no newer python:3.13 base image carries the fix | **A pinned security upgrade in the shared base stage.** The python-base stage of the Dockerfile installs exactly pam 1.5.2-6+deb12u3 (libpam0g, libpam-modules, libpam-modules-bin, libpam-runtime) from bookworm-security (DLA-4941-1), with a comment to remove the line once the pinned base digest carries that version. The base image stays pinned by digest. The upstream mariadb (gosu) and caddy findings stay report-only (CD-18): no newer image of either exists on 2026-11-27, and they are triaged in the validation report. |
