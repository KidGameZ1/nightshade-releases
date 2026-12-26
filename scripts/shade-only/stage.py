#!/usr/bin/env python3
"""Freeze explicitly selected compiled outputs; the full source checkout stays local."""
import argparse
from pathlib import Path
import shutil
import tempfile
import zipfile
import schema


def stage(args):
    schema.version(args.version)
    schema.require(not args.output.exists(), "Refusing to replace a frozen input archive")
    schema.validate_triangle(args.qa / Path(schema.TRIANGLE_FIXTURE).relative_to("qa"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="nightshade-shade-inputs-") as temporary:
        root = Path(temporary)
        suffix = ".exe" if args.platform == "windows-x64" else ""
        selection = [(args.programs / (name + ".shadebin"), "programs/" + name + ".shadebin") for name in schema.PROGRAMS]
        selection += [(args.native / (name + suffix), "native/" + name + suffix) for name in ("shade", "shade-desktop")]
        selection += [(path, "branding/" + path.name) for path in args.branding.iterdir() if path.is_file() and schema.allowed_input_path("branding/" + path.name, args.platform)]
        selection += [(path, "notices/" + path.name) for path in args.notices.iterdir() if path.is_file() and schema.allowed_input_path("notices/" + path.name, args.platform)]
        selection += [(path, "qa/" + path.relative_to(args.qa).as_posix()) for path in args.qa.rglob("*") if path.is_file() or path.is_symlink()]
        selection += [(path, "providers/" + path.name) for path in args.providers.glob("*-" + args.platform + ".nslanguage")]
        inventory = []
        for source, name in selection:
            role = schema.allowed_input_path(name, args.platform)
            schema.require(role is not None, "Refusing non-allowlisted core source or payload: " + name)
            schema.require(source.is_file() and not source.is_symlink(), "Input must be an ordinary frozen file: " + str(source))
            destination = root / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            inventory.append({"path": name, "role": role, "bytes": destination.stat().st_size, "sha256": schema.digest(destination)})
        meta = {"formatVersion": 1, "kind": "nightshade.shade-release-inputs", "version": args.version, "platform": args.platform, "files": sorted(inventory, key=lambda value: value["path"])}
        schema.json_write(root / "input-manifest.json", meta)
        schema.validate_inputs(root, args.platform, args.version)
        temporary_zip = args.output.with_name(args.output.name + ".tmp")
        schema.require(not temporary_zip.exists(), "Previous staging file exists")
        with zipfile.ZipFile(temporary_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(root).as_posix())
        with zipfile.ZipFile(temporary_zip) as archive:
            schema.require(archive.testzip() is None, "Frozen input archive failed integrity verification")
        temporary_zip.replace(args.output)
        schema.json_write(args.output.with_name(args.output.name + ".inventory.json"), meta)
        checksum = schema.digest(args.output)
        args.output.with_name(args.output.name + ".sha256").write_text(checksum + "  " + args.output.name + "\n")
        return checksum


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--platform", choices=schema.PLATFORMS, required=True)
    for name in ("programs", "native", "qa", "branding", "notices", "providers", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    print(stage(parser.parse_args()))


if __name__ == "__main__":
    main()
