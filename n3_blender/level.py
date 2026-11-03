from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import struct

from .errors import N3FormatError
from .package import PackageEntry
from .navigation import (
    NavigationTerrainCorrelation,
    PackagedNavigation,
    correlate_navigation_terrain,
    navigation_from_package,
)
from .prop_attribute import (
    PackagedPropAttributes,
    PropAttributeRecord,
    prop_attributes_from_package,
)
from .resource_package import (
    StaticResourceAsset,
    StaticResourceLibrary,
    StaticResourcePackagePair,
    inventory_static_resources,
    load_static_resource_library_from_pair,
)
from .terrain_material import (
    TerrainMaterialAsset,
    load_terrain_material_asset,
)


SKIN_CATALOG_FORMAT_PROFILE = "n3.skinlist.fixed-749-v1"
LEVEL_FORMAT_PROFILE = "n3.level.placement-aux-grids-prop-attributes-v3"
SKIN_CATALOG_RECORD_COUNT = 749
SKIN_CATALOG_RECORD_SIZE = 184
SKIN_CATALOG_NAME_SIZE = 64

_SKIN_CATALOG_HEADER_SIZE = 4
_SKIN_CATALOG_MEMBER_NAME = "SKINLIST.DAT"


@dataclass(frozen=True)
class SkinCatalogEntry:
    index: int
    skin_id: int
    skin_name: str
    opaque_metadata: bytes = field(repr=False)


@dataclass(frozen=True)
class SkinCatalog:
    entries: tuple[SkinCatalogEntry, ...]
    source_label: str
    source_size: int
    source_sha256: str
    format_profile: str = SKIN_CATALOG_FORMAT_PROFILE

    def entry_for_id(self, skin_id: int) -> SkinCatalogEntry:
        for entry in self.entries:
            if entry.skin_id == skin_id:
                return entry
        raise KeyError(skin_id)


@dataclass(frozen=True)
class LevelSkinAsset:
    catalog_entry: SkinCatalogEntry
    placement_count: int
    asset: StaticResourceAsset | None
    prop_attribute: PropAttributeRecord | None
    issues: tuple[str, ...]

    @property
    def is_supported(self) -> bool:
        return self.asset is not None

    @property
    def status(self) -> str:
        if not self.placement_count:
            return "unused"
        return "supported" if self.is_supported else "unsupported"


@dataclass(frozen=True)
class LevelAsset:
    terrain_material: TerrainMaterialAsset
    navigation: PackagedNavigation
    navigation_terrain: NavigationTerrainCorrelation
    skin_catalog_entry: PackageEntry
    skin_catalog: SkinCatalog
    prop_attributes: PackagedPropAttributes
    static_library: StaticResourceLibrary
    skin_assets: tuple[LevelSkinAsset, ...]
    format_profile: str = LEVEL_FORMAT_PROFILE

    @property
    def placement_count(self) -> int:
        return self.terrain_material.map_asset.map.prop_placements.count

    @property
    def supported_placement_count(self) -> int:
        return sum(
            skin_asset.placement_count
            for skin_asset in self.skin_assets
            if skin_asset.is_supported
        )

    @property
    def unsupported_placement_count(self) -> int:
        return self.placement_count - self.supported_placement_count

    @property
    def prop_attribute_placement_count(self) -> int:
        return sum(
            skin_asset.placement_count
            for skin_asset in self.skin_assets
            if skin_asset.prop_attribute is not None
        )

    @property
    def prop_attribute_skin_count(self) -> int:
        return sum(
            skin_asset.placement_count > 0
            and skin_asset.prop_attribute is not None
            for skin_asset in self.skin_assets
        )


def _decode_catalog_name(
    raw: bytes,
    *,
    label: str,
    index: int,
) -> str:
    terminator = raw.find(b"\0")
    if terminator <= 0:
        raise N3FormatError(
            f"{label}: skin catalog record {index} has no bounded name"
        )
    if any(raw[terminator + 1 :]):
        raise N3FormatError(
            f"{label}: skin catalog record {index} has nonzero name "
            "padding"
        )
    try:
        name = raw[:terminator].decode("ascii")
    except UnicodeDecodeError as error:
        raise N3FormatError(
            f"{label}: skin catalog record {index} name is not ASCII"
        ) from error
    if (
        not name.casefold().endswith(".skin")
        or "/" in name
        or "\\" in name
        or ":" in name
        or any(ord(character) < 0x20 for character in name)
    ):
        raise N3FormatError(
            f"{label}: skin catalog record {index} has unsafe skin "
            f"name {name!r}"
        )
    return name


def parse_skin_catalog(
    data: bytes,
    *,
    label: str = "SKINLIST.DAT",
) -> SkinCatalog:
    expected_size = (
        _SKIN_CATALOG_HEADER_SIZE
        + SKIN_CATALOG_RECORD_COUNT * SKIN_CATALOG_RECORD_SIZE
    )
    if len(data) != expected_size:
        raise N3FormatError(
            f"{label}: skin catalog has {len(data)} bytes; expected "
            f"{expected_size}"
        )
    count = struct.unpack_from(">I", data)[0]
    if count != SKIN_CATALOG_RECORD_COUNT:
        raise N3FormatError(
            f"{label}: skin catalog declares {count} records; expected "
            f"{SKIN_CATALOG_RECORD_COUNT}"
        )

    entries = []
    skin_ids = set()
    normalized_names = set()
    for index in range(count):
        offset = (
            _SKIN_CATALOG_HEADER_SIZE
            + index * SKIN_CATALOG_RECORD_SIZE
        )
        skin_id = struct.unpack_from(">I", data, offset)[0]
        if skin_id in skin_ids:
            raise N3FormatError(
                f"{label}: skin catalog ID {skin_id} is duplicated"
            )
        skin_ids.add(skin_id)
        skin_name = _decode_catalog_name(
            data[
                offset + 4
                : offset + 4 + SKIN_CATALOG_NAME_SIZE
            ],
            label=label,
            index=index,
        )
        normalized_name = skin_name.casefold()
        if normalized_name in normalized_names:
            raise N3FormatError(
                f"{label}: skin catalog name {skin_name!r} is duplicated"
            )
        normalized_names.add(normalized_name)
        entries.append(
            SkinCatalogEntry(
                index=index,
                skin_id=skin_id,
                skin_name=skin_name,
                opaque_metadata=data[
                    offset + 4 + SKIN_CATALOG_NAME_SIZE
                    : offset + SKIN_CATALOG_RECORD_SIZE
                ],
            )
        )
    return SkinCatalog(
        entries=tuple(entries),
        source_label=label,
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
    )


def _skin_catalog_entry(
    terrain_material: TerrainMaterialAsset,
) -> PackageEntry:
    package = terrain_material.map_asset.package
    resolution = package.lookup(_SKIN_CATALOG_MEMBER_NAME)
    if resolution.status != "resolved":
        raise N3FormatError(
            f"{terrain_material.map_asset.package_path}: "
            f"{_SKIN_CATALOG_MEMBER_NAME} is {resolution.status}"
        )
    return resolution.candidates[0]


def load_level_asset(path: str | Path) -> LevelAsset:
    terrain_material = load_terrain_material_asset(path)
    map_asset = terrain_material.map_asset
    package = map_asset.package
    navigation = navigation_from_package(
        map_asset.package_path,
        package,
    )
    navigation_terrain = correlate_navigation_terrain(
        navigation.navigation,
        map_asset.map.terrain,
    )
    catalog_entry = _skin_catalog_entry(terrain_material)
    catalog = parse_skin_catalog(
        package.member_bytes(catalog_entry),
        label=f"{map_asset.package_path}:{catalog_entry.name}",
    )
    catalog_by_id = {
        entry.skin_id: entry for entry in catalog.entries
    }
    catalog_names = {
        entry.skin_name.casefold()
        for entry in catalog.entries
    }
    prop_attributes = prop_attributes_from_package(
        map_asset.package_path,
        package,
    )
    for record in prop_attributes.catalog.records:
        if record.skin_name.casefold() not in catalog_names:
            raise N3FormatError(
                f"{map_asset.package_path}:{prop_attributes.entry.name}: "
                f"skin name {record.skin_name!r} is absent from "
                f"{catalog_entry.name}"
            )
    prop_attribute_by_name = {
        record.skin_name.casefold(): record
        for record in prop_attributes.catalog.records
    }
    for skin_id in map_asset.map.active_skins.skin_ids:
        if skin_id not in catalog_by_id:
            raise N3FormatError(
                f"{map_asset.package_path}:{map_asset.entry.name}: "
                f"active skin ID {skin_id} is absent from "
                f"{catalog_entry.name}"
            )

    package_pair = StaticResourcePackagePair(
        resource_path=map_asset.package_path,
        texture_path=terrain_material.texture_path,
        resource_package=package,
        texture_package=terrain_material.texture_package,
        inventory=inventory_static_resources(
            package,
            terrain_material.texture_package,
        ),
    )
    placement_counts = Counter(
        placement.skin_id
        for placement in map_asset.map.prop_placements.records
    )
    candidate_by_name = {
        candidate.skin_entry.name.casefold(): candidate
        for candidate in package_pair.inventory.candidates
    }
    requested_members = {
        catalog_by_id[skin_id].skin_name.casefold()
        for skin_id, count in placement_counts.items()
        if count
        and catalog_by_id[skin_id].skin_name.casefold()
        in candidate_by_name
    }
    static_library = load_static_resource_library_from_pair(
        package_pair,
        skin_members=requested_members,
    )
    asset_by_name = {
        asset.candidate.skin_entry.name.casefold(): asset
        for asset in static_library.assets
    }

    skin_assets = []
    for skin_id in map_asset.map.active_skins.skin_ids:
        entry = catalog_by_id[skin_id]
        placement_count = placement_counts[skin_id]
        normalized_name = entry.skin_name.casefold()
        asset = asset_by_name.get(normalized_name)
        issues = []
        if placement_count and asset is None:
            candidate = candidate_by_name.get(normalized_name)
            related_names = {normalized_name}
            if candidate is not None:
                related_names.add(candidate.model_entry.name.casefold())
                related_names.update(
                    texture.name.casefold()
                    for texture in candidate.texture_entries
                )
            issues.extend(
                f"{issue.stage}: {issue.message}"
                for issue in static_library.issues
                if issue.member_name.casefold() in related_names
            )
            if not issues:
                issues.append(
                    "No supported static descriptor/model candidate "
                    "resolved from the catalog member"
                )
        skin_assets.append(
            LevelSkinAsset(
                catalog_entry=entry,
                placement_count=placement_count,
                asset=asset,
                prop_attribute=prop_attribute_by_name.get(
                    normalized_name
                ),
                issues=tuple(issues),
            )
        )
    return LevelAsset(
        terrain_material=terrain_material,
        navigation=navigation,
        navigation_terrain=navigation_terrain,
        skin_catalog_entry=catalog_entry,
        skin_catalog=catalog,
        prop_attributes=prop_attributes,
        static_library=static_library,
        skin_assets=tuple(skin_assets),
    )
