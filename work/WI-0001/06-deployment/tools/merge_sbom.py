"""Appends the components of sbom-additions.json to the CI SBOM (WI-0001 phase 6, RD-08).

DEPLOYMENT TOOLING, NOT APPLICATION CODE. Standard library only. Not run yet; the person reviews it.

    python merge_sbom.py --ci sbom.json --additions sbom-additions.json --out sbom-release.json

The CI SBOM is the artifact "sbom" of the checks job of the CI run of the release (syft dir:. in
CycloneDX JSON). The output is that file plus the additions; a component whose name and version
are already present is not added twice. Nothing else in the SBOM changes. The output is what
"verify_release.py sbom --sbom" reads (deployment plan, S-09).
"""

import argparse
import json
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ci", required=True)
    parser.add_argument("--additions", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    with open(args.ci, encoding="utf-8") as handle:
        sbom = json.load(handle)
    with open(args.additions, encoding="utf-8") as handle:
        additions = json.load(handle)["components"]
    components = sbom.setdefault("components", [])
    present = {(c.get("name"), c.get("version")) for c in components}
    added = 0
    for component in additions:
        key = (component.get("name"), component.get("version"))
        if key not in present:
            components.append(component)
            added += 1
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(sbom, handle, indent=2)
        handle.write("\n")
    sys.stdout.write(f"components in the CI SBOM: {len(components) - added}; added: {added}; written: {args.out}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
