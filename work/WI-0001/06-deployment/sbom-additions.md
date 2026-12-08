# SBOM additions for the vendored front-end files (RD-08, CD-17)

Written 2026-12-08 by the release-engineer. For the person to review before the SBOM check (S-09).
Everything below is read from `src/static_client/static/VENDORED.txt` and from the file list of
`src/static_client/static/`. No hash was computed by an agent; no file was run.

## What the product ships (the files that exist)

| Component | Version | Source | File in the repository | sha256 | Licence file |
| --- | --- | --- | --- | --- | --- |
| htmx.org | 2.0.11 | npm tarball `htmx.org-2.0.11` (registry sha512 integrity checked before extraction, VENDORED.txt) | `js/htmx.min.js`, unchanged from `package/dist/htmx.min.js` | `d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717` (VENDORED.txt) | `LICENSE-htmx` (0BSD) |
| bootstrap, CSS only | 5.3.9 | npm tarball `bootstrap-5.3.9` | `css/bootstrap.min.css`, with the final `sourceMappingURL` line removed | upstream file `package/dist/css/bootstrap.min.css`: `9caac977a0af0c2229abd397eee3345899c4020da2a1a0b711c1cc543fe3719d` (VENDORED.txt). The shipped file differs by the removed line, so its own sha256 is **not in the repository**: the person computes it (`Get-FileHash -Algorithm SHA256 css/bootstrap.min.css`) at review and writes it into the report | `LICENSE-bootstrap` (MIT) |

Project files, not vendored: `css/app.css`, `js/app.js`, `img/bs-*.svg` (six SVG files drawn for this app,
VENDORED.txt). They are the project's own code and are not listed as components.

The machine-readable form is `tools/sbom-additions.json` (CycloneDX components). `tools/merge_sbom.py` appends it
to the CI SBOM; the result is what `verify_release.py sbom` reads.

## What `verify_release.py sbom` also asks for, and the product does not have

`src/deploy/verify_release.py` (`REQUIRED_COMPONENTS`, `LICENCE_NOTICE`) requires components for **SortableJS**,
**Lucide** (with the file `LICENSE-lucide`) and the **mascot SVG files** (`mascot-*`). `VENDORED.txt` says these are
"not yet vendored", and the folder holds none of them. I did not list them: an entry for a file that is not shipped
would make the SBOM false. With the real additions the check is expected to print exactly these four lines and exit 1:

```
FAIL: the SBOM does not list the drag library (SortableJS)
FAIL: the SBOM does not list the Lucide SVG files
FAIL: the SBOM does not list the mascot SVG files
FAIL: the licence notice file LICENSE-lucide is not next to the Lucide files
```

It must not print any line about HTMX, segno, the Bootstrap CSS or a Bootstrap JavaScript file. That is recorded as
defect DD-02. Resolving it is not mine: either `verify_release.py` is changed to what the product ships (code, so a
G5 rejection), or the user records a decision that these four lines are expected because the design elements
(SD-15 mascot, SD-17 Lucide icons, the drag library) are not in the build. The person reports what the check prints
and the release-engineer compares it with this list.
