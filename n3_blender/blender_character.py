from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Protocol

import bpy
from mathutils import Matrix, Quaternion

from .animation import (
    AnimationBone,
    AnimationKey,
    BoneTrack,
    RepresentativeClip,
    parse_clip_selection,
    select_representative_clips,
)
from .blender_import import (
    _GAME_TO_BLENDER,
    _create_mesh_object,
    _texture_role,
    create_texture_image,
    rollback_on_error,
)
from .character import (
    CharacterAsset,
    load_character_asset,
    resolve_palette_bone_names,
)
from .errors import N3FormatError
from .identity import shareable_path
from .model import MaterialRecord
from .package import PackageEntry
from .skin import SkinParameter, SkinPass
from .texture import TextureImage


CHARACTER_BLENDER_PROFILE = "n3.character.blender-v2"
MATERIAL_PREVIEW_PROFILE = "principled-evidence-v1"
ACTION_PREVIEW_PROFILE = "source-frames-v5"
# Source bones run along their local +X axis; Blender bones run along +Y.
# This axis permutation keeps the source rest orientation recoverable exactly.
_SOURCE_BONE_TO_BLENDER = Matrix(
    (
        (0.0, 1.0, 0.0, 0.0),
        (-1.0, 0.0, 0.0, 0.0),
        (0.0, 0.0, 1.0, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    )
)
ANIMATION_IMPORT_MODES = {
    "NONE",
    "REPRESENTATIVE",
    "SELECTED",
    "ALL",
}


@dataclass(frozen=True)
class CharacterImportResult:
    collection: bpy.types.Collection
    armature: bpy.types.Object
    meshes: tuple[bpy.types.Object, ...]
    materials: tuple[bpy.types.Material, ...]
    actions: tuple[bpy.types.Action, ...]
    representative_clips: tuple[RepresentativeClip, ...]
    warnings: tuple[str, ...]

    @property
    def objects(self) -> tuple[bpy.types.Object, ...]:
        return (self.armature, *self.meshes)


class _PackageTexture(Protocol):
    entry: PackageEntry
    image: TextureImage


def _parameter(
    skin_pass: SkinPass,
    name: str,
) -> SkinParameter | None:
    return next(
        (
            parameter
            for parameter in skin_pass.parameters
            if parameter.name == name
        ),
        None,
    )


def _texture_lookup(
    textures: tuple[_PackageTexture, ...],
) -> dict[str, _PackageTexture]:
    result = {}
    for texture in textures:
        key = Path(texture.entry.name).stem.casefold()
        if key in result:
            raise N3FormatError(
                f"Character texture stem {key!r} is ambiguous"
            )
        result[key] = texture
    return result


def _set_image_role(
    image: bpy.types.Image,
    role: str,
) -> None:
    image["n3.texture.preview_role"] = role
    if role in {"normal", "specular"}:
        image.colorspace_settings.name = "Non-Color"


def _material_metadata(
    material: bpy.types.Material,
    skin_pass: SkinPass,
    pass_index: int,
) -> None:
    material["n3.material.preview_profile"] = MATERIAL_PREVIEW_PROFILE
    material["n3.skin.pass.index"] = pass_index
    material["n3.skin.effect"] = skin_pass.effect
    material["n3.skin.texture_references"] = json.dumps(
        skin_pass.textures,
        separators=(",", ":"),
    )
    material["n3.skin.parameters"] = json.dumps(
        [
            {
                "name": parameter.name,
                "type": parameter.type_code,
                "values": parameter.values,
            }
            for parameter in skin_pass.parameters
        ],
        separators=(",", ":"),
    )
    material["n3.skin.tail_references"] = json.dumps(
        [
            {
                "kind": reference.kind,
                "path": reference.path,
                "offset": reference.offset,
            }
            for reference in skin_pass.tail_references
        ],
        separators=(",", ":"),
    )
    material["n3.skin.tail_parameters"] = json.dumps(
        [
            {
                "name": parameter.name,
                "type": parameter.type_code,
                "values": parameter.values,
                "offset": parameter.offset,
            }
            for parameter in skin_pass.tail_parameters
        ],
        separators=(",", ":"),
    )


def _create_package_material(
    *,
    asset_name: str,
    texture_path: Path,
    textures: tuple[_PackageTexture, ...],
    skin_pass: SkinPass | None,
    source: MaterialRecord | None,
    pass_index: int,
    image_cache: dict[str, bpy.types.Image],
    warnings: list[str],
) -> bpy.types.Material:
    material = bpy.data.materials.new(
        source.name
        if source is not None and source.name
        else f"{asset_name} Material {pass_index:02d}"
    )
    if skin_pass is not None:
        _material_metadata(material, skin_pass, pass_index)
    else:
        material["n3.material.preview_profile"] = MATERIAL_PREVIEW_PROFILE
    if source is not None:
        material["n3.material.name_tail"] = source.name_tail
        material["n3.material.model_texture_references"] = json.dumps(
            source.textures,
            separators=(",", ":"),
        )
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    output.name = "Material Output"
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    shader.name = "N3 Principled Preview"
    diffuse = (
        _parameter(skin_pass, "MaterialDiffuse")
        if skin_pass is not None
        else None
    )
    if diffuse is not None and len(diffuse.values) == 4:
        shader.inputs["Base Color"].default_value = diffuse.values
    elif source is not None:
        shader.inputs["Base Color"].default_value = source.diffuse
    shader.inputs["Roughness"].default_value = 0.5
    if skin_pass is None and source is not None:
        shader.inputs["Specular IOR Level"].default_value = min(
            max(source.specular_power / 128.0, 0.0),
            1.0,
        )
    links.new(shader.outputs["BSDF"], output.inputs["Surface"])

    textures_by_stem = _texture_lookup(textures)
    references = (
        skin_pass.textures
        if skin_pass is not None
        else source.textures
        if source is not None
        else ()
    )
    assigned_roles = set()
    for reference in references:
        role = _texture_role(reference)
        if role == "environment":
            continue
        if role in assigned_roles:
            warnings.append(
                f"{material.name}: additional {role} texture "
                f"{reference!r} remains metadata"
            )
            continue
        texture = textures_by_stem.get(Path(reference).stem.casefold())
        if texture is None:
            warnings.append(
                f"{material.name}: texture {reference!r} was not resolved"
            )
            continue
        image = image_cache.get(texture.entry.normalized_name)
        if image is None:
            image = create_texture_image(
                f"{asset_name}_{Path(texture.entry.name).stem}",
                texture.image,
                source_path=texture_path,
                source_member=texture.entry.name,
            )
            image_cache[texture.entry.normalized_name] = image
        _set_image_role(image, role)
        image_node = nodes.new("ShaderNodeTexImage")
        image_node.name = f"N3 {role}"
        image_node.label = reference
        image_node.image = image
        if role == "base-color":
            links.new(
                image_node.outputs["Color"],
                shader.inputs["Base Color"],
            )
            links.new(image_node.outputs["Alpha"], shader.inputs["Alpha"])
        elif role == "normal":
            normal_node = nodes.new("ShaderNodeNormalMap")
            normal_node.name = "N3 Normal Map"
            links.new(
                image_node.outputs["Color"],
                normal_node.inputs["Color"],
            )
            links.new(
                normal_node.outputs["Normal"],
                shader.inputs["Normal"],
            )
        elif role == "specular":
            supported = (
                source is not None
                if skin_pass is None
                else (
                    _parameter(skin_pass, "MaterialSpecular") is not None
                    or _parameter(skin_pass, "SpecularPower") is not None
                )
            )
            if not supported:
                warnings.append(
                    f"{material.name}: specular texture {reference!r} "
                    "remains metadata because the pass has no specular "
                    "parameter evidence"
                )
                continue
            to_value = nodes.new("ShaderNodeRGBToBW")
            to_value.name = "N3 Specular Value"
            links.new(image_node.outputs["Color"], to_value.inputs["Color"])
            links.new(
                to_value.outputs["Val"],
                shader.inputs["Specular IOR Level"],
            )
        assigned_roles.add(role)
    return material


def _source_matrix_to_blender(
    source_row_matrix: tuple[tuple[float, ...], ...],
    scale: float,
) -> Matrix:
    source_column_matrix = Matrix(source_row_matrix).transposed()
    converted = (
        _GAME_TO_BLENDER
        @ source_column_matrix
        @ _GAME_TO_BLENDER.inverted()
    )
    converted.translation *= scale
    return converted


def _rebase_source_pose(
    source_pose: Matrix,
    source_rest: Matrix,
    blender_rest: Matrix,
) -> Matrix:
    return source_pose @ source_rest.inverted() @ blender_rest


def _bone_lengths(
    rest_matrices: tuple[Matrix, ...],
    bones: tuple[AnimationBone, ...],
) -> tuple[float, ...]:
    children: dict[int, list[int]] = {
        index: [] for index in range(len(bones))
    }
    for bone in bones:
        if bone.parent_index is not None:
            children[bone.parent_index].append(bone.index)
    lengths = []
    for bone in bones:
        head = rest_matrices[bone.index].translation
        child_distances = [
            (rest_matrices[index].translation - head).length
            for index in children[bone.index]
            if (rest_matrices[index].translation - head).length > 1e-5
        ]
        if child_distances:
            length = min(child_distances)
        elif bone.parent_index is not None:
            parent_distance = (
                head
                - rest_matrices[bone.parent_index].translation
            ).length
            length = parent_distance * 0.35
        else:
            length = 0.05
        lengths.append(max(length, 0.002))
    return tuple(lengths)


def _create_armature(
    context: bpy.types.Context,
    asset: CharacterAsset,
    collection: bpy.types.Collection,
    scale: float,
) -> tuple[bpy.types.Object, tuple[Matrix, ...]]:
    armature_data = bpy.data.armatures.new(
        f"{asset.candidate.name} Armature"
    )
    armature = bpy.data.objects.new(
        f"{asset.candidate.name} Armature",
        armature_data,
    )
    collection.objects.link(armature)
    rest_matrices = tuple(
        _source_matrix_to_blender(bone.rest_matrix, scale)
        for bone in asset.animation.bones
    )
    lengths = _bone_lengths(rest_matrices, asset.animation.bones)

    previous_active = context.view_layer.objects.active
    previous_selection = tuple(context.selected_objects)
    previous_mode = context.mode
    bpy.ops.object.mode_set(mode="OBJECT") if previous_mode != "OBJECT" else None
    for selected in context.selected_objects:
        selected.select_set(False)
    armature.select_set(True)
    context.view_layer.objects.active = armature
    try:
        bpy.ops.object.mode_set(mode="EDIT")
        edit_bones = {}
        for bone, rest_matrix, length in zip(
            asset.animation.bones,
            rest_matrices,
            lengths,
            strict=True,
        ):
            edit_bone = armature_data.edit_bones.new(bone.name)
            # A zero-length bone cannot store a direction, so size it first.
            edit_bone.tail = (0.0, length, 0.0)
            edit_bone.matrix = rest_matrix @ _SOURCE_BONE_TO_BLENDER
            edit_bones[bone.index] = edit_bone
        for bone in asset.animation.bones:
            if bone.parent_index is not None:
                edit_bones[bone.index].parent = edit_bones[
                    bone.parent_index
                ]
                edit_bones[bone.index].use_connect = False
        bpy.ops.object.mode_set(mode="OBJECT")
    finally:
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        armature.select_set(False)
        for selected in previous_selection:
            selected.select_set(True)
        context.view_layer.objects.active = previous_active

    for bone in asset.animation.bones:
        data_bone = armature_data.bones[bone.name]
        data_bone["n3.bone.index"] = bone.index
        data_bone["n3.bone.parent_index"] = (
            bone.parent_index if bone.parent_index is not None else -1
        )
        data_bone["n3.hierarchy.profile"] = (
            asset.animation.hierarchy_profile
        )
    armature["n3.character.profile"] = CHARACTER_BLENDER_PROFILE
    armature["n3.animation.source.sha256"] = (
        asset.animation.source_sha256
    )
    armature["n3.animation.clip_count"] = len(asset.animation.clips)
    armature["n3.animation.bone_count"] = len(asset.animation.bones)
    return armature, rest_matrices


def _add_skinning(
    obj: bpy.types.Object,
    record,
    armature: bpy.types.Object,
) -> None:
    group_names = resolve_palette_bone_names(
        record.bone_palette,
        (bone.name for bone in armature.data.bones),
    )
    groups = tuple(
        obj.vertex_groups.new(name=name)
        for name in group_names
    )
    for vertex_index, influence in enumerate(record.skin_influences):
        for palette_index, weight in zip(
            influence.bone_indices,
            influence.weights,
            strict=True,
        ):
            if weight > 0.0:
                groups[palette_index].add(
                    (vertex_index,),
                    weight,
                    "REPLACE",
                )
    obj.parent = armature
    obj.matrix_parent_inverse = armature.matrix_world.inverted()
    modifier = obj.modifiers.new("N3 Armature", "ARMATURE")
    modifier.object = armature
    modifier.use_vertex_groups = True
    obj["n3.skin.influence_profile"] = "palette-normalized-v1"
    obj["n3.skin.palette"] = json.dumps(
        record.bone_palette,
        separators=(",", ":"),
    )


def _sample_vector(
    keys: tuple[AnimationKey, ...],
    frame: int,
    default: tuple[float, ...],
) -> tuple[float, ...]:
    if not keys or frame < keys[0].frame:
        return default
    right = bisect_right(keys, frame, key=lambda key: key.frame)
    if right >= len(keys):
        return keys[-1].value
    left_key = keys[right - 1]
    right_key = keys[right]
    if left_key.frame == right_key.frame:
        return right_key.value
    factor = (frame - left_key.frame) / (
        right_key.frame - left_key.frame
    )
    return tuple(
        left + (right_value - left) * factor
        for left, right_value in zip(
            left_key.value,
            right_key.value,
            strict=True,
        )
    )


def _sample_quaternion(
    keys: tuple[AnimationKey, ...],
    frame: int,
    default_xyzw: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    if not keys or frame < keys[0].frame:
        return default_xyzw
    right = bisect_right(keys, frame, key=lambda key: key.frame)
    if right >= len(keys):
        return keys[-1].value
    left_key = keys[right - 1]
    right_key = keys[right]
    if left_key.frame == right_key.frame:
        return right_key.value
    factor = (frame - left_key.frame) / (
        right_key.frame - left_key.frame
    )
    left = Quaternion(
        (
            left_key.value[3],
            left_key.value[0],
            left_key.value[1],
            left_key.value[2],
        )
    ).normalized()
    right_value = Quaternion(
        (
            right_key.value[3],
            right_key.value[0],
            right_key.value[1],
            right_key.value[2],
        )
    ).normalized()
    value = left.slerp(right_value, factor)
    return value.x, value.y, value.z, value.w


def _local_source_matrix(
    bone: AnimationBone,
    track: BoneTrack,
    frame: int,
) -> Matrix:
    translation = _sample_vector(
        track.translation_keys,
        frame,
        bone.default_translation,
    )
    rotation_xyzw = _sample_quaternion(
        track.rotation_keys,
        frame,
        bone.default_rotation_xyzw,
    )
    scale = _sample_vector(
        track.scale_keys,
        frame,
        bone.default_scale,
    )
    rotation = Quaternion(
        (
            rotation_xyzw[3],
            rotation_xyzw[0],
            rotation_xyzw[1],
            rotation_xyzw[2],
        )
    ).normalized().to_matrix().transposed()
    source = Matrix.Identity(4)
    for row in range(3):
        for column in range(3):
            source[row][column] = (
                rotation[row][column] * scale[row]
            )
    for component in range(3):
        source[3][component] = translation[component]
    return source


def _global_source_matrices(
    asset: CharacterAsset,
    clip_index: int,
    frame: int,
) -> tuple[Matrix, ...]:
    clip = asset.animation.clips[clip_index]
    matrices = []
    for bone, track in zip(
        asset.animation.bones,
        clip.tracks,
        strict=True,
    ):
        local = _local_source_matrix(bone, track, frame)
        global_matrix = (
            local
            if bone.parent_index is None
            else local @ matrices[bone.parent_index]
        )
        matrices.append(global_matrix)
    return tuple(matrices)


def _action_fcurves(
    action: bpy.types.Action,
) -> tuple[bpy.types.FCurve, ...]:
    legacy_fcurves = tuple(getattr(action, "fcurves", ()))
    if legacy_fcurves:
        return legacy_fcurves
    return tuple(
        fcurve
        for layer in getattr(action, "layers", ())
        for strip in layer.strips
        for channelbag in getattr(strip, "channelbags", ())
        for fcurve in channelbag.fcurves
    )


def _set_linear_interpolation(action: bpy.types.Action) -> None:
    for fcurve in _action_fcurves(action):
        for keyframe in fcurve.keyframe_points:
            keyframe.interpolation = "LINEAR"
        fcurve.update()


def _samples_are_constant(
    samples: list[tuple[float, ...]],
) -> bool:
    first = samples[0]
    return all(
        max(
            abs(actual - expected)
            for actual, expected in zip(sample, first, strict=True)
        )
        <= 1e-7
        for sample in samples[1:]
    )


def _key_property_samples(
    pose_bone: bpy.types.PoseBone,
    *,
    data_path: str,
    samples: list[tuple[float, ...]],
    group: str,
) -> None:
    indices = (
        (0,)
        if len(samples) == 1
        else (0, len(samples) - 1)
        if _samples_are_constant(samples)
        else range(len(samples))
    )
    for sample_index in indices:
        setattr(pose_bone, data_path, samples[sample_index])
        pose_bone.keyframe_insert(
            data_path=data_path,
            frame=sample_index + 1,
            group=group,
        )


def _create_action(
    asset: CharacterAsset,
    armature: bpy.types.Object,
    clip_index: int,
    scale: float,
    source_rest_matrices: tuple[Matrix, ...],
    *,
    selection_mode: str,
    representative: RepresentativeClip | None = None,
) -> bpy.types.Action:
    clip = asset.animation.clips[clip_index]
    role_name = (
        representative.role.replace("-", "_")
        if representative is not None
        else None
    )
    action = bpy.data.actions.new(
        (
            f"{asset.candidate.name} {role_name} {clip_index:03d}"
            if role_name is not None
            else f"{asset.candidate.name} Clip_{clip_index:03d}"
        )
    )
    action.use_fake_user = True
    action["n3.animation.preview_profile"] = ACTION_PREVIEW_PROFILE
    action["n3.animation.selection_mode"] = selection_mode
    action["n3.animation.clip_index"] = clip_index
    action["n3.animation.frame_count"] = clip.frame_count
    action["n3.animation.track_mode"] = 2
    action["n3.animation.translation_key_count"] = sum(
        len(track.translation_keys) for track in clip.tracks
    )
    action["n3.animation.rotation_key_count"] = sum(
        len(track.rotation_keys) for track in clip.tracks
    )
    action["n3.animation.scale_key_count"] = sum(
        len(track.scale_keys) for track in clip.tracks
    )
    action["n3.animation.source_member"] = (
        asset.candidate.animation_entry.name
        if asset.candidate.animation_entry is not None
        else ""
    )
    action["n3.animation.source_sha256"] = (
        asset.animation.source_sha256
    )
    action["n3.animation.format_profile"] = (
        asset.animation.format_profile
    )
    action["n3.animation.hierarchy_profile"] = (
        asset.animation.hierarchy_profile
    )
    action["n3.animation.byte_order"] = asset.animation.byte_order
    action["n3.animation.semantic_name_assigned"] = False
    action["n3.animation.notify_markers_assigned"] = False
    action["n3.animation.source_frame_mapping"] = "one-to-one"
    action["n3.animation.source_fps_unverified"] = 30
    if representative is not None:
        action["n3.animation.role"] = representative.role
        action["n3.animation.motion_per_frame"] = (
            representative.motion_per_frame
        )
        action["n3.animation.leg_motion_per_frame"] = (
            representative.leg_motion_per_frame
        )
        action["n3.animation.loop_error"] = representative.loop_error

    animation_data = armature.animation_data_create()
    animation_data.action = action
    for pose_bone in armature.pose.bones:
        pose_bone.rotation_mode = "QUATERNION"
    samples_by_bone: dict[
        str,
        tuple[
            list[tuple[float, ...]],
            list[tuple[float, ...]],
            list[tuple[float, ...]],
        ],
    ] = {
        bone.name: ([], [], [])
        for bone in asset.animation.bones
    }
    for source_frame in range(clip.frame_count):
        source_globals = _global_source_matrices(
            asset,
            clip_index,
            source_frame,
        )
        blender_globals = tuple(
            _rebase_source_pose(
                _source_matrix_to_blender(
                    tuple(tuple(row) for row in source_global),
                    scale,
                ),
                source_rest,
                armature.data.bones[bone.name].matrix_local,
            )
            for bone, source_global, source_rest in zip(
                asset.animation.bones,
                source_globals,
                source_rest_matrices,
                strict=True,
            )
        )
        for bone, blender_global in zip(
            asset.animation.bones,
            blender_globals,
            strict=True,
        ):
            data_bone = armature.data.bones[bone.name]
            parent_data_bone = data_bone.parent
            armature.pose.bones[bone.name].matrix_basis = (
                data_bone.convert_local_to_pose(
                    blender_global,
                    data_bone.matrix_local,
                    parent_matrix=(
                        blender_globals[bone.parent_index]
                        if bone.parent_index is not None
                        else Matrix.Identity(4)
                    ),
                    parent_matrix_local=(
                        parent_data_bone.matrix_local
                        if parent_data_bone is not None
                        else Matrix.Identity(4)
                    ),
                    invert=True,
                )
            )
        for bone in asset.animation.bones:
            pose_bone = armature.pose.bones[bone.name]
            locations, rotations, scales = samples_by_bone[bone.name]
            locations.append(tuple(pose_bone.location))
            rotation = pose_bone.rotation_quaternion.copy()
            if rotations:
                # q and -q are one pose; opposite signs would spin subframes.
                rotation.make_compatible(Quaternion(rotations[-1]))
            rotations.append(tuple(rotation))
            scales.append(tuple(pose_bone.scale))
    for bone in asset.animation.bones:
        pose_bone = armature.pose.bones[bone.name]
        locations, rotations, scales = samples_by_bone[bone.name]
        _key_property_samples(
            pose_bone,
            data_path="location",
            samples=locations,
            group=bone.name,
        )
        _key_property_samples(
            pose_bone,
            data_path="rotation_quaternion",
            samples=rotations,
            group=bone.name,
        )
        _key_property_samples(
            pose_bone,
            data_path="scale",
            samples=scales,
            group=bone.name,
        )
    _set_linear_interpolation(action)
    return action


@rollback_on_error
def import_character_package(
    context: bpy.types.Context,
    path: str | Path,
    *,
    candidate_name: str | None = None,
    scale: float = 0.01,
    create_actions: bool | None = None,
    animation_mode: str | None = None,
    clip_selection: str = "",
    representative_clip_indices: tuple[int, int, int] | None = None,
) -> CharacterImportResult:
    if create_actions is not None and animation_mode is not None:
        raise ValueError(
            "Use either create_actions or animation_mode, not both"
        )
    mode = (
        animation_mode.upper()
        if animation_mode is not None
        else "NONE"
        if create_actions is False
        else "REPRESENTATIVE"
    )
    if mode not in ANIMATION_IMPORT_MODES:
        raise ValueError(
            f"Unsupported animation import mode {mode!r}"
        )
    if mode != "SELECTED" and clip_selection.strip():
        raise ValueError(
            "Clip selection is only valid in SELECTED animation mode"
        )
    if mode != "REPRESENTATIVE" and representative_clip_indices is not None:
        raise ValueError(
            "Representative clip indices require REPRESENTATIVE mode"
        )

    asset = load_character_asset(
        path,
        candidate_name=candidate_name,
    )
    warnings = list(asset.selection_failures)
    warnings.extend(
        f"Optional environment texture {reference!r} was not resolved; "
        "reflection remains metadata"
        for reference in asset.candidate.optional_unresolved_textures
    )
    # Resolve the clips first so a bad selection fails before anything is built.
    representatives: tuple[RepresentativeClip, ...] = ()
    clip_indices: tuple[int, ...] = ()
    if mode == "REPRESENTATIVE":
        if representative_clip_indices is None:
            try:
                representatives = select_representative_clips(
                    asset.animation
                )
            except N3FormatError as error:
                mode = "SELECTED"
                clip_indices = tuple(range(min(3, len(asset.animation.clips))))
                warnings.append(
                    f"{error}; imported the first {len(clip_indices)} source "
                    "clips instead"
                )
        else:
            if (
                len(set(representative_clip_indices)) != 3
                or any(
                    index < 0 or index >= len(asset.animation.clips)
                    for index in representative_clip_indices
                )
            ):
                raise N3FormatError(
                    "Representative clip indices must contain three "
                    "distinct in-range clips"
                )
            representatives = tuple(
                RepresentativeClip(
                    role=role,
                    clip_index=index,
                    frame_count=asset.animation.clips[index].frame_count,
                    motion_per_frame=0.0,
                    leg_motion_per_frame=0.0,
                    loop_error=0.0,
                )
                for role, index in zip(
                    (
                        "idle-candidate",
                        "locomotion-candidate",
                        "action-candidate",
                    ),
                    representative_clip_indices,
                    strict=True,
                )
            )
    elif mode == "SELECTED":
        clip_indices = parse_clip_selection(
            clip_selection,
            len(asset.animation.clips),
        )
    elif mode == "ALL":
        clip_indices = tuple(range(len(asset.animation.clips)))

    collection = bpy.data.collections.new(asset.candidate.name)
    context.collection.children.link(collection)
    collection["n3.character.profile"] = CHARACTER_BLENDER_PROFILE
    collection["n3.character.candidate"] = asset.candidate.name
    collection["n3.package.resource"] = shareable_path(
        asset.package_pair.resource_path
    )
    collection["n3.package.texture"] = shareable_path(
        asset.package_pair.texture_path
    )
    collection["n3.model.source.sha256"] = asset.model.source_sha256
    collection["n3.animation.source.sha256"] = (
        asset.animation.source_sha256
    )
    collection["n3.animation.source.member"] = (
        asset.candidate.animation_entry.name
        if asset.candidate.animation_entry is not None
        else ""
    )
    collection["n3.animation.linkage"] = (
        asset.candidate.animation_linkage
    )
    collection["n3.animation.clip_count"] = len(asset.animation.clips)
    collection["n3.animation.import_mode"] = mode
    collection["n3.skin.source.sha256"] = (
        asset.candidate.skin.source_sha256
    )
    collection["n3.unresolved.optional_environment_textures"] = json.dumps(
        asset.candidate.optional_unresolved_textures,
        separators=(",", ":"),
    )

    image_cache: dict[str, bpy.types.Image] = {}
    materials = tuple(
        _create_package_material(
            asset_name=asset.candidate.name,
            texture_path=asset.package_pair.texture_path,
            textures=asset.textures,
            skin_pass=skin_pass,
            source=(
                record.materials[0] if record.materials else None
            ),
            pass_index=pass_index,
            image_cache=image_cache,
            warnings=warnings,
        )
        for pass_index, (skin_pass, record) in enumerate(
            zip(
                asset.candidate.skin.passes,
                asset.model.records,
                strict=True,
            )
        )
    )
    armature, source_rest_matrices = _create_armature(
        context,
        asset,
        collection,
        scale,
    )
    meshes = []
    for record_index, (record, material, skin_pass) in enumerate(
        zip(
            asset.model.records,
            materials,
            asset.candidate.skin.passes,
            strict=True,
        )
    ):
        obj = _create_mesh_object(
            record,
            collection,
            scale,
            material,
            warnings,
        )
        _add_skinning(obj, record, armature)
        obj["n3.record.index"] = record_index
        obj["n3.skin.pass.effect"] = skin_pass.effect
        obj["n3.skin.pass.assignment"] = "record-order-observed-v1"
        meshes.append(obj)

    if mode == "REPRESENTATIVE":
        actions = tuple(
            _create_action(
                asset,
                armature,
                representative.clip_index,
                scale,
                source_rest_matrices,
                selection_mode=mode,
                representative=representative,
            )
            for representative in representatives
        )
    else:
        actions = tuple(
            _create_action(
                asset,
                armature,
                clip_index,
                scale,
                source_rest_matrices,
                selection_mode=mode,
            )
            for clip_index in clip_indices
        )

    if actions:
        armature.animation_data.action = actions[0]
        # Only extend the range: the scene may already hold the user's work.
        scene = context.scene
        scene.frame_start = min(scene.frame_start, 1)
        scene.frame_end = max(
            scene.frame_end,
            int(actions[0]["n3.animation.frame_count"]),
        )
        scene.frame_set(scene.frame_current)

    return CharacterImportResult(
        collection=collection,
        armature=armature,
        meshes=tuple(meshes),
        materials=materials,
        actions=actions,
        representative_clips=representatives,
        warnings=tuple(warnings),
    )
