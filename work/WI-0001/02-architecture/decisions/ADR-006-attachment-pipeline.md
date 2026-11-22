# ADR-006: Attachment upload, processing and delivery

- Status: accepted
- Date: 2026-11-22

## Context

SEC-036 to SEC-041, SEC-068, SEC-072, SEC-045, REQ-030 to REQ-034, REQ-053, REQ-060, NFR-013. Intake A12 left inline display to this phase. Uploads are untrusted content from authenticated users, may hold personal data, and are shown to every logged-in user.

## Decision

Upload path, in order; any failure refuses the upload with the fixed message of REQ-032 or a size or count message and stores nothing:

1. Authorise (`can(user, upload, item)`, SEC-068), check count under 5 (REQ-031) and the upload rate (30 an hour, SEC-045).
2. Size: the proxy limits request bodies to 10.5 MB (`request_body max_size`); gunicorn/Django `DATA_UPLOAD_MAX_MEMORY_SIZE` and `FILE_UPLOAD_MAX_MEMORY_SIZE` set so large files stream to a temp file on a size-limited tmpfs; the app counts bytes while reading and aborts above 10,000,000 (SEC-037, REQ-060).
3. Hand the bytes to the **image worker**, a separate container with no network, no secrets and no volumes except a socket volume (ADR-015, which replaces the earlier child-process design; TM-003). Inside it each job runs in a forked child with `RLIMIT_CPU` 10 s, `RLIMIT_AS` 448 MiB, `RLIMIT_FSIZE` and a 10-second wall-clock kill (SEC-072, SEC-087). The worker uses Pillow with `Image.MAX_IMAGE_PIXELS = 25,000,000` and raising on decompression-bomb warnings, opens the file, takes the format from the decoded content (allowlist: PNG, JPEG, WebP, GIF; SVG, PDF and anything else is not decodable and is refused; file name and client MIME type are ignored, SEC-036), refuses GIF or WebP with more than 200 frames, and **re-encodes** every frame into a new file in the same format without EXIF, ICC, comment or other metadata chunks (SEC-038). A file that cannot be decoded and re-encoded is refused.
4. The app stores the re-encoded output under `/data/attachments/<aa>/<uuid4>.<ext>` (ext from the detected format), writes a row (item, uploader, detected type, size, original name kept only as display text, escaped on output), writes an audit entry, bumps the item's updated date.

Delivery:

- `GET /attachments/<id>/download` (default): authenticated, item-link checked (ADR-004), `Content-Type` from the allowlist by detected format, `X-Content-Type-Options: nosniff`, `Content-Disposition: attachment; filename="attachment-<id>.<ext>"` (a generated name, never the uploaded name), `Cache-Control: no-store` (SEC-040, SEC-041, SEC-073). Streamed by Django `FileResponse` from the volume; the proxy never reads the volume.
- `GET /attachments/<id>/inline` (decision on the A12 open point): same checks and headers, but `Content-Disposition: inline`, and an extra `Content-Security-Policy: default-src 'none'; sandbox`. It is used only by the `<img>` thumbnail on the item page, so the user sees screenshots without downloading them. Because the file is a re-encoded raster image of an allowlisted type served with nosniff and a sandbox CSP, it cannot run as script.
- Item page: the page CSP of SEC-034 (`default-src 'self'`) already allows same-origin images.
- Successful downloads are not logged individually (decision on the A9 open point); uploads, removals and denied access are (SEC-046).

## Options rejected

- Antivirus scanning (ClamAV): adds a daemon with a large signature database and memory use on the NAS; re-encoding with a strict allowlist removes embedded payloads from the accepted formats, which is the stronger control for images. ASVS 4.0.3 V12.4.2 asks for antivirus scanning; the user does not require it in the app because the NAS already runs antivirus on stored items (AD-05), accepted as residual risk RR-15; see "Requirement issues" (RI-07) in `architecture.md`.
- Trusting `python-magic` or the file extension for type: only sniffs, and does not disarm polyglots; re-encoding does.
- Decoding inside the gunicorn worker: a decoder crash or runaway decode would take down request handling; the child process contains it.
- Serving attachments from the proxy or a static route: bypasses the per-object check.
- SVG support: scriptable; excluded by REQ-032.
- Always-attachment, no inline: safe but users must download every screenshot to see it, which hurts the main use; the inline route has the same protections.

## Consequences

- Re-encoding changes the bytes (lossy for JPEG and WebP unless quality is set high; phase 3 sets quality 90 or lossless where the library allows). The 10 MB limit applies to the uploaded file; the stored file may differ in size.
- Peak memory of one decode is bounded by 25 Mpixel RGBA (about 100 MB); at most 2 concurrent decodes are allowed by a semaphore so 20 users cannot exhaust memory (NFR-003).
- Pillow is a high-exposure dependency: pinned, scanned (SEC-063), and present only in the isolated worker image (ADR-015).
- Total attachment size is capped by a quota and a free-space check before every upload (SEC-092, TM-011).
- Bulk download by an authenticated or hijacked account leaves no trace and is accepted as residual risk (AD-14, TM-014, RR-20).
