#!/usr/bin/env python3
"""Binary-only CI entry point. Downloads draft inputs; never uploads/promotes releases."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import schema
import providers


def fetch(repository, tag, name, destination):
    schema.relative(name)
    subprocess.run(["gh", "release", "download", tag, "--repo", repository, "--pattern", name, "--dir", str(destination)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("package", "verify", "package-and-verify"), required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--platform", choices=schema.PLATFORMS, required=True)
    parser.add_argument("--repository", required=True)
    args = parser.parse_args()
    schema.version(args.version)
    schema.require(schema.current_platform() == args.platform, "Runner machine architecture does not match the requested target")
    hashes = json.loads(os.environ["NIGHTSHADE_INPUT_HASHES"])
    expected = hashes.get(args.platform, "")
    schema.require(isinstance(expected, str) and len(expected) == 64, "Expected platform input SHA-256 is required")
    downloads = Path("downloads").resolve()
    downloads.mkdir(exist_ok=True)
    archive = "Nightshade-" + args.version + "-" + args.platform + "-shade-inputs.zip"
    fetch(args.repository, "v" + args.version, archive, downloads)
    scripts = Path(__file__).resolve().parent
    common = ["--inputs", str(downloads / archive), "--sha256", expected, "--version", args.version, "--platform", args.platform]
    if args.phase in {"package", "package-and-verify"}:
        subprocess.run([sys.executable, str(scripts / "package.py"), *common, "--output", "output"], check=True)
        if args.phase == "package": return
    installers = Path("output/installers").resolve()
    if args.phase == "verify":
        installers = downloads
        manifest_name = "Nightshade-" + args.version + "-" + args.platform + "-manifest.json"
        fetch(args.repository, "v" + args.version, manifest_name, downloads)
        manifest = schema.json_read(downloads / manifest_name)
        for entry in manifest["files"]:
            fetch(args.repository, "v" + args.version, entry["name"], downloads)
        fetch(args.repository, "v" + args.version, "Nightshade-" + args.version + "-" + args.platform + "-SHA256SUMS.txt", downloads)
    if os.name=="nt":providers.windows_compilers()
    cxx = shutil.which("clang++")
    dotnet = shutil.which("dotnet")
    schema.require(cxx is not None and dotnet is not None, "Optional provider verification requires a C++20 compiler and .NET 9 SDK")
    subprocess.run([sys.executable, str(scripts / "verify.py"), *common, "--installers", str(installers), "--output", "output/evidence/native", "--cxx-directory", str(Path(cxx).resolve().parent), "--dotnet-directory", str(Path(dotnet).resolve().parent)], check=True)
    native = schema.json_read(Path("output/evidence/native/native-verification.json"))
    schema.require(native.get("passed") is True and native.get("inputSha256") == expected and native.get("actualPlatform") == args.platform, "Native verification receipt does not match this job")
    schema.json_write(Path("output/evidence/ci-provenance.json"), {"formatVersion": 1, "version": args.version, "platform": args.platform, "inputSha256": expected, "manifestSha256": native["manifestSha256"], "runId": os.environ.get("GITHUB_RUN_ID"), "runAttempt": os.environ.get("GITHUB_RUN_ATTEMPT"), "commit": os.environ.get("GITHUB_SHA"), "workflowSha": os.environ.get("GITHUB_WORKFLOW_SHA"), "repository": os.environ.get("GITHUB_REPOSITORY"), "phase": args.phase, "published": False})


if __name__ == "__main__":
    main()
