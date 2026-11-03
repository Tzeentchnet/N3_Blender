from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math
from pathlib import Path, PurePosixPath
import struct

from .errors import N3FormatError
from .package import PackageEntry, PackageFile, load_pak


BSMAP_FORMAT_PROFILE = (
    "n3.bsmap.heightfield-material-placement-aux-grids-v2"
)
BSMAP_BYTE_ORDER = "big-endian"
BSMAP_MAGIC = b"FCM\0"
BSMAP_VERSION = 101
BSMAP_FLAGS = 0x001BFFFF
BSMAP_SECTION_COUNT = 20
TERRAIN_CELL_SIZE = 200.0
MISSING_HEIGHT = 0xFFFF

_MAX_SOURCE_SIZE = 128 * 1024 * 1024
_MAX_GRID_AXIS = 2048
_MAX_VERTEX_COUNT = 4 * 1024 * 1024
_MAX_TEXTURE_REFERENCES = 64
_MAX_MATERIAL_MAP_AXIS = 4096
_MAX_MATERIAL_MAP_PIXELS = 4 * 1024 * 1024
_MAX_ACTIVE_SKINS = 4096
_MAX_PROP_PLACEMENTS = 1_000_000
_PROP_PLACEMENT_RECORD_SIZE = 32
_PROP_PLACEMENT_SECTION_INDEX = 5
_VERTEX_COLOR_SECTION_INDEX = 2
_VERTEX_AUXILIARY_SECTION_INDEX = 3
_FINE_FLAG_SECTION_INDEX = 6
_ACTIVE_SKIN_SECTION_INDEX = 15
_MATERIAL_MAP_SECTION_INDEX = 16
_FINE_AUXILIARY_SECTION_INDEX = 19
_FINE_GRID_KIND = 1
_MATERIAL_MAP_KIND = 2
_MATERIAL_MAP_TAIL_SIZE = 20
SPECIAL_PLACEMENT_HEIGHT_MIN = 2_147_000_000.0


@dataclass(frozen=True)
class BSMapSection:
    index: int
    offset: int
    size: int


@dataclass(frozen=True)
class TerrainHeightGrid:
    cell_width: int
    cell_height: int
    heights: tuple[int, ...]
    cell_size: float = TERRAIN_CELL_SIZE
    missing_height: int = MISSING_HEIGHT

    @property
    def vertex_width(self) -> int:
        return self.cell_width + 1

    @property
    def vertex_height(self) -> int:
        return self.cell_height + 1

    @property
    def vertex_count(self) -> int:
        return self.vertex_width * self.vertex_height

    @property
    def missing_height_count(self) -> int:
        return self.heights.count(self.missing_height)

    def height(self, column: int, row: int) -> int:
        if (
            column < 0
            or column >= self.vertex_width
            or row < 0
            or row >= self.vertex_height
        ):
            raise IndexError(
                f"Terrain vertex ({column}, {row}) is outside "
                f"{self.vertex_width}x{self.vertex_height}"
            )
        return self.heights[row * self.vertex_width + column]

    def sample_height(self, x: float, z: float) -> float | None:
        grid_x = x / self.cell_size
        grid_z = z / self.cell_size
        if not (
            0.0 <= grid_x < self.cell_width
            and 0.0 <= grid_z < self.cell_height
        ):
            return None
        column = int(grid_x)
        row = int(grid_z)
        factor_x = grid_x - column
        factor_z = grid_z - row
        values = (
            self.height(column, row),
            self.height(column + 1, row),
            self.height(column, row + 1),
            self.height(column + 1, row + 1),
        )
        if self.missing_height in values:
            return None
        top_left, top_right, bottom_left, bottom_right = values
        return (
            top_left * (1.0 - factor_x) * (1.0 - factor_z)
            + top_right * factor_x * (1.0 - factor_z)
            + bottom_left * (1.0 - factor_x) * factor_z
            + bottom_right * factor_x * factor_z
        )


@dataclass(frozen=True)
class TerrainUInt32Grid:
    section_index: int
    width: int
    height: int
    values: bytes = field(repr=False)

    @property
    def value_count(self) -> int:
        return self.width * self.height

    @property
    def unique_values(self) -> tuple[int, ...]:
        return tuple(sorted({
            value[0]
            for value in struct.iter_unpack(">I", self.values)
        }))

    @property
    def values_sha256(self) -> str:
        return hashlib.sha256(self.values).hexdigest()

    def value(self, column: int, row: int) -> int:
        if (
            column < 0
            or column >= self.width
            or row < 0
            or row >= self.height
        ):
            raise IndexError(
                f"Terrain section-{self.section_index} value "
                f"({column}, {row}) is outside "
                f"{self.width}x{self.height}"
            )
        return struct.unpack_from(
            ">I",
            self.values,
            (row * self.width + column) * 4,
        )[0]


@dataclass(frozen=True)
class TerrainByteGrid:
    section_index: int
    kind: int
    width: int
    height: int
    values: bytes = field(repr=False)

    @property
    def value_count(self) -> int:
        return self.width * self.height

    @property
    def unique_values(self) -> tuple[int, ...]:
        return tuple(sorted(set(self.values)))

    @property
    def values_sha256(self) -> str:
        return hashlib.sha256(self.values).hexdigest()

    def value(self, column: int, row: int) -> int:
        if (
            column < 0
            or column >= self.width
            or row < 0
            or row >= self.height
        ):
            raise IndexError(
                f"Terrain section-{self.section_index} value "
                f"({column}, {row}) is outside "
                f"{self.width}x{self.height}"
            )
        return self.values[row * self.width + column]


@dataclass(frozen=True)
class TerrainMaterialIndexMap:
    width: int
    height: int
    material_ids: bytes = field(repr=False)
    trailing_data: bytes = field(repr=False)
    kind: int = _MATERIAL_MAP_KIND

    @property
    def pixel_count(self) -> int:
        return self.width * self.height

    @property
    def unique_material_ids(self) -> tuple[int, ...]:
        return tuple(sorted(set(self.material_ids)))

    def material_id(self, column: int, row: int) -> int:
        if (
            column < 0
            or column >= self.width
            or row < 0
            or row >= self.height
        ):
            raise IndexError(
                f"Terrain material pixel ({column}, {row}) is outside "
                f"{self.width}x{self.height}"
            )
        return self.material_ids[row * self.width + column]


@dataclass(frozen=True)
class ActiveSkinList:
    skin_ids: tuple[int, ...]

    @property
    def count(self) -> int:
        return len(self.skin_ids)


@dataclass(frozen=True)
class PropPlacement:
    parent_id: int | None
    instance_id: int
    skin_id: int
    source_position: tuple[float, float, float]
    source_y_bits: int
    packed_yaw: int
    packed_scale: tuple[int, int, int]
    spatial_key: tuple[int, int]

    @property
    def uses_special_height(self) -> bool:
        return self.source_position[1] >= SPECIAL_PLACEMENT_HEIGHT_MIN

    @property
    def inferred_yaw_turns(self) -> float:
        return self.packed_yaw / 256.0

    @property
    def inferred_source_scale(self) -> tuple[float, float, float]:
        return tuple(value / 50.0 for value in self.packed_scale)


@dataclass(frozen=True)
class PropPlacementStream:
    records: tuple[PropPlacement, ...]
    trailing_data: bytes = field(repr=False)

    @property
    def count(self) -> int:
        return len(self.records)

    @property
    def special_height_count(self) -> int:
        return sum(record.uses_special_height for record in self.records)

    @property
    def linked_parent_count(self) -> int:
        return sum(record.parent_id is not None for record in self.records)

    @property
    def zero_scale_count(self) -> int:
        return sum(
            0 in record.packed_scale for record in self.records
        )


@dataclass(frozen=True)
class BSMapFile:
    texture_references: tuple[str, ...]
    texture_section_tail: bytes = field(repr=False)
    terrain: TerrainHeightGrid
    vertex_color_grid: TerrainUInt32Grid
    vertex_auxiliary_grid: TerrainUInt32Grid
    fine_flag_grid: TerrainByteGrid
    fine_auxiliary_grid: TerrainByteGrid
    active_skins: ActiveSkinList
    prop_placements: PropPlacementStream
    material_indices: TerrainMaterialIndexMap
    sections: tuple[BSMapSection, ...]
    source_label: str
    source_size: int
    source_sha256: str
    format_profile: str
    byte_order: str
    source_bytes: bytes = field(repr=False, compare=False)


@dataclass(frozen=True)
class PackagedBSMap:
    package_path: Path
    package: PackageFile
    entry: PackageEntry
    map: BSMapFile


def _section_ranges(
    data: bytes,
    label: str,
) -> tuple[BSMapSection, ...]:
    if len(data) < 16:
        raise N3FormatError(f"{label}: file is shorter than the BSMAP header")
    if data[:4] != BSMAP_MAGIC:
        raise N3FormatError(
            f"{label}: unsupported BSMAP magic {data[:4]!r}"
        )
    version, flags, section_count = struct.unpack_from(">3I", data, 4)
    if version != BSMAP_VERSION:
        raise N3FormatError(
            f"{label}: unsupported BSMAP version {version}"
        )
    if flags != BSMAP_FLAGS:
        raise N3FormatError(
            f"{label}: unsupported BSMAP flags 0x{flags:08X}"
        )
    if section_count != BSMAP_SECTION_COUNT:
        raise N3FormatError(
            f"{label}: unsupported BSMAP section count {section_count}"
        )
    header_size = 16 + section_count * 4
    if len(data) < header_size:
        raise N3FormatError(
            f"{label}: truncated BSMAP section table"
        )
    offsets = struct.unpack_from(f">{section_count}I", data, 16)
    if offsets[0] != header_size:
        raise N3FormatError(
            f"{label}: first BSMAP section starts at 0x{offsets[0]:X}; "
            f"expected 0x{header_size:X}"
        )
    previous = header_size - 1
    for index, offset in enumerate(offsets):
        if offset <= previous:
            raise N3FormatError(
                f"{label}: BSMAP section {index} offset 0x{offset:X} "
                "does not strictly follow the previous section"
            )
        if offset >= len(data):
            raise N3FormatError(
                f"{label}: BSMAP section {index} offset 0x{offset:X} "
                f"exceeds the {len(data)}-byte file"
            )
        previous = offset
    boundaries = (*offsets, len(data))
    return tuple(
        BSMapSection(index, start, end - start)
        for index, (start, end) in enumerate(
            zip(boundaries, boundaries[1:])
        )
    )


def _parse_texture_references(
    data: bytes,
    section: BSMapSection,
    label: str,
) -> tuple[tuple[str, ...], bytes]:
    payload = data[section.offset : section.offset + section.size]
    references = []
    offset = 0
    while offset + 4 <= len(payload):
        size = struct.unpack_from(">I", payload, offset)[0]
        end = offset + 4 + size
        if size < 1 or size > 255 or end > len(payload):
            break
        raw = payload[offset + 4 : end]
        try:
            reference = raw.decode("ascii")
        except UnicodeDecodeError:
            break
        normalized = reference.replace("\\", "/")
        path = PurePosixPath(normalized)
        if (
            not reference.casefold().endswith(".dds")
            or normalized.startswith("/")
            or path.is_absolute()
            or ":" in normalized
            or any(part in {"", ".", ".."} for part in path.parts)
            or any(ord(character) < 0x20 for character in reference)
        ):
            break
        references.append(reference)
        if len(references) > _MAX_TEXTURE_REFERENCES:
            raise N3FormatError(
                f"{label}: BSMAP texture reference count exceeds "
                f"{_MAX_TEXTURE_REFERENCES}"
            )
        offset = end
    if not references:
        raise N3FormatError(
            f"{label}: BSMAP texture section has no supported references"
        )
    return tuple(references), payload[offset:]


def _parse_height_grid(
    data: bytes,
    section: BSMapSection,
    label: str,
) -> TerrainHeightGrid:
    if section.size < 12:
        raise N3FormatError(
            f"{label}: BSMAP terrain section is shorter than its header"
        )
    width, height, payload_size = struct.unpack_from(
        ">3I",
        data,
        section.offset,
    )
    if (
        width < 1
        or height < 1
        or width > _MAX_GRID_AXIS
        or height > _MAX_GRID_AXIS
    ):
        raise N3FormatError(
            f"{label}: invalid BSMAP terrain dimensions "
            f"{width}x{height}"
        )
    vertex_count = (width + 1) * (height + 1)
    if vertex_count > _MAX_VERTEX_COUNT:
        raise N3FormatError(
            f"{label}: BSMAP terrain has {vertex_count} vertices; "
            f"maximum is {_MAX_VERTEX_COUNT}"
        )
    expected_size = vertex_count * 2
    if payload_size != expected_size:
        raise N3FormatError(
            f"{label}: BSMAP terrain payload declares {payload_size} "
            f"bytes; expected {expected_size}"
        )
    if section.size != 12 + expected_size:
        raise N3FormatError(
            f"{label}: BSMAP terrain section has {section.size - 12} "
            f"payload bytes; expected {expected_size}"
        )
    heights = struct.unpack_from(
        f">{vertex_count}H",
        data,
        section.offset + 12,
    )
    return TerrainHeightGrid(width, height, heights)


def _parse_vertex_u32_grid(
    data: bytes,
    section: BSMapSection,
    terrain: TerrainHeightGrid,
    label: str,
) -> TerrainUInt32Grid:
    if section.size < 12:
        raise N3FormatError(
            f"{label}: BSMAP section {section.index} vertex grid is "
            "shorter than its header"
        )
    width, height, payload_size = struct.unpack_from(
        ">3I",
        data,
        section.offset,
    )
    expected_dimensions = (
        terrain.cell_width,
        terrain.cell_height,
    )
    if (width, height) != expected_dimensions:
        raise N3FormatError(
            f"{label}: BSMAP section {section.index} vertex-grid "
            f"dimensions are {width}x{height}; expected "
            f"{expected_dimensions[0]}x{expected_dimensions[1]}"
        )
    expected_payload_size = terrain.vertex_count * 4
    if payload_size != expected_payload_size:
        raise N3FormatError(
            f"{label}: BSMAP section {section.index} vertex-grid "
            f"payload declares {payload_size} bytes; expected "
            f"{expected_payload_size}"
        )
    if section.size != 12 + expected_payload_size:
        raise N3FormatError(
            f"{label}: BSMAP section {section.index} vertex grid has "
            f"{section.size - 12} payload bytes; expected "
            f"{expected_payload_size}"
        )
    start = section.offset + 12
    return TerrainUInt32Grid(
        section_index=section.index,
        width=width + 1,
        height=height + 1,
        values=data[start : start + expected_payload_size],
    )


def _parse_fine_byte_grid(
    data: bytes,
    section: BSMapSection,
    terrain: TerrainHeightGrid,
    label: str,
) -> TerrainByteGrid:
    if section.size < 12:
        raise N3FormatError(
            f"{label}: BSMAP section {section.index} fine grid is "
            "shorter than its header"
        )
    kind, width, height = struct.unpack_from(
        ">3I",
        data,
        section.offset,
    )
    if kind != _FINE_GRID_KIND:
        raise N3FormatError(
            f"{label}: unsupported BSMAP section {section.index} "
            f"fine-grid kind {kind}"
        )
    expected_dimensions = (
        terrain.cell_width * 2,
        terrain.cell_height * 2,
    )
    if (width, height) != expected_dimensions:
        raise N3FormatError(
            f"{label}: BSMAP section {section.index} fine-grid "
            f"dimensions are {width}x{height}; expected "
            f"{expected_dimensions[0]}x{expected_dimensions[1]}"
        )
    value_count = width * height
    if section.size != 12 + value_count:
        raise N3FormatError(
            f"{label}: BSMAP section {section.index} fine grid has "
            f"{section.size - 12} values; expected {value_count}"
        )
    start = section.offset + 12
    return TerrainByteGrid(
        section_index=section.index,
        kind=kind,
        width=width,
        height=height,
        values=data[start : start + value_count],
    )


def _parse_material_indices(
    data: bytes,
    section: BSMapSection,
    label: str,
) -> TerrainMaterialIndexMap:
    minimum_size = 12 + _MATERIAL_MAP_TAIL_SIZE
    if section.size < minimum_size:
        raise N3FormatError(
            f"{label}: BSMAP material-map section is shorter than "
            f"{minimum_size} bytes"
        )
    kind, width, height = struct.unpack_from(
        ">3I",
        data,
        section.offset,
    )
    if kind != _MATERIAL_MAP_KIND:
        raise N3FormatError(
            f"{label}: unsupported BSMAP material-map kind {kind}"
        )
    if (
        width < 1
        or height < 1
        or width > _MAX_MATERIAL_MAP_AXIS
        or height > _MAX_MATERIAL_MAP_AXIS
    ):
        raise N3FormatError(
            f"{label}: invalid BSMAP material-map dimensions "
            f"{width}x{height}"
        )
    pixel_count = width * height
    if pixel_count > _MAX_MATERIAL_MAP_PIXELS:
        raise N3FormatError(
            f"{label}: BSMAP material map has {pixel_count} pixels; "
            f"maximum is {_MAX_MATERIAL_MAP_PIXELS}"
        )
    expected_size = 12 + pixel_count + _MATERIAL_MAP_TAIL_SIZE
    if section.size != expected_size:
        raise N3FormatError(
            f"{label}: BSMAP material-map section has {section.size} "
            f"bytes; expected {expected_size}"
        )
    start = section.offset + 12
    end = start + pixel_count
    return TerrainMaterialIndexMap(
        width=width,
        height=height,
        material_ids=data[start:end],
        trailing_data=data[end : end + _MATERIAL_MAP_TAIL_SIZE],
    )


def _parse_active_skins(
    data: bytes,
    section: BSMapSection,
    label: str,
) -> ActiveSkinList:
    if section.size < 4:
        raise N3FormatError(
            f"{label}: BSMAP active-skin section is shorter than its "
            "count"
        )
    count = struct.unpack_from(">I", data, section.offset)[0]
    if count > _MAX_ACTIVE_SKINS:
        raise N3FormatError(
            f"{label}: BSMAP active-skin count {count} exceeds "
            f"{_MAX_ACTIVE_SKINS}"
        )
    expected_size = 4 + count * 4
    if section.size != expected_size:
        raise N3FormatError(
            f"{label}: BSMAP active-skin section has {section.size} "
            f"bytes; expected {expected_size}"
        )
    skin_ids = struct.unpack_from(
        f">{count}I",
        data,
        section.offset + 4,
    )
    if len(set(skin_ids)) != count:
        raise N3FormatError(
            f"{label}: BSMAP active-skin IDs are not unique"
        )
    return ActiveSkinList(skin_ids)


def _parse_prop_placements(
    data: bytes,
    section: BSMapSection,
    active_skins: ActiveSkinList,
    label: str,
) -> PropPlacementStream:
    if section.size < 4:
        raise N3FormatError(
            f"{label}: BSMAP prop-placement section is shorter than its "
            "count"
        )
    count = struct.unpack_from(">I", data, section.offset)[0]
    if count > _MAX_PROP_PLACEMENTS:
        raise N3FormatError(
            f"{label}: BSMAP prop-placement count {count} exceeds "
            f"{_MAX_PROP_PLACEMENTS}"
        )
    records_size = count * _PROP_PLACEMENT_RECORD_SIZE
    records_end = section.offset + 4 + records_size
    section_end = section.offset + section.size
    if records_end > section_end:
        available = max(0, section.size - 4)
        raise N3FormatError(
            f"{label}: BSMAP prop-placement section has {available} "
            f"record bytes; expected at least {records_size}"
        )

    active_ids = set(active_skins.skin_ids)
    instance_ids = set()
    records = []
    for index in range(count):
        offset = (
            section.offset
            + 4
            + index * _PROP_PLACEMENT_RECORD_SIZE
        )
        (
            parent_value,
            instance_id,
            skin_id,
            source_x,
            source_y,
            source_z,
            packed_yaw,
            scale_x,
            scale_y,
            scale_z,
            spatial_x,
            spatial_z,
        ) = struct.unpack_from(">3I3f4B2H", data, offset)
        if instance_id in instance_ids:
            raise N3FormatError(
                f"{label}: BSMAP prop-placement instance ID "
                f"{instance_id} is duplicated"
            )
        instance_ids.add(instance_id)
        if skin_id not in active_ids:
            raise N3FormatError(
                f"{label}: BSMAP prop placement {index} uses skin ID "
                f"{skin_id}, which is absent from section 15"
            )
        if not all(
            math.isfinite(value)
            for value in (source_x, source_y, source_z)
        ):
            raise N3FormatError(
                f"{label}: BSMAP prop placement {index} has a "
                "non-finite position"
            )
        records.append(
            PropPlacement(
                parent_id=(
                    None if parent_value == 0xFFFFFFFF else parent_value
                ),
                instance_id=instance_id,
                skin_id=skin_id,
                source_position=(source_x, source_y, source_z),
                source_y_bits=struct.unpack_from(
                    ">I",
                    data,
                    offset + 16,
                )[0],
                packed_yaw=packed_yaw,
                packed_scale=(scale_x, scale_y, scale_z),
                spatial_key=(spatial_x, spatial_z),
            )
        )
    return PropPlacementStream(
        records=tuple(records),
        trailing_data=data[records_end:section_end],
    )


def parse_bsmap(
    data: bytes,
    *,
    label: str = "BSMAP asset",
) -> BSMapFile:
    if len(data) > _MAX_SOURCE_SIZE:
        raise N3FormatError(
            f"{label}: BSMAP file exceeds {_MAX_SOURCE_SIZE} bytes"
        )
    sections = _section_ranges(data, label)
    texture_references, texture_tail = _parse_texture_references(
        data,
        sections[0],
        label,
    )
    terrain = _parse_height_grid(data, sections[1], label)
    vertex_color_grid = _parse_vertex_u32_grid(
        data,
        sections[_VERTEX_COLOR_SECTION_INDEX],
        terrain,
        label,
    )
    vertex_auxiliary_grid = _parse_vertex_u32_grid(
        data,
        sections[_VERTEX_AUXILIARY_SECTION_INDEX],
        terrain,
        label,
    )
    fine_flag_grid = _parse_fine_byte_grid(
        data,
        sections[_FINE_FLAG_SECTION_INDEX],
        terrain,
        label,
    )
    fine_auxiliary_grid = _parse_fine_byte_grid(
        data,
        sections[_FINE_AUXILIARY_SECTION_INDEX],
        terrain,
        label,
    )
    active_skins = _parse_active_skins(
        data,
        sections[_ACTIVE_SKIN_SECTION_INDEX],
        label,
    )
    prop_placements = _parse_prop_placements(
        data,
        sections[_PROP_PLACEMENT_SECTION_INDEX],
        active_skins,
        label,
    )
    material_indices = _parse_material_indices(
        data,
        sections[_MATERIAL_MAP_SECTION_INDEX],
        label,
    )
    return BSMapFile(
        texture_references=texture_references,
        texture_section_tail=texture_tail,
        terrain=terrain,
        vertex_color_grid=vertex_color_grid,
        vertex_auxiliary_grid=vertex_auxiliary_grid,
        fine_flag_grid=fine_flag_grid,
        fine_auxiliary_grid=fine_auxiliary_grid,
        active_skins=active_skins,
        prop_placements=prop_placements,
        material_indices=material_indices,
        sections=sections,
        source_label=label,
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
        format_profile=BSMAP_FORMAT_PROFILE,
        byte_order=BSMAP_BYTE_ORDER,
        source_bytes=data,
    )


def load_bsmap(path: str | Path) -> BSMapFile:
    source = Path(path)
    try:
        if source.stat().st_size > _MAX_SOURCE_SIZE:
            raise N3FormatError(
                f"{source}: BSMAP file exceeds {_MAX_SOURCE_SIZE} bytes"
            )
        data = source.read_bytes()
    except OSError as error:
        raise OSError(f"Could not read N3 BSMAP {source}: {error}") from error
    return parse_bsmap(data, label=str(source))


def load_packaged_bsmap(path: str | Path) -> PackagedBSMap:
    package_path = Path(path)
    package = load_pak(package_path)
    entries = tuple(
        entry
        for entry in package.entries
        if entry.name.casefold().endswith(".bsmap")
    )
    if not entries:
        raise N3FormatError(
            f"{package_path}: package has no .BSMAP member"
        )
    if len(entries) > 1:
        raise N3FormatError(
            f"{package_path}: package has {len(entries)} .BSMAP members; "
            "selection is ambiguous"
        )
    entry = entries[0]
    map_file = parse_bsmap(
        package.member_bytes(entry),
        label=f"{package_path}:{entry.name}",
    )
    return PackagedBSMap(package_path, package, entry, map_file)
