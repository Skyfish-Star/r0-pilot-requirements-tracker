# ADR-001: Framework and framework features

- Status: accepted (profile-driven; details marked assumption are the architect's choice)
- Date: 2026-11-22

## Context

The profile fixes Django (server-rendered templates, HTMX for interactive parts), MariaDB, Docker Compose on a Synology NAS, linux/amd64. Requirements that depend on framework features: CSRF (SEC-022), output encoding (SEC-032), parameterised queries (SEC-033), security headers (SEC-034, SEC-043), generic errors (SEC-035), `manage.py check --deploy` in the profile, drag and keyboard rank moves (REQ-016, REQ-061), WCAG AA (NFR-008).

## Decision

- Django (current LTS at build time, pinned) on Python 3.12 or later, served by gunicorn (sync workers with threads, behind the proxy only). Static files served by WhiteNoise from the app container. No separate web server for the app.
- Django templates with auto-escaping on; `|safe` and `mark_safe` are banned by a lint/semgrep rule (SEC-032). All data access through the Django ORM; raw SQL banned except in reviewed migrations (SEC-033).
- `django.contrib.admin` is not installed. All admin functions are purpose-built, role-checked views (smaller surface, one authorisation path; see ADR-004).
- Django `CsrfViewMiddleware` on; the token is carried in a `<meta>` tag and sent by HTMX in the `X-CSRFToken` header through one external script (no inline script; CSP forbids it) (SEC-022).
- HTMX and the drag-to-reorder library (SortableJS or equivalent) are vendored, version-pinned and served from `'self'`; their names, versions and sha256 are listed in the SBOM and checked by the dependency scan (SEC-096, TM-016). `htmx.config.allowEval = false`. No CDN scripts (SEC-034 `script-src 'self'`).
- Security headers set by one app middleware: CSP, nosniff, Referrer-Policy, HSTS (also `SECURE_HSTS_SECONDS=31536000`), `Cache-Control: no-store` on every authenticated response (SEC-034, SEC-043, SEC-073). `DEBUG=False`; custom 400/403/404/500 pages with an error ID only (SEC-035). `ALLOWED_HOSTS` is the one public host name.
- **Deploy settings for `check --deploy --fail-level WARNING` (PF-010):** `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")` (safe because only the proxy can reach the app and it overwrites the header); `SECURE_SSL_REDIRECT = True` (`/healthz` is answered before this middleware, ADR-014); `SECURE_HSTS_SECONDS = 31536000`, `SECURE_HSTS_INCLUDE_SUBDOMAINS = True`; `SECURE_HSTS_PRELOAD = False` and system check W021 silenced in `SILENCED_SYSTEM_CHECKS` with the reason that the public name is not known and may be a provider sub-domain that cannot be preloaded; `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` true; `SECURE_CONTENT_TYPE_NOSNIFF = True`; `X_FRAME_OPTIONS = "DENY"`; `SECURE_REFERRER_POLICY = "no-referrer"`; `SECRET_KEY` generated at 50 or more random characters. Any other silenced check needs a written reason in the settings file.
- **Host header (SEC-084, THR-055):** `ALLOWED_HOSTS` holds only the public name (set when known, phase 6); a request with any other Host is answered 400 by Django before any handler, and the proxy site address matches only that name.
- **Server process (PF-004):** gunicorn `gthread`, 2 workers x 4 threads, `timeout` 60 s, `graceful_timeout` 30 s, `max_requests` 1000 with jitter; the proxy buffers upload bodies (ADR-014).
- Keyboard rank move: Up/Down buttons per row, working without JavaScript as plain form posts, enhanced by HTMX (REQ-061, NFR-008).

## Options rejected

- Django admin site: large surface, role model does not fit (Triager and Reporter must never see it), extra authorisation path to test.
- Django REST Framework and a single-page client: profile says server-rendered; doubles the validation and CSRF surface.
- Node/Flask/FastAPI: not the profile.
- Serving static files from the proxy: adds a shared volume and a path where the proxy reads app data; WhiteNoise is enough for 20 concurrent users.

## Consequences

- One authorisation path to test (SEC-023). Fewer built-in screens to rely on; every screen is written and tested.
- Framework security patches are tracked by dependency scanning (SEC-063).
