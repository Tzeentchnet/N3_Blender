from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import struct

from .errors import N3FormatError
from .package import PackageEntry, PackageFile, load_pak


PROP_ATTRIBUTE_FORMAT_PROFILE = "n3.bsattr.fixed-359-prop-grid-v1"
PROP_ATTRIBUTE_BYTE_ORDER = "big-endian"
PROP_ATTRIBUTE_VERSION = 100
PROP_ATTRIBUTE_RECORD_COUNT = 359
PROP_ATTRIBUTE_GRID_VALUES = frozenset((0, 1, 2, 5))

_HEADER_SIZE = 8
_MAX_SOURCE_SIZE = 16 * 1024 * 1024
_MAX_NAME_SIZE = 255
_MAX_GRID_DIMENSION = 4096
_MAX_GRID_CELLS = 16 * 1024 * 1024


@dataclass(frozen=True)
class PropAttributeRecord:
    index: int
    offset: int
    encoded_size: int
    skin_name: str
    extent_values: tuple[int, int, int, int]
    unassigned_value: int
    width: int
    height: int
    values: bytes = field(repr=False)

    @property
    def cell_count(self) -> int:
        return self.width * self.height

    @property
    def unique_values(self) -> tuple[int, ...]:
        return tuple(sorted(set(self.values)))

    @property
    def value_counts(self) -> tuple[tuple[int, int], ...]:
        counts = Counter(self.values)
        return tuple(sorted(counts.items()))

    @property
    def values_sha256(self) -> str:
        return hashlib.sha256(self.values).hexdigest()

    @property
    def unassigned_value_signed(self) -> int:
        return (
            self.unassigned_value
            if self.unassigned_value < 0x80000000
            else self.unassigned_value - 0x100000000
        )


@dataclass(frozen=True)
class PropAttributeCatalog:
    records: tuple[PropAttributeRecord, ...]
    source_label: str
    source_size: int
    source_sha256: str
    format_profile: str = PROP_ATTRIBUTE_FORMAT_PROFILE
    byte_order: str = PROP_ATTRIBUTE_BYTE_ORDER
    source_bytes: bytes = field(repr=False, compare=False, default=b"")

    def record_for_name(self, skin_name: str) -> PropAttributeRecord:
        normalized = skin_name.casefold()
        for record in self.records:
            if record.skin_name.casefold() == normalized:
                return record
        raise KeyError(skin_name)

    @property
    def cell_count(self) -> int:
        return sum(record.cell_count for record in self.records)

    @property
    def value_counts(self) -> tuple[tuple[int, int], ...]:
        counts: Counter[int] = Counter()
        for record in self.records:
            counts.update(record.values)
        return tuple(sorted(counts.items()))


@dataclass(frozen=True)
class PackagedPropAttributes:
    package_path: Path
    package: PackageFile
    entry: PackageEntry
    catalog: PropAttributeCatalog


def _decode_skin_name(
    data: bytes,
    *,
    label: str,
    index: int,
) -> str:
    try:
        skin_name = data.decode("ascii")
    except UnicodeDecodeError as error:
        raise N3FormatError(
            f"{label}: BSATTR record {index} name is not ASCII"
        ) from error
    if (
        not skin_name
        or not skin_name.casefold().endswith(".skin")
        or "/" in skin_name
        or "\\" in skin_name
        or ":" in skin_name
        or any(ord(character) < 0x20 for character in skin_name)
    ):
        raise N3FormatError(
            f"{label}: BSATTR record {index} has unsafe skin name "
            f"{skin_name!r}"
        )
    return skin_name


def parse_prop_attributes(
    data: bytes,
    *,
    label: str = "PROPATTR.BSATTR",
) -> PropAttributeCatalog:
    if len(data) < _HEADER_SIZE:
        raise N3FormatError(
            f"{label}: BSATTR file is too short for its header"
        )
    if len(data) > _MAX_SOURCE_SIZE:
        raise N3FormatError(
            f"{label}: BSATTR file exceeds {_MAX_SOURCE_SIZE} bytes"
        )
    version, record_count = struct.unpack_from(">2I", data)
    if version != PROP_ATTRIBUTE_VERSION:
        raise N3FormatError(
            f"{label}: unsupported BSATTR version {version}"
        )
    if record_count != PROP_ATTRIBUTE_RECORD_COUNT:
        raise N3FormatError(
            f"{label}: BSATTR declares {record_count} records; expected "
            f"{PROP_ATTRIBUTE_RECORD_COUNT}"
        )

    records = []
    normalized_names = set()
    offset = _HEADER_SIZE
    for index in range(record_count):
        record_offset = offset
        if offset + 4 > len(data):
            raise N3FormatError(
                f"{label}: BSATTR record {index} name length is truncated"
            )
        name_size = struct.unpack_from(">I", data, offset)[0]
        offset += 4
        if not 1 <= name_size <= _MAX_NAME_SIZE:
            raise N3FormatError(
                f"{label}: BSATTR record {index} has invalid name size "
                f"{name_size}"
            )
        if offset + name_size + 28 > len(data):
            raise N3FormatError(
                f"{label}: BSATTR record {index} header is truncated"
            )
        skin_name = _decode_skin_name(
            data[offset : offset + name_size],
            label=label,
            index=index,
        )
        offset += name_size
        normalized_name = skin_name.casefold()
        if normalized_name in normalized_names:
            raise N3FormatError(
                f"{label}: BSATTR skin name {skin_name!r} is duplicated"
            )
        normalized_names.add(normalized_name)

        fields = struct.unpack_from(">7I", data, offset)
        offset += 28
        extent_values = fields[:4]
        unassigned_value = fields[4]
        width, height = fields[5:]
        if (
            not 1 <= width <= _MAX_GRID_DIMENSION
            or not 1 <= height <= _MAX_GRID_DIMENSION
        ):
            raise N3FormatError(
                f"{label}: BSATTR record {index} has invalid grid "
                f"{width}x{height}"
            )
        expected_width = extent_values[0] + extent_values[2] + 1
        expected_height = extent_values[1] + extent_values[3] + 1
        if width != expected_width or height != expected_height:
            raise N3FormatError(
                f"{label}: BSATTR record {index} grid {width}x{height} "
                f"does not match opposing extents "
                f"{expected_width}x{expected_height}"
            )
        cell_count = width * height
        if cell_count > _MAX_GRID_CELLS:
            raise N3FormatError(
                f"{label}: BSATTR record {index} grid has too many cells"
            )
        if offset + cell_count > len(data):
            raise N3FormatError(
                f"{label}: BSATTR record {index} grid is truncated"
            )
        values = data[offset : offset + cell_count]
        offset += cell_count
        unsupported_values = set(values) - PROP_ATTRIBUTE_GRID_VALUES
        if unsupported_values:
            raise N3FormatError(
                f"{label}: BSATTR record {index} has unsupported grid "
                f"values {sorted(unsupported_values)}"
            )
        records.append(
            PropAttributeRecord(
                index=index,
                offset=record_offset,
                encoded_size=offset - record_offset,
                skin_name=skin_name,
                extent_values=extent_values,
                unassigned_value=unassigned_value,
                width=width,
                height=height,
                values=values,
            )
        )
    if offset != len(data):
        raise N3FormatError(
            f"{label}: BSATTR has {len(data) - offset} trailing bytes"
        )
    return PropAttributeCatalog(
        records=tuple(records),
        source_label=label,
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
        source_bytes=data,
    )


def prop_attributes_from_package(
    package_path: str | Path,
    package: PackageFile,
) -> PackagedPropAttributes:
    source = Path(package_path)
    entries = tuple(
        entry
        for entry in package.entries
        if entry.name.casefold().endswith(".bsattr")
    )
    if not entries:
        raise N3FormatError(f"{source}: package has no .BSATTR member")
    if len(entries) > 1:
        raise N3FormatError(
            f"{source}: package has ambiguous .BSATTR members "
            f"{[entry.name for entry in entries]}"
        )
    entry = entries[0]
    return PackagedPropAttributes(
        package_path=source,
        package=package,
        entry=entry,
        catalog=parse_prop_attributes(
            package.member_bytes(entry),
            label=f"{source}:{entry.name}",
        ),
    )


def load_prop_attributes(path: str | Path) -> PropAttributeCatalog:
    source = Path(path)
    return parse_prop_attributes(source.read_bytes(), label=str(source))


def load_packaged_prop_attributes(
    path: str | Path,
) -> PackagedPropAttributes:
    source = Path(path)
    return prop_attributes_from_package(source, load_pak(source))
