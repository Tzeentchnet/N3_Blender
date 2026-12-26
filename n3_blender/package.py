from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from pathlib import Path, PurePosixPath
import struct
import zlib

from .binary import decode_fixed_ascii
from .errors import N3FormatError


PACKAGE_FORMAT_PROFILE = "n3.pak.read-v1"
PACKAGE_BYTE_ORDER = "big-endian"

_HEADER_SIZE = 0x800
_ENTRY_NAME_SIZE = 0x100
_ENTRY_SIZE = 0x10C
_MAX_SOURCE_SIZE = 128 * 1024 * 1024
_MAX_DECOMPRESSED_SIZE = 128 * 1024 * 1024
_MAX_ENTRY_COUNT = 4096
_MAX_MEMBER_SIZE = 128 * 1024 * 1024
_U32 = struct.Struct(">I")
_ENTRY_FIELDS = struct.Struct(">3I")


@dataclass(frozen=True)
class PackageEntry:
    index: int
    name: str
    normalized_name: str
    flags: int
    offset: int
    size: int


@dataclass(frozen=True)
class PackageLookup:
    status: str
    candidates: tuple[PackageEntry, ...]


@dataclass(frozen=True)
class PackageFile:
    entries: tuple[PackageEntry, ...]
    source_label: str
    source_size: int
    source_sha256: str
    decompressed_size: int
    decompressed_sha256: str
    format_profile: str
    byte_order: str
    source_bytes: bytes = field(repr=False, compare=False)
    decompressed_bytes: bytes = field(repr=False, compare=False)

    def lookup(self, name: str) -> PackageLookup:
        normalized = _normalize_member_name(
            name,
            label=f"{self.source_label}: lookup",
        )
        candidates = tuple(
            entry
            for entry in self.entries
            if entry.normalized_name == normalized
        )
        return PackageLookup(
            "resolved"
            if len(candidates) == 1
            else "missing"
            if not candidates
            else "ambiguous",
            candidates,
        )

    def _validate_member(self, entry: PackageEntry) -> None:
        if (
            entry.index < 0
            or entry.index >= len(self.entries)
            or self.entries[entry.index] != entry
        ):
            raise ValueError("Package entry does not belong to this package")

    def member_bytes(self, entry: PackageEntry) -> bytes:
        self._validate_member(entry)
        return self.decompressed_bytes[
            entry.offset : entry.offset + entry.size
        ]

    def member_sha256(self, entry: PackageEntry) -> str:
        self._validate_member(entry)
        member = memoryview(self.decompressed_bytes)[
            entry.offset : entry.offset + entry.size
        ]
        return hashlib.sha256(member).hexdigest()


def find_case_insensitive_sibling(
    source: str | Path,
    expected_name: str,
    *,
    description: str,
) -> Path:
    source_path = Path(source)
    matches = tuple(
        sorted(
            (
                candidate
                for candidate in source_path.parent.iterdir()
                if candidate.is_file()
                and candidate.name.casefold() == expected_name.casefold()
            ),
            key=lambda candidate: candidate.name,
        )
    )
    if not matches:
        raise N3FormatError(
            f"{source_path}: {description} {expected_name!r} is missing"
        )
    if len(matches) > 1:
        raise N3FormatError(
            f"{source_path}: {description} {expected_name!r} is ambiguous"
        )
    return matches[0]


def _normalize_member_name(name: str, *, label: str) -> str:
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        not normalized
        or normalized.startswith("/")
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in path.parts)
        or ":" in normalized
    ):
        raise N3FormatError(
            f"{label}: unsafe package member path {name!r}"
        )
    return "/".join(path.parts).casefold()


def _decompress_package(data: bytes, label: str) -> bytes:
    if len(data) < _HEADER_SIZE + 2:
        raise N3FormatError(
            f"{label}: file is shorter than the PAK header"
        )
    if len(data) > _MAX_SOURCE_SIZE:
        raise N3FormatError(
            f"{label}: PAK file exceeds {_MAX_SOURCE_SIZE} bytes"
        )
    if len(data) % _HEADER_SIZE:
        raise N3FormatError(
            f"{label}: PAK file size is not 2048-byte aligned"
        )
    expected_size = _U32.unpack_from(data)[0]
    if not 1 <= expected_size <= _MAX_DECOMPRESSED_SIZE:
        raise N3FormatError(
            f"{label}: invalid PAK decompressed size {expected_size}"
        )
    if any(data[4:_HEADER_SIZE]):
        raise N3FormatError(
            f"{label}: unsupported PAK header profile "
            "(nonzero reserved header bytes)"
        )

    # Never call flush() here: it inflates unconsumed input without a limit.
    decompressor = zlib.decompressobj()
    try:
        decompressed = decompressor.decompress(
            data[_HEADER_SIZE:],
            expected_size + 1,
        )
    except zlib.error as error:
        raise N3FormatError(
            f"{label}: invalid zlib package payload: {error}"
        ) from error
    if decompressor.unconsumed_tail:
        raise N3FormatError(
            f"{label}: zlib package payload exceeds declared output size"
        )
    if not decompressor.eof:
        raise N3FormatError(
            f"{label}: zlib package payload did not reach end-of-stream"
        )
    if any(decompressor.unused_data):
        raise N3FormatError(
            f"{label}: PAK has nonzero bytes after its zlib stream"
        )
    if len(decompressed) != expected_size:
        raise N3FormatError(
            f"{label}: zlib package payload produced "
            f"{len(decompressed)} bytes; expected {expected_size}"
        )
    return decompressed


def _parse_entries(data: bytes, label: str) -> tuple[PackageEntry, ...]:
    if len(data) < 4:
        raise N3FormatError(
            f"{label}: decompressed PAK has no entry count"
        )
    entry_count = _U32.unpack_from(data)[0]
    if not 1 <= entry_count <= _MAX_ENTRY_COUNT:
        raise N3FormatError(
            f"{label}: invalid PAK entry count {entry_count}"
        )
    table_end = 4 + entry_count * _ENTRY_SIZE
    if table_end > len(data):
        raise N3FormatError(
            f"{label}: PAK entry table exceeds decompressed payload"
        )

    entries = []
    for index in range(entry_count):
        offset = 4 + index * _ENTRY_SIZE
        name = decode_fixed_ascii(
            data[offset : offset + _ENTRY_NAME_SIZE],
            f"PAK entry {index} name",
            label,
        )
        normalized_name = _normalize_member_name(name, label=label)
        flags, member_offset, member_size = _ENTRY_FIELDS.unpack_from(
            data,
            offset + _ENTRY_NAME_SIZE,
        )
        if flags != 0:
            raise N3FormatError(
                f"{label}: PAK entry {index} has unsupported flags "
                f"0x{flags:08X}"
            )
        if member_offset % _HEADER_SIZE:
            raise N3FormatError(
                f"{label}: PAK entry {index} offset "
                f"0x{member_offset:X} is not 2048-byte aligned"
            )
        if not 1 <= member_size <= _MAX_MEMBER_SIZE:
            raise N3FormatError(
                f"{label}: PAK entry {index} has invalid size "
                f"{member_size}"
            )
        if (
            member_offset < table_end
            or member_offset + member_size > len(data)
        ):
            raise N3FormatError(
                f"{label}: PAK entry {index} range "
                f"0x{member_offset:X}+0x{member_size:X} exceeds "
                "the decompressed payload"
            )
        entries.append(
            PackageEntry(
                index,
                name,
                normalized_name,
                flags,
                member_offset,
                member_size,
            )
        )

    ordered = sorted(entries, key=lambda entry: entry.offset)
    for previous, current in zip(ordered, ordered[1:]):
        if previous.offset + previous.size > current.offset:
            raise N3FormatError(
                f"{label}: PAK entries {previous.index} and "
                f"{current.index} overlap"
            )
    return tuple(entries)


def parse_pak(
    data: bytes,
    *,
    label: str = "PAK asset",
) -> PackageFile:
    decompressed = _decompress_package(data, label)
    return PackageFile(
        entries=_parse_entries(decompressed, label),
        source_label=label,
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
        decompressed_size=len(decompressed),
        decompressed_sha256=hashlib.sha256(decompressed).hexdigest(),
        format_profile=PACKAGE_FORMAT_PROFILE,
        byte_order=PACKAGE_BYTE_ORDER,
        source_bytes=data,
        decompressed_bytes=decompressed,
    )


def load_pak(path: str | Path) -> PackageFile:
    source = Path(path)
    try:
        if source.stat().st_size > _MAX_SOURCE_SIZE:
            raise N3FormatError(
                f"{source}: PAK file exceeds {_MAX_SOURCE_SIZE} bytes"
            )
        data = source.read_bytes()
    except OSError as error:
        raise OSError(f"Could not read N3 package {source}: {error}") from error
    return parse_pak(data, label=str(source))
