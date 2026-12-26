from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import math
from pathlib import Path, PurePosixPath
import re
import struct

from .binary import BinaryReader
from .errors import N3FormatError


SKIN_FORMAT_PROFILE = "n3.skin.dependencies-v2"
SKIN_BYTE_ORDER = "big-endian"
SKIN_SCAN_RECORD_BUDGET = "skin-scan-record-budget"

_REFERENCE_SUFFIXES = {
    ".bm": "model",
    ".fx": "effect",
    ".dds": "texture",
    ".bmp": "texture",
}
_PARAMETER_CODES = {
    *range(0x18, 0x1E),
    *range(0x20, 0x2D),
}
_VECTOR_PARAMETERS = {
    "MaterialAmbient",
    "MaterialDiffuse",
    "MaterialSpecular",
    "uvanimation_position",
    "uvanimation_rotation",
    "uvanimation_scale",
}
_SCALAR_PARAMETERS = {
    "SpecularPower",
    "ReflectPower",
    "BumpPower",
    "morph_weight",
}
_PARAMETER_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CUSTOM_PARAMETER_NAME = re.compile(r"^fx_custom[0-9]+$")
_MAX_FILE_SIZE = 16 * 1024 * 1024
_MAX_STRING_SIZE = 512
# Supported versions and the size of the fixed render-state block after every
# pass. Unused bytes in a block, and anything after the last one, can hold
# leftovers of an earlier save.
_PASS_STATE_SIZES = {0x1003: 20, 0x1004: 136}


@dataclass(frozen=True)
class SkinReference:
    kind: str
    path: str
    offset: int
    encoded_size: int


@dataclass(frozen=True)
class SkinParameter:
    name: str
    type_code: int
    values: tuple[float, ...]
    offset: int
    encoded_size: int


@dataclass(frozen=True)
class OpaqueRange:
    offset: int
    size: int


@dataclass(frozen=True)
class SkinPass:
    effect: str
    textures: tuple[str, ...]
    parameters: tuple[SkinParameter, ...]
    offset: int
    encoded_size: int
    opaque_tail: OpaqueRange
    tail_references: tuple[SkinReference, ...] = ()
    tail_parameters: tuple[SkinParameter, ...] = ()


@dataclass(frozen=True)
class SkinFile:
    version: int
    model_reference: str
    group_count: int
    material_slot_count: int
    references: tuple[SkinReference, ...]
    parameters: tuple[SkinParameter, ...]
    passes: tuple[SkinPass, ...]
    opaque_ranges: tuple[OpaqueRange, ...]
    source_label: str
    source_size: int
    source_sha256: str
    format_profile: str
    byte_order: str
    source_bytes: bytes = field(repr=False, compare=False)


def _sized_ascii_at(
    data: bytes,
    offset: int,
    *,
    allow_empty: bool = False,
) -> tuple[str, int] | None:
    if offset < 0 or offset + 4 > len(data):
        return None
    size = struct.unpack_from(">I", data, offset)[0]
    if (
        size < (1 if allow_empty else 2)
        or size > _MAX_STRING_SIZE
        or offset + 4 + size > len(data)
    ):
        return None
    raw = data[offset + 4 : offset + 4 + size]
    if raw[-1] != 0 or any(byte < 0x20 or byte > 0x7E for byte in raw[:-1]):
        return None
    return raw[:-1].decode("ascii"), 4 + size


def _parameter_payload_size(name: str, type_code: int) -> int | None:
    if type_code not in _PARAMETER_CODES:
        return None
    if name in _VECTOR_PARAMETERS:
        return 16
    if name in _SCALAR_PARAMETERS:
        return 4
    if _CUSTOM_PARAMETER_NAME.fullmatch(name):
        return 0
    return None


def _parameter_at(data: bytes, offset: int) -> SkinParameter | None:
    parsed = _sized_ascii_at(data, offset)
    if parsed is None:
        return None
    name, encoded_size = parsed
    end = offset + encoded_size
    if not _PARAMETER_NAME.fullmatch(name) or end + 4 > len(data):
        return None
    type_code = struct.unpack_from(">I", data, end)[0]
    payload_size = _parameter_payload_size(name, type_code)
    if payload_size is None or end + 4 + payload_size > len(data):
        return None
    values = (
        struct.unpack_from(
            ">" + "f" * (payload_size // 4),
            data,
            end + 4,
        )
        if payload_size
        else ()
    )
    if not all(math.isfinite(value) for value in values):
        raise N3FormatError(
            f"parameter {name!r} contains a non-finite value"
        )
    return SkinParameter(
        name,
        type_code,
        values,
        offset,
        encoded_size + 4 + payload_size,
    )


def _pass_at(
    data: bytes,
    offset: int,
) -> SkinPass | None:
    parsed = _sized_ascii_at(data, offset)
    if parsed is None:
        return None
    effect, encoded_size = parsed
    if _reference_kind(effect) != "effect":
        return None
    cursor = offset + encoded_size
    if cursor + 4 > len(data):
        return None
    texture_count = struct.unpack_from(">I", data, cursor)[0]
    cursor += 4
    if texture_count > 64:
        return None
    textures = []
    for _ in range(texture_count):
        parsed_texture = _sized_ascii_at(
            data,
            cursor,
            allow_empty=True,
        )
        if parsed_texture is None:
            return None
        texture, texture_size = parsed_texture
        if (
            texture
            and _reference_kind(texture) != "texture"
        ):
            return None
        textures.append(texture)
        cursor += texture_size

    if cursor + 4 > len(data):
        return None
    parameter_count = struct.unpack_from(">I", data, cursor)[0]
    cursor += 4
    if parameter_count > 256:
        return None
    parameters = []
    for _ in range(parameter_count):
        parameter = _parameter_at(data, cursor)
        if parameter is None:
            return None
        parameters.append(parameter)
        cursor += parameter.encoded_size

    return SkinPass(
        effect=effect,
        textures=tuple(textures),
        parameters=tuple(parameters),
        offset=offset,
        encoded_size=cursor - offset,
        opaque_tail=OpaqueRange(cursor, 0),
    )


def _reference_kind(value: str) -> str | None:
    normalized = value.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        path.is_absolute()
        or not path.parts
        or ":" in normalized
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        return None
    return _REFERENCE_SUFFIXES.get(path.suffix.casefold())


def _opaque_ranges(
    size: int,
    known_ranges: list[tuple[int, int]],
) -> tuple[OpaqueRange, ...]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(known_ranges):
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))

    ranges = []
    cursor = 0
    for start, end in merged:
        if start > cursor:
            ranges.append(OpaqueRange(cursor, start - cursor))
        cursor = max(cursor, end)
    if cursor < size:
        ranges.append(OpaqueRange(cursor, size - cursor))
    return tuple(ranges)


def parse_skin(
    data: bytes,
    *,
    label: str = "SKIN asset",
    max_scan_records: int | None = None,
) -> SkinFile:
    if max_scan_records is not None and (
        type(max_scan_records) is not int or max_scan_records < 0
    ):
        raise ValueError("SKIN scan record budget must be a nonnegative integer")
    if len(data) > _MAX_FILE_SIZE:
        raise N3FormatError(
            f"{label}: SKIN file exceeds {_MAX_FILE_SIZE} bytes"
        )
    reader = BinaryReader(data, label=label)
    if reader.read_u32("SKIN reserved field") != 0:
        raise N3FormatError(f"{label}: unsupported SKIN header")
    version = reader.read_u32("SKIN version")
    if version not in _PASS_STATE_SIZES:
        raise N3FormatError(
            f"{label}: unsupported SKIN version 0x{version:04X}"
        )
    model_reference = reader.read_sized_ascii(
        "SKIN model reference",
        max_size=_MAX_STRING_SIZE,
    )
    if _reference_kind(model_reference) != "model":
        raise N3FormatError(
            f"{label}: SKIN model reference is not a safe .bm path"
        )

    group_count = reader.read_u32("SKIN group count")
    if group_count != 1:
        raise N3FormatError(
            f"{label}: unsupported SKIN group count {group_count}"
        )
    material_slot_count = reader.read_u32("SKIN material slot count")
    if not 1 <= material_slot_count <= 64:
        raise N3FormatError(
            f"{label}: invalid SKIN material slot count "
            f"{material_slot_count}"
        )

    references: list[SkinReference] = []
    parameters: list[SkinParameter] = []
    pass_offset = reader.offset
    known_ranges = [(0, pass_offset)]

    def require_scan_capacity() -> None:
        if (
            max_scan_records is not None
            and len(references) + len(parameters) >= max_scan_records
        ):
            raise N3FormatError(
                f"{label}: scan record budget {max_scan_records} exceeded",
                code=SKIN_SCAN_RECORD_BUDGET,
            )

    for offset in range(8, max(8, len(data) - 3)):
        parsed = _sized_ascii_at(data, offset)
        if parsed is None:
            continue
        value, encoded_size = parsed
        end = offset + encoded_size
        kind = _reference_kind(value)
        if kind is not None:
            require_scan_capacity()
            references.append(
                SkinReference(kind, value, offset, encoded_size)
            )
            known_ranges.append((offset, end))
            continue

        try:
            parameter = _parameter_at(data, offset)
        except N3FormatError:
            # Leftover bytes may decode as NaN; real passes are checked below.
            continue
        if parameter is not None:
            require_scan_capacity()
            parameters.append(parameter)
            known_ranges.append(
                (
                    parameter.offset,
                    parameter.offset + parameter.encoded_size,
                )
            )

    model_references = [
        reference
        for reference in references
        if reference.kind == "model"
    ]
    if (
        len(model_references) != 1
        or model_references[0].offset != 8
        or model_references[0].path != model_reference
    ):
        raise N3FormatError(
            f"{label}: expected exactly one header model reference"
        )

    parsed_passes: list[SkinPass] = []
    while len(parsed_passes) < material_slot_count:
        parsed_pass = _pass_at(data, pass_offset)
        if parsed_pass is None:
            break
        pass_offset += parsed_pass.encoded_size + _PASS_STATE_SIZES[version]
        if pass_offset > len(data):
            break
        parsed_passes.append(parsed_pass)
    if len(parsed_passes) != material_slot_count:
        raise N3FormatError(
            f"{label}: parsed {len(parsed_passes)} material passes; "
            f"expected {material_slot_count}"
        )
    passes = []
    for index, parsed_pass in enumerate(parsed_passes):
        end = parsed_pass.offset + parsed_pass.encoded_size
        next_offset = (
            parsed_passes[index + 1].offset
            if index + 1 < len(parsed_passes)
            else len(data)
        )
        passes.append(
            replace(
                parsed_pass,
                opaque_tail=OpaqueRange(end, next_offset - end),
                tail_references=tuple(
                    reference
                    for reference in references
                    if end <= reference.offset < next_offset
                ),
                tail_parameters=tuple(
                    parameter
                    for parameter in parameters
                    if end <= parameter.offset < next_offset
                ),
            )
        )
        known_ranges.append((parsed_pass.offset, end))

    return SkinFile(
        version=version,
        model_reference=model_reference,
        group_count=group_count,
        material_slot_count=material_slot_count,
        references=tuple(references),
        parameters=tuple(parameters),
        passes=tuple(passes),
        opaque_ranges=_opaque_ranges(len(data), known_ranges),
        source_label=label,
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
        format_profile=SKIN_FORMAT_PROFILE,
        byte_order=SKIN_BYTE_ORDER,
        source_bytes=data,
    )


def load_skin(path: str | Path) -> SkinFile:
    source = Path(path)
    try:
        if source.stat().st_size > _MAX_FILE_SIZE:
            raise N3FormatError(
                f"{source}: SKIN file exceeds {_MAX_FILE_SIZE} bytes"
            )
        data = source.read_bytes()
    except OSError as error:
        raise OSError(f"Could not read N3 skin {source}: {error}") from error
    return parse_skin(data, label=str(source))
