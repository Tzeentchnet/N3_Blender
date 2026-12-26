from __future__ import annotations

import importlib
import importlib.util
import os
import re
import runpy
import sys
import zipfile
from pathlib import Path

import bpy

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXPECTED_IMPORTS = frozenset(
    {
        "import_scene.n3_bm",
        "import_scene.n3_skin",
        "import_scene.n3_character_package",
        "import_scene.n3_static_resource_package",
        "import_scene.n3_bsmap_terrain_package",
        "import_scene.n3_level_package",
        "import_scene.n3_navigation_package",
        "import_scene.n3_camera_package",
        "import_scene.n3_detached_attachment",
    }
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def check_environment() -> Path:
    require(tuple(bpy.app.version) == (5, 2, 2), f"Blender 5.2.2 required, got {bpy.app.version!r}")
    profile_value = os.environ.get("N3_BLENDER_TEST_PROFILE")
    require(bool(profile_value), "isolated Blender profile is required")
    profile_path = Path(profile_value)
    require(profile_path.is_absolute(), "profile path must be absolute")
    require(not profile_path.is_symlink() and not profile_path.is_junction(), "profile must not be a link")
    profile = profile_path.resolve()
    dist = PROJECT_ROOT / "dist"
    require(not dist.is_symlink() and not dist.is_junction(), "dist must not be a link")
    require(
        profile.parent == dist.resolve()
        and re.fullmatch(r"blender-smoke-[0-9a-f]{32}", profile.name) is not None
        and profile.is_dir(),
        "profile must be a dedicated blender-smoke directory in dist",
    )
    for resource in ("CONFIG", "SCRIPTS", "DATAFILES", "EXTENSIONS"):
        variable = os.environ.get(f"BLENDER_USER_{resource}")
        require(bool(variable), f"BLENDER_USER_{resource} is not set")
        require(Path(variable).resolve().is_relative_to(profile), f"{resource} environment escapes the profile")
        actual = bpy.utils.user_resource(resource)
        require(bool(actual), f"Blender has no {resource} user directory")
        require(Path(actual).resolve().is_relative_to(profile), f"{resource} resolves outside the profile: {actual}")
    for name in ("BLENDER_USER_RESOURCES", "TEMP", "TMP", "TMPDIR"):
        value = os.environ.get(name)
        require(bool(value) and Path(value).resolve().is_relative_to(profile), f"{name} must be inside the profile")
    for name in (
        "BLENDER_SYSTEM_SCRIPTS",
        "BLENDER_SYSTEM_EXTENSIONS",
        "BLENDER_SYSTEM_DATAFILES",
        "BLENDER_SYSTEM_PYTHON",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONUSERBASE",
    ):
        require(not os.environ.get(name), f"{name} must be unset in the isolated profile")
    return profile


def registered_operators() -> set[str]:
    result = set()
    for namespace in dir(bpy.ops):
        for name in dir(getattr(bpy.ops, namespace)):
            result.add(f"{namespace}.{name}")
    return result


def registered_n3_operators() -> set[str]:
    return {
        identifier
        for identifier in registered_operators()
        if identifier.partition(".")[2].lower().startswith("n3")
    }


def check_operators(registration: object, baseline: set[str]) -> None:
    classes = registration._CLASSES
    declared = [cls.bl_idname for cls in classes]
    require(len(declared) == 9 and set(declared) == EXPECTED_IMPORTS, f"unexpected operator classes: {declared!r}")
    actual = registered_operators()
    require(
        actual - baseline == EXPECTED_IMPORTS and baseline <= actual,
        f"expected nine new imports and zero exports; "
        f"added={sorted(actual - baseline)!r}, removed={sorted(baseline - actual)!r}",
    )
    require(registered_n3_operators() == EXPECTED_IMPORTS, "unexpected registered N3 operators")
    for identifier in EXPECTED_IMPORTS:
        namespace, name = identifier.split(".")
        require(
            getattr(getattr(bpy.ops, namespace), name).get_rna_type() is not None,
            f"operator is not registered: {identifier}",
        )
    print("N3 operator contract passed: 9 imports, 0 exports")


def require_no_n3_operators() -> None:
    actual = registered_n3_operators()
    require(not actual, f"unexpected N3 operators before/after registration: {sorted(actual)!r}")


def test_source() -> None:
    require_no_n3_operators()
    baseline = registered_operators()
    sys.path.insert(0, str(PROJECT_ROOT))
    registration = importlib.import_module("n3_blender.registration")
    require(
        Path(registration.__file__).resolve().is_relative_to(PROJECT_ROOT),
        "source smoke test imported a different add-on",
    )
    registration.register()
    try:
        check_operators(registration, baseline)
    finally:
        registration.unregister()
    require_no_n3_operators()
    require(registered_operators() == baseline, "source unregister changed unrelated operators")
    runpy.run_path(str(PROJECT_ROOT / "tests" / "blender_smoke.py"), run_name="__main__")
    runpy.run_path(
        str(PROJECT_ROOT / "tests" / "blender_attachment_smoke.py"),
        run_name="__main__",
    )
    runpy.run_path(
        str(PROJECT_ROOT / "tests" / "blender_import_safety_smoke.py"),
        run_name="__main__",
    )
    runpy.run_path(
        str(PROJECT_ROOT / "tests" / "blender_deformation_matrix_smoke.py"),
        run_name="__main__",
    )
    require_no_n3_operators()
    print("N3 source and save/reopen gate passed")


def test_installed(profile: Path, archive: Path) -> None:
    require_no_n3_operators()
    repo_dir = profile / "installed-repository"
    repo_dir.mkdir()
    repo = bpy.context.preferences.extensions.repos.new(
        name="N3 isolated smoke",
        module="n3_smoke",
        custom_directory=str(repo_dir),
        remote_url="",
        source="USER",
    )
    require(repo.module == "n3_smoke", f"unexpected repository module: {repo.module!r}")
    require(Path(repo.directory).resolve() == repo_dir.resolve(), "repository escaped the profile")
    baseline = registered_operators()
    result = bpy.ops.extensions.package_install_files(
        filepath=str(archive.resolve()), repo=repo.module, enable_on_install=True
    )
    require(result == {"FINISHED"}, f"extension install failed: {result!r}")

    package_dir = repo_dir / "n3_asset_tools"
    with zipfile.ZipFile(archive, "r") as zipped:
        for info in zipped.infolist():
            installed = package_dir.joinpath(*info.filename.split("/"))
            require(installed.resolve().is_relative_to(package_dir.resolve()), "installed path escaped the repository")
            require(installed.is_file(), f"missing installed file: {info.filename}")
            require(installed.read_bytes() == zipped.read(info), f"installed file differs: {info.filename}")

    module_name = "bl_ext.n3_smoke.n3_asset_tools"
    module = importlib.import_module(module_name)
    require(
        Path(module.__file__).resolve() == (package_dir / "__init__.py").resolve(),
        "installed smoke test imported the source tree instead of the ZIP",
    )
    require(bpy.context.preferences.addons.get(module_name) is not None, "installed extension is not enabled")
    registration = importlib.import_module(f"{module_name}.n3_blender.registration")
    require(
        Path(registration.__file__).resolve().is_relative_to(package_dir.resolve()),
        "installed registration was not loaded from the ZIP",
    )
    check_operators(registration, baseline)

    spec = importlib.util.spec_from_file_location("n3_synthetic_fixtures", PROJECT_ROOT / "tests" / "fixtures.py")
    require(spec is not None and spec.loader is not None, "cannot load synthetic test fixtures")
    fixtures = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixtures)
    record = fixtures.make_record(
        name="Installed Smoke",
        positions=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
        indices=[0, 1, 2],
    )
    model_path = profile / "synthetic-installed.bm"
    model_path.write_bytes(fixtures.make_bm([record]))
    before = {obj.name for obj in bpy.data.objects}
    result = bpy.ops.import_scene.n3_bm(filepath=str(model_path), load_textures=False)
    require(result == {"FINISHED"}, f"installed synthetic import failed: {result!r}")
    imported = [obj for obj in bpy.data.objects if obj.name not in before and obj.type == "MESH"]
    require(len(imported) == 1, f"expected one imported mesh, found {len(imported)}")
    object_name = imported[0].name
    scene_path = profile / "synthetic-installed.blend"
    require(bpy.ops.wm.save_as_mainfile(filepath=str(scene_path)) == {"FINISHED"}, "save failed")
    require(bpy.ops.wm.open_mainfile(filepath=str(scene_path)) == {"FINISHED"}, "reopen failed")
    require(object_name in bpy.data.objects, "installed import did not survive save/reopen")
    check_operators(registration, baseline)
    print("N3 isolated ZIP install, synthetic import, and save/reopen gate passed")


def main() -> None:
    profile = check_environment()
    require("--" in sys.argv, "expected source or installed smoke mode")
    args = sys.argv[sys.argv.index("--") + 1 :]
    if args == ["source"]:
        test_source()
    elif len(args) == 2 and args[0] == "installed":
        test_installed(profile, Path(args[1]))
    else:
        raise RuntimeError(f"invalid smoke arguments: {args!r}")


if __name__ == "__main__":
    main()
