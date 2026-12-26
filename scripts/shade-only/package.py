#!/usr/bin/env python3
"""Native OS packaging of frozen Shade IR/binaries. Never builds private sources or publishes."""
import argparse
from pathlib import Path
import plistlib
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
import schema


def run(argv, log):
    with Path(log).open("ab") as output:
        subprocess.run([str(arg) for arg in argv], stdout=output, stderr=subprocess.STDOUT, check=True, timeout=300)


def app_paths(root, label, target):
    name = "Nightshade " + label
    if target == "macos-arm64":
        app = root / (name + ".app")
        return app, app / "Contents/MacOS" / name, app / "Contents/Resources"
    app = root / name
    return app, app / (name + (".exe" if target == "windows-x64" else "")), app / "resources"


def executable_icon(inputs, executable, verify=False):
    command = [inputs / "native/shade-desktop.exe", "--verify-executable-icon" if verify else "--set-executable-icon", executable, "--icon", inputs / "branding/nightshade.ico"]
    result = subprocess.run([str(p) for p in command], capture_output=True, text=True, timeout=30)
    schema.require(result.returncode == 0, "Windows application icon failed: " + result.stdout + result.stderr)


def prepare_player(inputs, resources, target, version):
    """Play has its own native process identity, separate from the Editor."""
    suffix = ".exe" if target == "windows-x64" else ""
    if target != "macos-arm64":
        launcher = resources / "bin" / ("nightshade-player" + suffix)
        shutil.copy2(inputs / ("native/shade-desktop" + suffix), launcher)
        launcher.chmod(0o755)
        if target == "windows-x64": executable_icon(inputs, launcher)
        return
    app = resources / "Nightshade Player.app"
    launcher = app / "Contents/MacOS/Nightshade Player"
    data = app / "Contents/Resources"
    launcher.parent.mkdir(parents=True); data.mkdir(parents=True)
    shutil.copy2(inputs / "native/shade-desktop", launcher); launcher.chmod(0o755)
    shutil.copy2(inputs / "programs/player.shadebin", data / "player.shadebin")
    shutil.copy2(inputs / "branding/nightshade.icns", data / "nightshade.icns")
    schema.json_write(data / "nightshade-app.json", {"formatVersion": 1, "program": "player.shadebin", "type": schema.PROGRAMS["player"], "resources": "."})
    info = {"CFBundleName": "Nightshade Player", "CFBundleExecutable": "Nightshade Player", "CFBundleIdentifier": "com.nightshade.player", "CFBundlePackageType": "APPL", "CFBundleShortVersionString": version.split("-", 1)[0], "CFBundleVersion": "1", "CFBundleIconFile": "nightshade.icns", "NSHighResolutionCapable": True}
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))


def assemble(inputs, suite, meta):
    target, version = meta["platform"], meta["version"]
    suffix = ".exe" if target == "windows-x64" else ""
    for label in ("Hub", "Editor"):
        app, launcher, resources = app_paths(suite, label, target)
        launcher.parent.mkdir(parents=True)
        resources.mkdir(parents=True)
        shutil.copy2(inputs / ("native/shade-desktop" + suffix), launcher)
        launcher.chmod(0o755)
        if target == "windows-x64": executable_icon(inputs, launcher)
        names = ["hub"] if label == "Hub" else ["editor", "player", "build-worker", "compiler"]
        for name in names:
            shutil.copy2(inputs / ("programs/" + name + ".shadebin"), resources / (name + ".shadebin"))
        schema.json_write(resources / "nightshade-app.json", {"formatVersion": 1, "program": label.lower() + ".shadebin", "type": schema.PROGRAMS[label.lower()], "resources": ".", "icon": "branding/hub.png"})
        schema.json_write(resources / "nightshade-version.json", {"version": version, "platform": target, "language": "shade"})
        if label == "Editor":
            (resources / "compiler-usage.txt").write_text(
                "Shade-authored compiler preview (native-0.1)\n\n"
                "compiler.shadebin is produced by two self-compilation generations.\n"
                "Play, Export and autocomplete use this Shade-authored compiler. Data previews and initial developer/packaging bootstraps still use the native compiler.\n\n"
                "Write a UTF-8 request JSON with sources: [{path: absolute source path, label: optional diagnostic filename}] and output: absolute artifact path.\n"
                "Use proper quoted JSON keys/strings. Create the output parent directory first.\n"
                "Launch this native Editor executable with:\n"
                "  --app <absolute resources/compiler.shadebin> --type shade.compiler.CompilerDriver\n"
                "  --project <absolute request.json> --user-data <isolated compiler state folder>\n"
                "  --headless --until-quit --fuel 100000000 --depth 512 --timeout-seconds 550\n\n"
                "The state folder's compiler-result.json reports success, diagnostics, types and output.\n"
                "Rejected compilation preserves previous output. The emitted IR runs without compiler/source files.\n"
                "No Java, Python or external language compiler is used by this frontend.\n", encoding="utf-8")
            (resources / "bin").mkdir()
            shutil.copy2(inputs / ("native/shade" + suffix), resources / "bin" / ("shade" + suffix))
            (resources / "bin" / ("shade" + suffix)).chmod(0o755)
            relative = "../MacOS/Nightshade Editor" if target == "macos-arm64" else "../Nightshade Editor" + suffix
            schema.json_write(resources / "nightshade-editor.json", {"formatVersion": 2, "application": "nightshade.editor", "language": "shade", "version": version, "launcher": relative, "app": "editor.shadebin", "targets": ["desktop", "website", "program"]})
            prepare_player(inputs, resources, target, version)
        if (inputs / "branding").is_dir():
            shutil.copytree(inputs / "branding", resources / "branding")
        shutil.copytree(inputs / "notices", resources / "notices")
        shutil.copy2(inputs / "notices/native-shade.txt", resources / "native-shade-notices.txt")
        if target == "macos-arm64":
            icon = inputs / "branding/nightshade.icns"
            schema.require(icon.is_file(), "The macOS application icon is required")
            shutil.copy2(icon, resources / "nightshade.icns")
            info = {"CFBundleName": "Nightshade " + label, "CFBundleExecutable": "Nightshade " + label, "CFBundleIdentifier": "com.nightshade." + label.lower(), "CFBundlePackageType": "APPL", "CFBundleShortVersionString": version.split("-", 1)[0], "CFBundleVersion": "1", "CFBundleIconFile": "nightshade.icns", "NSHighResolutionCapable": True}
            (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    return suite


def zip_tree(source, output):
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(source.rglob("*")):
            schema.require(not path.is_symlink(), "Application payload must contain ordinary files only")
            if path.is_file():
                archive.write(path, path.relative_to(source).as_posix())
    with zipfile.ZipFile(output) as archive:
        schema.require(archive.testzip() is None, "Generated suite archive failed CRC")


def package(archive, expected_sha, version, target, output):
    schema.require(schema.current_platform() == target, "Native packaging must run on the exact target OS and architecture")
    output = Path(output)
    schema.require(not output.exists(), "Choose a new package output directory")
    output.mkdir(parents=True)
    evidence = output / "evidence"
    installers = output / "installers"
    evidence.mkdir()
    installers.mkdir()
    with tempfile.TemporaryDirectory(prefix="nightshade-shade-package-") as temporary:
        stage = Path(temporary)
        inputs = stage / "inputs"
        schema.extract(archive, inputs, expected_sha)
        meta = schema.validate_inputs(inputs, target, version)
        suite = assemble(inputs, stage / "suite", meta)
        if target == "macos-arm64":
            # Resources is a data directory for codesign. A deep signature on
            # the outer bundle alone does not seal the embedded Player app.
            _, _, resources = app_paths(suite, "Editor", target)
            player = resources / "Nightshade Player.app"
            run(["/usr/bin/codesign", "--force", "--sign", "-", player], evidence / "signing.log")
            for label in ("Hub", "Editor"):
                app, _, _ = app_paths(suite, label, target)
                run(["/usr/bin/codesign", "--force", "--deep", "--sign", "-", app], evidence / "signing.log")
                run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], evidence / "signing.log")
            run(["/usr/bin/codesign", "--verify", "--deep", "--strict", player], evidence / "signing.log")
        payload = []
        for path in sorted(suite.rglob("*")):
            if path.is_file():
                payload.append({"path": path.relative_to(suite).as_posix(), "bytes": path.stat().st_size, "sha256": schema.digest(path)})
        schema.json_write(evidence / "core-payload.json", {"formatVersion": 1, "files": payload})
        prefix = "Nightshade-" + version + "-" + target
        zip_tree(suite, installers / (prefix + ".zip"))
        if target == "macos-arm64":
            run(["/usr/bin/hdiutil", "create", "-volname", "Nightshade " + version, "-srcfolder", suite, "-format", "UDZO", "-ov", installers / (prefix + ".dmg")], evidence / "dmg.log")
            run(["/usr/bin/hdiutil", "verify", installers / (prefix + ".dmg")], evidence / "dmg.log")
        if target == "linux-x64":
            with tarfile.open(installers / (prefix + ".tar.gz"), "w:gz") as archive_tar:
                for child in sorted(suite.iterdir()):
                    archive_tar.add(child, arcname=child.name, recursive=True)
        for provider in (inputs / "providers").glob("*.nslanguage"):
            shutil.copy2(provider, installers / provider.name)
        artifacts = [{"name": path.name, "bytes": path.stat().st_size, "sha256": schema.digest(path), "role": "optional-provider" if path.suffix == ".nslanguage" else "suite"} for path in sorted(installers.iterdir()) if path.is_file()]
        manifest = {"formatVersion": 1, "kind": "nightshade.shade-release", "version": version, "platform": target, "inputSha256": expected_sha, "coreLanguage": "shade", "nativeBootstrap": "rust", "javaRequiredByCore": False, "providersInstalledByDefault": [], "signing": "ad-hoc" if target == "macos-arm64" else "unsigned", "files": artifacts, "corePayload": payload}
        manifest_path = installers / (prefix + "-manifest.json")
        schema.json_write(manifest_path, manifest)
        checksums = [entry["sha256"] + "  " + entry["name"] for entry in artifacts]
        checksums.append(schema.digest(manifest_path) + "  " + manifest_path.name)
        (installers / (prefix + "-SHA256SUMS.txt")).write_text("\n".join(checksums) + "\n", encoding="utf-8")
        schema.json_write(evidence / "package-receipt.json", {"formatVersion": 1, "version": version, "platform": target, "actualPlatform": schema.current_platform(), "inputSha256": expected_sha, "manifestSha256": schema.digest(manifest_path), "packageIntegrityPassed": True, "nativeApplicationsVerified": False, "published": False})
    return manifest_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--platform", choices=schema.PLATFORMS, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(package(args.inputs, args.sha256, schema.version(args.version), args.platform, args.output))


if __name__ == "__main__":
    main()
