import hashlib
import importlib.util
import io
import json
from pathlib import Path
import stat
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile
import zlib
import schema
import providers
import stage

spec = importlib.util.spec_from_file_location("shade_package", Path(__file__).with_name("package.py"))
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)
spec = importlib.util.spec_from_file_location("shade_verify", Path(__file__).with_name("verify.py"))
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)


class BoundaryTests(unittest.TestCase):
    def test_numbered_development_versions_match_installed_hub(self):
        for value in ("0.6.0", "0.6.0-dev", "0.6.0-dev.0", "0.6.0-dev.10", "999999.0.1-dev.999999"):
            self.assertEqual(schema.version(value), value)
        for value in ("0.6.0-dev.", "0.6.0-dev.01", "0.6.0-dev.1.2", "0.6.0-dev.1e2", "0.6.0-dev.1000000",
                      "1000000.6.0", "0.6.0-dev.-1", "0.6.0-rc.1", "0.6.0-dev.1/.."):
            with self.assertRaises(schema.InvalidInput):
                schema.version(value)

    def test_lighting_gate_rejects_missing_contributions_and_lit_hud(self):
        rows = [bytearray(1100 * 3) for _ in range(700)]
        def fill(x, y, rgb):
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1): rows[y + dy][(x + dx) * 3:(x + dx) * 3 + 3] = bytes(rgb)
        for i, rgb in enumerate(((102, 0, 0), (0, 64, 0), (0, 0, 64), (0, 0, 0), (102, 102, 102), (0, 0, 0))):
            x = round((i % 3 + .5) * 1100 / 3)
            fill(x, (i // 3) * 350 + 175, rgb)
            fill(x, (i // 3 + 1) * 350 - 10, (51, 178, 229))
        with patch.object(verify, "png_pixels", return_value=(1100, 700, 3, rows)), patch.object(schema, "digest", return_value="fixture"):
            self.assertTrue(verify.lighting_pixels("fixture")["passed"])
            fill(550, 525, (6, 6, 6))
            with self.assertRaisesRegex(schema.InvalidInput, "sixteen lights"): verify.lighting_pixels("fixture")
            fill(550, 525, (102, 102, 102)); fill(550, 340, (0, 0, 0))
            with self.assertRaisesRegex(schema.InvalidInput, "unlit HUD"): verify.lighting_pixels("fixture")
            fill(550, 350, (51, 26, 0))
            self.assertTrue(verify.lighting_pixels("fixture", exported=True)["passed"])
            fill(550, 350, (51, 0, 0))
            with self.assertRaisesRegex(schema.InvalidInput, "Shade and Flow"): verify.lighting_pixels("fixture", exported=True)

    def test_ui_export_requires_exact_input_delivery_and_asset_pixels(self):
        value={"passed":True,"frames":6,"gameplay":{"ui":{"label":{"text":"Volume changed"},"volume":{"value":.75},"other":{"value":.75},"music":{"checked":True},"nickname":{"text":"Nova Ω"}}},"behaviors":[{"type":"Menu","fields":{"clicks":1,"worldClicks":0}}]}
        verify.ui_export_values(value)
        value["behaviors"][0]["fields"]["worldClicks"]=1
        with self.assertRaisesRegex(schema.InvalidInput,"consumption"):verify.ui_export_values(value)
        rows=[bytearray(800*3) for _ in range(600)]
        for x,y,rgb in ((100,480,(40,190,130)),(600,540,(28,26,36)),(500,240,(150,82,209))):
            for dy in (-1,0,1):
                for dx in (-1,0,1):rows[y+dy][(x+dx)*3:(x+dx)*3+3]=bytes(rgb)
        with patch.object(verify,"png_pixels",return_value=(800,600,3,rows)),patch.object(schema,"digest",return_value="fixture"):
            self.assertTrue(verify.ui_pixels("fixture")["passed"])
            rows[480][300:303]=bytes((0,0,0))
            with self.assertRaisesRegex(schema.InvalidInput,"renamed image"):verify.ui_pixels("fixture")

    def test_export_reliability_requires_native_lock_and_worker_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            receipt = dict(passed=True, platform="windows-x64", unitChecks=8, workerChecks=2, windowsLockChecks=4, framesWhileLocked=30)
            path = folder / "export-reliability-verification.json"
            schema.json_write(path, receipt)
            self.assertTrue(verify.export_reliability_evidence(folder, "windows-x64")["passed"])
            for key, value in [("workerChecks", 0), ("windowsLockChecks", 0), ("framesWhileLocked", 1), ("platform", "macos-arm64"), ("passed", False)]:
                schema.json_write(path, dict(receipt, **{key:value}))
                with self.subTest(key=key), self.assertRaises(schema.InvalidInput):
                    verify.export_reliability_evidence(folder, "windows-x64")

    def test_installation_reliability_requires_native_locks_and_responsive_worker(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            receipt = dict(passed=True, platform="windows-x64", unitChecks=10, workerChecks=1, windowsLockChecks=4, framesWhileLocked=30, waitingStatusObserved=True)
            path = folder / "installation-reliability-verification.json"
            schema.json_write(path, receipt)
            self.assertTrue(verify.installation_reliability_evidence(folder, "windows-x64")["passed"])
            for key, value in [("unitChecks", 0), ("workerChecks", 0), ("windowsLockChecks", 0), ("framesWhileLocked", 1), ("waitingStatusObserved", False), ("platform", "linux-x64"), ("passed", False)]:
                schema.json_write(path, dict(receipt, **{key:value}))
                with self.subTest(key=key), self.assertRaises(schema.InvalidInput):
                    verify.installation_reliability_evidence(folder, "windows-x64")
            schema.json_write(path, dict(receipt, platform="macos-arm64", windowsLockChecks=0, framesWhileLocked=0))
            self.assertTrue(verify.installation_reliability_evidence(folder, "macos-arm64")["passed"])

    def test_failed_native_check_retains_diagnostics_without_project_payload(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); work = root / "work"; output = root / "evidence"
            work.mkdir(); output.mkdir()
            schema.json_write(output / "work-location.json", {"directory": str(work)})
            (work / "run.log").write_text("native compiler failure")
            (work / "Private.shade").write_text("private source")
            (work / "program.shadebin").write_bytes(b"compiled payload")
            schema.json_write(work / "host-report.json", {"error": "test failure"})
            verify.retain_failure(output, ValueError("native check failed"))
            retained = output / "failure"
            self.assertEqual((retained / "run.log").read_text(), "native compiler failure")
            self.assertFalse((retained / "Private.shade").exists())
            self.assertFalse((retained / "program.shadebin").exists())
            self.assertFalse(schema.json_read(retained / "failure.json")["passed"])

    def native_checks(self, root):
        checks = []
        for identity in sorted(schema.REQUIRED_CHECKS):
            contract = schema.NATIVE_FEATURE_CHECKS.get(identity, {"type": "fixture.ExistingCheck", "mode": "test"})
            checks.append(dict(id=identity, program="qa/release-checks.shadebin", timeoutSeconds=180, **contract))
        types = {check["type"]: {} for check in checks}
        for identity, (minimum, anchor) in schema.RENDER_TESTS.items():
            names = [anchor] + ["testCase" + str(i) for i in range(1, minimum)]
            types[schema.NATIVE_FEATURE_CHECKS[identity]["type"]] = {
                "functions": {name: {"parameters": [], "body": ["statement"]} for name in names}}
        schema.json_write(root / "qa/release-checks.shadebin", {"format_version": 1, "types": types})
        from base64 import b64decode
        (root / schema.TRIANGLE_FIXTURE).parent.mkdir()
        (root / schema.TRIANGLE_FIXTURE).write_bytes(b64decode("Z2xURgIAAABkAQAAJAEAAEpTT057ImFzc2V0Ijp7InZlcnNpb24iOiIyLjAifSwic2NlbmUiOjAsInNjZW5lcyI6W3sibm9kZXMiOlswXX1dLCJub2RlcyI6W3sibWVzaCI6MH1dLCJidWZmZXJzIjpbeyJieXRlTGVuZ3RoIjozNn1dLCJidWZmZXJWaWV3cyI6W3siYnVmZmVyIjowLCJieXRlTGVuZ3RoIjozNn1dLCJhY2Nlc3NvcnMiOlt7ImJ1ZmZlclZpZXciOjAsImNvbXBvbmVudFR5cGUiOjUxMjYsImNvdW50IjozLCJ0eXBlIjoiVkVDMyJ9XSwibWVzaGVzIjpbeyJwcmltaXRpdmVzIjpbeyJhdHRyaWJ1dGVzIjp7IlBPU0lUSU9OIjowfX1dfV19JAAAAEJJTgAAAAAAAAAAAAAAAAAAAIA/AAAAAAAAAAAAAAAAAACAPwAAAAA=", validate=True))
        return checks

    def test_native_checks_cannot_be_omitted_or_downgraded(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checks = self.native_checks(root)
            listed = {"qa/release-checks.shadebin": {}, "qa/fixtures/Audio Tone.wav": {},
                      "qa/fixtures/UI Tile.png": {}, "qa/fixtures/MovementData.nsflow": {}, schema.TRIANGLE_FIXTURE: {}}
            manifest = root / "qa/checks.json"
            schema.json_write(manifest, {"formatVersion": 1, "checks": checks})
            validated = schema.validate_checks(root, listed)
            self.assertEqual(len(validated), 65)
            self.assertEqual({check["id"] for check in validated}, schema.REQUIRED_CHECKS)
            for identity in sorted(schema.REQUIRED_CHECKS):
                remaining = [check for check in checks if check["id"] != identity]
                schema.json_write(manifest, {"formatVersion": 1, "checks": remaining})
                with self.subTest(missing=identity), self.assertRaisesRegex(schema.InvalidInput, "checks are missing"):
                    schema.validate_checks(root, listed)
            for identity, contract in schema.NATIVE_FEATURE_CHECKS.items():
                # The alternate type exists in the frozen fixture. Rejection must
                # come from the mandatory contract, independent of type lookup.
                changes = {"type": "fixture.ExistingCheck", "mode": "run" if contract["mode"] == "test" else "test"}
                if "frames" in contract:
                    changes["frames"] = 1
                if "fixtureResources" in contract:
                    changes["fixtureResources"] = False
                for key, value in changes.items():
                    changed = [dict(check, **{key: value}) if check["id"] == identity else check for check in checks]
                    schema.json_write(manifest, {"formatVersion": 1, "checks": changed})
                    with self.subTest(identity=identity, key=key), self.assertRaisesRegex(
                            schema.InvalidInput, "Mandatory native feature check contract differs: " + identity):
                        schema.validate_checks(root, listed)

    def test_renderer_accepts_only_the_pinned_public_triangle(self):
        for target in schema.PLATFORMS:
            self.assertEqual(schema.allowed_input_path("qa/fixtures/triangle.glb", target), "public-fixture")
            for name in ("private.glb", "triangle.GLB", "Triangle.glb", "other/triangle.glb"):
                self.assertIsNone(schema.allowed_input_path("qa/fixtures/" + name, target))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checks = self.native_checks(root)
            schema.json_write(root / "qa/checks.json", {"formatVersion": 1, "checks": checks})
            listed = {"qa/release-checks.shadebin", "qa/fixtures/Audio Tone.wav",
                      "qa/fixtures/UI Tile.png", "qa/fixtures/MovementData.nsflow"}
            with self.assertRaisesRegex(schema.InvalidInput, "frozen triangle"):
                schema.validate_checks(root, listed)
            listed.add(schema.TRIANGLE_FIXTURE)
            triangle = root / schema.TRIANGLE_FIXTURE
            original = triangle.read_bytes()
            self.assertEqual(len(original), 356)
            inputs = SimpleNamespace(qa=root / "qa", output=root / "inputs.zip", version="0.6.0-dev.2")
            for invalid in (original + b"extra", original[:-1] + bytes([original[-1] ^ 1])):
                triangle.write_bytes(invalid)
                with self.assertRaisesRegex(schema.InvalidInput, "pinned public triangle"):
                    stage.stage(inputs)
                self.assertFalse(inputs.output.exists())
                with self.assertRaisesRegex(schema.InvalidInput, "pinned public triangle"):
                    schema.validate_checks(root, listed)

    def test_qa_resources_copy_only_the_named_public_fixtures(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.native_checks(root)
            fixtures = root / "qa/fixtures"
            (fixtures / "MovementData.nsflow").touch()
            (fixtures / "unrelated.glb").touch()
            resources = root / "Editor Resources"
            resources.mkdir()
            qa = verify.prepare_fixture_resources(resources, root, root / "QA Resources")
            copied = qa / "verification/fixtures"
            self.assertEqual({p.name for p in copied.iterdir()}, {"MovementData.nsflow", "triangle.glb"})
            self.assertEqual(schema.digest(copied / "triangle.glb"), schema.TRIANGLE_SHA256)
            self.assertFalse((resources / "verification").exists())

    def test_compiled_cache_and_scene_cases_require_complete_native_reports(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checks = {check["id"]: check for check in self.native_checks(root)}
            for identity, name in (("scene-renderer", "SceneRendererVerification"),
                                   ("ui-cache", "GameUiCacheVerification")):
                check = checks[identity]
                self.assertEqual(check["type"], "nightshade.verification." + name)
                self.assertEqual(check["mode"], "test")
                command = verify.check_command(check, Path("editor"), root, root, root, root)
                self.assertTrue({"--headless", "--test"} <= set(command))
                program = schema.json_read(root / check["program"])
                names = schema.render_test_cases(check, program)
                tests = [dict(name=test, type=check["type"], passed=True) for test in names]
                verify.verify_render_tests(check, root, {"tests": tests})
                for bad in (tests[:-1], tests + tests[:1], [dict(t, type="wrong") for t in tests]):
                    with self.assertRaisesRegex(schema.InvalidInput, "Native test evidence"):
                        verify.verify_render_tests(check, root, {"tests": bad})
                program["types"][check["type"]]["functions"][names[0]]["body"] = []
                with self.assertRaisesRegex(schema.InvalidInput, "Missing compiled test"):
                    schema.render_test_cases(check, program)

    def test_save_scene_flow_and_dependency_checks_use_their_real_entry_points(self):
        for identity, name in {
            "save-slots": "SaveSlotsVerification",
            "scene-transitions": "SceneTransitionVerification",
            "flow-save": "FlowSaveVerification",
            "flow-index": "FlowIndexVerification",
            "flow-editing": "FlowEditingVerification",
            "flow-canvas": "FlowCanvasVerification",
            "extension-dependencies": "ExtensionDependencyVerification",
        }.items():
            with self.subTest(identity=identity):
                self.assertEqual(schema.NATIVE_FEATURE_CHECKS[identity], {
                    "type": "nightshade.verification." + name,
                    "mode": "run" if identity == "extension-dependencies" else "test",
                })

    def test_gpu_command_requires_a_real_window_and_retained_image(self):
        check = dict(id="shader-gpu", program="qa/checks.shadebin", timeoutSeconds=180, **schema.NATIVE_FEATURE_CHECKS["shader-gpu"])
        command = verify.check_command(check, Path("editor"), Path("inputs"), Path("project"), Path("resources"), Path("evidence"))
        self.assertNotIn("--headless", command); self.assertNotIn("--test", command)
        self.assertEqual(command[command.index("--frames") + 1], "30")
        self.assertEqual(command[command.index("--screenshot") + 1], Path("evidence/shader-window.png"))
        check = dict(id="gameplay-runtime", program="qa/checks.shadebin", timeoutSeconds=180, **schema.NATIVE_FEATURE_CHECKS["gameplay-runtime"])
        command = verify.check_command(check, Path("editor"), Path("inputs"), Path("project"), Path("resources"), Path("evidence"))
        self.assertIn("--test", command); self.assertIn("--headless", command); self.assertNotIn("--frames", command)

    def test_completed_checks_release_payloads_only_after_evidence_copy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); check=root/"work"/"controller-export"; output=root/"evidence"
            (check/"Exported Game").mkdir(parents=True)
            (check/"Exported Game"/"payload.bin").write_bytes(b"disposable compiled payload")
            (check/"run.log").write_text("passed")
            schema.json_write(check/"controller-export-verification.json",{"passed":True})
            verify.retain_completed_check(check,output)
            self.assertFalse(check.exists())
            self.assertEqual((output/"controller-export/run.log").read_text(),"passed")
            self.assertTrue(schema.json_read(output/"controller-export/controller-export-verification.json")["passed"])
            self.assertFalse((output/"controller-export/Exported Game").exists())

    def test_evidence_copy_failure_keeps_disposable_payload_for_diagnosis(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); check=root/"work"; check.mkdir()
            (check/"payload.bin").write_bytes(b"retained after failure")
            with (check/"host-report.json").open("wb") as f:f.truncate(16*1024**2+1)
            with self.assertRaises(schema.InvalidInput):verify.retain_completed_check(check,root/"evidence")
            self.assertTrue((check/"payload.bin").is_file())
            with self.assertRaises(schema.InvalidInput):verify.retain_completed_check(check,check/"evidence")

    def test_editor_visual_contract_requires_rendering_and_completed_fixture(self):
        check = dict(id="animation-editor", program="qa/checks.shadebin", timeoutSeconds=180, **schema.NATIVE_FEATURE_CHECKS["animation-editor"])
        command = verify.check_command(check, Path("editor"), Path("inputs"), Path("project"), Path("resources"), Path("evidence"))
        self.assertNotIn("--headless", command); self.assertIn("--screenshot", command)
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/"report.json"
            good={"passed":True,"stopped":True,"frames":4,"error":None,"fields":{"passed":True}}
            schema.json_write(path,good); verify.report_passed(path,"visual",4)
            for change in ({"fields":{}},{"frames":0},{"stopped":False},{"passed":False}):
                schema.json_write(path,dict(good,**change))
                with self.subTest(change=change),self.assertRaises(schema.InvalidInput):verify.report_passed(path,"visual",4)

    def test_gpu_reports_use_the_declared_frame_count(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/"report.json"
            for frames in (4,30):
                schema.json_write(path,{"passed":True,"stopped":True,"frames":frames,"error":None,"fields":{"checked":True}})
                verify.report_passed(path,"gpu",frames)
                with self.assertRaises(schema.InvalidInput):verify.report_passed(path,"gpu",frames+1)

    def test_qa_larger_than_native_program_limit_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); checks = self.native_checks(root)
            schema.json_write(root / "qa/checks.json", {"formatVersion":1,"checks":checks})
            with (root / "qa/release-checks.shadebin").open("r+b") as stream: stream.truncate(schema.MAX_PROGRAM_BYTES + 1)
            with self.assertRaisesRegex(schema.InvalidInput, "64 MiB"):
                schema.validate_checks(root, {"qa/release-checks.shadebin": {}})

    def test_gpu_report_must_render_and_execute_driver_check(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.json"
            good = {"passed": True, "stopped": True, "frames": 30, "fields": {"checked": True}}
            schema.json_write(path, good); verify.report_passed(path, "gpu")
            for change in ({"frames": 0}, {"stopped": False}, {"fields": {"checked": False}}, {"passed": False}, {"error": "driver failed"}):
                schema.json_write(path, dict(good, **change))
                with self.subTest(change=change), self.assertRaises(schema.InvalidInput): verify.report_passed(path, "gpu")

    def shader_image(self, path, bad=False):
        width, height = 1100, 700
        rows = [bytearray([14, 14, 18, 255]) * width for _ in range(height)]
        colors = ((64,64,64), (0,0,0), (140,51,230), (38,204,89))
        for i, color in enumerate(colors):
            if bad and i == 3: color = colors[2]  # Lost per-object override must fail.
            for y in range(500,521):
                for x in range(130+i*230,151+i*230): rows[y][x*4:x*4+4] = bytes((*color,255))
        def chunk(kind, payload): return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xffffffff)
        data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB",width,height,8,6,0,0,0)) + chunk(b"IDAT",zlib.compress(b"".join(b"\x00"+row for row in rows))) + chunk(b"IEND",b"")
        path.write_bytes(data)

    def test_shader_pixels_verify_defaults_zero_and_independent_overrides(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); screenshot = root / "shader-window.png"; self.shader_image(screenshot)
            result = verify.shader_pixels(screenshot); self.assertTrue(result["passed"]); self.assertEqual(len(result["samples"]),4)
            schema.json_write(root / "shader-gpu-fixture/shader-verification.json", {"passed":True,"driverDiagnostic":"0:3: missingValue is undeclared"})
            verify.shader_evidence(root, {"type":schema.NATIVE_FEATURE_CHECKS["shader-gpu"]["type"]})
            self.assertTrue(schema.json_read(root / "shader-pixels-verification.json")["passed"])
            self.shader_image(screenshot, bad=True)
            with self.assertRaises(schema.InvalidInput): verify.shader_pixels(screenshot)
            screenshot.write_bytes(screenshot.read_bytes()[:-1])
            with self.assertRaises(schema.InvalidInput): verify.shader_pixels(screenshot)

    def test_exported_shaders_use_logical_coordinates_at_each_display_scale(self):
        viewport = {"width": 1280, "height": 740}
        for ratio in (1, 1.25, 2):
            width, height = round(1280 * ratio), round(740 * ratio)
            rows = [bytes(3 * width)] * height
            y = round(310 * ratio)
            for dy in (-2, 0, 2):
                row = bytearray(rows[y+dy])
                for x, rgb in ((200, (204,77,51)), (550, (38,204,89)), (900, (64,115,217))):
                    for dx in (-2, 0, 2):
                        start = 3 * (round(x * ratio) + dx)
                        row[start:start+3] = bytes(rgb)
                rows[y+dy] = row
            with self.subTest(ratio=ratio), patch.object(verify, "png_pixels", return_value=(width, height, 3, rows)), patch.object(schema, "digest", return_value="fixture"):
                result = verify.shader_export_pixels("fixture", viewport)
                self.assertEqual(result["samples"][2]["x"], round(900 * ratio))
                rows[y+2][3 * (round(550 * ratio) - 2)] = 0
                with self.assertRaisesRegex(schema.InvalidInput, "NSFlow"):
                    verify.shader_export_pixels("fixture", viewport)
                for invalid in (None, {}, {"width":1280, "height":520}, {"width":"1280", "height":740}):
                    with self.assertRaises(schema.InvalidInput):
                        verify.shader_export_pixels("fixture", invalid)

    def test_rejects_unsafe_paths(self):
        for path in ("../source", "/source", "C:/source", "a\\b", "a//b", "a/./b", "a/../b", "a\x00b"):
            with self.subTest(path=path), self.assertRaises(schema.InvalidInput):
                schema.relative(path)
        self.assertEqual(schema.relative("programs/editor.shadebin"), "programs/editor.shadebin")

    def test_source_privacy_allowlist(self):
        for path in ("framework/src/Entity.java", "shade-apps/editor/Editor.shade", "programs/editor.shade", "native/main.rs", "qa/CoreSource.java", "qa/fixtures/Secret.cpp"):
            self.assertIsNone(schema.allowed_input_path(path, "macos-arm64"))
        self.assertEqual(schema.allowed_input_path("programs/editor.shadebin", "macos-arm64"), "program")
        self.assertEqual(schema.allowed_input_path("native/shade-desktop.exe", "windows-x64"), "native")
        self.assertIsNone(schema.allowed_input_path("native/shade-desktop", "windows-x64"))

    def test_public_provider_transport_rejects_private_or_extra_files(self):
        self.assertIn("java/src/nightshade/provider/Worker.java",providers.PUBLIC)
        self.assertIn("cpp/worker.cpp",providers.PUBLIC)
        for name in ("../shade-apps/editor/Editor.shade","shade-apps/editor/Editor.shade","native/main.rs","shade/PrivateFramework.shade"):
            self.assertNotIn(name,providers.PUBLIC)
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);files=[]
            for name in providers.PUBLIC:
                relative="language-plugins/"+name;path=root/relative
                path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b"public fixture")
                files.append({"path":relative,"bytes":path.stat().st_size,"sha256":schema.digest(path)})
            schema.json_write(root/"public-provider-inputs.json",{"formatVersion":1,"kind":"nightshade.public-language-inputs","files":files})
            providers.validate(root)
            (root/"private-core.rs").write_text("private fixture")
            with self.assertRaises(schema.InvalidInput):providers.validate(root)

    def test_public_provider_source_is_narrowly_explicit(self):
        self.assertTrue(schema.public_provider_path("cpp", "worker.cpp"))
        self.assertTrue(schema.public_provider_path("cpp", "include/nightshade/sdk.hpp"))
        self.assertTrue(schema.public_provider_path("python", "worker.py"))
        self.assertTrue(schema.public_provider_path("lua", "worker.lua"))
        self.assertTrue(schema.public_provider_path("java", "examples/Spin.java"))
        self.assertFalse(schema.public_provider_path("java", "editor/Editor.java"))
        self.assertFalse(schema.public_provider_path("cpp", "shade-sdk/Editor.shade"))
        self.assertFalse(schema.public_provider_path("java", "examples/AllFramework.java"))

    def test_native_headers_identify_actual_architecture(self):
        headers = {}
        macho = bytearray(64); macho[:4] = b"\xcf\xfa\xed\xfe"; struct.pack_into("<I", macho, 4, 0x0100000C); headers["macos-arm64"] = macho
        elf = bytearray(64); elf[:6] = b"\x7fELF\x02\x01"; struct.pack_into("<H", elf, 18, 62); headers["linux-x64"] = elf
        pe = bytearray(134); pe[:2] = b"MZ"; struct.pack_into("<I", pe, 60, 128); pe[128:] = b"PE\x00\x00\x64\x86"; headers["windows-x64"] = pe
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "native"
            for target, data in headers.items():
                path.write_bytes(data); self.assertEqual(schema.native_architecture(path), target)
            path.write_bytes(b"not a native executable")
            self.assertEqual(schema.native_architecture(path), "unrecognized")
            for data in (b"MZ", b"\xcf\xfa\xed\xfe", b"\x7fELF\x02\x01"):
                path.write_bytes(data)
                self.assertEqual(schema.native_architecture(path), "unrecognized")

    def test_identifiers_and_inventories_cannot_escape_or_shadow(self):
        for identifier in ("../outside", "/tmp/qa", "a/b", "", "..", None):
            with self.subTest(identifier=identifier), self.assertRaises(schema.InvalidInput):
                schema.check_identifier(identifier)
        self.assertEqual(schema.check_identifier("editor-authoring-workflow"), "editor-authoring-workflow")
        item={"path":"file.zip","bytes":1,"sha256":"a"*64}
        self.assertEqual(schema.inventory([item])["file.zip"],item)
        for entries in ([item,item], [item,dict(item,path="FILE.ZIP")], [dict(item,path="../file.zip")], [dict(item,bytes=-1)], [dict(item,sha256="bad")]):
            with self.assertRaises(schema.InvalidInput):schema.inventory(entries)

    def test_archive_rejects_links_and_case_collisions(self):
        for names, linked in ((["../outside"], False), (["A", "a"], False), (["payload"], True)):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                for name in names:
                    info = zipfile.ZipInfo(name)
                    if linked: info.external_attr = (stat.S_IFLNK | 0o777) << 16
                    archive.writestr(info, "payload")
            buffer.seek(0)
            with zipfile.ZipFile(buffer) as archive, self.assertRaises(schema.InvalidInput):
                schema.archive_members(archive)

    def test_extraction_requires_exact_hash_and_fresh_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); path = root / "input.zip"
            with zipfile.ZipFile(path, "w") as archive: archive.writestr("safe/file", "value")
            with self.assertRaises(schema.InvalidInput): schema.extract(path, root / "wrong", "0" * 64)
            schema.extract(path, root / "out", schema.digest(path))
            self.assertEqual((root / "out/safe/file").read_text(), "value")
            with self.assertRaises(schema.InvalidInput): schema.extract(path, root / "out", schema.digest(path))

    def frozen_inputs(self, root, target):
        inputs = root / "inputs"
        suffix = ".exe" if target == "windows-x64" else ""
        for name in ("native/shade" + suffix, "native/shade-desktop" + suffix,
                     "notices/native-shade.txt", "branding/nightshade.icns", "branding/hub.png"):
            path = inputs / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
        for name, entry in schema.PROGRAMS.items():
            types = {entry: {"functions": {"start": {}}}}
            if name == "hub":
                types["nightshade.hub.WorkspaceTemplates"] = {"functions": {"source": {}}}
            if name == "editor":
                types["examples.workspace.Workspace"] = {"functions": {"start": {}}}
                types["examples.workspace.WebBuild"] = {"functions": {"begin": {}}}
            schema.json_write(inputs / "programs" / (name + ".shadebin"), {"format_version": 1, "types": types})
        return inputs

    def test_packaged_hub_cannot_claim_editor_identity(self):
        for target in schema.PLATFORMS:
            with self.subTest(target=target), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs = self.frozen_inputs(root, target)
                suffix = ".exe" if target == "windows-x64" else ""
                with patch.object(package, "executable_icon") as icon_packager:
                    suite = package.assemble(inputs, root / "suite", {"platform": target, "version": "0.6.0-dev"})
                self.assertEqual(icon_packager.call_count, 3 if target == "windows-x64" else 0)
                _, hub, hub_resources = package.app_paths(suite, "Hub", target)
                _, editor, editor_resources = package.app_paths(suite, "Editor", target)
                self.assertTrue(hub.is_file() and editor.is_file())
                self.assertFalse((hub_resources / "nightshade-editor.json").exists())
                self.assertFalse((hub_resources / "editor.shadebin").exists())
                self.assertFalse((hub_resources / "compiler.shadebin").exists())
                self.assertTrue((editor_resources / "compiler.shadebin").is_file())
                self.assertIn("Play, Export and autocomplete use this Shade-authored compiler",(editor_resources / "compiler-usage.txt").read_text())
                descriptor = schema.json_read(editor_resources / "nightshade-editor.json")
                self.assertEqual(descriptor["application"], "nightshade.editor")
                self.assertEqual(descriptor["targets"], ["desktop", "website", "program"])
                self.assertEqual(schema.json_read(editor_resources / "nightshade-app.json")["type"], "nightshade.editor.Editor")
                self.assertFalse(any(p.suffix == ".jar" for p in suite.rglob("*")))
                player = editor_resources / "bin" / ("nightshade-player" + suffix)
                if target == "macos-arm64":
                    player = editor_resources / "Nightshade Player.app/Contents/MacOS/Nightshade Player"
                    self.assertEqual(schema.json_read(editor_resources / "Nightshade Player.app/Contents/Resources/nightshade-app.json")["type"], schema.PROGRAMS["player"])
                self.assertEqual(player.read_bytes(), (inputs / ("native/shade-desktop" + suffix)).read_bytes())

    def test_empty_or_unfinished_qa_cannot_satisfy_native_gate(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/"report.json"
            for value,mode in (({"passed":True,"tests":[]},"test"),({"error":None,"fields":{"passed":False}},"run"),({"error":None,"fields":{}},"run")):
                schema.json_write(path,value)
                with self.assertRaises(schema.InvalidInput):verify.report_passed(path,mode)
            schema.json_write(path,{"passed":True,"tests":[{"passed":True}]});verify.report_passed(path,"test")
            schema.json_write(path,{"error":None,"fields":{"passed":True}});verify.report_passed(path,"run")

    def test_unexpected_optional_runtime_cannot_enter_core(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);file=root/"java.exe";file.write_bytes(b"fixture")
            inventory=[{"path":"java.exe","bytes":7,"sha256":schema.digest(file)}]
            with self.assertRaises(schema.InvalidInput):verify.payload_inventory(root,inventory)

    def test_compiled_program_must_match_frozen_input_even_with_new_inventory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs = self.frozen_inputs(root, "linux-x64")
            suite = package.assemble(inputs, root / "suite", {"platform": "linux-x64", "version": "0.6.0-dev"})
            verify.frozen_payload(suite, inputs, "linux-x64")
            _, _, resources = package.app_paths(suite, "Editor", "linux-x64")
            (resources / "player.shadebin").write_text('{"changed":true}')
            with self.assertRaisesRegex(schema.InvalidInput, "compiled program differs from frozen input: player"):
                verify.frozen_payload(suite, inputs, "linux-x64")

    def test_frozen_input_and_package_cannot_both_omit_workspace_types(self):
        for program, name, error in (
            ("hub", "nightshade.hub.WorkspaceTemplates", "Missing compiled workspace templates"),
            ("editor", "examples.workspace.Workspace", "Missing workspace implementation: examples.workspace.Workspace"),
            ("editor", "examples.workspace.WebBuild", "Missing workspace implementation: examples.workspace.WebBuild"),
        ):
            with self.subTest(missing=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs = self.frozen_inputs(root, "linux-x64")
                source = inputs / "programs" / (program + ".shadebin")
                ir = schema.json_read(source)
                del ir["types"][name]
                schema.json_write(source, ir)
                suite = package.assemble(inputs, root / "suite", {"platform": "linux-x64", "version": "0.6.0-dev"})
                with self.assertRaisesRegex(schema.InvalidInput, error):
                    verify.frozen_payload(suite, inputs, "linux-x64")

    def test_packaged_editor_cannot_drop_a_workspace_target(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs = self.frozen_inputs(root, "linux-x64")
            suite = package.assemble(inputs, root / "suite", {"platform": "linux-x64", "version": "0.6.0-dev"})
            _, _, resources = package.app_paths(suite, "Editor", "linux-x64")
            path = resources / "nightshade-editor.json"
            original = schema.json_read(path)
            for target in ("desktop", "website", "program"):
                remaining = [name for name in original["targets"] if name != target]
                schema.json_write(path, dict(original, targets=remaining))
                with self.subTest(missing=target), self.assertRaisesRegex(schema.InvalidInput, "workspace targets"):
                    verify.frozen_payload(suite, inputs, "linux-x64")


if __name__ == "__main__":
    unittest.main()
