from __future__ import annotations

import argparse
import hashlib
import stat
import sys
import zipfile
from pathlib import Path
from typing import BinaryIO, Callable

if __package__:
    from .check_extension_archive import check_archive
    from .check_manifest import (
        PROJECT_ROOT,
        ContractError,
        ExtensionManifest,
        _is_link_or_reparse_point,
        load_manifest,
        read_source_bytes,
    )
else:
    from check_extension_archive import check_archive
    from check_manifest import (
        PROJECT_ROOT,
        ContractError,
        ExtensionManifest,
        _is_link_or_reparse_point,
        load_manifest,
        read_source_bytes,
    )


def write_candidate(
    destination: BinaryIO,
    manifest: ExtensionManifest,
    source_bytes: Callable[[str], bytes],
) -> None:
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in manifest.archive_paths:
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, source_bytes(path), compresslevel=9)


def build_candidate(root: Path = PROJECT_ROOT) -> Path:
    root = Path(root).absolute()
    manifest = load_manifest(root)
    dist = root / "dist"
    try:
        dist.mkdir(exist_ok=True)
        dist_stat = dist.lstat()
    except OSError as error:
        raise ContractError(f"cannot create or inspect dist: {error}") from error
    if _is_link_or_reparse_point(dist_stat) or not stat.S_ISDIR(dist_stat.st_mode):
        raise ContractError("dist must be a real directory, not a symlink or reparse point")
    output = dist / f"{manifest.identifier}-{manifest.version}-ci-candidate.zip"
    try:
        with output.open("xb") as file:
            try:
                write_candidate(file, manifest, lambda path: read_source_bytes(root, path))
            except BaseException:
                file.close()
                output.unlink(missing_ok=True)
                raise
    except FileExistsError as error:
        raise ContractError(f"refusing to overwrite existing CI candidate: {output}") from error
    except OSError as error:
        raise ContractError(f"cannot write CI candidate: {error}") from error
    try:
        check_archive(output, root)
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a local CI candidate; this is not a Blender release ZIP."
    )
    parser.add_argument("--source-dir", type=Path, default=PROJECT_ROOT)
    args = parser.parse_args(argv)
    try:
        output = build_candidate(args.source_dir)
        with output.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
    except (ContractError, OSError) as error:
        print(f"CI candidate FAILED: {error}", file=sys.stderr)
        return 1
    print(f"CI candidate OK (not a release): {output}; SHA-256 {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
