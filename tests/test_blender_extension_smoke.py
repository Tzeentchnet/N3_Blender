from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest import mock
import uuid


ROOT = Path(__file__).resolve().parent.parent
POWERSHELL = shutil.which("pwsh") or shutil.which("powershell")


class FakeNamespace:
    def __init__(self, names: set[str]) -> None:
        self.names = names

    def __dir__(self) -> list[str]:
        return sorted(self.names)

    def __getattr__(self, name: str) -> object:
        if name not in self.names:
            raise AttributeError(name)
        return SimpleNamespace(get_rna_type=lambda: object())


class FakeOperators:
    def __init__(self, identifiers: set[str]) -> None:
        self.namespaces: dict[str, set[str]] = {}
        for identifier in identifiers:
            namespace, name = identifier.split(".")
            self.namespaces.setdefault(namespace, set()).add(name)

    def __dir__(self) -> list[str]:
        return sorted(self.namespaces)

    def __getattr__(self, namespace: str) -> FakeNamespace:
        if namespace not in self.namespaces:
            raise AttributeError(namespace)
        return FakeNamespace(self.namespaces[namespace])


class BlenderSmokeContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = ROOT / "dist" / ("blender-smoke-" + "0" * 32)
        real_is_dir = Path.is_dir
        is_dir_patch = mock.patch.object(
            Path, "is_dir", lambda path: path == self.profile or real_is_dir(path)
        )
        is_dir_patch.start()
        self.addCleanup(is_dir_patch.stop)
        self.resource_paths = {
            resource: str(self.profile / resource.lower())
            for resource in ("CONFIG", "SCRIPTS", "DATAFILES", "EXTENSIONS")
        }
        self.bpy = SimpleNamespace(
            app=SimpleNamespace(version=(5, 2, 2)),
            utils=SimpleNamespace(user_resource=self.resource_paths.__getitem__),
            ops=FakeOperators(set()),
        )
        spec = importlib.util.spec_from_file_location(
            "n3_blender_smoke_contract", ROOT / "tools" / "blender_extension_smoke.py"
        )
        assert spec is not None and spec.loader is not None
        self.smoke = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {"bpy": self.bpy}):
            spec.loader.exec_module(self.smoke)
        self.environment = {"N3_BLENDER_TEST_PROFILE": str(self.profile)}
        self.environment.update(
            {f"BLENDER_USER_{resource}": path for resource, path in self.resource_paths.items()}
        )
        self.environment["BLENDER_USER_RESOURCES"] = str(self.profile / "resources")
        for name in ("TEMP", "TMP", "TMPDIR"):
            self.environment[name] = str(self.profile / "scratch")

    def test_requires_exact_blender_522(self) -> None:
        with mock.patch.dict(os.environ, self.environment, clear=True):
            self.assertEqual(self.smoke.check_environment(), self.profile.resolve())
            for version in ((5, 2, 0), (5, 2, 1), (5, 2, 3), (5, 3, 0)):
                with self.subTest(version=version):
                    self.bpy.app.version = version
                    with self.assertRaisesRegex(RuntimeError, "5.2.2 required"):
                        self.smoke.check_environment()

    def test_rejects_missing_or_escaping_blender_resources(self) -> None:
        for resource in self.resource_paths:
            with self.subTest(resource=resource, kind="missing environment"):
                environment = dict(self.environment)
                del environment[f"BLENDER_USER_{resource}"]
                with mock.patch.dict(os.environ, environment, clear=True):
                    with self.assertRaisesRegex(RuntimeError, "not set"):
                        self.smoke.check_environment()
            with self.subTest(resource=resource, kind="environment escape"):
                environment = dict(self.environment)
                environment[f"BLENDER_USER_{resource}"] = str(ROOT)
                with mock.patch.dict(os.environ, environment, clear=True):
                    with self.assertRaisesRegex(RuntimeError, "escapes the profile"):
                        self.smoke.check_environment()
            with self.subTest(resource=resource, kind="actual path escape"):
                original = self.resource_paths[resource]
                self.resource_paths[resource] = str(ROOT)
                try:
                    with mock.patch.dict(os.environ, self.environment, clear=True):
                        with self.assertRaisesRegex(RuntimeError, "outside the profile"):
                            self.smoke.check_environment()
                finally:
                    self.resource_paths[resource] = original

    def test_rejects_nonisolated_profile_scratch_and_python_overrides(self) -> None:
        for name, value in (
            ("N3_BLENDER_TEST_PROFILE", str(ROOT)),
            ("BLENDER_USER_RESOURCES", str(ROOT)),
            ("TEMP", str(ROOT)),
            ("TMP", str(ROOT)),
            ("TMPDIR", str(ROOT)),
            ("PYTHONPATH", str(ROOT)),
            ("BLENDER_SYSTEM_SCRIPTS", str(ROOT)),
        ):
            with self.subTest(name=name):
                environment = dict(self.environment)
                environment[name] = value
                with mock.patch.dict(os.environ, environment, clear=True):
                    with self.assertRaises(RuntimeError):
                        self.smoke.check_environment()

    def test_requires_nine_imports_and_rejects_any_new_export(self) -> None:
        expected = set(self.smoke.EXPECTED_IMPORTS)
        baseline = {"wm.save_as_mainfile", "export_scene.existing_other_addon"}
        registration = SimpleNamespace(
            _CLASSES=[SimpleNamespace(bl_idname=name) for name in sorted(expected)]
        )
        self.bpy.ops = FakeOperators(baseline | expected)
        self.smoke.check_operators(registration, baseline)

        for changed in (
            baseline | (expected - {"import_scene.n3_skin"}),
            baseline | expected | {"export_scene.n3_writer"},
            baseline | expected | {"export_scene.not_named_n3"},
            expected,
        ):
            with self.subTest(changed=changed):
                self.bpy.ops = FakeOperators(changed)
                with self.assertRaisesRegex(RuntimeError, "nine new imports and zero exports"):
                    self.smoke.check_operators(registration, baseline)

        self.bpy.ops = FakeOperators(baseline | expected)
        registration._CLASSES.append(SimpleNamespace(bl_idname="export_scene.n3_writer"))
        with self.assertRaisesRegex(RuntimeError, "unexpected operator classes"):
            self.smoke.check_operators(registration, baseline)

    def test_rejects_preexisting_n3_operators(self) -> None:
        self.bpy.ops = FakeOperators({"import_scene.n3_bm"})
        with self.assertRaisesRegex(RuntimeError, "unexpected N3 operators"):
            self.smoke.require_no_n3_operators()


@unittest.skipUnless(
    os.name == "nt" and POWERSHELL,
    "The wrapper contract requires Windows PowerShell",
)
class BlenderWrapperArgumentsTests(unittest.TestCase):
    def test_source_and_installed_modes_are_passed_as_whole_arguments(self) -> None:
        dist = ROOT / "dist"
        dist.mkdir(exist_ok=True)
        scratch = dist / f"wrapper arguments {uuid.uuid4().hex}"
        scratch.mkdir()
        self.addCleanup(shutil.rmtree, scratch, ignore_errors=True)
        project = scratch / "synthetic project"
        tools = project / "tools"
        tools.mkdir(parents=True)
        (project / "blender_manifest.toml").write_text(
            'version = "1.0.0"\n', encoding="utf-8"
        )
        wrapper = tools / "test_blender.ps1"
        wrapper.write_bytes((ROOT / "tools" / "test_blender.ps1").read_bytes())
        (tools / "check_manifest.py").write_text(
            "print('synthetic manifest')\n", encoding="utf-8"
        )
        (tools / "check_extension_archive.py").write_text(
            "from pathlib import Path\n"
            "import sys\n"
            "if not Path(sys.argv[1]).is_file(): raise SystemExit(1)\n",
            encoding="utf-8",
        )
        (tools / "blender_extension_smoke.py").write_text("", encoding="utf-8")
        fake_blender = scratch / "fake_blender.ps1"
        fake_blender.write_text(
            """\
if ($args.Count -eq 1 -and $args[0] -eq '--version') {
    Write-Output 'Blender 5.2.2 LTS'
    exit 0
}
[System.IO.File]::WriteAllText(
    $env:N3_WRAPPER_TEST_ARGUMENTS,
    (ConvertTo-Json -Compress -InputObject @($args))
)
exit 0
""",
            encoding="utf-8",
        )
        project_dist = project / "dist"
        project_dist.mkdir()
        archive = project_dist / "wrapper contract.zip"
        archive.write_bytes(b"synthetic")

        arguments_file = scratch / "arguments.json"
        environment = {
            **os.environ,
            "N3_WRAPPER_TEST_ARGUMENTS": str(arguments_file),
            "PYTHONDONTWRITEBYTECODE": "1",
            "TEMP": str(scratch),
            "TMP": str(scratch),
            "TMPDIR": str(scratch),
        }
        cases = (
            ((), ["source"]),
            (("-ArchivePath", str(archive)), ["installed", str(archive)]),
        )
        for extra, expected in cases:
            with self.subTest(mode=expected[0]):
                arguments_file.unlink(missing_ok=True)
                result = subprocess.run(
                    [
                        POWERSHELL,
                        "-NoProfile",
                        "-NonInteractive",
                        "-File",
                        str(wrapper),
                        "-BlenderPath",
                        str(fake_blender),
                        *extra,
                    ],
                    cwd=project,
                    env=environment,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                self.assertEqual(
                    result.returncode, 0, f"{result.stdout}\n{result.stderr}"
                )
                arguments = json.loads(arguments_file.read_text(encoding="utf-8"))
                script_index = arguments.index("--python") + 1
                self.assertEqual(
                    arguments[script_index],
                    str(tools / "blender_extension_smoke.py"),
                )
                self.assertEqual(arguments[script_index + 1 :], expected)


if __name__ == "__main__":
    unittest.main()
