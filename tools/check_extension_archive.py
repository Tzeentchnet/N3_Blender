from __future__ import annotations

import argparse
import hashlib
import os
import stat
import struct
import sys
import zipfile
import zlib
from pathlib import Path
from typing import BinaryIO, Callable

if __package__:
    from .check_manifest import (
        PROJECT_ROOT,
        ContractError,
        ExtensionManifest,
        _is_link_or_reparse_point,
        checked_directory_chain,
        load_manifest,
        read_source_bytes,
        validate_relative_path,
        validate_unique_paths,
    )
else:
    from check_manifest import (
        PROJECT_ROOT,
        ContractError,
        ExtensionManifest,
        _is_link_or_reparse_point,
        checked_directory_chain,
        load_manifest,
        read_source_bytes,
        validate_relative_path,
        validate_unique_paths,
    )


def _validate_local_header(zipped: zipfile.ZipFile, info: zipfile.ZipInfo) -> int:
    file = zipped.fp
    if file is None:
        raise ContractError("ZIP archive closed unexpectedly")
    file.seek(info.header_offset)
    header = file.read(30)
    if len(header) != 30 or header[:4] != b"PK\x03\x04":
        raise ContractError(f"invalid local ZIP header: {info.filename!r}")
    flags, compression = struct.unpack_from("<HH", header, 6)
    if flags & (0x0001 | 0x0040 | 0x2000):
        raise ContractError(f"encrypted ZIP member: {info.filename!r}")
    if flags != info.flag_bits or compression != info.compress_type:
        raise ContractError(f"inconsistent local ZIP header: {info.filename!r}")
    crc, compressed_size, file_size = struct.unpack_from("<III", header, 14)
    name_size, extra_size = struct.unpack_from("<HH", header, 26)
    if extra_size:
        raise ContractError(f"local ZIP extra fields are not allowed: {info.filename!r}")
    expected = (info.CRC, info.compress_size, info.file_size)
    if any(value > 0xFFFFFFFF for value in expected[1:]):
        raise ContractError(f"ZIP64 members are not supported: {info.filename!r}")
    end = info.header_offset + 30 + name_size + info.compress_size
    if flags & 0x0008:
        if any(value not in (0, actual) for value, actual in zip(
            (crc, compressed_size, file_size), expected, strict=True
        )):
            raise ContractError(f"CRC or size differs in local ZIP header: {info.filename!r}")
        file.seek(end)
        descriptor = file.read(16)
        if (
            len(descriptor) >= 16
            and descriptor[:4] == b"PK\x07\x08"
            and struct.unpack_from("<III", descriptor, 4) == expected
        ):
            end += 16
        elif len(descriptor) >= 12 and struct.unpack_from("<III", descriptor) == expected:
            end += 12
        else:
            raise ContractError(f"invalid CRC or size in ZIP data descriptor: {info.filename!r}")
    elif (crc, compressed_size, file_size) != expected:
        raise ContractError(f"CRC or size differs in local ZIP header: {info.filename!r}")
    return end


def _validate_envelope(zipped: zipfile.ZipFile, infos: list[zipfile.ZipInfo]) -> None:
    file = zipped.fp
    if file is None:
        raise ContractError("ZIP archive closed unexpectedly")
    if zipped.comment:
        raise ContractError("ZIP comments are not allowed")
    file.seek(0, os.SEEK_END)
    if file.tell() < 22:
        raise ContractError("truncated ZIP archive")
    archive_size = file.tell()
    file.seek(-22, os.SEEK_END)
    end = file.read(22)
    if end[:4] != b"PK\x05\x06" or end[-2:] != b"\0\0":
        raise ContractError("ZIP has a trailing payload or unsupported end record")
    _, disk, central_disk, disk_count, count, central_size, central_offset, _ = struct.unpack(
        "<4sHHHHIIH", end
    )
    if (
        disk != 0
        or central_disk != 0
        or disk_count != count
        or count != len(infos)
        or central_offset != zipped.start_dir
        or central_offset + central_size != archive_size - 22
    ):
        raise ContractError("unsupported or inconsistent ZIP central directory")
    if infos and min(info.header_offset for info in infos) != 0:
        raise ContractError("ZIP has a leading payload")


def validate_zip(
    archive: Path | BinaryIO,
    manifest: ExtensionManifest,
    source_bytes: Callable[[str], bytes],
) -> int:
    try:
        with zipfile.ZipFile(archive, "r") as zipped:
            infos = zipped.infolist()
            _validate_envelope(zipped, infos)
            names = []
            member_ends = {}
            for info in infos:
                name = validate_relative_path(info.orig_filename)
                if info.filename != name:
                    raise ContractError(f"normalized ZIP member name is unsafe: {name!r}")
                if info.comment or info.extra:
                    raise ContractError(f"ZIP member comments and extra fields are not allowed: {name!r}")
                if info.flag_bits & (0x0001 | 0x0040 | 0x2000):
                    raise ContractError(f"encrypted ZIP member: {name!r}")
                mode = info.external_attr >> 16
                file_type = stat.S_IFMT(mode)
                if (
                    stat.S_ISLNK(mode)
                    or info.external_attr & 0x400
                    or file_type not in (0, stat.S_IFREG)
                ):
                    raise ContractError(f"symlink or non-regular ZIP member: {name!r}")
                if info.is_dir() or info.external_attr & 0x10:
                    raise ContractError(f"directory ZIP member is not allowed: {name!r}")
                member_ends[info.header_offset] = _validate_local_header(zipped, info)
                names.append(name)

            validate_unique_paths(names)
            ordered_offsets = sorted(member_ends)
            for index, offset in enumerate(ordered_offsets):
                next_offset = (
                    ordered_offsets[index + 1]
                    if index + 1 < len(ordered_offsets)
                    else zipped.start_dir
                )
                if member_ends[offset] != next_offset:
                    raise ContractError("ZIP has unexpected data or overlapping members")
            expected, actual = set(manifest.archive_paths), set(names)
            missing, unexpected = sorted(expected - actual), sorted(actual - expected)
            if missing or unexpected:
                raise ContractError(
                    f"archive contents differ from the manifest; "
                    f"missing={missing!r}; unexpected={unexpected!r}"
                )

            for info in infos:
                expected_bytes = source_bytes(info.filename)
                if info.file_size != len(expected_bytes):
                    raise ContractError(f"source/archive byte mismatch: {info.filename!r}")
                try:
                    actual_bytes = zipped.read(info)
                except (zipfile.BadZipFile, EOFError, OSError, RuntimeError, NotImplementedError, zlib.error) as error:
                    raise ContractError(
                        f"cannot read ZIP member or CRC failed: {info.filename!r}: {error}"
                    ) from error
                if actual_bytes != expected_bytes:
                    raise ContractError(f"source/archive byte mismatch: {info.filename!r}")
            return len(infos)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError, UnicodeError, struct.error) as error:
        raise ContractError(f"invalid or unreadable ZIP archive: {error}") from error


def check_archive(archive_path: Path, root: Path = PROJECT_ROOT) -> int:
    archive_path = Path(archive_path).absolute()
    checked_directory_chain(archive_path.parent)
    try:
        archive_stat = archive_path.lstat()
    except OSError as error:
        raise ContractError(f"missing or inaccessible ZIP archive: {error}") from error
    if _is_link_or_reparse_point(archive_stat) or not stat.S_ISREG(archive_stat.st_mode):
        raise ContractError(f"ZIP archive must be a regular file, not a symlink: {archive_path}")
    manifest = load_manifest(root)
    return validate_zip(
        archive_path, manifest, lambda path: read_source_bytes(root, path)
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a Blender extension ZIP against its source.")
    parser.add_argument("archive", type=Path)
    parser.add_argument("--source-dir", type=Path, default=PROJECT_ROOT)
    args = parser.parse_args(argv)
    try:
        count = check_archive(args.archive, args.source_dir)
        with args.archive.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
    except (ContractError, OSError) as error:
        print(f"Archive check FAILED: {error}", file=sys.stderr)
        return 1
    print(f"Archive OK: {count} files match the source; SHA-256 {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
