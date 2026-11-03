"""Bounded AS-101 and INFO-100 profiles without clip or effect semantics.

AS record offsets must be ordered and contiguous. INFO suffix bytes stay
opaque, including any leading count. Filter and schema status describe the
observed loader and authoring vocabulary, not runtime dispatch.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass, field
from typing import Literal

from .binary import BinaryReader
from .errors import N3FormatError

AS_FORMAT_PROFILE = "n3.as.101-ordered-contiguous-v1"
INFO_FORMAT_PROFILE = "n3.info.100-fixed-rows-opaque-suffix-v1"
SIGNAL_BYTE_ORDER = "big-endian"
AS_VERSION = 101
INFO_VERSION = 100
AS_EMPTY_SENTINEL = 0x10000
AS_MAX_GROUPS = 2048
INFO_MAX_ROWS = 2048
AS_MAX_RECORDS = 65_535
AS_MAX_PARAMETER_WORDS = 262_144
SIGNAL_MAX_SOURCE_SIZE = 16 * 1024 * 1024
AS_SCHEMA_KIND_MIN = 0
AS_SCHEMA_KIND_MAX = 41
INFO_ROW_SIZE = 86

_AS_HEADER_SIZE = 520
_INFO_HEADER_SIZE = 524
_AS_RECORD_HEADER = struct.Struct(">iiI")
_AS_TABLE_ENTRY = struct.Struct(">II")
_I32 = struct.Struct(">i")


class SignalBudgetError(N3FormatError):
    """A decoded-signal allocation limit would be exceeded."""


@dataclass(frozen=True)
class SignalOpaqueRange:
    offset: int
    data: bytes = field(repr=False)

    @property
    def size(self) -> int:
        return len(self.data)

    @property
    def end(self) -> int:
        return self.offset + self.size

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


@dataclass(frozen=True)
class ASRecord:
    ordinal: int
    table_offset: int
    offset: int
    kind: int
    time_like_word: int
    bounded_word: int
    parameter_words: tuple[int, ...] = field(repr=False)
    parameter_sha256: str
    opaque_tail: SignalOpaqueRange
    source_sha256: str

    @property
    def parameter_offset(self) -> int:
        return self.offset + _AS_RECORD_HEADER.size

    @property
    def word_count(self) -> int:
        return len(self.parameter_words)

    @property
    def encoded_size(self) -> int:
        return self.opaque_tail.end - self.offset

    @property
    def filtered(self) -> bool:
        """Report the observed loader's filter without dropping the record."""
        return self.time_like_word < 0 or not 0 <= self.bounded_word < 16

    @property
    def authoring_schema_status(self) -> Literal["known", "unsupported"]:
        """Classify the known ID vocabulary, not runtime dispatch support."""
        return (
            "known"
            if AS_SCHEMA_KIND_MIN <= self.kind <= AS_SCHEMA_KIND_MAX
            else "unsupported"
        )


@dataclass(frozen=True)
class ASGroup:
    ordinal: int
    offset: int
    declared_record_count: int
    table_offset: int | None
    records: tuple[ASRecord, ...]
    encoded_size: int
    source_sha256: str

    @property
    def is_sentinel(self) -> bool:
        return self.declared_record_count == AS_EMPTY_SENTINEL

    @property
    def is_empty(self) -> bool:
        return self.declared_record_count in (0, AS_EMPTY_SENTINEL)

    @property
    def filtered_record_count(self) -> int:
        return sum(record.filtered for record in self.records)


@dataclass(frozen=True)
class CountedOpaqueRange:
    count_offset: int
    count: int
    element_size: int
    values: SignalOpaqueRange


@dataclass(frozen=True)
class ASFooter:
    offset: int
    list64: CountedOpaqueRange
    arrays: tuple[CountedOpaqueRange, CountedOpaqueRange]
    source_sha256: str

    @property
    def encoded_size(self) -> int:
        return self.arrays[-1].values.end - self.offset


@dataclass(frozen=True)
class ASFile:
    header_opaque: SignalOpaqueRange
    groups: tuple[ASGroup, ...]
    footer: ASFooter
    source_label: str
    source_size: int
    source_sha256: str
    format_profile: str = AS_FORMAT_PROFILE
    byte_order: str = SIGNAL_BYTE_ORDER
    source_bytes: bytes = field(default=b"", repr=False, compare=False)

    @property
    def version(self) -> int:
        return AS_VERSION

    @property
    def group_count(self) -> int:
        return len(self.groups)

    @property
    def record_count(self) -> int:
        return sum(len(group.records) for group in self.groups)

    @property
    def filtered_record_count(self) -> int:
        return sum(group.filtered_record_count for group in self.groups)

    @property
    def empty_group_count(self) -> int:
        return sum(group.is_empty for group in self.groups)

    @property
    def sentinel_group_count(self) -> int:
        return sum(group.is_sentinel for group in self.groups)

    @property
    def records_end(self) -> int:
        return self.footer.offset


@dataclass(frozen=True)
class InfoRow:
    ordinal: int
    offset: int
    type_id: int
    index_value: int
    attribute: int
    opaque_middle: SignalOpaqueRange
    opaque_tail: SignalOpaqueRange
    source_sha256: str

    @property
    def encoded_size(self) -> int:
        return INFO_ROW_SIZE


@dataclass(frozen=True)
class InfoFile:
    header_word: SignalOpaqueRange
    header_opaque: SignalOpaqueRange
    rows: tuple[InfoRow, ...]
    suffix: SignalOpaqueRange
    source_label: str
    source_size: int
    source_sha256: str
    format_profile: str = INFO_FORMAT_PROFILE
    byte_order: str = SIGNAL_BYTE_ORDER
    source_bytes: bytes = field(default=b"", repr=False, compare=False)

    @property
    def version(self) -> int:
        return INFO_VERSION

    @property
    def row_count(self) -> int:
        return len(self.rows)

    @property
    def rows_end(self) -> int:
        return self.suffix.offset

    @property
    def suffix_count(self) -> int | None:
        # This observed leading word does not establish a suffix layout.
        if self.suffix.size < _I32.size:
            return None
        return _I32.unpack_from(self.suffix.data)[0]


def _source_hash(data: bytes, start: int, end: int) -> str:
    return hashlib.sha256(memoryview(data)[start:end]).hexdigest()


def _check_source(
    data: bytes | bytearray | memoryview,
    label: str,
    kind: str,
    minimum: int,
) -> None:
    size = data.nbytes if isinstance(data, memoryview) else len(data)
    if size > SIGNAL_MAX_SOURCE_SIZE:
        raise N3FormatError(
            f"{label}: {kind} file exceeds {SIGNAL_MAX_SOURCE_SIZE} bytes"
        )
    if size < minimum:
        raise N3FormatError(f"{label}: {kind} file is shorter than its header")


def _opaque(reader: BinaryReader, size: int, field_name: str) -> SignalOpaqueRange:
    offset = reader.offset
    return SignalOpaqueRange(offset, reader.read_bytes(size, field_name))


def _read_i32(reader: BinaryReader, field_name: str) -> int:
    reader.require(_I32.size, field_name)
    value = _I32.unpack_from(reader.data, reader.offset)[0]
    reader.offset += _I32.size
    return value


def _counted_opaque(
    reader: BinaryReader,
    element_size: int,
    field_name: str,
) -> CountedOpaqueRange:
    count_offset = reader.offset
    count = reader.read_u32(f"{field_name} count")
    values = _opaque(reader, count * element_size, f"{field_name} values")
    return CountedOpaqueRange(count_offset, count, element_size, values)


def _decode_limit(value: int | None, maximum: int, name: str) -> int:
    if value is None:
        return maximum
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return min(value, maximum)


def _preflight_as(
    data: bytes,
    label: str,
    *,
    max_groups: int,
    max_records: int,
    max_parameter_words: int,
) -> None:
    """Validate all counts and offsets before materializing groups or records."""
    reader = BinaryReader(data, label=label)
    version = reader.read_u32("AS version")
    if version != AS_VERSION:
        raise N3FormatError(f"{label}: unsupported AS version {version}")
    group_count = reader.read_u32("AS group count")
    if group_count > max_groups:
        raise SignalBudgetError(
            f"{label}: AS group count {group_count} exceeds {max_groups}"
        )
    reader.require(512, "AS opaque header")
    reader.offset += 512
    if group_count > (len(data) - reader.offset) // 4:
        raise N3FormatError(f"{label}: AS group count exceeds available bytes")

    declared_records = 0
    declared_words = 0
    for group_index in range(group_count):
        record_count = reader.read_u32(f"AS group {group_index} record count")
        if record_count in (0, AS_EMPTY_SENTINEL):
            continue
        if record_count > max_records - declared_records:
            raise SignalBudgetError(
                f"{label}: AS total record count exceeds {max_records}"
            )
        declared_records += record_count
        table_offset = reader.offset
        reader.require(
            record_count * _AS_TABLE_ENTRY.size, f"AS group {group_index} record table"
        )
        reader.offset += record_count * _AS_TABLE_ENTRY.size
        reader.require(record_count * 28, f"AS group {group_index} records")
        for record_index in range(record_count):
            entry_offset = table_offset + record_index * _AS_TABLE_ENTRY.size
            _kind, record_offset = _AS_TABLE_ENTRY.unpack_from(data, entry_offset)
            if record_offset != reader.offset:
                raise N3FormatError(
                    f"{label}: AS group {group_index} record {record_index} "
                    f"offset 0x{record_offset:X} violates the ordered "
                    f"contiguous profile (expected 0x{reader.offset:X})"
                )
            reader.require(
                _AS_RECORD_HEADER.size,
                f"AS group {group_index} record {record_index} header",
            )
            word_count = struct.unpack_from(">I", data, reader.offset + 8)[0]
            reader.offset += _AS_RECORD_HEADER.size
            reader.require(
                word_count * 4 + 16,
                f"AS group {group_index} record {record_index} payload and tail",
            )
            if word_count > max_parameter_words - declared_words:
                raise SignalBudgetError(
                    f"{label}: AS total parameter word count exceeds {max_parameter_words}"
                )
            declared_words += word_count
            reader.offset += word_count * 4 + 16

    for name, element_size in (
        ("AS footer 64-byte list", 64),
        ("AS footer first array", 4),
        ("AS footer second array", 4),
    ):
        count = reader.read_u32(f"{name} count")
        reader.require(count * element_size, f"{name} values")
        reader.offset += count * element_size
    if reader.offset != len(data):
        raise N3FormatError(
            f"{label}: AS has {len(data) - reader.offset} trailing bytes "
            "outside the ordered contiguous profile"
        )


def parse_as(
    data: bytes | bytearray | memoryview,
    *,
    label: str = "AS asset",
    max_groups: int | None = None,
    max_records: int | None = None,
    max_parameter_words: int | None = None,
) -> ASFile:
    """Parse only the observed ordered, contiguous AS-101 profile."""
    _check_source(data, label, "AS", _AS_HEADER_SIZE)
    data = bytes(data)
    _check_source(data, label, "AS", _AS_HEADER_SIZE)
    _preflight_as(
        data,
        label,
        max_groups=_decode_limit(max_groups, AS_MAX_GROUPS, "max_groups"),
        max_records=_decode_limit(max_records, AS_MAX_RECORDS, "max_records"),
        max_parameter_words=_decode_limit(
            max_parameter_words, AS_MAX_PARAMETER_WORDS, "max_parameter_words"
        ),
    )
    reader = BinaryReader(data, label=label)
    version = reader.read_u32("AS version")
    if version != AS_VERSION:
        raise N3FormatError(f"{label}: unsupported AS version {version}")
    group_count = reader.read_u32("AS group count")
    if group_count > AS_MAX_GROUPS:
        raise N3FormatError(
            f"{label}: AS group count {group_count} exceeds {AS_MAX_GROUPS}"
        )
    header_opaque = _opaque(reader, 512, "AS opaque header")
    if group_count > (len(data) - reader.offset) // 4:
        raise N3FormatError(f"{label}: AS group count exceeds available bytes")

    groups = []
    declared_records = 0
    for group_index in range(group_count):
        group_offset = reader.offset
        record_count = reader.read_u32(f"AS group {group_index} record count")
        records = []
        table_offset = None
        if record_count not in (0, AS_EMPTY_SENTINEL):
            if record_count > AS_MAX_RECORDS - declared_records:
                raise N3FormatError(
                    f"{label}: AS total record count exceeds {AS_MAX_RECORDS}"
                )
            declared_records += record_count
            table_offset = reader.offset
            reader.require(
                record_count * _AS_TABLE_ENTRY.size,
                f"AS group {group_index} record table",
            )
            reader.offset += record_count * _AS_TABLE_ENTRY.size
            reader.require(record_count * 28, f"AS group {group_index} records")

            for record_index in range(record_count):
                entry_offset = table_offset + record_index * _AS_TABLE_ENTRY.size
                kind, record_offset = _AS_TABLE_ENTRY.unpack_from(data, entry_offset)
                if record_offset != reader.offset:
                    raise N3FormatError(
                        f"{label}: AS group {group_index} record {record_index} "
                        f"offset 0x{record_offset:X} violates the ordered "
                        f"contiguous profile (expected 0x{reader.offset:X})"
                    )
                reader.require(
                    _AS_RECORD_HEADER.size,
                    f"AS group {group_index} record {record_index} header",
                )
                time_like_word, bounded_word, word_count = (
                    _AS_RECORD_HEADER.unpack_from(data, reader.offset)
                )
                reader.offset += _AS_RECORD_HEADER.size
                parameter_offset = reader.offset
                reader.require(
                    word_count * 4 + 16,
                    f"AS group {group_index} record {record_index} payload and tail",
                )
                parameter_words = (
                    struct.unpack_from(f">{word_count}I", data, parameter_offset)
                    if word_count
                    else ()
                )
                reader.offset += word_count * 4
                parameter_sha256 = _source_hash(data, parameter_offset, reader.offset)
                opaque_tail = _opaque(
                    reader, 16, f"AS group {group_index} record {record_index} tail"
                )
                records.append(
                    ASRecord(
                        ordinal=record_index,
                        table_offset=entry_offset,
                        offset=record_offset,
                        kind=kind,
                        time_like_word=time_like_word,
                        bounded_word=bounded_word,
                        parameter_words=parameter_words,
                        parameter_sha256=parameter_sha256,
                        opaque_tail=opaque_tail,
                        source_sha256=_source_hash(data, record_offset, reader.offset),
                    )
                )
        groups.append(
            ASGroup(
                ordinal=group_index,
                offset=group_offset,
                declared_record_count=record_count,
                table_offset=table_offset,
                records=tuple(records),
                encoded_size=reader.offset - group_offset,
                source_sha256=_source_hash(data, group_offset, reader.offset),
            )
        )

    footer_offset = reader.offset
    list64 = _counted_opaque(reader, 64, "AS footer 64-byte list")
    arrays = (
        _counted_opaque(reader, 4, "AS footer first array"),
        _counted_opaque(reader, 4, "AS footer second array"),
    )
    if reader.offset != len(data):
        raise N3FormatError(
            f"{label}: AS has {len(data) - reader.offset} trailing bytes "
            "outside the ordered contiguous profile"
        )
    footer = ASFooter(
        offset=footer_offset,
        list64=list64,
        arrays=arrays,
        source_sha256=_source_hash(data, footer_offset, reader.offset),
    )
    return ASFile(
        header_opaque=header_opaque,
        groups=tuple(groups),
        footer=footer,
        source_label=label,
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
        source_bytes=data,
    )


def parse_info(
    data: bytes | bytearray | memoryview,
    *,
    label: str = "INFO asset",
    max_rows: int | None = None,
) -> InfoFile:
    """Parse INFO-100 fixed rows while leaving the suffix opaque."""
    _check_source(data, label, "INFO", _INFO_HEADER_SIZE)
    data = bytes(data)
    _check_source(data, label, "INFO", _INFO_HEADER_SIZE)
    reader = BinaryReader(data, label=label)
    version = reader.read_u32("INFO version")
    if version != INFO_VERSION:
        raise N3FormatError(f"{label}: unsupported INFO version {version}")
    row_count = struct.unpack_from(">I", data, 8)[0]
    row_limit = _decode_limit(max_rows, INFO_MAX_ROWS, "max_rows")
    if row_count > row_limit:
        raise SignalBudgetError(
            f"{label}: INFO row count {row_count} exceeds {row_limit}"
        )
    header_word = _opaque(reader, 4, "INFO opaque header word")
    reader.read_u32("INFO row count")
    header_opaque = _opaque(reader, 512, "INFO opaque header")
    reader.require(row_count * INFO_ROW_SIZE, "INFO rows")
    rows = []
    for row_index in range(row_count):
        row_offset = reader.offset
        type_id = _read_i32(reader, f"INFO row {row_index} type")
        index_value = _read_i32(reader, f"INFO row {row_index} index")
        opaque_middle = _opaque(reader, 16, f"INFO row {row_index} middle")
        attribute = _read_i32(reader, f"INFO row {row_index} attribute")
        opaque_tail = _opaque(reader, 58, f"INFO row {row_index} tail")
        rows.append(
            InfoRow(
                ordinal=row_index,
                offset=row_offset,
                type_id=type_id,
                index_value=index_value,
                attribute=attribute,
                opaque_middle=opaque_middle,
                opaque_tail=opaque_tail,
                source_sha256=_source_hash(data, row_offset, reader.offset),
            )
        )
    suffix = _opaque(reader, len(data) - reader.offset, "INFO opaque suffix")
    return InfoFile(
        header_word=header_word,
        header_opaque=header_opaque,
        rows=tuple(rows),
        suffix=suffix,
        source_label=label,
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
        source_bytes=data,
    )
