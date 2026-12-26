from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

import bpy

from .blender_import import _convert_vector, rollback_on_error
from .identity import game_relative_path, shareable_path
from .navigation import (
    NavigationTerrainCorrelation,
    PackagedNavigation,
    load_packaged_navigation,
)


NAVIGATION_BLENDER_PROFILE = "n3.nav.blender-wire-preview-v1"
NAVIGATION_VERTICAL_OFFSET = 0.05


@dataclass(frozen=True)
class NavigationImportResult:
    collection: bpy.types.Collection
    object: bpy.types.Object
    mesh: bpy.types.Mesh
    materials: tuple[bpy.types.Material, bpy.types.Material]
    warnings: tuple[str, ...]


def _navigation_material(
    name: str,
    color: tuple[float, float, float, float],
    flag: int,
) -> bpy.types.Material:
    material = bpy.data.materials.new(name)
    material.diffuse_color = color
    material["n3.navigation.blender_profile"] = (
        NAVIGATION_BLENDER_PROFILE
    )
    material["n3.navigation.face_flag"] = flag
    material["n3.navigation.flag_semantics_assigned"] = False
    return material


@rollback_on_error
def import_navigation_asset(
    context: bpy.types.Context,
    asset: PackagedNavigation,
    *,
    correlation: NavigationTerrainCorrelation | None = None,
    scale: float = 0.01,
    vertical_offset: float = NAVIGATION_VERTICAL_OFFSET,
) -> NavigationImportResult:
    navigation = asset.navigation
    name = Path(asset.entry.name).stem
    collection = bpy.data.collections.new(f"{name} Navigation")
    context.collection.children.link(collection)
    collection.hide_render = True

    vertex_indices: dict[tuple[float, float, float], int] = {}
    source_vertices = []
    faces = []
    for face in navigation.faces:
        indices = []
        for vertex in face.vertices:
            vertex_index = vertex_indices.get(vertex)
            if vertex_index is None:
                vertex_index = len(source_vertices)
                vertex_indices[vertex] = vertex_index
                source_vertices.append(vertex)
            indices.append(vertex_index)
        faces.append(tuple(indices))

    mesh = bpy.data.meshes.new(f"{name} Navigation")
    mesh.from_pydata(
        [
            _convert_vector(vertex, scale)
            for vertex in source_vertices
        ],
        [],
        faces,
    )
    mesh.update()
    face_index_attribute = mesh.attributes.new(
        "n3_nav_face_index",
        type="INT",
        domain="FACE",
    )
    face_index_attribute.data.foreach_set(
        "value",
        tuple(face.index for face in navigation.faces),
    )
    flag_attribute = mesh.attributes.new(
        "n3_nav_flag",
        type="INT",
        domain="FACE",
    )
    flag_attribute.data.foreach_set(
        "value",
        tuple(face.flag for face in navigation.faces),
    )
    for slot in range(3):
        neighbor_attribute = mesh.attributes.new(
            f"n3_nav_neighbor_{slot}",
            type="INT",
            domain="FACE",
        )
        neighbor_attribute.data.foreach_set(
            "value",
            tuple(
                -1 if face.neighbors[slot] is None else face.neighbors[slot]
                for face in navigation.faces
            ),
        )

    materials = (
        _navigation_material(
            f"{name} Navigation Flag 0",
            (0.04, 0.8, 0.2, 1.0),
            0,
        ),
        _navigation_material(
            f"{name} Navigation Flag 1",
            (1.0, 0.25, 0.03, 1.0),
            1,
        ),
    )
    for material in materials:
        mesh.materials.append(material)
    for polygon, face in zip(
        mesh.polygons,
        navigation.faces,
        strict=True,
    ):
        polygon.material_index = face.flag

    obj = bpy.data.objects.new(f"{name} Navigation", mesh)
    collection.objects.link(obj)
    obj.display_type = "WIRE"
    obj.show_in_front = True
    obj.show_wire = True
    obj.show_all_edges = True
    obj.hide_render = True
    obj.color = (0.04, 0.8, 0.2, 1.0)
    obj.location.z = vertical_offset

    normalized_path = game_relative_path(asset.package_path)
    tail_metadata = [
        [record.first, record.second]
        for record in navigation.tail_records
    ]
    ids: tuple[bpy.types.ID, ...] = (
        collection,
        obj,
        mesh,
        *materials,
    )
    for data_block in ids:
        data_block["n3.navigation.blender_profile"] = (
            NAVIGATION_BLENDER_PROFILE
        )
        data_block["n3.navigation.format_profile"] = (
            navigation.format_profile
        )
        data_block["n3.navigation.face_count"] = navigation.face_count
        data_block["n3.navigation.unique_vertex_count"] = (
            navigation.unique_vertex_count
        )
        data_block["n3.navigation.boundary_edge_count"] = (
            navigation.boundary_edge_count
        )
        data_block["n3.navigation.flag_one_count"] = (
            navigation.flag_one_count
        )
        data_block["n3.navigation.flag_semantics_assigned"] = False
        data_block["n3.navigation.tail_records"] = json.dumps(
            tail_metadata,
            separators=(",", ":"),
        )
        data_block["n3.navigation.tail_semantics_assigned"] = False
        data_block["n3.navigation.preview_vertical_offset"] = (
            vertical_offset
        )
        data_block["n3.source.sha256"] = navigation.source_sha256
        data_block["n3.source.size"] = navigation.source_size
        data_block["n3.source.container"] = shareable_path(
            asset.package_path
        )
        data_block["n3.source.member"] = asset.entry.name
        data_block["n3.package.sha256"] = asset.package.source_sha256
        data_block["n3.import.scale"] = scale
        data_block["n3.import.axis_conversion"] = "x,-z,y"
        if normalized_path is not None:
            data_block["n3.source.path"] = normalized_path
        if correlation is not None:
            data_block["n3.navigation.terrain_sample_count"] = (
                correlation.sample_count
            )
            data_block["n3.navigation.terrain_exact_match_count"] = (
                correlation.exact_match_count
            )
            data_block["n3.navigation.terrain_exact_match_ratio"] = (
                correlation.exact_match_ratio
            )
            data_block["n3.navigation.terrain_mean_absolute_error"] = (
                correlation.mean_absolute_error
            )
            data_block[
                "n3.navigation.terrain_percentile_95_absolute_error"
            ] = correlation.percentile_95_absolute_error
            data_block["n3.navigation.terrain_maximum_absolute_error"] = (
                correlation.maximum_absolute_error
            )

    warnings = (
        "NAV triangle geometry and reciprocal edge adjacency are "
        "corpus-validated; face-flag and trailing-pair semantics remain "
        "unassigned",
        f"Navigation preview is raised {vertical_offset:g} Blender units "
        "to avoid terrain z-fighting; source vertices are unchanged",
    )
    return NavigationImportResult(
        collection=collection,
        object=obj,
        mesh=mesh,
        materials=materials,
        warnings=warnings,
    )


def import_navigation_package(
    context: bpy.types.Context,
    path: str | Path,
    *,
    scale: float = 0.01,
    vertical_offset: float = NAVIGATION_VERTICAL_OFFSET,
) -> NavigationImportResult:
    return import_navigation_asset(
        context,
        load_packaged_navigation(path),
        scale=scale,
        vertical_offset=vertical_offset,
    )
