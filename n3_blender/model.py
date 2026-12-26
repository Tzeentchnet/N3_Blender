from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import IntEnum
import hashlib
import math
from pathlib import Path
import re
import struct
from typing import Iterable

from .binary import BinaryReader, decode_fixed_ascii
from .errors import (
    BM_INVALID_MESH_RECORD,
    BM_UNSUPPORTED_HEADER,
    BM_WEIGHTS_WITHOUT_BONE_INDICES,
    N3FormatError,
)


_FILE_HEADER = struct.Struct(">6I")
_FILE_HEADER_SHORT = struct.Struct(">5I")
_RECORD_HEADER = struct.Struct(">6I")
_STREAM_HEADER = struct.Struct(">3I")
_MATRIX_3X4 = struct.Struct(">12f")
_COLOR_4 = struct.Struct(">4f")
_AABB = struct.Struct(">6f")

_FILE_HEADER_SIZE = 0x18
_FILE_HEADER_SIZE_SHORT = 0x14
_FILE_SIGNATURE = 0x14AD
_RECORD_HEADER_SIZE = 0xB0
_RECORD_HEADER_SIZES = {0x18, 0x6C, 0x70, _RECORD_HEADER_SIZE}
_MATERIAL_SIZE = 0x850
_MATERIAL_NAME_SIZE = 0x100
_MATERIAL_TEXTURE_OFFSET = 0x150
_MATERIAL_TEXTURE_SLOTS = 7
_MATERIAL_TEXTURE_NAME_SIZE = 0xFF
_STREAM_TERMINATOR = (0, 0, 999)
_RECORD_MARKER_PATTERN = re.compile(
    b"|".join(
        re.escape(size.to_bytes(4, "big"))
        for size in sorted(_RECORD_HEADER_SIZES)
    )
)

BM_FORMAT_PROFILE = "n3.bm.read-v2"
BM_BYTE_ORDER = "big-endian"

_STREAM_STRIDES = {
    1: 8,
    2: 12,
    3: 16,
    6: 4,
    7: 8,
}
_IDENTITY_3X4 = (
    (1.0, 0.0, 0.0, 0.0),
    (0.0, 1.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0),
)


class PrimitiveTopology(IntEnum):
    TRIANGLE_LIST = 3
    TRIANGLE_STRIP = 4


@dataclass(frozen=True)
class MaterialRecord:
    name: str
    name_tail: int
    ambient: tuple[float, float, float, float]
    diffuse: tuple[float, float, float, float]
    specular: tuple[float, float, float, float]
    specular_power: float
    textures: tuple[str, ...]


@dataclass(frozen=True)
class VertexStream:
    format_code: int
    semantic: int
    semantic_index: int
    values: tuple[tuple[float, ...], ...] | bytes


@dataclass(frozen=True)
class SkinInfluence:
    bone_indices: tuple[int, ...]
    weights: tuple[float, ...]
    source_weights: tuple[float, ...]


@dataclass(frozen=True)
class MeshRecord:
    root_name: str
    name: str
    flags: int
    topology: PrimitiveTopology
    header_size: int
    has_transform: bool
    transform: tuple[
        tuple[float, float, float, float],
        tuple[float, float, float, float],
        tuple[float, float, float, float],
    ]
    positions: tuple[tuple[float, float, float], ...]
    normals: tuple[tuple[float, float, float], ...]
    uvs: tuple[tuple[float, float], ...]
    indices: tuple[int, ...]
    materials: tuple[MaterialRecord, ...]
    extra_streams: tuple[VertexStream, ...]
    stream_trailers: tuple[VertexStream, ...]
    bone_palette: tuple[str, ...] = ()
    skin_influences: tuple[SkinInfluence, ...] = ()
    trailing_data: bytes = field(default=b"", repr=False)

    @property
    def trailing_data_size(self) -> int:
        return len(self.trailing_data)

    def triangles(self) -> tuple[tuple[int, int, int], ...]:
        if self.topology is PrimitiveTopology.TRIANGLE_LIST:
            triangles = []
            for offset in range(0, len(self.indices), 3):
                triangle = self.indices[offset : offset + 3]
                if len(set(triangle)) == 3:
                    triangles.append(triangle)
            return tuple(triangles)

        triangles: list[tuple[int, int, int]] = []
        strip: list[int] = []
        parity = 0
        for index in self.indices:
            if index == 0xFFFF:
                strip.clear()
                parity = 0
                continue
            strip.append(index)
            if len(strip) < 3:
                continue
            first, second, third = strip[-3:]
            triangle = (
                (first, second, third)
                if parity % 2 == 0
                else (second, first, third)
            )
            parity += 1
            if len(set(triangle)) == 3:
                triangles.append(triangle)
        return tuple(triangles)


@dataclass(frozen=True)
class ModelFile:
    records: tuple[MeshRecord, ...]
    bounds_min: tuple[float, float, float]
    bounds_max: tuple[float, float, float]
    source_label: str
    source_size: int
    source_sha256: str
    format_profile: str
    byte_order: str
    header_size: int
    header_reserved: int | None
    file_marker: int
    opaque_tail: bytes = field(repr=False)
    source_bytes: bytes = field(repr=False, compare=False)


def _ensure_finite(values: Iterable[float], field: str, label: str) -> None:
    if not all(math.isfinite(value) for value in values):
        raise N3FormatError(f"{label}: {field} contains a non-finite float")


def _parse_material(raw: bytes, index: int, label: str) -> MaterialRecord:
    prefix = f"material {index}"
    name = decode_fixed_ascii(
        raw[: _MATERIAL_NAME_SIZE - 1], f"{prefix} name", label
    )
    ambient = _COLOR_4.unpack_from(raw, 0x100)
    diffuse = _COLOR_4.unpack_from(raw, 0x110)
    specular = _COLOR_4.unpack_from(raw, 0x120)
    specular_power = struct.unpack_from(">f", raw, 0x130)[0]
    _ensure_finite(
        (*ambient, *diffuse, *specular, specular_power),
        prefix,
        label,
    )

    textures = []
    for texture_index in range(_MATERIAL_TEXTURE_SLOTS):
        start = (
            _MATERIAL_TEXTURE_OFFSET
            + texture_index * _MATERIAL_TEXTURE_NAME_SIZE
        )
        slot = raw[start : start + _MATERIAL_TEXTURE_NAME_SIZE]
        encoded, separator, _trailing = slot.partition(b"\0")
        if not separator:
            raise N3FormatError(
                f"{label}: {prefix} texture {texture_index} is not "
                "NUL-terminated"
            )
        if not encoded:
            continue
        try:
            textures.append(encoded.decode("ascii"))
        except UnicodeDecodeError as error:
            raise N3FormatError(
                f"{label}: {prefix} texture {texture_index} is not ASCII"
            ) from error

    return MaterialRecord(
        name=name,
        name_tail=raw[_MATERIAL_NAME_SIZE - 1],
        ambient=ambient,
        diffuse=diffuse,
        specular=specular,
        specular_power=specular_power,
        textures=tuple(textures),
    )


def _record_header_is_valid(data: bytes, offset: int) -> bool:
    if offset < 0 or offset + _RECORD_HEADER.size > len(data):
        return False
    try:
        (
            header_size,
            flags,
            marker,
            topology,
            vertex_count,
            primitive_count,
        ) = _RECORD_HEADER.unpack_from(data, offset)
        if (
            header_size not in _RECORD_HEADER_SIZES
            or offset + header_size + 8 > len(data)
            or flags > 0x10000
            or marker != 1
            or topology not in PrimitiveTopology._value2member_map_
            or not 1 <= vertex_count <= 10_000_000
            or primitive_count > 30_000_000
        ):
            return False
        reader = BinaryReader(data, offset + header_size)
        reader.read_sized_ascii("record root name")
        reader.read_sized_ascii("record mesh name")
        material_count = reader.read_u32("record material count")
        return (
            material_count <= 64
            and reader.offset + material_count * _MATERIAL_SIZE <= len(data)
        )
    except (N3FormatError, struct.error, ValueError):
        return False


def _find_next_record(data: bytes, offset: int, label: str) -> int:
    search_offset = offset
    while search_offset < len(data):
        match = _RECORD_MARKER_PATTERN.search(data, search_offset)
        if match is None:
            break
        candidate = match.start()
        if _record_header_is_valid(data, candidate):
            return candidate
        search_offset = candidate + 1
    raise N3FormatError(
        f"{label}: could not locate the next mesh record after 0x{offset:X}"
    )


def _parse_float_stream(
    reader: BinaryReader,
    vertex_count: int,
    components: int,
    field: str,
) -> tuple[tuple[float, ...], ...]:
    values = []
    for vertex_index in range(vertex_count):
        item = tuple(
            reader.read_f32(f"{field} vertex {vertex_index}")
            for _ in range(components)
        )
        _ensure_finite(item, f"{field} vertex {vertex_index}", reader.label)
        values.append(item)
    return tuple(values)


def _parse_bone_palette(
    data: bytes,
    record_index: int,
    label: str,
) -> tuple[tuple[str, ...], bytes]:
    reader = BinaryReader(data, label=label)
    count = reader.read_u32(f"record {record_index} bone palette count")
    if count > 512:
        raise N3FormatError(
            f"{label}: record {record_index} has unsupported bone palette "
            f"count {count}"
        )
    names = tuple(
        reader.read_sized_ascii(
            f"record {record_index} bone palette {bone_index}"
        )
        for bone_index in range(count)
    )
    if len({name.casefold() for name in names}) != len(names):
        raise N3FormatError(
            f"{label}: record {record_index} bone palette has duplicate "
            "names"
        )
    return names, data[reader.offset :]


def _decode_index_stream(
    stream: VertexStream,
    influence_count: int,
    vertex_count: int,
) -> tuple[tuple[int, ...], ...]:
    if not isinstance(stream.values, bytes):
        raise AssertionError("Index stream was decoded as floats")
    storage_count = 2 if stream.format_code == 6 else 4
    values = []
    for vertex_index in range(vertex_count):
        unpacked = struct.unpack_from(
            f">{storage_count}H",
            stream.values,
            vertex_index * storage_count * 2,
        )
        values.append(unpacked[:influence_count])
    return tuple(values)


def _build_skin_influences(
    record: MeshRecord,
    record_index: int,
    label: str,
) -> tuple[SkinInfluence, ...]:
    index_streams = [
        stream
        for stream in record.extra_streams
        if stream.semantic == 2
        and stream.semantic_index in {10, 20, 40}
    ]
    weight_streams = [
        stream
        for stream in record.extra_streams
        if stream.semantic == 1 and stream.semantic_index == 0
    ]
    if not index_streams:
        if weight_streams:
            raise N3FormatError(
                f"{label}: record {record_index} has weights without bone "
                "indices",
                code=BM_WEIGHTS_WITHOUT_BONE_INDICES,
            )
        return ()
    if len(index_streams) != 1:
        raise N3FormatError(
            f"{label}: record {record_index} has multiple bone-index streams"
        )
    index_stream = index_streams[0]
    influence_count = index_stream.semantic_index // 10
    expected_format = 7 if influence_count == 4 else 6
    if index_stream.format_code != expected_format:
        raise N3FormatError(
            f"{label}: record {record_index} bone-index stream format does "
            f"not match {influence_count} influences"
        )
    indices = _decode_index_stream(
        index_stream,
        influence_count,
        len(record.positions),
    )

    if influence_count == 1:
        if weight_streams:
            raise N3FormatError(
                f"{label}: record {record_index} has an unexpected weight "
                "stream for rigid influences"
            )
        source_weights = ((1.0,),) * len(record.positions)
    else:
        expected_weight_format = influence_count - 1
        matching_weights = [
            stream
            for stream in weight_streams
            if stream.format_code == expected_weight_format
        ]
        if len(weight_streams) != 1 or len(matching_weights) != 1:
            raise N3FormatError(
                f"{label}: record {record_index} is missing its "
                f"{influence_count}-component weight stream"
            )
        values = matching_weights[0].values
        if isinstance(values, bytes):
            raise AssertionError("Weight stream was not decoded as floats")
        source_weights = values

    influences = []
    for vertex_index, (vertex_indices, vertex_weights) in enumerate(
        zip(indices, source_weights, strict=True)
    ):
        if any(weight < 0.0 for weight in vertex_weights):
            raise N3FormatError(
                f"{label}: record {record_index} vertex {vertex_index} "
                "has a negative skin weight"
            )
        weight_sum = sum(vertex_weights)
        if not 0.99 <= weight_sum <= 1.01:
            raise N3FormatError(
                f"{label}: record {record_index} vertex {vertex_index} "
                f"skin weights sum to {weight_sum}"
            )
        for bone_index, weight in zip(
            vertex_indices,
            vertex_weights,
            strict=True,
        ):
            if weight > 0.0 and bone_index >= len(record.bone_palette):
                raise N3FormatError(
                    f"{label}: record {record_index} vertex {vertex_index} "
                    f"uses bone palette index {bone_index}, but the palette "
                    f"has {len(record.bone_palette)} entries"
                )
        influences.append(
            SkinInfluence(
                bone_indices=vertex_indices,
                weights=tuple(
                    weight / weight_sum for weight in vertex_weights
                ),
                source_weights=vertex_weights,
            )
        )
    return tuple(influences)


def _parse_record(
    data: bytes,
    offset: int,
    record_index: int,
    label: str,
) -> tuple[MeshRecord, int]:
    if not _record_header_is_valid(data, offset):
        raise N3FormatError(
            f"{label}: invalid mesh record {record_index} at 0x{offset:X}",
            code=BM_INVALID_MESH_RECORD,
        )

    (
        header_size,
        flags,
        _marker,
        topology_value,
        vertex_count,
        primitive_count,
    ) = _RECORD_HEADER.unpack_from(data, offset)
    topology = PrimitiveTopology(topology_value)
    has_transform = header_size >= 0xA0
    if has_transform:
        matrix_values = _MATRIX_3X4.unpack_from(data, offset + 0x70)
        _ensure_finite(
            matrix_values,
            f"record {record_index} transform",
            label,
        )
        transform = (
            matrix_values[0:4],
            matrix_values[4:8],
            matrix_values[8:12],
        )
    else:
        transform = _IDENTITY_3X4

    reader = BinaryReader(data, offset + header_size, label)
    root_name = reader.read_sized_ascii(f"record {record_index} root name")
    name = reader.read_sized_ascii(f"record {record_index} mesh name")

    material_count = reader.read_u32(f"record {record_index} material count")
    if material_count > 64:
        raise N3FormatError(
            f"{label}: record {record_index} has unsupported material count "
            f"{material_count}"
        )
    materials = tuple(
        _parse_material(
            reader.read_bytes(
                _MATERIAL_SIZE, f"record {record_index} material {index}"
            ),
            index,
            label,
        )
        for index in range(material_count)
    )

    positions: tuple[tuple[float, float, float], ...] = ()
    normals: tuple[tuple[float, float, float], ...] = ()
    uvs: tuple[tuple[float, float], ...] = ()
    extra_streams: list[VertexStream] = []
    stream_trailers: list[VertexStream] = []
    stream_count = 0

    while True:
        reader.require(_STREAM_HEADER.size, f"record {record_index} stream")
        format_code, semantic, semantic_index = _STREAM_HEADER.unpack_from(
            data, reader.offset
        )
        reader.offset += _STREAM_HEADER.size
        if (format_code, semantic, semantic_index) == _STREAM_TERMINATOR:
            break
        stream_count += 1
        if stream_count > 32:
            raise N3FormatError(
                f"{label}: record {record_index} has too many vertex streams"
            )
        if format_code not in _STREAM_STRIDES:
            raise N3FormatError(
                f"{label}: record {record_index} uses unsupported vertex "
                f"format {format_code}"
            )

        elif format_code in {1, 2, 3}:
            values = _parse_float_stream(
                reader,
                vertex_count,
                format_code + 1,
                f"record {record_index} stream {semantic}:{semantic_index}",
            )
        else:
            values = reader.read_bytes(
                vertex_count * _STREAM_STRIDES[format_code],
                f"record {record_index} stream {semantic}:{semantic_index}",
            )

        if (format_code, semantic, semantic_index) == (2, 0, 0):
            if positions:
                raise N3FormatError(
                    f"{label}: record {record_index} repeats position stream"
                )
            positions = values
        elif (format_code, semantic, semantic_index) == (2, 3, 0):
            normals = values
        elif (format_code, semantic, semantic_index) == (1, 5, 0):
            uvs = values
        else:
            extra_streams.append(
                VertexStream(
                    format_code,
                    semantic,
                    semantic_index,
                    values,
                )
            )

        if (
            (format_code, semantic, semantic_index) == (2, 0, 0)
            and reader.offset + 92 + _STREAM_HEADER.size <= len(data)
            and _STREAM_HEADER.unpack_from(data, reader.offset)
            not in {
                (2, 3, 0),
                (1, 5, 0),
                _STREAM_TERMINATOR,
            }
            and _STREAM_HEADER.unpack_from(data, reader.offset + 92)
            == (2, 3, 0)
        ):
            stream_trailers.append(
                VertexStream(
                    format_code,
                    semantic,
                    semantic_index,
                    reader.read_bytes(
                        92,
                        f"record {record_index} position stream trailer",
                    ),
                )
            )

    if len(positions) != vertex_count:
        raise N3FormatError(
            f"{label}: record {record_index} has no supported position stream"
        )
    if normals and len(normals) != vertex_count:
        raise N3FormatError(
            f"{label}: record {record_index} normal count does not match "
            "its vertices"
        )
    if uvs and len(uvs) != vertex_count:
        raise N3FormatError(
            f"{label}: record {record_index} UV count does not match "
            "its vertices"
        )

    index_count = (
        primitive_count * 3
        if topology is PrimitiveTopology.TRIANGLE_LIST
        else primitive_count
    )
    indices = tuple(
        reader.read_u16(f"record {record_index} index {index}")
        for index in range(index_count)
    )
    # 0xFFFF restarts a strip; in a triangle list it is an ordinary index.
    allows_restart = topology is PrimitiveTopology.TRIANGLE_STRIP
    invalid = [
        index
        for index in indices
        if index >= vertex_count
        and not (allows_restart and index == 0xFFFF)
    ]
    if invalid:
        raise N3FormatError(
            f"{label}: record {record_index} index {invalid[0]} exceeds "
            f"vertex count {vertex_count}"
        )

    return (
        MeshRecord(
            root_name=root_name,
            name=name,
            flags=flags,
            topology=topology,
            header_size=header_size,
            has_transform=has_transform,
            transform=transform,
            positions=positions,
            normals=normals,
            uvs=uvs,
            indices=indices,
            materials=materials,
            extra_streams=tuple(extra_streams),
            stream_trailers=tuple(stream_trailers),
        ),
        reader.offset,
    )


def parse_bm(data: bytes, *, label: str = "BM asset") -> ModelFile:
    if len(data) < _FILE_HEADER_SIZE_SHORT:
        raise N3FormatError(f"{label}: file is shorter than the BM header")
    header_size = struct.unpack_from(">I", data)[0]
    if header_size == _FILE_HEADER_SIZE:
        if len(data) < _FILE_HEADER_SIZE:
            raise N3FormatError(
                f"{label}: file is shorter than the BM header"
            )
        (
            _header_size,
            signature,
            field_count,
            record_count,
            marker,
            reserved,
        ) = _FILE_HEADER.unpack_from(data)
    elif header_size == _FILE_HEADER_SIZE_SHORT:
        (
            _header_size,
            signature,
            field_count,
            record_count,
            marker,
        ) = _FILE_HEADER_SHORT.unpack_from(data)
        reserved = None
    else:
        raise N3FormatError(
            f"{label}: unsupported BM header size {header_size:#x}",
            code=BM_UNSUPPORTED_HEADER,
        )
    if (
        signature != _FILE_SIGNATURE
        or field_count != 15
        or         marker not in {1, 2}
        or reserved not in {None, 0, 1}
    ):
        raise N3FormatError(
            f"{label}: unsupported BM header "
            f"({header_size:#x}, {signature:#x}, {field_count}, "
            f"{marker}, {reserved})",
            code=BM_UNSUPPORTED_HEADER,
        )
    if not 0 <= record_count <= 10_000:
        raise N3FormatError(
            f"{label}: invalid mesh record count {record_count}"
        )

    records: list[MeshRecord] = []
    offset = header_size
    final_tail = b""
    for record_index in range(record_count):
        record, end = _parse_record(data, offset, record_index, label)
        if record_index + 1 < record_count:
            next_offset = (
                end
                if _record_header_is_valid(data, end)
                else _find_next_record(data, end, label)
            )
            trailing_data = data[end:next_offset]
            offset = next_offset
        else:
            offset = end
            trailing_data = data[end : len(data) - _AABB.size]
        if marker == 2:
            bone_palette, trailing_data = _parse_bone_palette(
                trailing_data,
                record_index,
                label,
            )
            record = replace(record, bone_palette=bone_palette)
            record = replace(
                record,
                skin_influences=_build_skin_influences(
                    record,
                    record_index,
                    label,
                ),
            )
        if record_index + 1 < record_count:
            record = replace(record, trailing_data=trailing_data)
        else:
            final_tail = trailing_data
        records.append(record)

    if len(data) - offset < _AABB.size:
        raise N3FormatError(
            f"{label}: final mesh record has no complete bounding box"
        )
    bounds = _AABB.unpack_from(data, len(data) - _AABB.size)
    _ensure_finite(bounds, "bounding box", label)
    bounds_min = bounds[:3]
    bounds_max = bounds[3:]
    opaque_tail = (
        final_tail
        if marker == 2 and record_count
        else data[offset : len(data) - _AABB.size]
    )

    return ModelFile(
        records=tuple(records),
        bounds_min=bounds_min,
        bounds_max=bounds_max,
        source_label=label,
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
        format_profile=BM_FORMAT_PROFILE,
        byte_order=BM_BYTE_ORDER,
        header_size=header_size,
        header_reserved=reserved,
        file_marker=marker,
        opaque_tail=opaque_tail,
        source_bytes=data,
    )


def load_bm(path: str | Path) -> ModelFile:
    source = Path(path)
    try:
        data = source.read_bytes()
    except OSError as error:
        raise OSError(f"Could not read N3 model {source}: {error}") from error
    return parse_bm(data, label=str(source))
