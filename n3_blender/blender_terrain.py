from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

import bpy

from .blender_import import (
    _convert_vector,
    _encode_rgba_png,
    create_texture_image,
    rollback_on_error,
)
from .bsmap import (
    MISSING_HEIGHT,
    TerrainByteGrid,
    TerrainUInt32Grid,
)
from .identity import game_relative_path, shareable_path
from .terrain_material import (
    TerrainMaterialAsset,
    load_terrain_material_asset,
)


TERRAIN_BLENDER_PROFILE = (
    "n3.bsmap.blender-heightfield-material-aux-grids-v2"
)
TERRAIN_TOPOLOGY_PROFILE = "quad-grid-preview-v1"
TERRAIN_MATERIAL_PROFILE = "five-layer-rgba-splat-preview-v1"
TERRAIN_VERTEX_COLOR_PROFILE = (
    "section-2-low-rgb-multiply-preview-v1"
)
TERRAIN_AUXILIARY_IMAGE_PROFILE = "packed-grid-diagnostic-images-v1"
TERRAIN_DETAIL_CELLS_PER_REPEAT = 8.0
TERRAIN_GLOBAL_UV_NAME = "N3 Terrain Global"
TERRAIN_DETAIL_UV_NAME = "N3 Terrain Detail"
TERRAIN_VERTEX_COLOR_NAME = "N3 Section 2 Vertex Color"


@dataclass(frozen=True)
class TerrainImportResult:
    collection: bpy.types.Collection
    object: bpy.types.Object
    material: bpy.types.Material
    detail_images: tuple[bpy.types.Image, ...]
    control_image: bpy.types.Image
    auxiliary_images: tuple[bpy.types.Image, ...]
    face_count: int
    warnings: tuple[str, ...]


def _create_terrain_material(
    name: str,
    asset: TerrainMaterialAsset,
    *,
    apply_vertex_colors: bool,
) -> tuple[
    bpy.types.Material,
    tuple[bpy.types.Image, ...],
    bpy.types.Image,
]:
    material = bpy.data.materials.new(f"{name} Terrain Preview")
    material["n3.terrain.material_profile"] = TERRAIN_MATERIAL_PROFILE
    material["n3.terrain.texture_references"] = json.dumps(
        asset.map_asset.map.texture_references,
        separators=(",", ":"),
    )
    material["n3.terrain.texture_blending_applied"] = True
    material["n3.terrain.control_orientation"] = "vertical-flip-v1"
    material["n3.terrain.control_dominant_match_ratio"] = (
        asset.dominant_match_ratio
    )
    material["n3.terrain.blend_equation"] = (
        "normalized-rgba-plus-one-minus-max-base-preview-v1"
    )
    material["n3.terrain.blend_equation_verified"] = False
    material["n3.terrain.detail_cells_per_repeat"] = (
        TERRAIN_DETAIL_CELLS_PER_REPEAT
    )
    material["n3.terrain.detail_uv_scale_verified"] = False
    material["n3.terrain.vertex_color_profile"] = (
        TERRAIN_VERTEX_COLOR_PROFILE
    )
    material["n3.terrain.vertex_color_preview_applied"] = (
        apply_vertex_colors
    )
    material["n3.terrain.vertex_color_semantics_verified"] = False
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (1300.0, 0.0)
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    shader.name = "N3 Terrain Preview Shader"
    shader.location = (1020.0, 0.0)
    shader.inputs["Roughness"].default_value = 1.0
    links.new(shader.outputs["BSDF"], output.inputs["Surface"])

    detail_uv = nodes.new("ShaderNodeUVMap")
    detail_uv.name = "N3 Detail UV"
    detail_uv.label = "Detail UV (scale not engine-verified)"
    detail_uv.uv_map = TERRAIN_DETAIL_UV_NAME
    detail_uv.location = (-1700.0, 300.0)
    detail_scale = nodes.new("ShaderNodeVectorMath")
    detail_scale.name = "N3 Detail Scale"
    detail_scale.label = (
        f"1 repeat / {TERRAIN_DETAIL_CELLS_PER_REPEAT:g} cells"
    )
    detail_scale.operation = "SCALE"
    detail_scale.inputs[3].default_value = (
        1.0 / TERRAIN_DETAIL_CELLS_PER_REPEAT
    )
    detail_scale.location = (-1480.0, 300.0)
    links.new(detail_uv.outputs["UV"], detail_scale.inputs[0])

    detail_images = []
    detail_nodes = []
    for index, layer in enumerate(asset.detail_textures):
        image = create_texture_image(
            f"{name}_Terrain_{index}_{Path(layer.entry.name).stem}",
            layer.image,
            source_path=asset.texture_path,
            source_member=layer.entry.name,
        )
        image.alpha_mode = "CHANNEL_PACKED"
        image["n3.terrain.texture_role"] = f"detail-{index}"
        image["n3.terrain.reference"] = layer.reference
        image["n3.terrain.material_id"] = layer.material_id
        detail_images.append(image)
        texture_node = nodes.new("ShaderNodeTexImage")
        texture_node.name = f"N3 Detail {index}"
        texture_node.label = (
            f"{index}: {layer.reference} (ID {layer.material_id})"
        )
        texture_node.image = image
        texture_node.extension = "REPEAT"
        texture_node.location = (-1200.0, 520.0 - index * 230.0)
        links.new(detail_scale.outputs["Vector"], texture_node.inputs["Vector"])
        detail_nodes.append(texture_node)

    global_uv = nodes.new("ShaderNodeUVMap")
    global_uv.name = "N3 Global UV"
    global_uv.uv_map = TERRAIN_GLOBAL_UV_NAME
    global_uv.location = (-1700.0, -980.0)
    control = asset.control_texture
    control_image = create_texture_image(
        f"{name}_Terrain_Control_{Path(control.entry.name).stem}",
        control.image,
        source_path=asset.texture_path,
        source_member=control.entry.name,
    )
    control_image.alpha_mode = "CHANNEL_PACKED"
    control_image.colorspace_settings.name = "Non-Color"
    control_image["n3.terrain.texture_role"] = "rgba-control"
    control_image["n3.terrain.reference"] = control.reference
    control_image["n3.terrain.vertical_flip_applied"] = True
    control_node = nodes.new("ShaderNodeTexImage")
    control_node.name = "N3 RGBA Control"
    control_node.label = f"RGBA control: {control.reference}"
    control_node.image = control_image
    control_node.extension = "EXTEND"
    control_node.interpolation = "Linear"
    control_node.location = (-1450.0, -980.0)
    links.new(global_uv.outputs["UV"], control_node.inputs["Vector"])

    separate = nodes.new("ShaderNodeSeparateColor")
    separate.name = "N3 Control RGB"
    separate.mode = "RGB"
    separate.location = (-1200.0, -980.0)
    links.new(control_node.outputs["Color"], separate.inputs["Color"])
    control_weights = (
        separate.outputs["Red"],
        separate.outputs["Green"],
        separate.outputs["Blue"],
        control_node.outputs["Alpha"],
    )
    maximum = control_weights[0]
    for index, weight in enumerate(control_weights[1:], start=1):
        maximum_node = nodes.new("ShaderNodeMath")
        maximum_node.name = f"N3 Control Maximum {index}"
        maximum_node.operation = "MAXIMUM"
        maximum_node.location = (-930.0 + index * 120.0, -1040.0)
        links.new(maximum, maximum_node.inputs[0])
        links.new(weight, maximum_node.inputs[1])
        maximum = maximum_node.outputs["Value"]
    base_weight = nodes.new("ShaderNodeMath")
    base_weight.name = "N3 Base Weight"
    base_weight.label = "Base = 1 - max(R, G, B, A)"
    base_weight.operation = "SUBTRACT"
    base_weight.use_clamp = True
    base_weight.inputs[0].default_value = 1.0
    base_weight.location = (-520.0, -1040.0)
    links.new(maximum, base_weight.inputs[1])

    blended_color = detail_nodes[0].outputs["Color"]
    accumulated_weight = base_weight.outputs["Value"]
    for index, (detail_node, weight) in enumerate(
        zip(detail_nodes[1:], control_weights, strict=True),
        start=1,
    ):
        total = nodes.new("ShaderNodeMath")
        total.name = f"N3 Weight Total {index}"
        total.operation = "ADD"
        total.location = (-260.0 + index * 220.0, -760.0)
        links.new(accumulated_weight, total.inputs[0])
        links.new(weight, total.inputs[1])
        factor = nodes.new("ShaderNodeMath")
        factor.name = f"N3 Normalized Weight {index}"
        factor.operation = "DIVIDE"
        factor.use_clamp = True
        factor.location = (-260.0 + index * 220.0, -900.0)
        links.new(weight, factor.inputs[0])
        links.new(total.outputs["Value"], factor.inputs[1])
        mix = nodes.new("ShaderNodeMixRGB")
        mix.name = f"N3 Layer Mix {index}"
        mix.blend_type = "MIX"
        mix.location = (-180.0 + index * 220.0, 140.0)
        links.new(factor.outputs["Value"], mix.inputs["Fac"])
        links.new(blended_color, mix.inputs[1])
        links.new(detail_node.outputs["Color"], mix.inputs[2])
        blended_color = mix.outputs["Color"]
        accumulated_weight = total.outputs["Value"]
    if apply_vertex_colors:
        vertex_color = nodes.new("ShaderNodeVertexColor")
        vertex_color.name = "N3 Section 2 Vertex Color"
        vertex_color.label = "Section 2 low RGB (semantics unverified)"
        vertex_color.layer_name = TERRAIN_VERTEX_COLOR_NAME
        vertex_color.location = (520.0, -360.0)
        multiply = nodes.new("ShaderNodeMixRGB")
        multiply.name = "N3 Section 2 Vertex Color Multiply"
        multiply.label = "Optional section 2 preview"
        multiply.blend_type = "MULTIPLY"
        multiply.inputs["Fac"].default_value = 1.0
        multiply.location = (780.0, 40.0)
        links.new(blended_color, multiply.inputs[1])
        links.new(vertex_color.outputs["Color"], multiply.inputs[2])
        blended_color = multiply.outputs["Color"]
    links.new(blended_color, shader.inputs["Base Color"])
    return material, tuple(detail_images), control_image


def _create_terrain_uv_layers(
    mesh: bpy.types.Mesh,
    *,
    vertex_width: int,
    cell_width: int,
    cell_height: int,
) -> None:
    global_uv = mesh.uv_layers.new(name=TERRAIN_GLOBAL_UV_NAME)
    detail_uv = mesh.uv_layers.new(name=TERRAIN_DETAIL_UV_NAME)
    for loop in mesh.loops:
        row, column = divmod(loop.vertex_index, vertex_width)
        global_uv.data[loop.index].uv = (
            column / cell_width,
            row / cell_height,
        )
        detail_uv.data[loop.index].uv = (
            float(column),
            1.0 - float(row),
        )


def _create_vertex_color_attributes(
    mesh: bpy.types.Mesh,
    grid: TerrainUInt32Grid,
) -> None:
    colors = []
    high_bytes = []
    for offset in range(0, len(grid.values), 4):
        high, red, green, blue = grid.values[offset : offset + 4]
        colors.extend((
            red / 255.0,
            green / 255.0,
            blue / 255.0,
            1.0,
        ))
        high_bytes.append(high)
    color_attribute = mesh.color_attributes.new(
        name=TERRAIN_VERTEX_COLOR_NAME,
        type="FLOAT_COLOR",
        domain="POINT",
    )
    color_attribute.data.foreach_set("color", colors)
    high_attribute = mesh.attributes.new(
        "n3_section_2_high_byte",
        type="INT",
        domain="POINT",
    )
    high_attribute.data.foreach_set("value", high_bytes)


def _create_auxiliary_image(
    name: str,
    *,
    width: int,
    height: int,
    rgba: bytes,
    section_index: int,
    values: bytes,
    value_type: str,
    unique_values: tuple[int, ...],
    channel_mapping: str,
    semantics: str,
    source_path: Path,
    source_member: str,
    kind: int | None = None,
) -> bpy.types.Image:
    image = bpy.data.images.new(
        name=name,
        width=width,
        height=height,
        alpha=True,
    )
    encoded = _encode_rgba_png(width, height, rgba)
    image.pack(data=encoded, data_len=len(encoded))
    image.source = "FILE"
    image.filepath_raw = f"{name}.png"
    image.use_fake_user = True
    image.alpha_mode = "CHANNEL_PACKED"
    image.colorspace_settings.name = "Non-Color"
    image["n3.terrain.auxiliary_image_profile"] = (
        TERRAIN_AUXILIARY_IMAGE_PROFILE
    )
    image["n3.terrain.section"] = section_index
    image["n3.terrain.grid_width"] = width
    image["n3.terrain.grid_height"] = height
    image["n3.terrain.grid_value_type"] = value_type
    image["n3.terrain.grid_values_sha256"] = hashlib.sha256(
        values
    ).hexdigest()
    image["n3.terrain.grid_unique_values"] = json.dumps(
        unique_values,
        separators=(",", ":"),
    )
    image["n3.terrain.grid_channel_mapping"] = channel_mapping
    image["n3.terrain.grid_semantics"] = semantics
    image["n3.terrain.grid_runtime_semantics_assigned"] = False
    image["n3.terrain.source_row_order"] = "top-to-bottom"
    image["n3.source.container"] = shareable_path(source_path)
    image["n3.source.member"] = source_member
    if kind is not None:
        image["n3.terrain.grid_kind"] = kind
    return image


def _create_uint32_grid_image(
    name: str,
    grid: TerrainUInt32Grid,
    *,
    source_path: Path,
    source_member: str,
    color_preview: bool,
) -> bpy.types.Image:
    if color_preview:
        rgba = bytearray(len(grid.values))
        for offset in range(0, len(grid.values), 4):
            high, red, green, blue = grid.values[offset : offset + 4]
            rgba[offset : offset + 4] = bytes((
                red,
                green,
                blue,
                high,
            ))
        channel_mapping = "png-rgba=source-low24-rgb-plus-high8-alpha"
        semantics = "low-rgb-point-color-preview"
    else:
        rgba = bytearray(grid.values)
        channel_mapping = "source-u32be-bytes-to-png-rgba"
        semantics = "unassigned"
    return _create_auxiliary_image(
        name,
        width=grid.width,
        height=grid.height,
        rgba=bytes(rgba),
        section_index=grid.section_index,
        values=grid.values,
        value_type="u32be",
        unique_values=grid.unique_values,
        channel_mapping=channel_mapping,
        semantics=semantics,
        source_path=source_path,
        source_member=source_member,
    )


def _create_byte_grid_image(
    name: str,
    grid: TerrainByteGrid,
    *,
    source_path: Path,
    source_member: str,
    semantics: str,
) -> bpy.types.Image:
    rgba = bytearray(grid.value_count * 4)
    for index, value in enumerate(grid.values):
        offset = index * 4
        rgba[offset : offset + 4] = bytes((
            value,
            value,
            value,
            255,
        ))
    return _create_auxiliary_image(
        name,
        width=grid.width,
        height=grid.height,
        rgba=bytes(rgba),
        section_index=grid.section_index,
        values=grid.values,
        value_type="u8",
        unique_values=grid.unique_values,
        channel_mapping="source-u8-to-png-rgb",
        semantics=semantics,
        source_path=source_path,
        source_member=source_member,
        kind=grid.kind,
    )


@rollback_on_error
def import_terrain_material_asset(
    context: bpy.types.Context,
    asset: TerrainMaterialAsset,
    *,
    scale: float = 0.01,
    apply_vertex_colors: bool = False,
) -> TerrainImportResult:
    map_asset = asset.map_asset
    map_file = map_asset.map
    terrain = map_file.terrain
    name = Path(map_asset.entry.name).stem

    collection = bpy.data.collections.new(f"{name} Terrain")
    context.collection.children.link(collection)
    mesh = bpy.data.meshes.new(f"{name} Terrain")
    stride = terrain.vertex_width
    vertices = [
        _convert_vector(
            (
                column * terrain.cell_size,
                0.0 if height == MISSING_HEIGHT else float(height),
                row * terrain.cell_size,
            ),
            scale,
        )
        for row in range(terrain.vertex_height)
        for column, height in enumerate(
            terrain.heights[
                row * stride : (row + 1) * stride
            ]
        )
    ]
    faces = []
    for row in range(terrain.cell_height):
        top = row * stride
        bottom = top + stride
        for column in range(terrain.cell_width):
            indices = (
                top + column,
                bottom + column,
                bottom + column + 1,
                top + column + 1,
            )
            if any(
                terrain.heights[index] == MISSING_HEIGHT
                for index in indices
            ):
                continue
            faces.append(indices)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    _create_terrain_uv_layers(
        mesh,
        vertex_width=terrain.vertex_width,
        cell_width=terrain.cell_width,
        cell_height=terrain.cell_height,
    )
    _create_vertex_color_attributes(mesh, map_file.vertex_color_grid)
    for polygon in mesh.polygons:
        polygon.use_smooth = True

    height_attribute = mesh.attributes.new(
        "n3_source_height",
        type="INT",
        domain="POINT",
    )
    height_attribute.data.foreach_set("value", terrain.heights)
    valid_attribute = mesh.attributes.new(
        "n3_height_valid",
        type="BOOLEAN",
        domain="POINT",
    )
    valid_attribute.data.foreach_set(
        "value",
        tuple(
            height != MISSING_HEIGHT for height in terrain.heights
        ),
    )

    material, detail_images, control_image = _create_terrain_material(
        name,
        asset,
        apply_vertex_colors=apply_vertex_colors,
    )
    auxiliary_images = (
        _create_uint32_grid_image(
            f"{name}_BSMAP_Section_2_Vertex_Color",
            map_file.vertex_color_grid,
            source_path=map_asset.package_path,
            source_member=map_asset.entry.name,
            color_preview=True,
        ),
        _create_uint32_grid_image(
            f"{name}_BSMAP_Section_3_Auxiliary",
            map_file.vertex_auxiliary_grid,
            source_path=map_asset.package_path,
            source_member=map_asset.entry.name,
            color_preview=False,
        ),
        _create_byte_grid_image(
            f"{name}_BSMAP_Section_6_Fine_Flags",
            map_file.fine_flag_grid,
            source_path=map_asset.package_path,
            source_member=map_asset.entry.name,
            semantics="navigation-associated-flags-unassigned",
        ),
        _create_byte_grid_image(
            f"{name}_BSMAP_Section_19_Auxiliary",
            map_file.fine_auxiliary_grid,
            source_path=map_asset.package_path,
            source_member=map_asset.entry.name,
            semantics="unassigned",
        ),
    )
    mesh.materials.append(material)
    obj = bpy.data.objects.new(f"{name} Terrain", mesh)
    collection.objects.link(obj)

    normalized_path = game_relative_path(map_asset.package_path)
    ids: tuple[bpy.types.ID, ...] = (
        collection,
        obj,
        mesh,
        material,
        *detail_images,
        control_image,
        *auxiliary_images,
    )
    section_metadata = [
        {
            "index": section.index,
            "offset": section.offset,
            "bytes": section.size,
        }
        for section in map_file.sections
    ]
    for data_block in ids:
        data_block["n3.terrain.blender_profile"] = (
            TERRAIN_BLENDER_PROFILE
        )
        data_block["n3.terrain.format_profile"] = (
            map_file.format_profile
        )
        data_block["n3.terrain.topology_profile"] = (
            TERRAIN_TOPOLOGY_PROFILE
        )
        data_block["n3.terrain.cell_width"] = terrain.cell_width
        data_block["n3.terrain.cell_height"] = terrain.cell_height
        data_block["n3.terrain.vertex_width"] = terrain.vertex_width
        data_block["n3.terrain.vertex_height"] = terrain.vertex_height
        data_block["n3.terrain.cell_size_source"] = terrain.cell_size
        data_block["n3.terrain.missing_height"] = MISSING_HEIGHT
        data_block["n3.terrain.missing_height_count"] = (
            terrain.missing_height_count
        )
        data_block["n3.terrain.texture_references"] = json.dumps(
            map_file.texture_references,
            separators=(",", ":"),
        )
        data_block["n3.terrain.texture_blending_applied"] = True
        data_block["n3.terrain.material_profile"] = (
            TERRAIN_MATERIAL_PROFILE
        )
        data_block["n3.terrain.material_format_profile"] = (
            asset.format_profile
        )
        data_block["n3.terrain.control_orientation"] = (
            "vertical-flip-v1"
        )
        data_block["n3.terrain.control_dominant_match_ratio"] = (
            asset.dominant_match_ratio
        )
        data_block["n3.terrain.blend_equation"] = (
            "normalized-rgba-plus-one-minus-max-base-preview-v1"
        )
        data_block["n3.terrain.blend_equation_verified"] = False
        data_block["n3.terrain.detail_cells_per_repeat"] = (
            TERRAIN_DETAIL_CELLS_PER_REPEAT
        )
        data_block["n3.terrain.detail_uv_scale_verified"] = False
        data_block["n3.terrain.vertex_color_profile"] = (
            TERRAIN_VERTEX_COLOR_PROFILE
        )
        data_block["n3.terrain.vertex_color_preview_applied"] = (
            apply_vertex_colors
        )
        data_block["n3.terrain.vertex_color_semantics_verified"] = False
        data_block["n3.terrain.auxiliary_image_profile"] = (
            TERRAIN_AUXILIARY_IMAGE_PROFILE
        )
        data_block["n3.terrain.auxiliary_images"] = json.dumps(
            [image.name for image in auxiliary_images],
            separators=(",", ":"),
        )
        data_block["n3.terrain.material_map_width"] = (
            map_file.material_indices.width
        )
        data_block["n3.terrain.material_map_height"] = (
            map_file.material_indices.height
        )
        data_block["n3.terrain.material_ids"] = json.dumps(
            map_file.material_indices.unique_material_ids,
            separators=(",", ":"),
        )
        data_block["n3.terrain.material_map_tail_sha256"] = (
            hashlib.sha256(
                map_file.material_indices.trailing_data
            ).hexdigest()
        )
        data_block["n3.terrain.sections"] = json.dumps(
            section_metadata,
            separators=(",", ":"),
        )
        data_block["n3.terrain.texture_tail_bytes"] = len(
            map_file.texture_section_tail
        )
        data_block["n3.terrain.texture_tail_sha256"] = hashlib.sha256(
            map_file.texture_section_tail
        ).hexdigest()
        data_block["n3.source.sha256"] = map_file.source_sha256
        data_block["n3.source.size"] = map_file.source_size
        data_block["n3.source.container"] = shareable_path(
            map_asset.package_path
        )
        data_block["n3.source.member"] = map_asset.entry.name
        data_block["n3.package.sha256"] = (
            map_asset.package.source_sha256
        )
        data_block["n3.terrain.texture_container"] = shareable_path(
            asset.texture_path
        )
        data_block["n3.terrain.texture_package_sha256"] = (
            asset.texture_package.source_sha256
        )
        data_block["n3.import.scale"] = scale
        data_block["n3.import.axis_conversion"] = "x,-z,y"
        if normalized_path is not None:
            data_block["n3.source.path"] = normalized_path

    obj["n3.terrain.face_count"] = len(faces)
    obj["n3.terrain.height_semantics"] = (
        "u16be-grid-placement-correlated-v1"
    )
    obj["n3.terrain.section_2_color_attribute"] = (
        TERRAIN_VERTEX_COLOR_NAME
    )
    obj["n3.terrain.section_6_navigation_association"] = (
        "strong-distribution-association-no-runtime-semantics-v1"
    )
    warnings = [
        "Terrain RGBA control ordering and vertical orientation are "
        "corpus-validated, but the exact engine blend equation and "
        f"{TERRAIN_DETAIL_CELLS_PER_REPEAT:g}-cell detail repeat scale "
        "remain preview assumptions",
        "BSMAP section 2 low RGB is exposed as a point color and "
        "optional material multiplier, but its runtime lighting or color "
        "semantics remain unverified",
        "BSMAP sections 3, 6, and 19 are retained as packed diagnostic "
        "images; section 6 is strongly associated with navigation "
        "coverage but is not assigned collision or walkability semantics",
    ]
    if terrain.missing_height_count:
        warnings.append(
            f"Terrain contains {terrain.missing_height_count} missing "
            "0xFFFF height samples; adjacent cells were omitted"
        )
    return TerrainImportResult(
        collection=collection,
        object=obj,
        material=material,
        detail_images=detail_images,
        control_image=control_image,
        auxiliary_images=auxiliary_images,
        face_count=len(faces),
        warnings=tuple(warnings),
    )


def import_bsmap_terrain_package(
    context: bpy.types.Context,
    path: str | Path,
    *,
    scale: float = 0.01,
    apply_vertex_colors: bool = False,
) -> TerrainImportResult:
    return import_terrain_material_asset(
        context,
        load_terrain_material_asset(path),
        scale=scale,
        apply_vertex_colors=apply_vertex_colors,
    )
