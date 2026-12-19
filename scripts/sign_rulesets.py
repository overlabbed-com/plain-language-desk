#!/usr/bin/env python3
"""Create integrity manifests for shipped rulesets and sign them.

Usage: sign_rulesets.py --private-key /path/to/ed25519.pem --key-id KEY_ID
The private key is never read by the service. Keep it in release custody.
"""

import argparse
import base64
import hashlib
import json
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

BUNDLES = Path(__file__).resolve().parents[1] / "src" / "plain_language_desk" / "rulesets"
BUNDLE_NAMES = ("faa-plain-language", "iso-24495", "asd-ste100", "din-8581")


def canonical(bundle_id: str, version: str, files: dict[str, str]) -> bytes:
    return json.dumps(
        {"bundle_id": bundle_id, "version": version, "files": files},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--private-key", required=True)
    parser.add_argument("--key-id", default="pld-release-2026-12")
    args = parser.parse_args()
    key = serialization.load_pem_private_key(Path(args.private_key).read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise SystemExit("private key must be Ed25519")
    public = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    )
    keys_path = BUNDLES / "trusted_keys.json"
    keys = {"keys": {args.key_id: base64.b64encode(public).decode("ascii")}}
    keys_path.write_text(json.dumps(keys, indent=2) + "\n", encoding="utf-8")
    for name in BUNDLE_NAMES:
        bundle = BUNDLES / name
        cfg = json.loads((bundle / "ruleset.json").read_text(encoding="utf-8"))
        files = {}
        for path in sorted(bundle.rglob("*")):
            if not path.is_file() or path.name == "manifest.json" or "__pycache__" in path.parts:
                continue
            relative = path.relative_to(bundle).as_posix()
            files[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
        payload = canonical(cfg["id"], cfg["version"], files)
        signature = key.sign(payload)
        manifest = {
            "schema": 1,
            "bundle_id": cfg["id"],
            "version": cfg["version"],
            "key_id": args.key_id,
            "files": files,
            "signature": base64.b64encode(signature).decode("ascii"),
        }
        (bundle / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"signed {name}: {len(files)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
