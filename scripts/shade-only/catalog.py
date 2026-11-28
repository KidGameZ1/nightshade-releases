#!/usr/bin/env python3
"""Prepare a native stable update catalog from all three verified suites. Never publish."""
import argparse
import base64
import json
from pathlib import Path
import re
import schema

PUBLIC_KEY = "MCowBQYDK2VwAyEAY20JdkTmDtRD0a8GkR+uoW93XucHHXXd1c46xW1c31E="


def stable(value):
    schema.require(isinstance(value, str) and re.fullmatch(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})", value), "Only stable native versions can enter the update catalog")
    return value


def catalog(directory, version, minimum):
    stable(version); stable(minimum)
    schema.require(tuple(map(int, minimum.split('.'))) <= tuple(map(int, version.split('.'))), "Minimum Hub version exceeds the offered release")
    records = []
    for platform in schema.PLATFORMS:
        folder = Path(directory) / platform.split('-')[0]
        prefix = "Nightshade-" + version + "-" + platform
        path = folder / (prefix + "-manifest.json")
        manifest = schema.json_read(path)
        schema.require(manifest.get("kind") == "nightshade.shade-release" and manifest.get("version") == version and manifest.get("platform") == platform, "Native release manifest identity differs")
        native = schema.json_read(folder / (prefix + "-native-verification.json"))
        schema.require(native.get("passed") is True and native.get("actualPlatform") == platform and native.get("manifestSha256") == schema.digest(path) and set(native.get("checks", [])) == schema.REQUIRED_CHECKS, "Exact native verification is missing for " + platform)
        name = prefix + ".zip"
        matches = [entry for entry in manifest.get("files", []) if entry.get("name") == name and entry.get("role") == "suite"]
        schema.require(len(matches) == 1, "A unique native suite ZIP is required")
        entry = matches[0]; archive = folder / name
        schema.require(0 < entry["bytes"] <= 1024**3 and archive.stat().st_size == entry["bytes"] and schema.digest(archive) == entry["sha256"], "Native suite size or checksum differs")
        records.append({"platform": platform, "url": "https://github.com/KidGameZ1/nightshade-releases/releases/download/v" + version + "/" + name, "bytes": entry["bytes"], "sha256": entry["sha256"]})
    return {"formatVersion": 1, "kind": "nightshade.shade-update-catalog", "channel": "stable", "version": version, "minimumHubVersion": minimum, "platforms": records}


def sign(data, private_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = serialization.load_der_private_key(Path(private_path).read_bytes(), password=None)
    schema.require(isinstance(key, Ed25519PrivateKey), "Expected an Ed25519 private key")
    public = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    schema.require(public == base64.b64decode(PUBLIC_KEY), "Signing key does not match the native Hub's pinned publisher key")
    signature = key.sign(data); key.public_key().verify(signature, data)
    return base64.b64encode(signature) + b"\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installers", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--minimum-hub-version", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--signing-key", type=Path, help="Optional local DER key; omitted means unsigned review output only")
    args = parser.parse_args()
    schema.require(not args.output.exists(), "Choose a new catalog output directory")
    data = (json.dumps(catalog(args.installers, args.version, args.minimum_hub_version), indent=2) + "\n").encode("utf-8")
    signature = sign(data, args.signing_key) if args.signing_key else None
    args.output.mkdir(parents=True)
    (args.output / "shade-catalog.json").write_bytes(data)
    if signature is not None: (args.output / "shade-catalog.sig").write_bytes(signature)
    print("Native catalog prepared" + (" and signed" if signature else " for unsigned review") + "; no release was uploaded or published.")


if __name__ == "__main__":
    main()
