from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re

from .bsmap import PackagedBSMap, load_packaged_bsmap
from .errors import N3FormatError
from .package import (
    PackageEntry,
    PackageFile,
    find_case_insensitive_sibling,
    load_pak,
)
from .texture import TextureImage, parse_36t


TERRAIN_MATERIAL_FORMAT_PROFILE = "n3.bsmap.terrain-material-v1"
TERRAIN_DETAIL_TEXTURE_COUNT = 5
TERRAIN_CONTROL_TEXTURE_INDEX = 5
TERRAIN_DOMINANT_MATCH_THRESHOLD = 0.85
TERRAIN_DETAIL_FORMAT_ID = 19
TERRAIN_CONTROL_FORMAT_ID = 6

_TILE_NAME = re.compile(r"TILE_([A-Z]{2})_(\d{2})")
_TILE_FAMILY_BASE_IDS = {
    "AB": 0,
    "CS": 5,
    "FM": 10,
    "FR": 15,
    "GV": 20,
    "MP": 25,
    "OC": 30,
    "PL": 35,
}


@dataclass(frozen=True)
class TerrainDetailTexture:
    reference: str
    material_id: int
    entry: PackageEntry
    image: TextureImage


@dataclass(frozen=True)
class TerrainControlTexture:
    reference: str
    entry: PackageEntry
    image: TextureImage


@dataclass(frozen=True)
class TerrainMaterialAsset:
    map_asset: PackagedBSMap
    texture_path: Path
    texture_package: PackageFile
    detail_textures: tuple[TerrainDetailTexture, ...]
    control_texture: TerrainControlTexture
    dominant_match_count: int
    dominant_sample_count: int
    format_profile: str = TERRAIN_MATERIAL_FORMAT_PROFILE

    @property
    def dominant_match_ratio(self) -> float:
        return self.dominant_match_count / self.dominant_sample_count


def terrain_material_id(reference: str) -> int:
    stem = PurePosixPath(reference.replace("\\", "/")).stem.upper()
    if stem == "TILE_VF_02":
        return 40
    match = _TILE_NAME.fullmatch(stem)
    if match is None:
        raise N3FormatError(
            f"Unsupported terrain detail texture name {reference!r}"
        )
    family, local_index_text = match.groups()
    base_id = _TILE_FAMILY_BASE_IDS.get(family)
    local_index = int(local_index_text)
    if base_id is None or local_index > 4:
        raise N3FormatError(
            f"Unsupported terrain detail texture name {reference!r}"
        )
    return base_id + local_index


def _texture_member_name(reference: str) -> str:
    normalized = reference.replace("\\", "/")
    return str(PurePosixPath(normalized).with_suffix(".36t"))


def _resolve_texture_entry(
    package: PackageFile,
    reference: str,
    *,
    label: str,
) -> PackageEntry:
    resolution = package.lookup(_texture_member_name(reference))
    if resolution.status != "resolved":
        raise N3FormatError(
            f"{label}: terrain texture reference {reference!r} is "
            f"{resolution.status}"
        )
    return resolution.candidates[0]


def _validate_texture(
    image: TextureImage,
    *,
    label: str,
    format_id: int,
    width: int,
    height: int,
) -> None:
    if image.dimension != 1 or image.depth != 1:
        raise N3FormatError(
            f"{label}: terrain texture must be a 2D single-layer image"
        )
    if image.format_id != format_id:
        raise N3FormatError(
            f"{label}: terrain texture format {image.format_id} does not "
            f"match required format {format_id}"
        )
    if image.width != width or image.height != height:
        raise N3FormatError(
            f"{label}: terrain texture is {image.width}x{image.height}; "
            f"material map is {width}x{height}"
        )


def _dominant_material_match(
    material_ids: bytes,
    width: int,
    height: int,
    control_rgba: bytes,
    layer_material_ids: tuple[int, ...],
) -> int:
    matches = 0
    for row in range(height):
        control_row = height - 1 - row
        for column in range(width):
            pixel_offset = (control_row * width + column) * 4
            channels = control_rgba[pixel_offset : pixel_offset + 4]
            strongest = max(channels)
            local_layer = (
                0
                if strongest < 128
                else 1 + channels.index(strongest)
            )
            material_offset = row * width + column
            matches += (
                layer_material_ids[local_layer]
                == material_ids[material_offset]
            )
    return matches


def load_terrain_material_asset(
    resource_path: str | Path,
) -> TerrainMaterialAsset:
    resource_source = Path(resource_path)
    suffix = "_res.pak"
    if not resource_source.name.casefold().endswith(suffix):
        raise N3FormatError(
            f"{resource_source}: terrain resource package name must end "
            "in '_res.pak'"
        )
    texture_name = resource_source.name[: -len(suffix)] + "_tex.pak"
    texture_path = find_case_insensitive_sibling(
        resource_source,
        texture_name,
        description="paired terrain texture package",
    )
    map_asset = load_packaged_bsmap(resource_source)
    references = map_asset.map.texture_references
    expected_reference_count = TERRAIN_DETAIL_TEXTURE_COUNT + 1
    if len(references) != expected_reference_count:
        raise N3FormatError(
            f"{resource_source}:{map_asset.entry.name}: terrain material "
            f"profile requires {expected_reference_count} texture "
            f"references; found {len(references)}"
        )
    map_stem = PurePosixPath(map_asset.entry.name).stem.casefold()
    control_stem = PurePosixPath(
        references[TERRAIN_CONTROL_TEXTURE_INDEX].replace("\\", "/")
    ).stem.casefold()
    if control_stem != map_stem:
        raise N3FormatError(
            f"{resource_source}:{map_asset.entry.name}: control texture "
            f"{references[TERRAIN_CONTROL_TEXTURE_INDEX]!r} does not "
            "match the map name"
        )

    texture_package = load_pak(texture_path)
    material_map = map_asset.map.material_indices
    layers = []
    used_entries = set()
    for reference in references[:TERRAIN_DETAIL_TEXTURE_COUNT]:
        material_id = terrain_material_id(reference)
        entry = _resolve_texture_entry(
            texture_package,
            reference,
            label=f"{texture_path}",
        )
        if entry.index in used_entries:
            raise N3FormatError(
                f"{texture_path}: duplicate terrain texture member "
                f"{entry.name!r}"
            )
        used_entries.add(entry.index)
        image = parse_36t(
            texture_package.member_bytes(entry),
            label=f"{texture_path}:{entry.name}",
        )
        _validate_texture(
            image,
            label=f"{texture_path}:{entry.name}",
            format_id=TERRAIN_DETAIL_FORMAT_ID,
            width=material_map.width,
            height=material_map.height,
        )
        layers.append(
            TerrainDetailTexture(
                reference=reference,
                material_id=material_id,
                entry=entry,
                image=image,
            )
        )
    layer_material_ids = tuple(layer.material_id for layer in layers)
    if len(set(layer_material_ids)) != TERRAIN_DETAIL_TEXTURE_COUNT:
        raise N3FormatError(
            f"{resource_source}:{map_asset.entry.name}: terrain detail "
            "texture material IDs are not unique"
        )
    unsupported_ids = (
        set(material_map.material_ids) - set(layer_material_ids)
    )
    if unsupported_ids:
        formatted = ", ".join(str(value) for value in sorted(unsupported_ids))
        raise N3FormatError(
            f"{resource_source}:{map_asset.entry.name}: material map uses "
            f"IDs not represented by its detail textures: {formatted}"
        )

    control_reference = references[TERRAIN_CONTROL_TEXTURE_INDEX]
    control_entry = _resolve_texture_entry(
        texture_package,
        control_reference,
        label=f"{texture_path}",
    )
    if control_entry.index in used_entries:
        raise N3FormatError(
            f"{texture_path}: control texture reuses detail member "
            f"{control_entry.name!r}"
        )
    control_image = parse_36t(
        texture_package.member_bytes(control_entry),
        label=f"{texture_path}:{control_entry.name}",
    )
    _validate_texture(
        control_image,
        label=f"{texture_path}:{control_entry.name}",
        format_id=TERRAIN_CONTROL_FORMAT_ID,
        width=material_map.width,
        height=material_map.height,
    )
    match_count = _dominant_material_match(
        material_map.material_ids,
        material_map.width,
        material_map.height,
        control_image.rgba,
        layer_material_ids,
    )
    match_ratio = match_count / material_map.pixel_count
    if match_ratio < TERRAIN_DOMINANT_MATCH_THRESHOLD:
        raise N3FormatError(
            f"{resource_source}:{map_asset.entry.name}: vertically "
            "flipped RGBA control dominance matches only "
            f"{match_ratio:.2%} of the material-ID map; expected at "
            f"least {TERRAIN_DOMINANT_MATCH_THRESHOLD:.0%}"
        )
    return TerrainMaterialAsset(
        map_asset=map_asset,
        texture_path=texture_path,
        texture_package=texture_package,
        detail_textures=tuple(layers),
        control_texture=TerrainControlTexture(
            reference=control_reference,
            entry=control_entry,
            image=control_image,
        ),
        dominant_match_count=match_count,
        dominant_sample_count=material_map.pixel_count,
    )
