#!/usr/bin/env python3
"""Verify exact packaged bytes on their native architecture; no publication operation exists."""
import argparse
import hashlib
import math
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import struct
import tempfile
import time
import zipfile
import zlib
import schema
import package
import export_locks


def run(argv, cwd, log, timeout, environment=None):
    try:
        with Path(log).open("wb") as output:
            subprocess.run([str(arg) for arg in argv], cwd=cwd, env=environment, stdout=output, stderr=subprocess.STDOUT, check=True, timeout=timeout)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        with Path(log).open("rb") as output:
            output.seek(max(0, output.seek(0, 2) - 12000))
            print("Native command diagnostics:\n" + output.read().decode("utf-8", errors="replace"), flush=True)
        raise


def report_passed(path, mode, frames=30):
    value = schema.json_read(path)
    schema.require(value.get("error") is None, "Native application reported an error: " + str(value.get("error")))
    if mode == "test":
        schema.require(value["passed"] is True, "Compiled native check did not pass")
        schema.require(isinstance(value.get("tests"), list) and len(value["tests"]) > 0 and all(test.get("passed") is True for test in value["tests"]), "Compiled test type ran no successful checks")
    elif mode == "visual":
        schema.require(value.get("passed") is True and value.get("stopped") is True and value.get("frames", 0) >= frames and value.get("fields", {}).get("passed") is True, "Native Editor visual fixture did not finish")
    elif mode == "gpu":
        schema.require(value.get("passed") is True and value.get("stopped") is True and value.get("frames", 0) >= frames, "Native shader window did not finish its bounded render run")
        schema.require(value.get("fields", {}).get("checked") is True, "Native shader compiler check did not execute")
    else:
        schema.require(value.get("fields", {}).get("passed") is True, "Compiled lifecycle check did not report completion")
    return value


def export_reliability_evidence(folder, target):
    receipt = schema.json_read(Path(folder) / "export-reliability-verification.json")
    schema.require(receipt.get("passed") is True and receipt.get("platform") == target, "Export reliability did not complete on the native target")
    schema.require(receipt.get("unitChecks") == 8 and receipt.get("workerChecks") == 2, "Export conflict/cancellation or real worker cleanup checks did not run")
    expected = 4 if target == "windows-x64" else 0
    schema.require(receipt.get("windowsLockChecks") == expected, "Required Windows directory-lock checks did not execute")
    if expected:
        schema.require(receipt.get("framesWhileLocked", 0) > 10, "Export blocked application updates during the native lock")
    return receipt


def installation_reliability_evidence(folder, target):
    receipt = schema.json_read(Path(folder) / "installation-reliability-verification.json")
    schema.require(receipt.get("passed") is True and receipt.get("platform") == target, "Installation reliability did not finish on the native target")
    schema.require(receipt.get("unitChecks") == 10 and receipt.get("workerChecks") == 1 and receipt.get("waitingStatusObserved") is True, "Installation preservation, scheduling, cancellation or Hub waiting status was not exercised")
    expected = 4 if target == "windows-x64" else 0
    schema.require(receipt.get("windowsLockChecks") == expected, "Required native Windows installation lock cases did not execute")
    if expected:
        schema.require(receipt.get("framesWhileLocked", 0) > 10, "Installation retries blocked updates")
    return receipt


def check_command(check, editor, inputs, project, resources, folder):
    command = [editor, "--app", inputs / check["program"], "--type", check["type"], "--project", project, "--resources", resources, "--user-data", folder, "--report", folder / "host-report.json"]
    if check["mode"] in {"gpu", "visual"}:
        command += ["--frames", str(check["frames"]), "--screenshot", folder / "shader-window.png", "--timeout-seconds", str(check["timeoutSeconds"])]
    else:
        command += ["--headless"]
        command += ["--test"] if check["mode"] == "test" else ["--until-quit", "--timeout-seconds", str(check["timeoutSeconds"])]
    return command


def png_pixels(path):
    """Decode the host's noninterlaced RGB/RGBA PNG without a runner dependency."""
    data = Path(path).read_bytes()
    schema.require(len(data) <= 64 * 1024**2 and data[:8] == b"\x89PNG\r\n\x1a\n", "Invalid native shader screenshot")
    offset = 8; packed = bytearray(); header = None; ended = False
    while offset < len(data):
        schema.require(offset + 12 <= len(data), "Truncated screenshot PNG chunk")
        size = struct.unpack_from(">I", data, offset)[0]; kind = data[offset + 4:offset + 8]; end = offset + 12 + size
        schema.require(end <= len(data), "Truncated screenshot PNG payload")
        payload = data[offset + 8:end - 4]
        schema.require(zlib.crc32(kind + payload) & 0xffffffff == struct.unpack_from(">I", data, end - 4)[0], "Screenshot PNG checksum differs")
        if kind == b"IHDR":
            schema.require(header is None and offset == 8 and len(payload) == 13, "Invalid screenshot PNG header")
            header = struct.unpack(">IIBBBBB", payload)
        elif kind == b"IDAT": packed.extend(payload)
        elif kind == b"IEND":
            schema.require(size == 0 and end == len(data), "Invalid screenshot PNG ending")
            ended = True
        offset = end
    schema.require(header is not None and ended, "Incomplete screenshot PNG")
    width, height, depth, color, compression, filtering, interlace = header
    schema.require(0 < width <= 8192 and 0 < height <= 8192 and width * height <= 16777216 and depth == 8 and color in (2, 6) and compression == filtering == interlace == 0, "Unsupported native screenshot encoding")
    channels = 3 if color == 2 else 4; stride = width * channels; expected = height * (stride + 1)
    inflater = zlib.decompressobj(); decoded = inflater.decompress(packed, expected + 1)
    schema.require(len(decoded) == expected and inflater.eof and not inflater.unused_data, "Invalid screenshot pixel data")
    rows = []; previous = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1); method = decoded[start]; row = bytearray(decoded[start + 1:start + 1 + stride])
        schema.require(method in range(5), "Unsupported screenshot PNG row filter")
        for x in range(stride):
            left = row[x - channels] if x >= channels else 0; up = previous[x]; corner = previous[x - channels] if x >= channels else 0
            predictor = 0
            if method == 1: predictor = left
            elif method == 2: predictor = up
            elif method == 3: predictor = (left + up) // 2
            elif method == 4:
                estimate = left + up - corner; distances = (abs(estimate - left), abs(estimate - up), abs(estimate - corner))
                predictor = (left, up, corner)[distances.index(min(distances))]
            row[x] = (row[x] + predictor) & 255
        rows.append(row); previous = row
    return width, height, channels, rows


def ui_export_values(value):
    schema.require(value.get("passed") is True and value.get("frames") == 6, "Relocated UI game did not finish six input frames")
    ui = value.get("gameplay", {}).get("ui", {})
    expected = {"label": ("text", "Volume changed"), "volume": ("value", .75), "other": ("value", .75), "music": ("checked", True), "nickname": ("text", "Nova Ω")}
    for identity, (field, expected_value) in expected.items():
        schema.require(ui.get(identity, {}).get(field) == expected_value, "Relocated UI state differs: " + identity + "." + field)
    menu = [item for item in value.get("behaviors", []) if item.get("type") == "Menu"]
    schema.require(len(menu) == 1 and menu[0].get("fields", {}).get("clicks") == 1 and menu[0]["fields"].get("worldClicks") == 0, "UI click delivery or gameplay input consumption differs")


def ui_pixels(path):
    width, height, channels, rows = png_pixels(path)
    schema.require(width >= 640 and height >= 400, "UI export window is too small")
    scale = min(width / 400, height / 300)
    ox = (width - 400 * scale) / 2; oy = (height - 300 * scale) / 2
    samples = []
    for name, x, y, rgb in (("renamed image asset", 50, 240, (40, 190, 130)), ("canvas panel", 300, 270, (28, 26, 36)), ("independent slider accent", 250, 120, (150, 82, 209))):
        px = round(ox + x * scale); py = round(oy + y * scale)
        values = [tuple(rows[py + dy][(px + dx) * channels:(px + dx) * channels + 3]) for dy in (-1, 0, 1) for dx in (-1, 0, 1)]
        schema.require(all(max(abs(a-b) for a,b in zip(v,rgb)) <= 3 for v in values), "UI rendered pixels differ for " + name + ": " + str(values))
        samples.append({"property":name,"expectedRgb":rgb,"actualRgb":values[4],"x":px,"y":py})
    return {"passed":True,"samples":samples,"screenshotSha256":schema.digest(path)}


def shader_pixels(path):
    width, height, channels, rows = png_pixels(path)
    schema.require(width >= 640 and height >= 400, "Shader verification window is too small")
    results = []
    for i, (label, expected) in enumerate((("GLSL initializer default", (64, 64, 64)), ("explicit zero override", (0, 0, 0)), ("graph default", (140, 51, 230)), ("graph override", (38, 204, 89)))):
        x = round((140 + i * 230) * width / 1100); y = round(510 * height / 700)
        samples = [tuple(rows[y + dy][(x + dx) * channels:(x + dx) * channels + 3]) for dy in (-2, 0, 2) for dx in (-2, 0, 2)]
        schema.require(all(max(abs(a - b) for a, b in zip(actual, expected)) <= 3 for actual in samples), "Rendered shader pixels differ for " + label + ": " + str(samples))
        results.append({"property": label, "expectedRgb": expected, "sampleRgb": samples[4], "x": x, "y": y})
    return {"passed": True, "width": width, "height": height, "samples": results, "screenshotSha256": schema.digest(path)}


def shader_evidence(folder, report):
    schema.require(report.get("type") == schema.NATIVE_FEATURE_CHECKS["shader-gpu"]["type"], "Wrong shader verification type ran")
    roots = list(folder.glob("shader-gpu-*/shader-verification.json"))
    schema.require(len(roots) == 1, "Missing or ambiguous native shader diagnostic receipt")
    diagnostic = schema.json_read(roots[0])
    schema.require(diagnostic.get("passed") is True and "missingValue" in diagnostic.get("driverDiagnostic", ""), "Invalid GLSL did not produce the expected driver diagnostic")
    evidence = shader_pixels(folder / "shader-window.png")
    evidence["driverDiagnostic"] = diagnostic["driverDiagnostic"]
    schema.json_write(folder / "shader-pixels-verification.json", evidence)


def shader_export_pixels(path, viewport):
    width, height, channels, rows = png_pixels(path)
    # ShaderExportVerification places three sprites in logical window units.
    # Read the viewport from the same frame as the screenshot, even when maximized.
    schema.require(isinstance(viewport, dict), "Missing shader game viewport")
    w, h = viewport.get("width"), viewport.get("height")
    schema.require(all(type(v) in (float, int) and math.isfinite(v) for v in (w, h))
                   and w >= 1000 and h >= 420 and width >= 1000 and height >= 420,
                   "Shader export window is too small or invalid")
    sx, sy = width / w, height / h
    schema.require(math.isclose(sx, sy, rel_tol=0.005), "Shader viewport and screenshot aspect ratios differ")
    samples = []
    for center, label, rgb in ((200, "Shade", (204, 77, 51)), (550, "NSFlow", (38, 204, 89)), (900, "Material", (64, 115, 217))):
        x, y = round(center * sx), round(310 * sy)
        schema.require(2 <= x < width-2 and 2 <= y < height-2, "Shader sample outside screenshot")
        values = [tuple(rows[y + dy][(x + dx) * channels:(x + dx) * channels + 3]) for dx in (-2, 0, 2) for dy in (-2, 0, 2)]
        schema.require(all(max(abs(a - b) for a, b in zip(value, rgb)) <= 3 for value in values),
                       f"Relocated exported shader differs for {label} at ({x}, {y}): {values}")
        samples.append({"source": label, "expectedRgb": rgb, "actualRgb": values[4], "x": x, "y": y})
    return {"passed": True, "width": width, "height": height, "viewport": viewport,
            "samples": samples, "screenshotSha256": schema.digest(path)}


def lighting_pixels(path, exported=False):
    width, height, channels, rows = png_pixels(path)
    schema.require(width >= 640 and height >= 400, "Lighting verification window is too small")
    targets = []
    if exported:
        targets.append((width // 2, height // 2, "Shade and Flow light contributions", (51, 26, 0)))
    else:
        for index, (label, rgb) in enumerate((("directional", (102, 0, 0)), ("point falloff", (0, 64, 0)), ("spot cone", (0, 0, 64)), ("outside spot cone", (0, 0, 0)), ("sixteen lights", (102, 102, 102)), ("disabled light", (0, 0, 0)))):
            x = round((index % 3 + .5) * width / 3)
            targets.append((x, round((index // 3 + .5) * height / 2), label, rgb))
            targets.append((x, round((index // 3 + 1) * height / 2 - 10 * height / 700), label + " unlit HUD", (51, 178, 229)))
    samples = []
    for x, y, label, expected in targets:
        values = [tuple(rows[y + dy][(x + dx) * channels:(x + dx) * channels + 3]) for dy in (-1, 0, 1) for dx in (-1, 0, 1)]
        schema.require(all(max(abs(a - b) for a, b in zip(value, expected)) <= 3 for value in values), "Rendered lighting differs for " + label + ": " + str(values))
        samples.append({"property": label, "expectedRgb": expected, "actualRgb": values[4]})
    return {"passed": True, "samples": samples, "screenshotSha256": schema.digest(path)}


def shadow_pixels(path, group=0, exported=False):
    width,height,channels,rows=png_pixels(path)
    schema.require(width>=640 and height>=400, "Shadow verification window is too small")
    expected = ((26,185,26,122,26,122), (185,185,185,185,185,105), (26,26,26,26,26,26))[group]
    labels = (("directional shadow","directional disabled","point shadow","point disabled","spot shadow","spot disabled"), ("casting disabled","receiving disabled","alpha cutoff","moving caster","vertex deformation","half strength"), ("point -Z","point -X","point +Z","point +X","point +Y","point -Y"))[group]
    samples=[]
    count=1 if exported else 6
    for i in range(count):
        x=round(width/2) if exported else round((i%3+.5)*width/3)
        y=round(height/2) if exported else round((i//3+.5)*height/2)
        value=26 if exported else expected[i]
        pixels=[tuple(rows[y+dy][(x+dx)*channels:(x+dx)*channels+3]) for dy in (-1,0,1) for dx in (-1,0,1)]
        schema.require(all(all(abs(c-value)<=3 for c in rgb) for rgb in pixels), "Shadow pixels differ for "+labels[i]+": "+str(pixels))
        samples.append({"property":labels[i],"expectedRgb":[value]*3,"actualRgb":pixels[4]})
        if not exported:
            hud_y=round((i//3+1)*height/2-10*height/700)
            rgb=tuple(rows[hud_y][x*channels:x*channels+3])
            schema.require(max(abs(a-b) for a,b in zip(rgb,(51,178,229)))<=3,"Shadows affected HUD: "+str(rgb))
    if group==1 and not exported:
        row=rows[round(height*.75)]
        edge=[tuple(row[x*channels:x*channels+3]) for x in range(round(width*(2+.40)/3),round(width*(2+.60)/3))]
        schema.require(any(110<rgb[0]<180 and max(rgb)-min(rgb)<=1 for rgb in edge),"Soft shadow edge has no filtered intermediate pixels")
    return {"passed":True,"samples":samples,"screenshotSha256":schema.digest(path)}


def payload_inventory(suite, inventory):
    listed = schema.inventory(inventory)
    actual = {path.relative_to(suite).as_posix() for path in suite.rglob("*") if path.is_file() or path.is_symlink()}
    schema.require(actual == set(listed), "Relocated core payload inventory differs")
    forbidden = {".jar", ".class", ".java", ".py", ".pyc", ".cs", ".lua", ".cpp", ".rs", ".shade", ".nslanguage"}
    for name, item in listed.items():
        path = suite / name
        schema.require(not path.is_symlink() and path.stat().st_size == item["bytes"] and schema.digest(path) == item["sha256"], "Core payload differs: " + name)
        schema.require(path.suffix.lower() not in forbidden, "Core application contains source, optional language runtime or provider package: " + name)
        schema.require(path.name.lower() not in {"java", "java.exe", "python", "python.exe", "dotnet", "dotnet.exe", "jvm.dll", "libjvm.dylib", "libjvm.so"}, "Optional runtime installed in core: " + name)


def unsigned_macos_digest(path):
    # Signing changes Mach-O signature bytes and bundle identifiers. Compare
    # disposable unsigned copies; never alter the verified packaged application.
    with tempfile.TemporaryDirectory(prefix="nightshade-native-identity-") as temporary:
        copy=Path(temporary)/"native";shutil.copy2(path,copy)
        result=subprocess.run(["/usr/bin/codesign","--remove-signature",copy],capture_output=True,text=True)
        schema.require(result.returncode==0 or "not signed" in result.stderr,"Could not normalize the Mach-O signature for provenance verification")
        data=bytearray(copy.read_bytes())
        schema.require(len(data)>=32 and data[:4]==b"\xcf\xfa\xed\xfe","Expected a 64-bit little-endian Mach-O executable")
        count=struct.unpack_from("<I",data,16)[0];offset=32
        for _ in range(count):
            schema.require(offset+8<=len(data),"Invalid Mach-O load command")
            command,size=struct.unpack_from("<II",data,offset)
            schema.require(size>=8 and offset+size<=len(data),"Invalid Mach-O command size")
            if command==0x19 and size>=72 and bytes(data[offset+8:offset+24]).rstrip(b"\0")==b"__LINKEDIT":
                # codesign leaves its former signature allocation in this one
                # virtual-size field. Restore the size of unsigned link data.
                file_size=struct.unpack_from("<Q",data,offset+48)[0]
                struct.pack_into("<Q",data,offset+32,(file_size+16383)&~16383)
            offset+=size
        return hashlib.sha256(data).hexdigest()


def frozen_payload(suite, inputs, target):
    suffix=".exe" if target=="windows-x64" else ""
    native_digest=unsigned_macos_digest if target=="macos-arm64" else schema.digest
    desktop=native_digest(inputs/("native/shade-desktop"+suffix))
    if target == "windows-x64":
        # Reapply only the declared ICO to a disposable frozen binary. Exact-byte
        # equality then checks every machine-code/data byte as well as resources.
        with tempfile.TemporaryDirectory(prefix="nightshade-icon-identity-") as temporary:
            expected = Path(temporary) / "expected.exe"
            shutil.copy2(inputs / "native/shade-desktop.exe", expected)
            package.executable_icon(inputs, expected)
            package.executable_icon(inputs, expected, verify=True)
            desktop = schema.digest(expected)
    for label in ("Hub","Editor"):
        _,launcher,resources=package.app_paths(suite,label,target)
        schema.require(native_digest(launcher)==desktop,"Packaged desktop executable differs from the frozen native input")
        entry = schema.json_read(resources / "nightshade-app.json")
        schema.require(entry.get("icon") == "branding/hub.png", "Application window icon is not configured")
        if target == "windows-x64": package.executable_icon(inputs, launcher, verify=True)
        if target == "macos-arm64":
            import plistlib
            info = plistlib.loads((launcher.parent.parent / "Info.plist").read_bytes())
            schema.require(info.get("CFBundleIconFile") == "nightshade.icns" and schema.digest(resources / "nightshade.icns") == schema.digest(inputs / "branding/nightshade.icns"), "Application bundle icon differs from the supplied ICNS")
        names=["hub"] if label=="Hub" else ["editor","player","build-worker","compiler"]
        for name in names:
            schema.require(schema.digest(resources/(name+".shadebin"))==schema.digest(inputs/("programs/"+name+".shadebin")),"Packaged compiled program differs from frozen input: "+name)
        if label == "Hub":
            types = schema.json_read(resources / "hub.shadebin")["types"]
            schema.require("nightshade.hub.WorkspaceTemplates" in types, "Missing compiled workspace templates")
        if label == "Editor":
            metadata = schema.json_read(resources / "nightshade-editor.json")
            schema.require(metadata.get("targets") == ["desktop", "website", "program"], "Editor workspace targets are missing")
            types = schema.json_read(resources / "editor.shadebin")["types"]
            for workspace_type in ("examples.workspace.Workspace", "examples.workspace.WebBuild"):
                schema.require(workspace_type in types, "Missing workspace implementation: " + workspace_type)
        for folder in ("branding","notices"):
            for source in (inputs/folder).rglob("*"):
                if source.is_file():schema.require(schema.digest(resources/folder/source.relative_to(inputs/folder))==schema.digest(source),"Packaged resource differs from frozen input")
        if label=="Editor":
            schema.require(native_digest(resources/"bin"/("shade"+suffix))==native_digest(inputs/("native/shade"+suffix)),"Packaged compiler differs from frozen input")
            player = resources / "bin" / ("nightshade-player" + suffix)
            if target == "macos-arm64":
                player = resources / "Nightshade Player.app/Contents/MacOS/Nightshade Player"
                schema.require(schema.digest(resources / "Nightshade Player.app/Contents/Resources/player.shadebin") == schema.digest(inputs / "programs/player.shadebin"), "Bundled Play program differs from frozen input")
            schema.require(native_digest(player) == desktop, "Bundled Play executable differs from frozen input")
            if target == "windows-x64": package.executable_icon(inputs, player, verify=True)


def plugin_fixture(root, providers, version, cxx, dotnet):
    project = root / "Five Optional Languages"
    (project / "plugins").mkdir(parents=True)
    (project / "assets").mkdir()
    (project / "scenes").mkdir()
    (project / ".nightshade").mkdir()
    entities = []
    extensions = {"java": ".java", "python": ".py", "cpp": ".hpp", "csharp": ".cs", "lua": ".lua"}
    for n, language in enumerate(schema.LANGUAGES):
        installed = project / "plugins" / ("com.nightshade.language." + language)
        schema.extract(providers[language], installed)
        source = project / "assets" / language / ("Spin" + extensions[language])
        source.parent.mkdir()
        shutil.copy2(installed / "examples" / source.name, source)
        identity = f"30000000-0000-4000-8000-{n+1:012d}"
        field = f"40000000-0000-4000-8000-{n+1:012d}"
        Path(str(source) + ".nsmeta").write_text(identity + "\n")
        schema.json_write(Path(str(source) + ".nstype"), {"formatVersion": 1, "sourceAssetId": identity, "schemas": {"Spin": {"fields": [{"id": field, "name": "speed"}]}}})
        for j, speed in enumerate((90, -45)):
            number = n * 2 + j + 1
            entities.append({"id": f"10000000-0000-4000-8000-{number:012d}", "name": language + " " + str(speed), "kind": "cube", "visible": True, "transform": {"position": {"x": n * 2, "y": j * 2, "z": 0}, "rotation": {"x": 0, "y": 0, "z": 0}, "scale": {"x": 1, "y": 1, "z": 1}}, "color": {"r": .5, "g": .2, "b": .8, "a": 1}, "behaviors": [{"id": f"20000000-0000-4000-8000-{number:012d}", "assetId": identity, "overrides": {field: speed}}]})
    schema.json_write(project / "project.nshade", {"formatVersion": 1, "id": "native-release-qa", "name": "Optional Languages QA", "editorVersion": version, "dimension": "3D", "runtimeTarget": "shade-native", "startScene": "scenes/Main.nsscene", "defaultSourceLanguage": "shade", "shadeLanguageVersion": "native-0.1"})
    schema.json_write(project / "scenes/Main.nsscene", {"formatVersion": 1, "id": "native-release-scene", "name": "Five optional languages", "dimension": "3D", "entities": entities})
    schema.json_write(project / ".nightshade/language-toolchains.json", {"formatVersion": 1, "toolchains": {"com.nightshade.language.cpp": str(cxx), "com.nightshade.language.csharp": str(dotnet)}})
    return project


def clean_environment():
    environment = {key: value for key, value in os.environ.items() if key not in {"JAVA_HOME", "PYTHONHOME", "PYTHONPATH", "DOTNET_ROOT", "DOTNET_ROOT_X64", "DOTNET_ROOT_ARM64"}}
    environment["PATH"] = ""
    return environment


def retain_failure(output, error):
    """Keep bounded diagnostics in CI artifacts without uploading project payloads."""
    output = Path(output)
    location = output / "work-location.json"
    if not location.is_file(): return
    work = Path(schema.json_read(location)["directory"])
    retained = output / "failure"
    retained.mkdir(exist_ok=True)
    remaining = 64 * 1024**2
    names = {"run.log", "empty-path.log", "host-report.json", "game-report.json", "shader-window.png", "shader-export-window.png", "lighting-export-window.png", "lighting-export-window.json", "shadow-export-window.png", "shadow-export-window.json"}
    copied = []
    for path in sorted(work.rglob("*")):
        if path.is_symlink() or not path.is_file(): continue
        if path.name not in names and not path.name.endswith("verification.json"): continue
        size = path.stat().st_size
        if size > min(remaining, 16 * 1024**2): continue
        relative = path.relative_to(work)
        destination = retained / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
        remaining -= size
        copied.append(relative.as_posix())
    schema.json_write(retained / "failure.json", {"passed": False, "error": str(error), "diagnostics": copied})


def remove_owned_work(folder):
    """Release only caller-owned QA staging after Windows finishes deferred file closes."""
    folder = Path(folder)
    def remove():
        if folder.exists():
            shutil.rmtree(folder)
    export_locks.retry_windows_io(remove, timeout=5.0)


def retain_completed_check(folder, output):
    """Retain compact receipts before releasing this invocation's successful test files."""
    folder, output = Path(folder), Path(output)
    schema.require(not output.resolve().is_relative_to(folder.resolve()), "Evidence must live outside the disposable check directory")
    retained = output / folder.name
    retained.mkdir(parents=True)
    for path in folder.rglob("*"):
        if not path.is_file() or path.is_symlink(): continue
        if path.name in {"character-export-window.png", "character-export-window.json", "character-window.log", "physics-export-window.png", "physics-export-window.json", "physics-window.log", "ui-export-window.png", "ui-export-window.json", "ui-window.log", "extension-export-window.png", "extension-export-window.json", "extension-window.log", "host-report.json", "run.log", "empty-path.log", "animation-window.log", "animation-export-window.png", "animation-export-window.json", "controller-window.log", "controller-export-window.png", "controller-export-window.json", "game-report.json", "exported-payload-inventory.json", "shader-window.png", "shader-export-window.png", "shader-export-window.json", "lighting-export-window.png", "lighting-export-window.json", "shadow-export-window.png", "shadow-export-window.json"} or path.name.endswith("verification.json"):
            schema.require(path.stat().st_size <= 16 * 1024**2, "Verification evidence file is unexpectedly large")
            destination = retained / path.relative_to(folder)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
    remove_owned_work(folder)


def prepare_fixture_resources(resources, input_root, destination):
    """Place only known public resources beside a disposable copy of the Editor data."""
    triangle = input_root / schema.TRIANGLE_FIXTURE
    schema.validate_triangle(triangle)
    shutil.copytree(resources, destination)
    fixtures = destination / "verification/fixtures"
    fixtures.mkdir(parents=True)
    shutil.copy2(input_root / "qa/fixtures/MovementData.nsflow", fixtures / "MovementData.nsflow")
    shutil.copy2(triangle, fixtures / "triangle.glb")
    schema.validate_triangle(fixtures / "triangle.glb")
    return destination


def verify_render_tests(check, input_root, report):
    expected = schema.render_test_cases(check, schema.json_read(input_root / check["program"]))
    tests = report["tests"]
    schema.require(all(test.get("type") == check["type"] for test in tests)
                   and sorted(test.get("name", "") for test in tests) == expected,
                   "Native test evidence omitted, duplicated or substituted methods: " + check["id"])


def verify(args):
    schema.require(schema.current_platform() == args.platform, "Native verification requires the exact target OS and machine architecture")
    output = args.output.resolve()
    schema.require(not output.exists(), "Choose a fresh verification evidence folder")
    output.mkdir(parents=True)
    # iCloud can add Finder metadata to .app directories even inside a .nosync
    # checkout. Verify the archive's actual bytes in ordinary local temporary
    # storage; do not strip metadata or resign an app to make a failed check pass.
    work = Path(tempfile.mkdtemp(prefix="nightshade-native-verification-"))
    schema.json_write(output / "work-location.json", {"directory": str(work), "retainedOnFailure": True})
    manifests = list(args.installers.glob("Nightshade-" + args.version + "-" + args.platform + "-manifest.json"))
    schema.require(len(manifests) == 1, "Expected exactly one release manifest")
    manifest_path = manifests[0]
    manifest = schema.json_read(manifest_path)
    schema.require(manifest.get("kind") == "nightshade.shade-release" and manifest.get("platform") == args.platform and manifest.get("version") == args.version, "Release manifest identity differs")
    schema.require(manifest.get("inputSha256") == args.sha256, "Release was packaged from different frozen inputs")
    artifacts = schema.inventory(manifest["files"], "name")
    schema.require(all("/" not in name for name in artifacts), "Release artifacts must be top-level files")
    for name, item in artifacts.items():
        path = args.installers / schema.relative(name)
        schema.require(path.is_file() and path.stat().st_size == item["bytes"] and schema.digest(path) == item["sha256"], "Published artifact differs: " + name)
        if path.suffix in {".zip", ".nslanguage"}:
            with zipfile.ZipFile(path) as archive:
                schema.require(archive.testzip() is None, "Published archive CRC failed: " + name)
    expected_checksums = {name: item["sha256"] for name, item in artifacts.items()}
    expected_checksums[manifest_path.name] = schema.digest(manifest_path)
    checksum_path = args.installers / ("Nightshade-" + args.version + "-" + args.platform + "-SHA256SUMS.txt")
    actual_checksums = {}
    for line in checksum_path.read_text().splitlines():
        checksum, name = line.split("  ", 1)
        schema.require(name not in actual_checksums, "Duplicate published checksum entry")
        actual_checksums[name] = checksum
    schema.require(actual_checksums == expected_checksums, "Published checksum inventory differs")
    input_root = work / "frozen-inputs"
    schema.extract(args.inputs, input_root, args.sha256)
    schema.validate_inputs(input_root, args.platform, args.version)
    prefix = "Nightshade-" + args.version + "-" + args.platform
    suite = work / "Relocated Applications With Spaces"
    schema.extract(args.installers / (prefix + ".zip"), suite)
    payload_inventory(suite, manifest["corePayload"])
    frozen_payload(suite,input_root,args.platform)
    unrelated = work / "Unrelated Working Directory"
    unrelated.mkdir()
    _, editor, resources = package.app_paths(suite, "Editor", args.platform)
    if args.platform == "macos-arm64":
        run(["/usr/bin/codesign", "--verify", "--deep", "--strict", resources / "Nightshade Player.app"],
            unrelated, output / "player-signature.log", 60)
    for label in ("Hub", "Editor"):
        app, launcher, _ = package.app_paths(suite, label, args.platform)
        schema.require(schema.native_architecture(launcher) == args.platform, "Packaged executable architecture differs")
        if args.platform == "macos-arm64":
            run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], unrelated, output / (label.lower() + "-signature.log"), 60)
        report = output / (label.lower() + "-window.json")
        screenshot = output / (label.lower() + "-window.png")
        run([launcher, "--frames", "60", "--screenshot", screenshot, "--report", report, "--user-data", output / (label + " Isolated Settings")], unrelated, output / (label.lower() + "-window.log"), 90, clean_environment())
        schema.require(schema.json_read(report).get("error") is None, label + " window failed")
        schema.require(schema.json_read(report).get("windowIconSha256") == schema.ORIGINAL_LOGO_SHA256["hub.png"], label + " did not load the original window icon")
        if args.platform != "macos-arm64": schema.require(schema.json_read(report).get("windowIconVerified") is True, label + " native window icon pixels were not verified: " + " | ".join(schema.json_read(report).get("logs", [])))
        image = screenshot.read_bytes()
        schema.require(len(image) > 2048 and image[:8] == b"\x89PNG\r\n\x1a\n", label + " did not produce a native window screenshot")
    providers = {}
    for name, item in artifacts.items():
        if item["role"] == "optional-provider":
            metadata = schema.provider(args.installers / name, args.platform)
            providers[metadata["language"]] = args.installers / name
    schema.require(set(providers) == set(schema.LANGUAGES), "All five optional providers must be tested")
    fixture = plugin_fixture(work, providers, args.version, args.cxx_directory, args.dotnet_directory)
    fixture_resources = prepare_fixture_resources(resources, input_root, work / "QA Resources")
    checked = []
    checks = schema.json_read(input_root / "qa/checks.json")["checks"]
    for check in checks:
        folder = work / check["id"]
        folder.mkdir()
        project = fixture if check["id"] in {"five-language-export","language-template-workflow"} else input_root / "qa/fixtures"
        if check["id"] == "hub-update-installation":
            project = folder / "Install Fixture"; project.mkdir()
            archive = args.installers / ("Nightshade-" + args.version + "-" + args.platform + ".zip")
            schema.json_write(project / "update-install-fixture.json", {"archive":str(archive.resolve()),"version":args.version,"bytes":archive.stat().st_size,"sha256":schema.digest(archive)})
        if check["id"] == "five-language-export":
            schema.json_write(folder / "expected.json", [90, -45] * 5)
        if check["id"] == "export-reliability":
            project = folder / "Lock Fixture"; project.mkdir()
            schema.json_write(project / "export-reliability-fixture.json", {"program":str(input_root / check["program"])})
        if check["id"] == "hub-install-reliability":
            project = folder / "Lock Fixture"; project.mkdir()
            schema.json_write(project / "installation-reliability-fixture.json", {"program":str(input_root / check["program"])})
        check_resources=fixture_resources if check.get("fixtureResources") else resources
        command = check_command(check, editor, input_root, project, check_resources, folder)
        if check["id"] in {"export-reliability", "hub-install-reliability", "hub-update-installation"}:
            with export_locks.ExportLocks(project, folder):
                run(command, unrelated, folder / "run.log", check["timeoutSeconds"] + 30)
        else:
            run(command, unrelated, folder / "run.log", check["timeoutSeconds"] + 30)
        report = report_passed(folder / "host-report.json", check["mode"], check.get("frames",30))
        if check["id"] in schema.RENDER_TESTS:
            verify_render_tests(check, input_root, report)
        if check["id"] == "game-compiler":
            schema.require(len(report["tests"]) == 3, "Incremental compilation, cancellation and original-source diagnostics were not exercised")
        if check["id"] == "code-assistance":
            receipts = list(folder.glob("code-verification-*/code-assistance-verification.json"))
            schema.require(len(receipts) == 1, "Missing or ambiguous code assistance receipt")
            receipt = schema.json_read(receipts[0])
            schema.require(receipt.get("passed") is True and receipt.get("frontend") == "shade" and len(receipt.get("checks", [])) == 9, "Packaged Shade assistance did not verify unsaved descriptions, incomplete code and stale responses")
        if check["id"] == "export-reliability":
            export_reliability_evidence(folder, args.platform)
        if check["id"] == "hub-install-reliability":
            installation_reliability_evidence(folder, args.platform)
        if check["id"] == "hub-recovery-process":
            fields = report.get("fields", {})
            schema.require(fields.get("crossProcessLeaseVerified") is True and fields.get("phase") == 6 and fields.get("child") == -1 and fields.get("service", {}).get("handle") == -1, "Packaged Editor/Hub recovery process workflow did not complete")
        if check["id"] == "hub-update-installation":
            if args.platform == "windows-x64":
                fields = report.get("fields", {})
                schema.require(fields.get("phase") == 4 and fields.get("framesWhileLocked", 0) > 10 and fields.get("worker", {}).get("promotion", {}).get("attempts", 0) >= 4, "The actual Hub installation did not recover from a held native directory lock")
            installed = schema.json_read(folder / "result.json")
            schema.require(installed.get("ok") is True and installed.get("state") == "installed", "Managed native update installation failed")
            for label in ("editor", "hub"):
                health = schema.json_read(folder / (label + "-health.json"))
                schema.require(health.get("passed") is True and health.get("javaRequired") is False, "Managed application failed its native health check")
            schema.require(Path(installed["editorManifest"]).is_file() and Path(installed["hubLauncher"]).is_file(), "Committed managed installation is missing")
        if check["mode"] == "visual":
            width,height,channels,rows = png_pixels(folder / "shader-window.png")
            colors = {bytes(row[x*channels:x*channels+3]) for row in rows[::4] for x in range(0,width,4)}
            schema.require(width >= 640 and height >= 400 and len(colors) >= 32, "Editor visual fixture produced a blank or undersized image")
        if check["id"] == "character-export":
            receipt = schema.json_read(folder / "character-export-verification.json")
            schema.require(receipt.get("passed") is True and receipt.get("runs") == 2 and receipt.get("playRuns") == 2 and receipt.get("authoredSceneUnchanged") is True and receipt.get("sourceFree") is True, "Character Play/export workflow did not finish")
            app = Path(receipt["artifact"]); launcher = app / "Character Game"
            if args.platform == "macos-arm64": launcher = app / "Contents/MacOS/Character Game"
            if args.platform == "windows-x64": launcher = app / "Character Game.exe"
            state = folder / "No External Runtime"; state.mkdir()
            schema.json_write(state / "game-verification.json", {"deltaSeconds":0.0625,"frames":24})
            run([launcher,"--headless","--until-quit","--timeout-seconds","60","--user-data",state],unrelated,folder/"empty-path.log",90,clean_environment())
            final = schema.json_read(state/"game-report.json")
            schema.require(final.get("passed") is True and len(final["gameplay"]["characters"]) == 2, "Exported character runtime failed")
            for index in range(2):
                position=final["scene"]["entities"][index+1]["transform"]["position"]
                schema.require(all(math.isclose(position[axis],receipt["expectedPositions"][index][axis],abs_tol=1e-6) for axis in ("x","y","z")), "Exported character movement differs from Play")
                schema.require(final["gameplay"]["characters"][index]["grounded"] is True, "Exported character did not land")
            schema.require(final["behaviors"][0]["fields"]["jumps"] == 1, "Exported Shade jump did not execute")
            screenshot=folder/"character-export-window.png"; graphical=folder/"character-export-window.json"
            run([launcher,"--frames","4","--screenshot",screenshot,"--report",graphical,"--user-data",folder/"Character GPU State"],unrelated,folder/"character-window.log",90,clean_environment())
            result=schema.json_read(graphical)
            schema.require(result.get("passed") is True and result.get("error") is None and result.get("javaRequired") is False and screenshot.stat().st_size>2048,"Exported character game could not render")
            width,height,channels,rows=png_pixels(screenshot)
            character_pixels=sum(1 for row in rows for x in range(width) if row[x*channels]>row[x*channels+1]+30 and row[x*channels+2]>row[x*channels]+20)
            schema.require(character_pixels>20,"Character screenshot contains no visible controller visual")
        if check["id"] == "physics-export":
            receipt = schema.json_read(folder / "physics-export-verification.json")
            schema.require(receipt.get("passed") is True and receipt.get("runs") == 2 and receipt.get("playRuns") == 2 and receipt.get("authoredSceneUnchanged") is True and receipt.get("sourceFree") is True, "Physics Play/export workflow did not finish")
            app = Path(receipt["artifact"]); launcher = app / "Physics Game"
            if args.platform == "macos-arm64": launcher = app / "Contents/MacOS/Physics Game"
            if args.platform == "windows-x64": launcher = app / "Physics Game.exe"
            state = folder / "No External Runtime"; state.mkdir()
            schema.json_write(state / "game-verification.json", {"deltaSeconds": 0.0625, "frames": 16})
            run([launcher, "--headless", "--until-quit", "--timeout-seconds", "60", "--user-data", state], unrelated, folder / "empty-path.log", 90, clean_environment())
            final = schema.json_read(state / "game-report.json")
            entities = final["scene"]["entities"]
            schema.require(final.get("passed") is True and math.isclose(entities[1]["transform"]["rotation"]["z"],90,abs_tol=.02) and math.isclose(entities[2]["transform"]["rotation"]["y"],-45,abs_tol=.02) and math.isclose(entities[3]["transform"]["position"]["y"],.5,abs_tol=.01), "Relocated physics poses differ without external runtimes")
            schema.require(final["gameplay"]["bodies"][3]["grounded"] is True and math.isclose(final["behaviors"][1]["fields"]["floorDistance"],5,abs_tol=1e-6), "Exported collision/query state differs")
            screenshot = folder / "physics-export-window.png"; graphical = folder / "physics-export-window.json"
            run([launcher,"--frames","60","--screenshot",screenshot,"--report",graphical,"--user-data",folder/"Physics GPU State"],unrelated,folder/"physics-window.log",90,clean_environment())
            result = schema.json_read(graphical)
            schema.require(result.get("passed") is True and result.get("error") is None and result.get("javaRequired") is False and screenshot.stat().st_size>2048,"Exported physics game could not render")
        if check["id"] == "ui-export":
            receipt = schema.json_read(folder / "ui-export-verification.json")
            schema.require(receipt.get("passed") is True and receipt.get("runs") == 2 and receipt.get("sourceFree") is True and receipt.get("authoredSceneUnchanged") is True, "UI authoring/export workflow did not finish")
            app = Path(receipt["artifact"]); launcher = app / "UI Game"
            if args.platform == "macos-arm64": launcher = app / "Contents/MacOS/UI Game"
            if args.platform == "windows-x64": launcher = app / "UI Game.exe"
            state = folder / "No External Runtime"; state.mkdir()
            schema.json_write(state / "game-verification.json", schema.json_read(folder / "Run 0/game-verification.json"))
            run([launcher, "--headless", "--until-quit", "--timeout-seconds", "30", "--user-data", state], unrelated, folder / "empty-path.log", 60, clean_environment())
            for directory in (folder / "Run 0", folder / "Run 1", state): ui_export_values(schema.json_read(directory / "game-report.json"))
            screenshot = folder / "ui-export-window.png"; graphical = folder / "ui-export-window.json"
            run([launcher, "--frames", "4", "--screenshot", screenshot, "--report", graphical, "--user-data", folder / "UI GPU State"], unrelated, folder / "ui-window.log", 90, clean_environment())
            result = schema.json_read(graphical)
            schema.require(result.get("passed") is True and result.get("error") is None and result.get("javaRequired") is False, "Exported UI game could not render")
            schema.json_write(folder / "ui-export-pixels-verification.json", ui_pixels(screenshot))
        if check["id"] == "audio-export":
            import wave
            receipt = schema.json_read(folder / "audio-export-verification.json")
            schema.require(receipt.get("passed") is True and receipt.get("runs") == 2 and receipt.get("sourceFree") is True and receipt.get("authoredSceneUnchanged") is True, "Audio authoring/export workflow did not finish")
            app=Path(receipt["artifact"]); launcher=app/"Audio Game"
            if args.platform=="macos-arm64": launcher=app/"Contents/MacOS/Audio Game"
            if args.platform=="windows-x64": launcher=app/"Audio Game.exe"
            state=folder/"No External Runtime";state.mkdir()
            schema.json_write(state/"game-verification.json",{"deltaSeconds":0.25,"frames":3,"captureAudio":True})
            run([launcher,"--headless","--until-quit","--timeout-seconds","30","--user-data",state],unrelated,folder/"empty-path.log",60,clean_environment())
            final=schema.json_read(state/"game-report.json")
            schema.require(final.get("passed") is True and final["behaviors"][0]["fields"]["finished"]==1 and final["audioCapture"]["frames"]==36000,"Relocated audio behavior differs without external runtimes")
            captures=[]
            for capture in [folder/"Run 0/Audio Capture.wav",folder/"Run 1/Audio Capture.wav",state/"Audio Capture.wav"]:
                with wave.open(str(capture),"rb") as wav:
                    schema.require(wav.getnchannels()==2 and wav.getsampwidth()==2 and wav.getframerate()==48000 and wav.getnframes()==36000,"Unexpected exported PCM format")
                    samples=list(struct.iter_unpack("<hh",wav.readframes(36000)))
                sums=[sum(frame[c]**2 for frame in samples) for c in (0,1)];ratio=math.sqrt(sums[0]/max(1,sums[1]))
                schema.require(sums[0]>1000000 and abs(ratio-4)<0.01,"Exported stereo channels differ from independent Shade/Flow source gains")
                schema.require(all(l==0 and r==0 for l,r in samples[25000:]),"A completed audio source kept producing samples")
                captures.append({"path":str(capture.relative_to(folder)),"sha256":schema.digest(capture),"frames":len(samples),"leftRightRatio":ratio})
            schema.require(len({c["sha256"] for c in captures})==1,"Fresh exported audio runs produced different PCM")
            schema.json_write(folder/"pcm-verification.json",{"passed":True,"captures":captures,"hardwarePlaybackVerified":False})
        if check["id"] == "extension-export":
            receipt = schema.json_read(folder / "extension-export-verification.json")
            schema.require(receipt.get("passed") is True and receipt.get("runs") == 2 and receipt.get("authoredSceneUnchanged") is True and receipt.get("sourceFree") is True, "Plugin authoring/export workflow did not finish")
            app = Path(receipt["artifact"])
            launcher = app / "Plugin Game"
            if args.platform == "macos-arm64": launcher = app / "Contents/MacOS/Plugin Game"
            if args.platform == "windows-x64": launcher = app / "Plugin Game.exe"
            state = folder / "No External Runtime"; state.mkdir()
            schema.json_write(state / "game-verification.json", {"deltaSeconds": 1, "frames": 1})
            run([launcher, "--headless", "--until-quit", "--timeout-seconds", "30", "--user-data", state], unrelated, folder / "empty-path.log", 60, clean_environment())
            final = schema.json_read(state / "game-report.json")
            schema.require(final.get("passed") is True and [e["transform"]["rotation"]["y"] for e in final["scene"]["entities"]] == [120,-60], "Relocated plugin results differ without external runtimes")
            schema.require(len(final["behaviors"]) == 4, "Plugin component/Flow instances missing")
            for behavior in final["behaviors"]:
                fields = behavior["fields"]
                schema.require(fields.get("calls") == 1 if behavior["type"] == "Flow" else fields.get("updates") == 1 and fields.get("stops") == 1, "Plugin instance lifecycle or isolation differs")
            screenshot = folder / "extension-export-window.png"; graphical = folder / "extension-export-window.json"
            run([launcher, "--frames", "60", "--screenshot", screenshot, "--report", graphical, "--user-data", folder / "Plugin GPU State"], unrelated, folder / "extension-window.log", 90, clean_environment())
            result = schema.json_read(graphical)
            schema.require(result.get("passed") is True and result.get("error") is None and result.get("javaRequired") is False and screenshot.stat().st_size > 2048, "Exported plugin game could not render")
        if check["id"] == "controller-export":
            receipt = schema.json_read(folder / "controller-export-verification.json")
            schema.require(receipt.get("passed") is True and receipt.get("runs") == 2 and receipt.get("authoredSceneUnchanged") is True and receipt.get("sourceFree") is True, "Animation authoring/export workflow did not finish")
            app = Path(receipt["artifact"])
            launcher = app / "Controller Game"
            if args.platform == "macos-arm64": launcher = app / "Contents/MacOS/Controller Game"
            if args.platform == "windows-x64": launcher = app / "Controller Game.exe"
            state = folder / "No External Runtime"; state.mkdir()
            schema.json_write(state / "game-verification.json", {"deltaSeconds": 1, "frames": 1})
            run([launcher, "--headless", "--until-quit", "--timeout-seconds", "30", "--user-data", state], unrelated, folder / "empty-path.log", 60, clean_environment())
            final = schema.json_read(state / "game-report.json")
            schema.require(final.get("passed") is True and [e["transform"]["rotation"]["y"] for e in final["scene"]["entities"]] == [180,90] and [e["color"]["r"] for e in final["scene"]["entities"]] == [0,.5], "Relocated animation poses differ without external runtimes")
            schema.require(final["behaviors"][0]["fields"]["changes"] == 2 and final["behaviors"][0]["fields"]["active"] == "Turn", "Animation state change event did not run")
            screenshot = folder / "controller-export-window.png"; graphical = folder / "controller-export-window.json"
            run([launcher, "--frames", "60", "--screenshot", screenshot, "--report", graphical, "--user-data", folder / "Controller GPU State"], unrelated, folder / "controller-window.log", 90, clean_environment())
            result = schema.json_read(graphical)
            schema.require(result.get("passed") is True and result.get("error") is None and result.get("javaRequired") is False and screenshot.stat().st_size > 2048, "Exported animation game could not render")
        if check["id"] == "animation-export":
            receipt = schema.json_read(folder / "animation-export-verification.json")
            schema.require(receipt.get("passed") is True and receipt.get("runs") == 2 and receipt.get("authoredSceneUnchanged") is True and receipt.get("sourceFree") is True, "Animation authoring/export workflow did not finish")
            app = Path(receipt["artifact"])
            launcher = app / "Animation Game"
            if args.platform == "macos-arm64": launcher = app / "Contents/MacOS/Animation Game"
            if args.platform == "windows-x64": launcher = app / "Animation Game.exe"
            state = folder / "No External Runtime"; state.mkdir()
            schema.json_write(state / "game-verification.json", {"deltaSeconds": 1, "frames": 1})
            run([launcher, "--headless", "--until-quit", "--timeout-seconds", "30", "--user-data", state], unrelated, folder / "empty-path.log", 60, clean_environment())
            final = schema.json_read(state / "game-report.json")
            schema.require(final.get("passed") is True and [e["transform"]["rotation"]["y"] for e in final["scene"]["entities"]] == [180,45] and [e["color"]["r"] for e in final["scene"]["entities"]] == [0,.75], "Relocated animation poses differ without external runtimes")
            schema.require(final["behaviors"][0]["fields"]["finished"] == 1, "Animation completion event did not run")
            screenshot = folder / "animation-export-window.png"; graphical = folder / "animation-export-window.json"
            run([launcher, "--frames", "60", "--screenshot", screenshot, "--report", graphical, "--user-data", folder / "Animation GPU State"], unrelated, folder / "animation-window.log", 90, clean_environment())
            result = schema.json_read(graphical)
            schema.require(result.get("passed") is True and result.get("error") is None and result.get("javaRequired") is False and screenshot.stat().st_size > 2048, "Exported animation game could not render")
        if check["id"] == "shader-gpu": shader_evidence(folder, report)
        if check["id"] in ("shadow-gpu","shadow-materials-gpu","shadow-faces-gpu"):
            group=("shadow-gpu","shadow-materials-gpu","shadow-faces-gpu").index(check["id"])
            schema.json_write(folder / "shadow-pixels-verification.json", shadow_pixels(folder / "shader-window.png", group))
        if check["id"] == "shadow-export":
            receipt=schema.json_read(folder / "shadow-export-verification.json")
            schema.require(receipt.get("passed") is True and receipt.get("sourceUnchanged") is True and receipt.get("shadeShadows") is True and receipt.get("flowShadows") is True,"Shadow authoring/export lifecycle failed")
            app=Path(receipt["artifact"]);launcher=app/"Shadow Game"
            if args.platform=="macos-arm64":launcher=app/"Contents/MacOS/Shadow Game"
            if args.platform=="windows-x64":launcher=app/"Shadow Game.exe"
            screenshot=folder/"shadow-export-window.png";gpu_report=folder/"shadow-export-window.json"
            run([launcher,"--frames","4","--screenshot",screenshot,"--report",gpu_report,"--user-data",folder/"Shadow GPU State"],unrelated,folder/"empty-path.log",90,clean_environment())
            result=schema.json_read(gpu_report)
            schema.require(result.get("passed") is True and result.get("error") is None and result.get("javaRequired") is False,"Exported shadow game failed without external runtimes")
            schema.json_write(folder/"shadow-export-pixels-verification.json",shadow_pixels(screenshot,exported=True))
        if check["id"] == "lighting-gpu":
            schema.json_write(folder / "lighting-pixels-verification.json", lighting_pixels(folder / "shader-window.png"))
        if check["id"] == "lighting-export":
            receipt = schema.json_read(folder / "lighting-export-verification.json")
            schema.require(receipt.get("passed") is True and receipt.get("sourceUnchanged") is True and receipt.get("shadeIntensity") == .8 and receipt.get("flowIntensity") == .4, "Lighting authoring/export lifecycle failed")
            app = Path(receipt["artifact"])
            launcher = app / "Lighting Game"
            if args.platform == "macos-arm64": launcher = app / "Contents/MacOS/Lighting Game"
            if args.platform == "windows-x64": launcher = app / "Lighting Game.exe"
            screenshot = folder / "lighting-export-window.png"
            gpu_report = folder / "lighting-export-window.json"
            run([launcher, "--frames", "30", "--screenshot", screenshot, "--report", gpu_report, "--user-data", folder / "Lighting GPU State"], unrelated, folder / "empty-path.log", 90, clean_environment())
            result = schema.json_read(gpu_report)
            schema.require(result.get("passed") is True and result.get("error") is None and result.get("javaRequired") is False, "Exported lighting game failed without external runtimes")
            schema.json_write(folder / "lighting-export-pixels-verification.json", lighting_pixels(screenshot, exported=True))
        if check["id"] == "shader-export":
            receipt = schema.json_read(folder / "shader-export-verification.json")
            schema.require(receipt.get("passed") is True and receipt.get("sourceUnchanged") is True, "Shader authoring/export lifecycle failed")
            app = Path(receipt["artifact"])
            launcher = app / "Shader Game"
            if args.platform == "macos-arm64": launcher = app / "Contents/MacOS/Shader Game"
            if args.platform == "windows-x64": launcher = app / "Shader Game.exe"
            screenshot = folder / "shader-export-window.png"
            gpu_report = folder / "shader-export-window.json"
            run([launcher, "--frames", "30", "--screenshot", screenshot, "--report", gpu_report, "--user-data", folder / "Shader GPU State"], unrelated, folder / "empty-path.log", 90, clean_environment())
            result = schema.json_read(gpu_report)
            schema.require(result.get("passed") is True and result.get("error") is None and result.get("javaRequired") is False, "Exported shader game failed without external runtimes")
            viewport = result.get("fields", {}).get("world", {}).get("uiViewport")
            schema.json_write(folder / "shader-export-pixels-verification.json", shader_export_pixels(screenshot, viewport))
        if check["id"] == "language-template-workflow":
            template=schema.json_read(folder/"language-template-verification.json")
            schema.require(template.get("passed") is True and [entity["transform"]["rotation"]["y"] for entity in template["scene"]["entities"]]==[90,-45]*5 and len(template.get("states",[]))==10,"Actual Editor language templates failed their native lifecycle check")
        if check["id"] == "five-language-export":
            receipt = schema.json_read(folder / "game-export-verification.json")
            schema.require(receipt.get("passed") and receipt.get("rotations") == [90, -45] * 5 and len(receipt.get("languageInstances", [])) == 10, "Five-provider exported behavior differs")
            app = Path(receipt["artifact"])
            launcher = app / "Optional Languages QA"
            if args.platform == "macos-arm64": launcher = app / "Contents/MacOS/Optional Languages QA"
            if args.platform == "windows-x64": launcher = app / "Optional Languages QA.exe"
            state = folder / "No External Runtime"
            state.mkdir()
            schema.json_write(state / "game-verification.json", {"deltaSeconds": 1, "frames": 1})
            run([launcher, "--headless", "--until-quit", "--timeout-seconds", "90", "--user-data", state], unrelated, folder / "empty-path.log", 120, clean_environment())
            final = schema.json_read(state / "game-report.json")
            schema.require(final.get("passed") is True and [e["transform"]["rotation"]["y"] for e in final["scene"]["entities"]] == [90, -45] * 5, "Relocated game depends on an external language runtime")
            schema.require(len(final.get("languageInstances", [])) == 10 and all(instance["fields"]["stops"] == 1 for instance in final["languageInstances"]), "Worker lifecycle cleanup differs")
            exported_inventory = [{"path": p.relative_to(app).as_posix(), "bytes": p.stat().st_size, "sha256": schema.digest(p)} for p in sorted(app.rglob("*")) if p.is_file()]
            schema.json_write(folder / "exported-payload-inventory.json", {"formatVersion": 1, "files": exported_inventory})
        retain_completed_check(folder, output)
        checked.append(check["id"])
    receipt = {"formatVersion": 1, "kind": "nightshade.shade-native-verification", "version": args.version, "platform": args.platform, "actualPlatform": schema.current_platform(), "machine": platform.machine(), "runner": platform.platform(), "inputSha256": args.sha256, "manifestSha256": schema.digest(manifest_path), "passed": True, "frozenProgramAndExecutableIdentityVerified":True, "nativeWindowsOpened": ["Hub", "Editor"], "coreHasExternalLanguageRuntime": False, "checkedProviders": list(schema.LANGUAGES), "checks": checked, "scope": "Real native app launch/screenshots, compiled workflow checks, actual compilers/providers and relocated export. Screenshots require visual review; no simulated click coverage is claimed.", "published": False}
    schema.json_write(output / "native-verification.json", receipt)
    schema.json_write(output / "input-inventory.json", schema.json_read(input_root / "input-manifest.json"))
    remove_owned_work(work)  # Only this invocation's owned staging tree, after receipts/hashes are retained.
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("inputs", "installers", "output", "cxx-directory", "dotnet-directory"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--platform", choices=schema.PLATFORMS, required=True)
    args = parser.parse_args()
    try:
        result = verify(args)
    except Exception as error:
        retain_failure(args.output, error)
        raise
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
