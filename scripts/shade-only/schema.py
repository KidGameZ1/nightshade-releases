"""Strict, source-private transport rules for the new Shade application release."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import stat
import struct
import zipfile

PLATFORMS = ("macos-arm64", "windows-x64", "linux-x64")
LANGUAGES = ("java", "python", "cpp", "csharp", "lua")
PROGRAMS = {"hub": "nightshade.hub.Hub", "editor": "nightshade.editor.Editor", "player": "nightshade.player.GamePlayer", "build-worker": "nightshade.tools.GameBuildWorker", "compiler": "shade.compiler.CompilerDriver"}
REQUIRED_CHECKS = {"hub-project-workflow", "editor-authoring-workflow", "flow-shared-runtime", "core-export-relocation", "five-language-export", "flow-data-compiler", "flow-data-runtime", "data-authoring", "flow-data-canvas", "flow-code-assistance", "language-template-workflow"}
NATIVE_FEATURE_CHECKS = {
    "save-slots": {"type": "nightshade.verification.SaveSlotsVerification", "mode": "test"},
    "scene-transitions": {"type": "nightshade.verification.SceneTransitionVerification", "mode": "test"},
    "scene-renderer": {"type": "nightshade.verification.SceneRendererVerification", "mode": "test", "fixtureResources": True},
    "ui-cache": {"type": "nightshade.verification.GameUiCacheVerification", "mode": "test"},
    "flow-save": {"type": "nightshade.verification.FlowSaveVerification", "mode": "test"},
    "flow-index": {"type": "nightshade.verification.FlowIndexVerification", "mode": "test"},
    "flow-editing": {"type": "nightshade.verification.FlowEditingVerification", "mode": "test"},
    "flow-canvas": {"type": "nightshade.verification.FlowCanvasVerification", "mode": "test"},
    "extension-dependencies": {"type": "nightshade.verification.ExtensionDependencyVerification", "mode": "run"},
    "game-compiler": {"type": "nightshade.verification.GameCompilerVerification", "mode": "test"},
    "code-assistance": {"type": "nightshade.editor.CodeAssistanceVerification", "mode": "run"},
    "shade-compiler": {"type": "nightshade.verification.CompilerWorkflowVerification", "mode": "run"},
    "character-workflow": {"type": "nightshade.verification.CharacterVerification", "mode": "test"},
    "character-editor": {"type": "nightshade.verification.CharacterEditorVisual", "mode": "visual", "frames": 4},
    "character-export": {"type": "nightshade.verification.CharacterExportVerification", "mode": "run"},
    "physics-runtime": {"type": "nightshade.verification.PhysicsWorldVerification", "mode": "test"},
    "physics-workflow": {"type": "nightshade.verification.PhysicsUpgradeVerification", "mode": "test"},
    "physics-components": {"type": "nightshade.verification.ComponentAuthoringVerification", "mode": "test"},
    "physics-editor": {"type": "nightshade.verification.PhysicsEditorVisual", "mode": "visual", "frames": 4},
    "physics-export": {"type": "nightshade.verification.PhysicsExportVerification", "mode": "run"},
    "ui-workflow": {"type": "nightshade.verification.GameUiVerification", "mode": "test"},
    "ui-editor": {"type": "nightshade.verification.GameUiEditorVisual", "mode": "visual", "frames": 4},
    "ui-export": {"type": "nightshade.verification.GameUiExportVerification", "mode": "run"},
    "export-reliability": {"type": "nightshade.verification.ExportReliabilityVerification", "mode": "run"},
    "audio-workflow": {"type": "nightshade.verification.AudioVerification", "mode": "test"},
    "audio-editor": {"type": "nightshade.verification.AudioEditorVisual", "mode": "visual", "frames": 4},
    "audio-export": {"type": "nightshade.verification.AudioExportVerification", "mode": "run"},
    "extension-workflow": {"type": "nightshade.verification.ExtensionVerification", "mode": "test"},
    "extension-editor": {"type": "nightshade.verification.ExtensionEditorVisual", "mode": "visual", "frames": 4},
    "extension-graph": {"type": "nightshade.verification.ExtensionGraphVisual", "mode": "visual", "frames": 4},
    "extension-export": {"type": "nightshade.verification.ExtensionExportVerification", "mode": "run"},
    "animation-controller": {"type": "nightshade.verification.AnimationControllerVerification", "mode": "test"},
    "controller-editor": {"type": "nightshade.verification.AnimationControllerVisual", "mode": "visual", "frames": 4},
    "controller-export": {"type": "nightshade.verification.AnimationControllerExportVerification", "mode": "run"},
    "animation-workflow": {"type": "nightshade.verification.AnimationVerification", "mode": "test"},
    "animation-editor": {"type": "nightshade.verification.AnimationEditorVisual", "mode": "visual", "frames": 4},
    "animation-export": {"type": "nightshade.verification.AnimationExportVerification", "mode": "run"},
    "hub-project-recovery": {"type": "nightshade.hub.ProjectRecoveryVerification", "mode": "test"},
    "hub-recovery-process": {"type": "nightshade.hub.RecoveryProcessVerification", "mode": "run"},
    "hub-update-policy": {"type": "nightshade.hub.UpdatePolicyVerification", "mode": "test"},
    "hub-update-installation": {"type": "nightshade.hub.UpdateInstallVerification", "mode": "run"},
    "hub-install-reliability": {"type": "nightshade.hub.UpdatePromotionVerification", "mode": "run"},
    "shader-gpu": {"type": "nightshade.verification.ShaderGpuVerification", "mode": "gpu", "frames": 30},
    "gameplay-runtime": {"type": "nightshade.verification.GameplayRuntimeVerification", "mode": "test"},
    "shader-export": {"type": "nightshade.verification.ShaderExportVerification", "mode": "run"},
    "shadow-workflow": {"type": "nightshade.verification.ShadowVerification", "mode": "test"},
    "shadow-gpu": {"type": "nightshade.verification.ShadowGpuVerification", "mode": "gpu", "frames": 4},
    "shadow-materials-gpu": {"type": "nightshade.verification.ShadowMaterialsGpuVerification", "mode": "gpu", "frames": 4},
    "shadow-faces-gpu": {"type": "nightshade.verification.ShadowFacesGpuVerification", "mode": "gpu", "frames": 4},
    "shadow-export": {"type": "nightshade.verification.ShadowExportVerification", "mode": "run"},
    "lighting-workflow": {"type": "nightshade.verification.LightingVerification", "mode": "test"},
    "lighting-gpu": {"type": "nightshade.verification.LightingGpuVerification", "mode": "gpu", "frames": 30},
    "lighting-export": {"type": "nightshade.verification.LightingExportVerification", "mode": "run"},
    "prefab-workflow": {"type": "nightshade.verification.PrefabWorkflowVerification", "mode": "test"},
}
REQUIRED_CHECKS |= NATIVE_FEATURE_CHECKS.keys()
TRIANGLE_FIXTURE = "qa/fixtures/triangle.glb"
TRIANGLE_SHA256 = "0ee73d599903566ede5cf42602981956adae39c92ebef3aecc48a7f52b98288d"
RENDER_TESTS = {
    "scene-renderer": (16, "testGlbBinaryChunksAndBufferOwnership"),
    "ui-cache": (12, "testCanvasAndUiLimitsAfterAValidPlan"),
}
MAX_ARCHIVE_BYTES = 2 * 1024**3
MAX_PROGRAM_BYTES = 64 * 1024**2
MAX_FILES = 50000
ORIGINAL_LOGO_SHA256 = {
    "hub.png":"eacecbe9141484c34473cdeeec531b89a123f911503dfd656e9feac9377cd5d0",
    "hub-transparent.png":"73fcafca80057bf53262990ffe541403aa7128659848acab3f47056b77fdb2ad",
    "studio.png":"f3fd08194b85070796b8511bfbb3091200588f61838147900c15148e501769c1",
    "studio-transparent.png":"fdedeb9ece524d27033cd5ea53ad5d328b00d1bd9bb7d5d9232ab985f6f6befe",
    "studio-mark.png":"eff1d1de0f2c7d810475f390a7ae6591a3b6cf0f0253f83aa0d20fa9a3d49e01",
}
ORIGINAL_ICON_SHA256 = {
    "nightshade.ico": "1791632a1e7fd5207f7ff57f608b0ed51e6a21b6bc720e8ac697622213a34bfb",
    "nightshade.icns": "bc52faa6f681a166b892a686b77ceb3afc42c7fd6a8a4494d37c43f6f4a98da2",
}


class InvalidInput(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidInput(message)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def current_platform():
    system = {"Darwin": "macos", "Windows": "windows", "Linux": "linux"}.get(platform.system(), "unsupported")
    architecture = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "x64", "amd64": "x64"}.get(platform.machine().lower(), platform.machine().lower())
    return system + "-" + architecture


def version(value):
    # Mirror the installed-version contract in the Hub's UpdateCatalog.
    part = r"(?:0|[1-9][0-9]{0,5})"
    require(isinstance(value, str) and re.fullmatch(rf"{part}\.{part}\.{part}(?:-dev(?:\.{part})?)?", value),
            "Invalid release version")
    return value


def relative(value):
    require(isinstance(value, str) and value and "\\" not in value and ":" not in value and "\x00" not in value, "Invalid relative path")
    require(not value.startswith("/") and all(p not in {"", ".", ".."} for p in value.split("/")), "Unsafe relative path: " + value)
    return value


def json_read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def json_write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def archive_members(archive):
    entries = archive.infolist()
    require(len(entries) <= MAX_FILES, "Archive has too many files")
    names = set()
    total = 0
    for entry in entries:
        require(not entry.is_dir(), "Transport archives must contain ordinary files only")
        name = relative(entry.filename)
        require(name.casefold() not in names, "Duplicate or case-colliding archive path: " + name)
        names.add(name.casefold())
        require(not stat.S_ISLNK(entry.external_attr >> 16), "Symbolic links are forbidden in release inputs")
        require(not entry.flag_bits & 1, "Encrypted release inputs are unsupported")
        total += entry.file_size
        require(total <= MAX_ARCHIVE_BYTES, "Archive expands beyond the release input limit")
    return entries


def extract(archive_path, destination, expected_sha=None):
    destination = Path(destination)
    require(not destination.exists(), "Refusing to overwrite extraction destination: " + str(destination))
    if expected_sha is not None:
        require(re.fullmatch(r"[0-9a-f]{64}", expected_sha or ""), "Expected SHA-256 is required")
        require(digest(archive_path) == expected_sha, "Release input SHA-256 differs")
    with zipfile.ZipFile(archive_path) as archive:
        entries = archive_members(archive)
        require(archive.testzip() is None, "Corrupt release archive")
        destination.mkdir(parents=True)
        for entry in entries:
            target = destination / entry.filename
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, target.open("xb") as output:
                while data := source.read(1024 * 1024):
                    output.write(data)
            target.chmod(0o755 if entry.external_attr >> 16 & 0o111 else 0o644)


def native_architecture(path):
    with Path(path).open("rb") as stream:
        header = stream.read(64)
        if len(header) >= 8 and header[:4] == b"\xcf\xfa\xed\xfe":
            machine = struct.unpack_from("<I", header, 4)[0]
            return "macos-arm64" if machine == 0x0100000C else "unsupported-macho"
        if len(header) >= 20 and header[:4] == b"\x7fELF" and header[4:6] == b"\x02\x01":
            return "linux-x64" if struct.unpack_from("<H", header, 18)[0] == 62 else "unsupported-elf"
        if len(header) >= 64 and header[:2] == b"MZ":
            stream.seek(struct.unpack_from("<I", header, 60)[0])
            pe = stream.read(6)
            return "windows-x64" if pe[:4] == b"PE\x00\x00" and pe[4:] == b"\x64\x86" else "unsupported-pe"
    return "unrecognized"


def check_identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,79}", value), "Invalid native QA identifier")
    return value


def inventory(items, key="path"):
    require(isinstance(items, list) and len(items) <= MAX_FILES, "Invalid inventory")
    result = {}
    folded = set()
    for item in items:
        require(isinstance(item, dict), "Invalid inventory entry")
        name = relative(item.get(key))
        require(name.casefold() not in folded, "Duplicate or case-colliding inventory path: " + name)
        require(isinstance(item.get("bytes"), int) and item["bytes"] >= 0, "Invalid inventory byte count")
        require(isinstance(item.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", item["sha256"]), "Invalid inventory checksum")
        folded.add(name.casefold())
        result[name] = item
    return result


def allowed_input_path(name, target):
    suffix = ".exe" if target == "windows-x64" else ""
    if name in {"native/shade" + suffix, "native/shade-desktop" + suffix}:
        return "native"
    if name in {"programs/" + item + ".shadebin" for item in PROGRAMS}:
        return "program"
    if name in {"branding/" + item for item in ORIGINAL_LOGO_SHA256 | ORIGINAL_ICON_SHA256}:
        return "branding"
    if re.fullmatch(r"notices/[a-zA-Z0-9_.-]+\.(txt|md)", name):
        return "notice"
    if name == "qa/checks.json" or re.fullmatch(r"qa/[a-z0-9-]+\.shadebin", name):
        return "verification"
    if name == TRIANGLE_FIXTURE:
        return "public-fixture"
    if name.startswith("qa/fixtures/") and PurePosixPath(name).suffix in {".json", ".nshade", ".nsscene", ".nsmeta", ".nstype", ".nsflow", ".png", ".wav"}:
        return "public-fixture"
    if re.fullmatch(r"providers/Nightshade-[A-Za-z]+-[0-9.]+-" + re.escape(target) + r"\.nslanguage", name):
        return "optional-provider"
    return None


def provider(path, target):
    """Public worker/SDK source is explicit; core implementation source is forbidden."""
    with zipfile.ZipFile(path) as archive:
        entries = archive_members(archive)
        require(archive.testzip() is None, "Corrupt optional provider archive")
        meta = json.loads(archive.read("ns-language.json"))
        manifest = json.loads(archive.read("package-manifest.json"))
        language = meta.get("language")
        require(meta.get("formatVersion") == 1 and manifest.get("formatVersion") == 1, "Unsupported provider manifest format")
        require(language in LANGUAGES and meta.get("id") == "com.nightshade.language." + language, "Unexpected optional provider identity")
        require(meta.get("optional") is True and meta.get("platform") == target and meta.get("sdkApiVersion") == 1, "Incompatible optional provider package")
        require(manifest.get("platform") == target and manifest.get("id") == meta["id"], "Provider inventory identity differs")
        require(manifest.get("version") == meta.get("version") and str(path).endswith("-" + version(meta.get("version")) + "-" + target + ".nslanguage"), "Provider version/name differs")
        require(meta.get("protocol", {}).get("name") == "nightshade.language" and meta["protocol"].get("version") == 1, "Provider worker protocol differs")
        listed = inventory(manifest["files"])
        require(set(listed) | {"package-manifest.json"} == {entry.filename for entry in entries}, "Unexpected or missing provider payload")
        for name, item in listed.items():
            relative(name)
            require(public_provider_path(language, name), "Provider contains non-allowlisted implementation source or payload: " + name)
            data = archive.read(name)
            require(len(data) == item["bytes"] and hashlib.sha256(data).hexdigest() == item["sha256"], "Provider payload hash differs: " + name)
        return meta


def public_provider_path(language, name):
    if name in {"ns-language.json", "PROTOCOL.md", "nightshade-java-provider.jar", "gson-2.13.2.jar", "Nightshade.Language.CSharp.dll", "Nightshade.Language.CSharp.pdb", "Nightshade.Language.CSharp.deps.json", "Nightshade.Language.CSharp.runtimeconfig.json"}:
        return True
    if name.startswith(("licenses/", "runtime/", "export-runtime/")):
        return True  # Selected upstream runtimes/notices; never installed in the core applications.
    if name in {"shade-sdk/Documentation.shade", "shade-sdk/LanguageBuild.shade", "shade-sdk/LanguageSession.shade", "shade-sdk/ProviderInstallation.shade"}:
        return True
    if name == "examples/Spin" + {"java": ".java", "python": ".py", "cpp": ".hpp", "csharp": ".cs", "lua": ".lua"}[language]:
        return True
    public = {
        "java": set(), "csharp": set(),
        "python": {"worker.py", "nightshade_sdk/__init__.py"},
        "cpp": {"worker.cpp", "include/nightshade/sdk.hpp", "include/json.hpp"},
        "lua": {"lua", "lua.exe", "luac", "luac.exe", "lua55.dll", "worker.lua", "nightshade_sdk.lua", "compile.lua", "json.lua"},
    }
    return name in public[language]


def validate_inputs(root, target=None, expected_version=None):
    root = Path(root)
    meta = json_read(root / "input-manifest.json")
    require(meta.get("formatVersion") == 1 and meta.get("kind") == "nightshade.shade-release-inputs", "Wrong release input format")
    require(meta.get("platform") in PLATFORMS, "Unsupported input architecture")
    target = target or meta["platform"]
    require(meta["platform"] == target, "Input platform differs")
    version(meta.get("version"))
    require(expected_version is None or meta["version"] == expected_version, "Input release version differs")
    files = meta.get("files", [])
    require(isinstance(files, list) and len(files) <= MAX_FILES, "Invalid input inventory")
    listed = {}
    for entry in files:
        name = relative(entry["path"])
        require(name.casefold() not in {n.casefold() for n in listed}, "Duplicate input inventory path")
        require(allowed_input_path(name, target) == entry.get("role") and entry.get("role") is not None, "Source/private file or invalid role in binary input: " + name)
        path = root / name
        require(path.is_file() and not path.is_symlink(), "Missing or linked input file: " + name)
        require(path.stat().st_size == entry["bytes"] and digest(path) == entry["sha256"], "Input payload differs: " + name)
        listed[name] = entry
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() or p.is_symlink()}
    require(actual == set(listed) | {"input-manifest.json"}, "Unexpected input files outside the inventory")
    suffix = ".exe" if target == "windows-x64" else ""
    required = {"native/shade" + suffix, "native/shade-desktop" + suffix, "qa/checks.json", "notices/native-shade.txt"}
    required |= {"programs/" + name + ".shadebin" for name in PROGRAMS}
    required |= {"branding/" + name for name in ORIGINAL_LOGO_SHA256}
    require(required <= set(listed), "Required native/program/QA input is absent")
    for name, expected in (ORIGINAL_LOGO_SHA256 | ORIGINAL_ICON_SHA256).items():
        require(digest(root/"branding"/name)==expected,"The creator's original logo bytes must remain unchanged: "+name)
    for name in ("shade", "shade-desktop"):
        require(native_architecture(root / ("native/" + name + suffix)) == target, "Native input executable architecture differs")
    for name, entry_type in PROGRAMS.items():
        require((root / ("programs/" + name + ".shadebin")).stat().st_size <= MAX_PROGRAM_BYTES, "Compiled application exceeds the native host's 64 MiB limit: " + name)
        ir = json_read(root / ("programs/" + name + ".shadebin"))
        require(ir.get("format_version") == 1 and entry_type in ir.get("types", {}), "Wrong compiled application entry point: " + name)
        require(not ({"sources", "source_files", "files"} & set(ir)), "Compiled IR unexpectedly contains source files")
    selected = []
    for name in listed:
        if listed[name]["role"] == "optional-provider":
            selected.append(provider(root / name, target)["language"])
    require(sorted(selected) == sorted(LANGUAGES), "Exactly five separate optional language packages are required")
    validate_checks(root, listed)
    return meta


def validate_triangle(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size == 356
            and digest(path) == TRIANGLE_SHA256, "Expected the pinned public triangle.glb fixture")


def render_test_cases(check, program):
    """Require implemented tests and retain the complete method list for native evidence."""
    minimum, anchor = RENDER_TESTS[check["id"]]
    functions = program["types"][check["type"]].get("functions", {})
    names = sorted(name for name, fn in functions.items()
                   if name.startswith("test") and fn.get("parameters") == [])
    require(len(names) >= minimum and anchor in names and all(functions[name].get("body") for name in names),
            "Missing compiled test implementations: " + check["id"])
    return names


def validate_checks(root, listed):
    checks = json_read(root / "qa/checks.json")
    require(checks.get("formatVersion") == 1 and isinstance(checks.get("checks"), list), "Invalid compiled QA contract")
    ids = [check_identifier(item.get("id")) for item in checks["checks"]]
    require(len(ids) == len(set(ids)) and REQUIRED_CHECKS <= set(ids), "Mandatory native release checks are missing")
    for item in checks["checks"]:
        require(item.get("mode") in {"test", "run", "gpu", "visual"} and 1 <= item.get("timeoutSeconds", 0) <= 900, "Invalid QA execution mode/timeout")
        if item["id"] in NATIVE_FEATURE_CHECKS:
            require(all(item.get(key) == value for key, value in NATIVE_FEATURE_CHECKS[item["id"]].items()), "Mandatory native feature check contract differs: " + item["id"])
        require(item.get("mode") != "gpu" or item["id"] in {"shader-gpu", "lighting-gpu", "shadow-gpu", "shadow-materials-gpu", "shadow-faces-gpu"}, "Unknown graphical QA contract")
        require(item.get("mode") != "visual" or item["id"] in {"animation-editor", "controller-editor", "extension-editor", "extension-graph", "audio-editor", "ui-editor", "physics-editor", "character-editor"}, "Unknown visual QA contract")
        require(item.get("mode") in {"gpu", "visual"} or "frames" not in item, "Only graphical checks accept a frame limit")
        require(item.get("program") in listed and item["program"].startswith("qa/") and item["program"].endswith(".shadebin"), "QA must use a frozen compiled program")
        require(re.fullmatch(r"[A-Za-z_][A-Za-z_0-9.]*", item.get("type", "")), "Invalid QA entry type")
        require(isinstance(item.get("fixtureResources", False), bool), "Invalid QA resource fixture flag")
        if item["id"].startswith("audio-"):
            require("qa/fixtures/Audio Tone.wav" in listed,"Audio QA requires its frozen PCM fixture")
        if item["id"].startswith("ui-"):
            require("qa/fixtures/UI Tile.png" in listed,"UI QA requires its frozen image fixture")
        if item["id"] == "scene-renderer":
            require(TRIANGLE_FIXTURE in listed, "Renderer QA requires its frozen triangle.glb fixture")
            validate_triangle(root / TRIANGLE_FIXTURE)
        if item.get("fixtureResources"):
            require("qa/fixtures/MovementData.nsflow" in listed, "Visual data QA requires its frozen graph fixture")
        require((root / item["program"]).stat().st_size <= MAX_PROGRAM_BYTES, "Compiled QA exceeds the native host's 64 MiB limit: " + item["id"])
        qa_program = json_read(root / item["program"])
        require(qa_program.get("format_version") == 1 and item["type"] in qa_program.get("types", {}), "QA entry point is missing from its frozen compiled program")
        if item["id"] in RENDER_TESTS:
            render_test_cases(item, qa_program)
    return checks["checks"]
