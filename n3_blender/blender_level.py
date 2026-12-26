from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path

import bpy

from .blender_import import _convert_vector, rollback_on_error, signed_u32
from .blender_navigation import (
    NavigationImportResult,
    import_navigation_asset,
)
from .blender_prop_attribute import (
    assign_prop_attribute_metadata,
    create_prop_attribute_image,
)
from .blender_resource import (
    StaticResourceImportResult,
    import_static_resource_library,
)
from .blender_terrain import (
    TerrainImportResult,
    import_terrain_material_asset,
)
from .bsmap import PropPlacement
from .identity import redact_paths
from .level import LevelAsset, load_level_asset
from .prop_attribute import PropAttributeRecord


LEVEL_BLENDER_PROFILE = (
    "n3.level.blender-placement-aux-grids-prop-attributes-v4"
)
PLACEMENT_POSITION_PROFILE = "section-5-float3-v1"
PLACEMENT_YAW_PROFILE = "u8-negative-turns-over-256-inferred-v2"
PLACEMENT_SCALE_PROFILE = "u8-components-over-50-inferred-v1"
PLACEMENT_PARENT_PROFILE = "metadata-only-unassigned-v1"


@dataclass(frozen=True)
class LevelImportResult:
    collection: bpy.types.Collection
    placement_collection: bpy.types.Collection
    terrain: TerrainImportResult
    navigation: NavigationImportResult
    static_resources: StaticResourceImportResult
    prop_attribute_images: tuple[bpy.types.Image, ...]
    instances: tuple[bpy.types.Object, ...]
    markers: tuple[bpy.types.Object, ...]
    warnings: tuple[str, ...]


def _move_collection(
    collection: bpy.types.Collection,
    source_parent: bpy.types.Collection,
    destination_parent: bpy.types.Collection,
) -> None:
    source_parent.children.unlink(collection)
    destination_parent.children.link(collection)


def _placement_location(
    level: LevelAsset,
    source_position: tuple[float, float, float],
    uses_special_height: bool,
    scale: float,
) -> tuple[tuple[float, float, float], str]:
    source_x, source_y, source_z = source_position
    if not uses_special_height:
        return (
            _convert_vector(source_position, scale),
            "source-float-y-v1",
        )
    sampled_height = (
        level.terrain_material.map_asset.map.terrain.sample_height(
            source_x,
            source_z,
        )
    )
    if sampled_height is None:
        sampled_height = 0.0
        height_profile = "special-y-zero-preview-fallback-v1"
    else:
        height_profile = "special-y-terrain-sampled-preview-v1"
    return (
        _convert_vector(
            (source_x, sampled_height, source_z),
            scale,
        ),
        height_profile,
    )


def _assign_placement_metadata(
    obj: bpy.types.Object,
    *,
    placement: PropPlacement,
    skin_name: str,
    supported: bool,
    issues: tuple[str, ...],
    yaw_applied: bool,
    scale_applied: bool,
    height_profile: str,
    prop_attribute: PropAttributeRecord | None,
    prop_attribute_image: bpy.types.Image | None,
    level: LevelAsset,
) -> None:
    obj["n3.level.blender_profile"] = LEVEL_BLENDER_PROFILE
    obj["n3.placement.position_profile"] = PLACEMENT_POSITION_PROFILE
    obj["n3.placement.yaw_profile"] = PLACEMENT_YAW_PROFILE
    obj["n3.placement.scale_profile"] = PLACEMENT_SCALE_PROFILE
    obj["n3.placement.parent_profile"] = PLACEMENT_PARENT_PROFILE
    obj["n3.placement.instance_id"] = signed_u32(
        placement.instance_id
    )
    obj["n3.placement.parent_id"] = (
        -1
        if placement.parent_id is None
        else signed_u32(placement.parent_id)
    )
    obj["n3.placement.skin_id"] = signed_u32(placement.skin_id)
    obj["n3.placement.skin_name"] = skin_name
    obj["n3.placement.source_position"] = json.dumps(
        placement.source_position,
        separators=(",", ":"),
    )
    obj["n3.placement.source_y_bits"] = (
        f"0x{placement.source_y_bits:08X}"
    )
    obj["n3.placement.packed_yaw"] = placement.packed_yaw
    obj["n3.placement.packed_scale"] = json.dumps(
        placement.packed_scale,
        separators=(",", ":"),
    )
    obj["n3.placement.spatial_key"] = json.dumps(
        placement.spatial_key,
        separators=(",", ":"),
    )
    obj["n3.placement.special_height"] = placement.uses_special_height
    obj["n3.placement.height_profile"] = height_profile
    obj["n3.placement.asset_supported"] = supported
    obj["n3.placement.inferred_yaw_applied"] = yaw_applied
    obj["n3.placement.inferred_scale_applied"] = scale_applied
    obj["n3.placement.issues"] = json.dumps(
        issues,
        separators=(",", ":"),
    )
    if prop_attribute is None:
        obj["n3.prop_attribute.available"] = False
        obj["n3.prop_attribute.grid_applied"] = False
    else:
        if prop_attribute_image is None:
            raise AssertionError(
                "Prop attribute record has no diagnostic image"
            )
        assign_prop_attribute_metadata(
            obj,
            level.prop_attributes,
            prop_attribute,
            image=prop_attribute_image,
        )


@rollback_on_error
def import_level_package(
    context: bpy.types.Context,
    path: str | Path,
    *,
    scale: float = 0.01,
    apply_inferred_transforms: bool = True,
    apply_vertex_colors: bool = False,
) -> LevelImportResult:
    level = load_level_asset(path)
    map_asset = level.terrain_material.map_asset
    map_file = map_asset.map
    name = Path(map_asset.entry.name).stem

    root = bpy.data.collections.new(f"{name} Level")
    context.collection.children.link(root)
    terrain_result = import_terrain_material_asset(
        context,
        level.terrain_material,
        scale=scale,
        apply_vertex_colors=apply_vertex_colors,
    )
    _move_collection(
        terrain_result.collection,
        context.collection,
        root,
    )
    navigation_result = import_navigation_asset(
        context,
        level.navigation,
        correlation=level.navigation_terrain,
        scale=scale,
    )
    _move_collection(
        navigation_result.collection,
        context.collection,
        root,
    )
    static_result = import_static_resource_library(
        context,
        level.static_library,
        scale=scale,
        link_to_context=False,
    )
    # The library collection has no users, so Blender drops it on save.
    for key, value in static_result.collection.items():
        if key.startswith(("n3.package.", "n3.resource.")):
            root[key] = value
    placements_collection = bpy.data.collections.new(
        f"{name} Prop Placements"
    )
    root.children.link(placements_collection)

    collection_by_skin_name = {
        collection["n3.package.skin_member"].casefold(): collection
        for collection in static_result.asset_collections
    }
    skin_asset_by_id = {
        skin_asset.catalog_entry.skin_id: skin_asset
        for skin_asset in level.skin_assets
    }
    used_prop_attributes = tuple(
        sorted(
            (
                skin_asset.prop_attribute
                for skin_asset in level.skin_assets
                if (
                    skin_asset.placement_count
                    and skin_asset.prop_attribute is not None
                )
            ),
            key=lambda record: record.index,
        )
    )
    prop_attribute_images = tuple(
        create_prop_attribute_image(
            level.prop_attributes,
            record,
        )
        for record in used_prop_attributes
    )
    prop_attribute_image_by_name = {
        record.skin_name.casefold(): image
        for record, image in zip(
            used_prop_attributes,
            prop_attribute_images,
            strict=True,
        )
    }
    for skin_asset in level.skin_assets:
        record = skin_asset.prop_attribute
        if record is None or not skin_asset.placement_count:
            continue
        asset_collection = collection_by_skin_name.get(
            skin_asset.catalog_entry.skin_name.casefold()
        )
        if asset_collection is not None:
            assign_prop_attribute_metadata(
                asset_collection,
                level.prop_attributes,
                record,
                image=prop_attribute_image_by_name[
                    record.skin_name.casefold()
                ],
            )
    instances = []
    markers = []
    zero_scale_fallbacks = 0
    for placement in map_file.prop_placements.records:
        skin_asset = skin_asset_by_id[placement.skin_id]
        skin_name = skin_asset.catalog_entry.skin_name
        asset_collection = collection_by_skin_name.get(
            skin_name.casefold()
        )
        object_name = (
            f"{placement.instance_id:08X} "
            f"{Path(skin_name).stem}"
        )
        obj = bpy.data.objects.new(object_name, None)
        placements_collection.objects.link(obj)
        obj.empty_display_size = 0.5
        if asset_collection is not None:
            obj.instance_type = "COLLECTION"
            obj.instance_collection = asset_collection
            obj.empty_display_type = "PLAIN_AXES"
            instances.append(obj)
        else:
            obj.empty_display_type = "CUBE"
            markers.append(obj)

        location, height_profile = _placement_location(
            level,
            placement.source_position,
            placement.uses_special_height,
            scale,
        )
        obj.location = location
        yaw_applied = False
        scale_applied = False
        if apply_inferred_transforms:
            # Positive yaw turns clockwise seen from above; the other way,
            # diagonal walls and fences stop lining up with their neighbours.
            obj.rotation_euler[2] = (
                -placement.inferred_yaw_turns * math.tau
            )
            yaw_applied = True
            if 0 not in placement.packed_scale:
                source_scale = placement.inferred_source_scale
                obj.scale = (
                    source_scale[0],
                    source_scale[2],
                    source_scale[1],
                )
                scale_applied = True
            else:
                zero_scale_fallbacks += 1
        _assign_placement_metadata(
            obj,
            placement=placement,
            skin_name=skin_name,
            supported=asset_collection is not None,
            issues=tuple(
                redact_paths(
                    issue,
                    level.static_library.package_pair.resource_path,
                    level.static_library.package_pair.texture_path,
                )
                for issue in skin_asset.issues
            ),
            yaw_applied=yaw_applied,
            scale_applied=scale_applied,
            height_profile=height_profile,
            prop_attribute=skin_asset.prop_attribute,
            prop_attribute_image=prop_attribute_image_by_name.get(
                skin_name.casefold()
            ),
            level=level,
        )

    placement_tail = map_file.prop_placements.trailing_data
    active_skin_metadata = [
        {
            "id": skin_asset.catalog_entry.skin_id,
            "name": skin_asset.catalog_entry.skin_name,
            "placements": skin_asset.placement_count,
            "status": skin_asset.status,
            "propAttribute": skin_asset.prop_attribute is not None,
        }
        for skin_asset in level.skin_assets
    ]
    for data_block in (root, placements_collection):
        data_block["n3.level.blender_profile"] = LEVEL_BLENDER_PROFILE
        data_block["n3.level.format_profile"] = level.format_profile
        data_block["n3.level.placement_count"] = level.placement_count
        data_block["n3.level.supported_placement_count"] = (
            level.supported_placement_count
        )
        data_block["n3.level.unsupported_placement_count"] = (
            level.unsupported_placement_count
        )
        data_block["n3.level.active_skins"] = json.dumps(
            active_skin_metadata,
            separators=(",", ":"),
        )
        data_block["n3.level.placement_tail_bytes"] = len(
            placement_tail
        )
        data_block["n3.level.placement_tail_sha256"] = hashlib.sha256(
            placement_tail
        ).hexdigest()
        data_block["n3.level.special_height_count"] = (
            map_file.prop_placements.special_height_count
        )
        data_block["n3.level.linked_parent_count"] = (
            map_file.prop_placements.linked_parent_count
        )
        data_block["n3.level.zero_scale_count"] = (
            map_file.prop_placements.zero_scale_count
        )
        data_block["n3.level.navigation_face_count"] = (
            level.navigation.navigation.face_count
        )
        data_block["n3.level.navigation_format_profile"] = (
            level.navigation.navigation.format_profile
        )
        data_block["n3.level.navigation_terrain_exact_match_ratio"] = (
            level.navigation_terrain.exact_match_ratio
        )
        data_block["n3.level.inferred_transforms_requested"] = (
            apply_inferred_transforms
        )
        data_block["n3.level.vertex_color_preview_requested"] = (
            apply_vertex_colors
        )
        data_block["n3.level.position_profile"] = (
            PLACEMENT_POSITION_PROFILE
        )
        data_block["n3.level.yaw_profile"] = PLACEMENT_YAW_PROFILE
        data_block["n3.level.scale_profile"] = PLACEMENT_SCALE_PROFILE
        data_block["n3.level.parent_profile"] = PLACEMENT_PARENT_PROFILE
        data_block["n3.level.skin_catalog_profile"] = (
            level.skin_catalog.format_profile
        )
        data_block["n3.level.skin_catalog_member"] = (
            level.skin_catalog_entry.name
        )
        data_block["n3.level.skin_catalog_sha256"] = (
            level.skin_catalog.source_sha256
        )
        data_block["n3.level.prop_attribute_profile"] = (
            level.prop_attributes.catalog.format_profile
        )
        data_block["n3.level.prop_attribute_member"] = (
            level.prop_attributes.entry.name
        )
        data_block["n3.level.prop_attribute_sha256"] = (
            level.prop_attributes.catalog.source_sha256
        )
        data_block["n3.level.prop_attribute_record_count"] = len(
            level.prop_attributes.catalog.records
        )
        data_block["n3.level.prop_attribute_skin_count"] = (
            level.prop_attribute_skin_count
        )
        data_block["n3.level.prop_attribute_placement_count"] = (
            level.prop_attribute_placement_count
        )
        data_block["n3.level.prop_attribute_images"] = json.dumps(
            [image.name for image in prop_attribute_images],
            separators=(",", ":"),
        )
        data_block["n3.level.prop_attribute_runtime_semantics_assigned"] = (
            False
        )
        data_block["n3.import.scale"] = scale
        data_block["n3.import.axis_conversion"] = "x,-z,y"

    warnings = [
        *terrain_result.warnings,
        *navigation_result.warnings,
        *static_result.warnings,
        "Prop positions, instance IDs, and skin assignments are "
        "corpus-validated; packed yaw and scale are an inferred preview",
        "Section-5 parent/link IDs and trailing data remain metadata-only",
        f"PROPATTR.BSATTR supplies unassigned diagnostic grids for "
        f"{level.prop_attribute_placement_count} placements across "
        f"{level.prop_attribute_skin_count} active skins; no collision "
        "or gameplay semantics are applied",
    ]
    if level.unsupported_placement_count:
        warnings.append(
            f"{level.unsupported_placement_count} placements use "
            "unsupported static assets and were retained as cube markers"
        )
    if map_file.prop_placements.special_height_count:
        warnings.append(
            f"{map_file.prop_placements.special_height_count} placements "
            "use special source Y values; terrain-sampled preview heights "
            "were used where available"
        )
    if apply_inferred_transforms and zero_scale_fallbacks:
        warnings.append(
            f"{zero_scale_fallbacks} placements contain a zero packed "
            "scale component; identity scale was retained"
        )
    if map_file.prop_placements.linked_parent_count:
        warnings.append(
            f"{map_file.prop_placements.linked_parent_count} placements "
            "have unresolved parent/link IDs; no Blender parenting was "
            "applied"
        )
    return LevelImportResult(
        collection=root,
        placement_collection=placements_collection,
        terrain=terrain_result,
        navigation=navigation_result,
        static_resources=static_result,
        prop_attribute_images=prop_attribute_images,
        instances=tuple(instances),
        markers=tuple(markers),
        warnings=tuple(warnings),
    )
