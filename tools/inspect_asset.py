from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from n3_blender.animation import load_ba
from n3_blender.bsmap import BSMapFile, load_bsmap, parse_bsmap
from n3_blender.camera import CameraFile, load_camera, parse_camera
from n3_blender.errors import N3FormatError
from n3_blender.forensics import (
    inspect_package_pair,
    load_binary_inspection,
)
from n3_blender.identity import game_relative_path
from n3_blender.level import parse_skin_catalog
from n3_blender.model import load_bm
from n3_blender.navigation import (
    NavigationMesh,
    NavigationTerrainCorrelation,
    correlate_navigation_terrain,
    load_navigation,
    parse_navigation,
)
from n3_blender.package import PackageEntry, load_pak
from n3_blender.prop_attribute import (
    PropAttributeCatalog,
    load_prop_attributes,
    parse_prop_attributes,
)
from n3_blender.resource_package import load_static_resource_pair
from n3_blender.skin import load_skin
from n3_blender.terrain_material import load_terrain_material_asset
from n3_blender.texture import load_36t


def _camera_report(
    camera: CameraFile,
    *,
    member: str | None = None,
) -> dict[str, object]:
    fields_of_view = tuple(
        state.field_of_view
        for state in camera.states
    )
    report: dict[str, object] = {
        "status": (
            "parsed-empty-profile"
            if camera.empty
            else "parsed-bounded-state-profile"
        ),
        "formatProfile": camera.format_profile,
        "byteOrder": camera.byte_order,
        "bytes": camera.source_size,
        "sha256": camera.source_sha256,
        "headerPaddingHex": camera.header_padding.hex(),
        "empty": camera.empty,
        "categoryCounts": camera.category_counts,
        "categorySemanticsAssigned": False,
        "stateCount": camera.state_count,
        "stateBytes": camera.recognized_state_bytes,
        "runCount": camera.run_count,
        "payloadBytes": camera.payload_size,
        "recognizedPayloadRatio": camera.recognized_state_ratio,
        "opaqueRangeCount": len(camera.opaque_ranges),
        "opaqueBytes": camera.opaque_bytes,
        "opaqueRanges": [
            {
                "offset": opaque.offset,
                "bytes": opaque.size,
                "sha256": opaque.sha256,
            }
            for opaque in camera.opaque_ranges
        ],
        "fieldOfViewPreview": (
            {
                "minimumRadians": min(fields_of_view),
                "maximumRadians": max(fields_of_view),
                "quantizationRadians": 0.005,
            }
            if fields_of_view
            else None
        ),
        "controlValueSets": sorted(
            {
                state.control_values
                for state in camera.states
            }
        ),
        "limitations": {
            "staticStateSamplesOnly": True,
            "timingAssigned": False,
            "categorySemanticsAssigned": False,
            "unassignedScalarsApplied": False,
            "opaqueBytesApplied": False,
        },
    }
    if member is not None:
        report["member"] = member
    return report


def _inspect_camera(path: Path) -> dict[str, object]:
    return {
        "type": "cam",
        "classification": "bounded-static-state-profile",
        "source": {
            "fileName": path.name,
            "gamePath": game_relative_path(path),
        },
        **_camera_report(load_camera(path)),
    }


def _prop_attribute_report(
    catalog: PropAttributeCatalog,
    *,
    member: str | None = None,
) -> dict[str, object]:
    report: dict[str, object] = {
        "status": "parsed-fixed-prop-grids",
        "formatProfile": catalog.format_profile,
        "byteOrder": catalog.byte_order,
        "bytes": catalog.source_size,
        "sha256": catalog.source_sha256,
        "recordCount": len(catalog.records),
        "gridCellCount": catalog.cell_count,
        "gridValueCounts": dict(catalog.value_counts),
        "gridRuntimeSemanticsAssigned": False,
        "modelBoundsProfile": (
            "100-source-unit-cell-extents-inferred-v1"
        ),
        "records": [
            {
                "index": record.index,
                "offset": record.offset,
                "encodedBytes": record.encoded_size,
                "skinName": record.skin_name,
                "extentValues": record.extent_values,
                "extentRelation": "width=e0+e2+1;height=e1+e3+1",
                "unassignedValue": record.unassigned_value,
                "unassignedValueSigned": (
                    record.unassigned_value_signed
                ),
                "width": record.width,
                "height": record.height,
                "gridValuesSha256": record.values_sha256,
                "gridValueCounts": dict(record.value_counts),
            }
            for record in catalog.records
        ],
    }
    if member is not None:
        report["member"] = member
    return report


def _inspect_prop_attributes(path: Path) -> dict[str, object]:
    return {
        "type": "bsattr",
        "classification": "bounded-unassigned-prop-grids",
        "source": {
            "fileName": path.name,
            "gamePath": game_relative_path(path),
        },
        **_prop_attribute_report(load_prop_attributes(path)),
    }


def _inspect_model(path: Path) -> dict[str, object]:
    model = load_bm(path)
    return {
        "type": "bm",
        "source": {
            "fileName": path.name,
            "gamePath": game_relative_path(path),
            "bytes": model.source_size,
            "sha256": model.source_sha256,
            "formatProfile": model.format_profile,
            "byteOrder": model.byte_order,
            "headerSize": model.header_size,
            "headerReserved": model.header_reserved,
        },
        "bounds": {
            "min": model.bounds_min,
            "max": model.bounds_max,
        },
        "records": [
            {
                "name": record.name,
                "root": record.root_name,
                "vertices": len(record.positions),
                "indices": len(record.indices),
                "triangles": len(record.triangles()),
                "topology": record.topology.name,
                "headerSize": record.header_size,
                "hasTransform": record.has_transform,
                "materials": [
                    {
                        "name": material.name,
                        "nameTail": material.name_tail,
                        "textures": material.textures,
                    }
                    for material in record.materials
                ],
                "extraStreams": [
                    {
                        "format": stream.format_code,
                        "semantic": stream.semantic,
                        "semanticIndex": stream.semantic_index,
                    }
                    for stream in record.extra_streams
                ],
                "streamTrailers": [
                    {
                        "format": stream.format_code,
                        "semantic": stream.semantic,
                        "semanticIndex": stream.semantic_index,
                        "bytes": len(stream.values),
                    }
                    for stream in record.stream_trailers
                ],
                "trailingDataBytes": record.trailing_data_size,
            }
            for record in model.records
        ],
        "opaqueTailBytes": len(model.opaque_tail),
    }


def _inspect_skin(path: Path) -> dict[str, object]:
    skin = load_skin(path)
    return {
        "type": "skin",
        "source": {
            "fileName": path.name,
            "gamePath": game_relative_path(path),
            "bytes": skin.source_size,
            "sha256": skin.source_sha256,
            "formatProfile": skin.format_profile,
            "byteOrder": skin.byte_order,
        },
        "version": skin.version,
        "modelReference": skin.model_reference,
        "groupCount": skin.group_count,
        "materialSlotCount": skin.material_slot_count,
        "references": [
            {
                "kind": reference.kind,
                "path": reference.path,
                "offset": reference.offset,
            }
            for reference in skin.references
        ],
        "parameters": [
            {
                "name": parameter.name,
                "type": parameter.type_code,
                "values": parameter.values,
                "offset": parameter.offset,
            }
            for parameter in skin.parameters
        ],
        "passes": [
            {
                "effect": skin_pass.effect,
                "textures": skin_pass.textures,
                "parameters": [
                    {
                        "name": parameter.name,
                        "type": parameter.type_code,
                        "values": parameter.values,
                        "offset": parameter.offset,
                    }
                    for parameter in skin_pass.parameters
                ],
                "tailReferences": [
                    {
                        "kind": reference.kind,
                        "path": reference.path,
                        "offset": reference.offset,
                    }
                    for reference in skin_pass.tail_references
                ],
                "tailParameters": [
                    {
                        "name": parameter.name,
                        "type": parameter.type_code,
                        "values": parameter.values,
                        "offset": parameter.offset,
                    }
                    for parameter in skin_pass.tail_parameters
                ],
                "offset": skin_pass.offset,
                "encodedBytes": skin_pass.encoded_size,
                "opaqueTail": {
                    "offset": skin_pass.opaque_tail.offset,
                    "bytes": skin_pass.opaque_tail.size,
                },
            }
            for skin_pass in skin.passes
        ],
        "opaqueRanges": [
            {
                "offset": opaque.offset,
                "bytes": opaque.size,
            }
            for opaque in skin.opaque_ranges
        ],
    }


def _inspect_ba(path: Path) -> dict[str, object]:
    companion = load_ba(path)
    return {
        "type": "ba",
        "classification": "unclassified-companion",
        "source": {
            "fileName": path.name,
            "gamePath": game_relative_path(path),
            "bytes": companion.source_size,
            "sha256": companion.source_sha256,
            "formatProfile": companion.format_profile,
            "byteOrder": companion.byte_order,
        },
        "headerWords": companion.header_words,
        "textMarkers": [
            {
                "offset": marker.offset,
                "value": marker.value,
            }
            for marker in companion.text_markers
        ],
    }


def _inspect_forensic(path: Path) -> dict[str, object]:
    kind = path.suffix.casefold().removeprefix(".")
    inspection = load_binary_inspection(path, kind=kind)
    report = {
        "type": kind,
        "classification": "forensic-only",
        "source": {
            "fileName": path.name,
            "gamePath": game_relative_path(path),
            "bytes": inspection.source_size,
            "sha256": inspection.source_sha256,
            "formatProfile": inspection.format_profile,
        },
        "headerWordsBigEndian": inspection.header_words_be,
        "headerWordsLittleEndian": inspection.header_words_le,
        "headerSha256": inspection.header_sha256,
        "alignment": inspection.alignment,
        "printableRunCount": inspection.printable_run_count,
        "maxPrintableRun": inspection.max_printable_run,
        "printableRuns": [
            {
                "offset": run.offset,
                "bytes": run.size,
            }
            for run in inspection.printable_runs
        ],
    }
    if kind == "pak":
        pair = inspect_package_pair(path)
        report["packagePair"] = {
            "status": pair.status,
            "role": pair.role,
            "counterpartName": pair.counterpart_name,
            "sourceBytes": pair.source_size,
            "counterpartBytes": pair.counterpart_size,
            "both2048Aligned": pair.both_2048_aligned,
            "sharedWords1Through3": pair.shared_words_1_through_3,
            "sourceWord0BigEndian": pair.source_word_0_be,
            "counterpartWord0BigEndian": pair.counterpart_word_0_be,
        }
    return report


def _inspect_package(path: Path) -> dict[str, object]:
    package = load_pak(path)
    pair = inspect_package_pair(path)
    normalized_counts: dict[str, int] = {}
    for entry in package.entries:
        normalized_counts[entry.normalized_name] = (
            normalized_counts.get(entry.normalized_name, 0) + 1
        )
    report = {
        "type": "pak",
        "classification": "bounded-container",
        "source": {
            "fileName": path.name,
            "gamePath": game_relative_path(path),
            "bytes": package.source_size,
            "sha256": package.source_sha256,
            "formatProfile": package.format_profile,
            "byteOrder": package.byte_order,
        },
        "decompressedBytes": package.decompressed_size,
        "decompressedSha256": package.decompressed_sha256,
        "entryCount": len(package.entries),
        "duplicateNormalizedNames": sorted(
            name
            for name, count in normalized_counts.items()
            if count > 1
        ),
        "entries": [
            {
                "index": entry.index,
                "name": entry.name,
                "offset": entry.offset,
                "bytes": entry.size,
            }
            for entry in package.entries
        ],
        "packagePair": {
            "status": pair.status,
            "role": pair.role,
            "counterpartName": pair.counterpart_name,
            "sourceBytes": pair.source_size,
            "counterpartBytes": pair.counterpart_size,
            "both2048Aligned": pair.both_2048_aligned,
            "sharedWords1Through3": pair.shared_words_1_through_3,
            "sourceWord0BigEndian": pair.source_word_0_be,
            "counterpartWord0BigEndian": pair.counterpart_word_0_be,
        },
    }
    static_pair = None
    if path.name.casefold().endswith("_res.pak"):
        try:
            static_pair = load_static_resource_pair(path)
        except (N3FormatError, OSError) as error:
            report["staticResourceInventory"] = {
                "status": "unavailable",
                "error": str(error),
            }
        else:
            inventory = static_pair.inventory
            report["staticResourceInventory"] = {
                "status": "inventoried",
                "formatProfile": static_pair.format_profile,
                "candidateCount": len(inventory.candidates),
                "candidates": [
                    {
                        "name": candidate.name,
                        "modelMember": candidate.model_entry.name,
                        "descriptorMember": candidate.skin_entry.name,
                        "materialPasses": len(candidate.skin.passes),
                        "textureMembers": [
                            entry.name
                            for entry in candidate.texture_entries
                        ],
                        "unresolvedTextures": (
                            candidate.unresolved_textures
                        ),
                        "optionalUnresolvedTextures": (
                            candidate.optional_unresolved_textures
                        ),
                        "ambiguousTextures": (
                            candidate.ambiguous_textures
                        ),
                        "dependenciesComplete": (
                            candidate.dependencies_complete
                        ),
                    }
                    for candidate in inventory.candidates
                ],
                "issues": [
                    {
                        "member": issue.member_name,
                        "stage": issue.stage,
                        "message": issue.message,
                    }
                    for issue in inventory.issues
                ],
                "unpairedModelMembers": [
                    {
                        "name": entry.name,
                        "bytes": entry.size,
                    }
                    for entry in inventory.unpaired_model_entries
                ],
                "opaqueMembers": [
                    {
                        "name": entry.name,
                        "bytes": entry.size,
                    }
                    for entry in inventory.opaque_entries
                ],
            }
    skin_catalog = None
    skin_catalog_entries = tuple(
        entry
        for entry in package.entries
        if entry.name.casefold() == "skinlist.dat"
    )
    if len(skin_catalog_entries) == 1:
        catalog_entry = skin_catalog_entries[0]
        try:
            skin_catalog = parse_skin_catalog(
                package.member_bytes(catalog_entry),
                label=f"{path}:{catalog_entry.name}",
            )
        except N3FormatError as error:
            report["skinCatalog"] = {
                "status": "rejected",
                "member": catalog_entry.name,
                "error": str(error),
            }
        else:
            report["skinCatalog"] = {
                "status": "parsed",
                "member": catalog_entry.name,
                "bytes": skin_catalog.source_size,
                "sha256": skin_catalog.source_sha256,
                "formatProfile": skin_catalog.format_profile,
                "recordCount": len(skin_catalog.entries),
            }
    elif len(skin_catalog_entries) > 1:
        report["skinCatalog"] = {
            "status": "ambiguous",
            "members": [entry.name for entry in skin_catalog_entries],
        }
    map_file = None
    bsmap_entries = tuple(
        entry
        for entry in package.entries
        if entry.name.casefold().endswith(".bsmap")
    )
    if len(bsmap_entries) == 1:
        entry = bsmap_entries[0]
        try:
            map_file = parse_bsmap(
                package.member_bytes(entry),
                label=f"{path}:{entry.name}",
            )
        except N3FormatError as error:
            report["terrainMap"] = {
                "status": "rejected",
                "member": entry.name,
                "error": str(error),
            }
        else:
            report["terrainMap"] = _bsmap_report(
                map_file,
                member=entry.name,
            )
            if skin_catalog is not None:
                catalog_by_id = {
                    item.skin_id: item
                    for item in skin_catalog.entries
                }
                candidate_names = (
                    {
                        candidate.skin_entry.name.casefold()
                        for candidate in static_pair.inventory.candidates
                    }
                    if static_pair is not None
                    else set()
                )
                package_names = {
                    package_entry.normalized_name
                    for package_entry in package.entries
                }
                placement_records = map_file.prop_placements.records
                unresolved_names = sorted(
                    {
                        catalog_by_id[placement.skin_id].skin_name
                        for placement in placement_records
                        if (
                            placement.skin_id in catalog_by_id
                            and catalog_by_id[
                                placement.skin_id
                            ].skin_name.casefold()
                            not in candidate_names
                        )
                    },
                    key=str.casefold,
                )
                report["propPlacementResolution"] = {
                    "status": "resolved-against-skin-catalog",
                    "catalogResolvedPlacements": sum(
                        placement.skin_id in catalog_by_id
                        for placement in placement_records
                    ),
                    "packageSkinResolvedPlacements": sum(
                        placement.skin_id in catalog_by_id
                        and catalog_by_id[
                            placement.skin_id
                        ].skin_name.casefold()
                        in package_names
                        for placement in placement_records
                    ),
                    "staticInventoryCandidatePlacements": sum(
                        placement.skin_id in catalog_by_id
                        and catalog_by_id[
                            placement.skin_id
                        ].skin_name.casefold()
                        in candidate_names
                        for placement in placement_records
                    ),
                    "unsupportedInventorySkinNames": unresolved_names,
                }
            try:
                terrain_material = load_terrain_material_asset(path)
            except (N3FormatError, OSError) as error:
                report["terrainMaterial"] = {
                    "status": "rejected",
                    "error": str(error),
                }
            else:
                report["terrainMaterial"] = {
                    "status": "resolved",
                    "formatProfile": terrain_material.format_profile,
                    "texturePackage": (
                        terrain_material.texture_path.name
                    ),
                    "detailLayers": [
                        {
                            "index": index,
                            "reference": layer.reference,
                            "materialId": layer.material_id,
                            "member": layer.entry.name,
                            "formatId": layer.image.format_id,
                            "width": layer.image.width,
                            "height": layer.image.height,
                        }
                        for index, layer in enumerate(
                            terrain_material.detail_textures
                        )
                    ],
                    "control": {
                        "reference": (
                            terrain_material.control_texture.reference
                        ),
                        "member": (
                            terrain_material.control_texture.entry.name
                        ),
                        "formatId": (
                            terrain_material.control_texture.image.format_id
                        ),
                        "width": (
                            terrain_material.control_texture.image.width
                        ),
                        "height": (
                            terrain_material.control_texture.image.height
                        ),
                        "orientation": "vertical-flip-v1",
                    },
                    "dominantMaterialMatches": (
                        terrain_material.dominant_match_count
                    ),
                    "dominantMaterialSamples": (
                        terrain_material.dominant_sample_count
                    ),
                    "dominantMaterialMatchRatio": (
                        terrain_material.dominant_match_ratio
                    ),
                }
    elif len(bsmap_entries) > 1:
        report["terrainMap"] = {
            "status": "ambiguous",
            "members": [entry.name for entry in bsmap_entries],
        }
    navigation_entries = tuple(
        entry
        for entry in package.entries
        if entry.name.casefold().endswith(".nav")
    )
    if len(navigation_entries) == 1:
        navigation_entry = navigation_entries[0]
        try:
            navigation = parse_navigation(
                package.member_bytes(navigation_entry),
                label=f"{path}:{navigation_entry.name}",
            )
            correlation = (
                correlate_navigation_terrain(
                    navigation,
                    map_file.terrain,
                )
                if map_file is not None
                else None
            )
        except N3FormatError as error:
            report["navigationMesh"] = {
                "status": "rejected",
                "member": navigation_entry.name,
                "error": str(error),
            }
        else:
            report["navigationMesh"] = _navigation_report(
                navigation,
                member=navigation_entry.name,
                correlation=correlation,
            )
    elif len(navigation_entries) > 1:
        report["navigationMesh"] = {
            "status": "ambiguous",
            "members": [entry.name for entry in navigation_entries],
        }
    camera_entries = tuple(
        entry
        for entry in package.entries
        if entry.name.casefold().endswith(".cam")
    )
    parsed_cameras: list[tuple[PackageEntry, CameraFile]] = []
    camera_reports: list[dict[str, object]] = []
    for entry in camera_entries:
        try:
            camera = parse_camera(
                package.member_bytes(entry),
                label=f"{path}:{entry.name}",
            )
        except N3FormatError as error:
            camera_reports.append(
                {
                    "status": "rejected",
                    "member": entry.name,
                    "error": str(error),
                }
            )
        else:
            parsed_cameras.append((entry, camera))
            camera_reports.append(
                _camera_report(camera, member=entry.name)
            )
    if camera_entries:
        payload_bytes = sum(
            camera.payload_size
            for _, camera in parsed_cameras
        )
        state_bytes = sum(
            camera.recognized_state_bytes
            for _, camera in parsed_cameras
        )
        report["cameraStates"] = {
            "status": (
                "parsed-bounded-state-profile"
                if len(parsed_cameras) == len(camera_entries)
                else "partially-rejected"
            ),
            "memberCount": len(camera_entries),
            "parsedMemberCount": len(parsed_cameras),
            "userMemberCount": sum(
                entry.name.casefold().startswith("user_")
                for entry, _ in parsed_cameras
            ),
            "stateCount": sum(
                camera.state_count
                for _, camera in parsed_cameras
            ),
            "userStateCount": sum(
                camera.state_count
                for entry, camera in parsed_cameras
                if entry.name.casefold().startswith("user_")
            ),
            "runCount": sum(
                camera.run_count
                for _, camera in parsed_cameras
            ),
            "payloadBytes": payload_bytes,
            "recognizedStateBytes": state_bytes,
            "opaqueBytes": sum(
                camera.opaque_bytes
                for _, camera in parsed_cameras
            ),
            "recognizedPayloadRatio": (
                state_bytes / payload_bytes
                if payload_bytes
                else 1.0
            ),
            "members": camera_reports,
        }
    prop_attribute_entries = tuple(
        entry
        for entry in package.entries
        if entry.name.casefold().endswith(".bsattr")
    )
    if len(prop_attribute_entries) == 1:
        entry = prop_attribute_entries[0]
        try:
            prop_attributes = parse_prop_attributes(
                package.member_bytes(entry),
                label=f"{path}:{entry.name}",
            )
        except N3FormatError as error:
            report["propAttributes"] = {
                "status": "rejected",
                "member": entry.name,
                "error": str(error),
            }
        else:
            prop_attribute_report = _prop_attribute_report(
                prop_attributes,
                member=entry.name,
            )
            if skin_catalog is not None:
                catalog_names = {
                    item.skin_name.casefold()
                    for item in skin_catalog.entries
                }
                prop_attribute_report["skinCatalogMatchCount"] = sum(
                    record.skin_name.casefold() in catalog_names
                    for record in prop_attributes.records
                )
            if map_file is not None and skin_catalog is not None:
                catalog_by_id = {
                    item.skin_id: item
                    for item in skin_catalog.entries
                }
                attribute_names = {
                    record.skin_name.casefold()
                    for record in prop_attributes.records
                }
                prop_attribute_report["placementMatchCount"] = sum(
                    catalog_by_id[
                        placement.skin_id
                    ].skin_name.casefold()
                    in attribute_names
                    for placement in map_file.prop_placements.records
                )
                prop_attribute_report["placementCount"] = (
                    map_file.prop_placements.count
                )
            report["propAttributes"] = prop_attribute_report
    elif len(prop_attribute_entries) > 1:
        report["propAttributes"] = {
            "status": "ambiguous",
            "members": [
                entry.name
                for entry in prop_attribute_entries
            ],
        }
    return report


def _bsmap_report(
    map_file: BSMapFile,
    *,
    member: str | None = None,
) -> dict[str, object]:
    report = {
        "status": (
            "parsed-heightfield-material-index-prop-placement-aux-grids"
        ),
        "formatProfile": map_file.format_profile,
        "byteOrder": map_file.byte_order,
        "bytes": map_file.source_size,
        "sha256": map_file.source_sha256,
        "textureReferences": map_file.texture_references,
        "textureSectionTailBytes": len(
            map_file.texture_section_tail
        ),
        "terrain": {
            "cellWidth": map_file.terrain.cell_width,
            "cellHeight": map_file.terrain.cell_height,
            "vertexWidth": map_file.terrain.vertex_width,
            "vertexHeight": map_file.terrain.vertex_height,
            "vertexCount": map_file.terrain.vertex_count,
            "cellSizeSourceUnits": map_file.terrain.cell_size,
            "missingHeight": map_file.terrain.missing_height,
            "missingHeightCount": (
                map_file.terrain.missing_height_count
            ),
        },
        "terrainAuxiliaryGrids": {
            "vertexU32": [
                {
                    "section": grid.section_index,
                    "width": grid.width,
                    "height": grid.height,
                    "valueCount": grid.value_count,
                    "uniqueValues": grid.unique_values,
                    "valuesSha256": grid.values_sha256,
                    "semantics": (
                        "low-rgb-point-color-preview"
                        if grid.section_index == 2
                        else "unassigned"
                    ),
                }
                for grid in (
                    map_file.vertex_color_grid,
                    map_file.vertex_auxiliary_grid,
                )
            ],
            "fineU8": [
                {
                    "section": grid.section_index,
                    "kind": grid.kind,
                    "width": grid.width,
                    "height": grid.height,
                    "valueCount": grid.value_count,
                    "uniqueValues": grid.unique_values,
                    "valuesSha256": grid.values_sha256,
                    "semantics": (
                        "navigation-associated-flags-unassigned"
                        if grid.section_index == 6
                        else "unassigned"
                    ),
                }
                for grid in (
                    map_file.fine_flag_grid,
                    map_file.fine_auxiliary_grid,
                )
            ],
        },
        "materialMap": {
            "kind": map_file.material_indices.kind,
            "width": map_file.material_indices.width,
            "height": map_file.material_indices.height,
            "pixelCount": map_file.material_indices.pixel_count,
            "materialIds": (
                map_file.material_indices.unique_material_ids
            ),
            "trailingBytes": len(
                map_file.material_indices.trailing_data
            ),
        },
        "activeSkins": {
            "count": map_file.active_skins.count,
            "ids": map_file.active_skins.skin_ids,
        },
        "propPlacements": {
            "count": map_file.prop_placements.count,
            "usedSkinIds": sorted(
                {
                    placement.skin_id
                    for placement in map_file.prop_placements.records
                }
            ),
            "linkedParentCount": (
                map_file.prop_placements.linked_parent_count
            ),
            "specialHeightCount": (
                map_file.prop_placements.special_height_count
            ),
            "zeroScaleComponentCount": (
                map_file.prop_placements.zero_scale_count
            ),
            "trailingBytes": len(
                map_file.prop_placements.trailing_data
            ),
            "trailingSha256": hashlib.sha256(
                map_file.prop_placements.trailing_data
            ).hexdigest(),
            "positionProfile": "section-5-float3-v1",
            "packedYawProfile": "u8-turns-over-256-inferred-v1",
            "packedScaleProfile": (
                "u8-components-over-50-inferred-v1"
            ),
        },
        "sections": [
            {
                "index": section.index,
                "offset": section.offset,
                "bytes": section.size,
            }
            for section in map_file.sections
        ],
    }
    if member is not None:
        report["member"] = member
    return report


def _inspect_bsmap(path: Path) -> dict[str, object]:
    map_file = load_bsmap(path)
    return {
        "type": "bsmap",
        "classification": (
            "semantic-heightfield-material-index-prop-placement-"
            "auxiliary-grid-partial"
        ),
        "source": {
            "fileName": path.name,
            "gamePath": game_relative_path(path),
        },
        **_bsmap_report(map_file),
    }


def _navigation_report(
    navigation: NavigationMesh,
    *,
    member: str | None = None,
    correlation: NavigationTerrainCorrelation | None = None,
) -> dict[str, object]:
    report = {
        "status": "parsed-triangle-adjacency",
        "formatProfile": navigation.format_profile,
        "byteOrder": navigation.byte_order,
        "bytes": navigation.source_size,
        "sha256": navigation.source_sha256,
        "faceCount": navigation.face_count,
        "uniqueVertexCount": navigation.unique_vertex_count,
        "boundaryEdgeCount": navigation.boundary_edge_count,
        "flagOneCount": navigation.flag_one_count,
        "flagSemanticsAssigned": False,
        "tailRecordCount": len(navigation.tail_records),
        "tailRecords": [
            [record.first, record.second]
            for record in navigation.tail_records
        ],
        "tailSemanticsAssigned": False,
    }
    if member is not None:
        report["member"] = member
    if correlation is not None:
        report["terrainCorrelation"] = {
            "sampleCount": correlation.sample_count,
            "exactMatchCount": correlation.exact_match_count,
            "exactMatchRatio": correlation.exact_match_ratio,
            "meanAbsoluteError": correlation.mean_absolute_error,
            "percentile95AbsoluteError": (
                correlation.percentile_95_absolute_error
            ),
            "maximumAbsoluteError": (
                correlation.maximum_absolute_error
            ),
        }
    return report


def _inspect_navigation(path: Path) -> dict[str, object]:
    return {
        "type": "nav",
        "classification": "semantic-triangle-adjacency",
        "source": {
            "fileName": path.name,
            "gamePath": game_relative_path(path),
        },
        **_navigation_report(load_navigation(path)),
    }


def _inspect_texture(path: Path) -> dict[str, object]:
    texture = load_36t(path)
    return {
        "type": "36t",
        "source": {
            "fileName": path.name,
            "gamePath": game_relative_path(path),
            "bytes": texture.source_size,
            "sha256": texture.source_sha256,
            "formatProfile": texture.format_profile,
            "byteOrder": texture.byte_order,
        },
        "width": texture.width,
        "height": texture.height,
        "depth": texture.depth,
        "dimension": texture.dimension,
        "previewLayer": texture.preview_layer,
        "payloadMode": texture.payload_mode,
        "format": texture.format_id,
        "hasTransparency": texture.has_transparency,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate or forensically summarize an N3 asset"
    )
    parser.add_argument("asset", type=Path)
    args = parser.parse_args()
    suffix = args.asset.suffix.casefold()
    if suffix == ".bm":
        report = _inspect_model(args.asset)
    elif suffix == ".skin":
        report = _inspect_skin(args.asset)
    elif suffix == ".36t":
        report = _inspect_texture(args.asset)
    elif suffix == ".ba":
        report = _inspect_ba(args.asset)
    elif suffix == ".pak":
        report = _inspect_package(args.asset)
    elif suffix == ".bsmap":
        report = _inspect_bsmap(args.asset)
    elif suffix == ".nav":
        report = _inspect_navigation(args.asset)
    elif suffix == ".cam":
        report = _inspect_camera(args.asset)
    elif suffix == ".bsattr":
        report = _inspect_prop_attributes(args.asset)
    elif suffix in {".set", ".earth", ".mete"}:
        report = _inspect_forensic(args.asset)
    else:
        parser.error(
            "asset must use .bm, .skin, .36t, .ba, .pak, .bsmap, .nav, "
            ".cam, .bsattr, .set, .earth, or .mete"
        )
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
