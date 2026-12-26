from __future__ import annotations

import argparse
from dataclasses import dataclass
import re
import stat
import sys
import tomllib
from pathlib import Path, PureWindowsPath
from typing import Any, Iterable


PROJECT_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = "blender_manifest.toml"

# This independent allowlist makes changes to the archive's contents explicit.
# Blender itself adds the manifest, so it must not appear in build.paths.
REQUIRED_BUILD_PATHS = (
    "__init__.py",
    "LICENSE",
    "README.md",
    "docs/ATTACHMENT-EVIDENCE.md",
    "docs/DEVELOPMENT.md",
    "docs/FORMATS.md",
    "docs/RELEASE.md",
    "docs/ROADMAP.md",
    "docs/ROOT-MOTION.md",
    "docs/RUNTIME-ANIMATION.md",
    "docs/images/n3-character-animation.gif",
    "docs/images/n3-character-import.png",
    "docs/images/n3-character-rig.png",
    "docs/images/n3-inphyy-render.png",
    "docs/images/n3-level-import.png",
    "docs/images/n3-navigation-import.png",
    "docs/images/n3-prop-import.png",
    "n3_blender/__init__.py",
    "n3_blender/animation.py",
    "n3_blender/attachment_graph.py",
    "n3_blender/attachment_preview.py",
    "n3_blender/binary.py",
    "n3_blender/blender_attachment.py",
    "n3_blender/blender_camera.py",
    "n3_blender/blender_character.py",
    "n3_blender/blender_import.py",
    "n3_blender/blender_level.py",
    "n3_blender/blender_navigation.py",
    "n3_blender/blender_prop_attribute.py",
    "n3_blender/blender_resource.py",
    "n3_blender/blender_skin.py",
    "n3_blender/blender_terrain.py",
    "n3_blender/bsmap.py",
    "n3_blender/camera.py",
    "n3_blender/character.py",
    "n3_blender/corpus_report.py",
    "n3_blender/dependencies.py",
    "n3_blender/errors.py",
    "n3_blender/forensics.py",
    "n3_blender/identity.py",
    "n3_blender/level.py",
    "n3_blender/model.py",
    "n3_blender/navigation.py",
    "n3_blender/package.py",
    "n3_blender/prop_attribute.py",
    "n3_blender/registration.py",
    "n3_blender/resource_package.py",
    "n3_blender/signal_capture.py",
    "n3_blender/signals.py",
    "n3_blender/skin.py",
    "n3_blender/terrain_material.py",
    "n3_blender/texture.py",
)


class ContractError(ValueError):
    """The extension manifest, source tree, or archive violates the contract."""


@dataclass(frozen=True)
class ExtensionManifest:
    identifier: str
    version: str
    build_paths: tuple[str, ...]

    @property
    def archive_paths(self) -> tuple[str, ...]:
        return (MANIFEST_PATH, *self.build_paths)


def validate_relative_path(path: object) -> str:
    if not isinstance(path, str) or not path:
        raise ContractError(f"path must be a nonempty string: {path!r}")
    if (
        "\\" in path
        or path.startswith("/")
        or PureWindowsPath(path).drive
        or ":" in path
        or any(ord(char) < 32 or ord(char) == 127 for char in path)
    ):
        raise ContractError(f"unsafe path: {path!r}")
    if any(part in ("", ".", "..") for part in path.split("/")):
        raise ContractError(f"unsafe path: {path!r}")
    return path


def validate_unique_paths(paths: Iterable[str]) -> None:
    # Check directory components as well as complete names on case-insensitive
    # filesystems, and reject a file that is also used as a parent directory.
    seen: dict[str, tuple[str, bool]] = {}
    for path in paths:
        validate_relative_path(path)
        parts = path.split("/")
        for index in range(len(parts)):
            prefix = "/".join(parts[: index + 1])
            is_file = index == len(parts) - 1
            previous = seen.get(prefix.casefold())
            if previous is not None:
                previous_name, previous_is_file = previous
                if previous_name != prefix:
                    raise ContractError(
                        f"case-colliding paths: {previous_name!r}, {prefix!r}"
                    )
                if is_file and previous_is_file:
                    raise ContractError(f"duplicate path: {prefix!r}")
                if is_file != previous_is_file:
                    raise ContractError(f"file/directory path collision: {prefix!r}")
            else:
                seen[prefix.casefold()] = (prefix, is_file)


def validate_manifest_data(data: dict[str, Any]) -> ExtensionManifest:
    if not isinstance(data, dict):
        raise ContractError("manifest must be a TOML table")
    for key, expected in (
        ("schema_version", "1.0.0"),
        ("id", "n3_asset_tools"),
        ("type", "add-on"),
        ("blender_version_min", "5.2.0"),
    ):
        if data.get(key) != expected:
            raise ContractError(f"{key} must be {expected!r}")
    for key in ("name", "tagline", "maintainer"):
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ContractError(f"{key} must be a nonempty string")
    version = data.get("version")
    if not isinstance(version, str) or not re.fullmatch(
        r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)",
        version,
    ):
        raise ContractError("version must be a numeric major.minor.patch")
    if data.get("license") != ["SPDX:GPL-3.0-or-later"]:
        raise ContractError("license must declare SPDX:GPL-3.0-or-later")
    if data.get("tags") != ["Import-Export"]:
        raise ContractError("tags must identify the Import-Export add-on")
    permissions = data.get("permissions")
    if (
        not isinstance(permissions, dict)
        or set(permissions) != {"files"}
        or not isinstance(permissions.get("files"), str)
        or not permissions["files"].strip()
    ):
        raise ContractError("only a nonempty files permission is allowed")
    if "wheels" in data or "platforms" in data:
        raise ContractError("implicit wheels and platform-specific builds are not allowed")

    build = data.get("build")
    if not isinstance(build, dict) or set(build) != {"paths"}:
        raise ContractError("[build] must contain only the literal paths list")
    paths = build["paths"]
    if not isinstance(paths, list) or not paths:
        raise ContractError("[build].paths must be a nonempty list")
    for path in paths:
        validate_relative_path(path)
    if any(path.casefold() == MANIFEST_PATH.casefold() for path in paths):
        raise ContractError("the manifest is implicit and must not be in build.paths")
    validate_unique_paths((MANIFEST_PATH, *paths))

    expected = set(REQUIRED_BUILD_PATHS)
    actual = set(paths)
    missing, unexpected = sorted(expected - actual), sorted(actual - expected)
    if missing or unexpected:
        raise ContractError(
            f"build.paths differs from the curated allowlist; "
            f"missing={missing!r}; unexpected={unexpected!r}"
        )
    return ExtensionManifest(data["id"], version, tuple(paths))


def _is_link_or_reparse_point(st: Any) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0) & 0x400
    )


def checked_directory_chain(path: Path) -> Path:
    directory = Path(path).absolute()
    for current in (*reversed(directory.parents), directory):
        try:
            st = current.lstat()
        except OSError as error:
            raise ContractError(f"missing or inaccessible source directory: {current}: {error}") from error
        if _is_link_or_reparse_point(st):
            raise ContractError(f"symlink or reparse point in directory path: {current}")
        if not stat.S_ISDIR(st.st_mode):
            raise ContractError(f"source parent is not a directory: {current}")
    return directory


def checked_source_file(root: Path, relative_path: str) -> Path:
    validate_relative_path(relative_path)
    current = checked_directory_chain(root)
    parts = relative_path.split("/")
    for index, part in enumerate(parts):
        current = current / part
        try:
            st = current.lstat()
        except OSError as error:
            raise ContractError(f"missing or inaccessible source path: {current}: {error}") from error
        if _is_link_or_reparse_point(st):
            raise ContractError(f"symlink or reparse point in source path: {current}")
        is_leaf = index == len(parts) - 1
        if is_leaf and not stat.S_ISREG(st.st_mode):
            raise ContractError(f"source is not a regular file: {current}")
        if not is_leaf and not stat.S_ISDIR(st.st_mode):
            raise ContractError(f"source parent is not a directory: {current}")
    return current


def read_source_bytes(root: Path, relative_path: str) -> bytes:
    path = checked_source_file(root, relative_path)
    try:
        return path.read_bytes()
    except OSError as error:
        raise ContractError(f"cannot read source file {relative_path!r}: {error}") from error


def load_manifest(root: Path = PROJECT_ROOT) -> ExtensionManifest:
    try:
        data = tomllib.loads(read_source_bytes(root, MANIFEST_PATH).decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ContractError(f"invalid manifest TOML: {error}") from error
    manifest = validate_manifest_data(data)
    for path in manifest.build_paths:
        checked_source_file(root, path)
    license_bytes = read_source_bytes(root, "LICENSE")
    for required in (
        b"GNU GENERAL PUBLIC LICENSE",
        b"Version 3, 29 June 2007",
        b"END OF TERMS AND CONDITIONS",
    ):
        if required not in license_bytes:
            raise ContractError(f"LICENSE is missing required text: {required!r}")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the Blender extension manifest and source files.")
    parser.add_argument("--source-dir", type=Path, default=PROJECT_ROOT)
    args = parser.parse_args(argv)
    try:
        manifest = load_manifest(args.source_dir)
    except ContractError as error:
        print(f"Manifest check FAILED: {error}", file=sys.stderr)
        return 1
    print(
        f"Manifest OK: {manifest.identifier} {manifest.version}; "
        f"{len(manifest.archive_paths)} archive files including the implicit manifest"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
