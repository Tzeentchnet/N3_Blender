from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import traceback
from types import SimpleNamespace


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import bpy
from mathutils import Matrix, Vector

from n3_blender.animation import AnimationBone, BoneTrack
from n3_blender.blender_camera import import_camera_package
from n3_blender.blender_import import import_bm
from n3_blender.blender_level import import_level_package
from n3_blender.blender_navigation import import_navigation_package
from n3_blender.blender_resource import import_static_resource_package
from n3_blender.blender_terrain import import_bsmap_terrain_package
from n3_blender.blender_character import (
    _add_skinning,
    _local_source_matrix,
    _rebase_source_pose,
    import_character_package,
)
from n3_blender.character import load_character_asset
from n3_blender.blender_skin import import_skin
from n3_blender.errors import N3FormatError
from n3_blender.model import BM_FORMAT_PROFILE
from n3_blender.registration import register, unregister
from tests.fixtures import (
    make_36t,
    make_36t_dxt3,
    make_36t_raw,
    make_36t_rgba8,
    make_36t_volume_rgba8,
    make_ba,
    make_bm,
    make_bsmap,
    make_bsmap_placement,
    make_camera,
    make_camera_state,
    make_deformation_packages,
    make_navigation,
    make_pak,
    make_prop_attributes,
    make_record,
    make_skin,
    make_skin_catalog,
)
from tools import deformation_matrix as deformation


_DEFORMATION_BASIS = (
    (0.01, 0.0, 0.0, 0.0),
    (0.0, 0.0, -0.01, 0.0),
    (0.0, 0.01, 0.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
)
_FORWARD_FRAMES = (0, 2, 1, 4, 3, 2, 0)
_REVERSE_FRAMES = (4, 1, 3, 0, 2, 4, 1)


def _matrix_rows(value) -> tuple[tuple[float, ...], ...]:
    return tuple(tuple(float(component) for component in row) for row in value)


def _assert_components_close(
    actual, expected, label: str, tolerance: float = 3e-5
) -> None:
    actual_values = tuple(float(value) for value in actual)
    expected_values = tuple(float(value) for value in expected)
    assert len(actual_values) == len(expected_values), (
        label, len(actual_values), len(expected_values)
    )
    assert all(
        math.isfinite(value) for value in (*actual_values, *expected_values)
    ), (
        f"{label}: non-finite comparison values"
    )
    errors = tuple(
        abs(a - b) for a, b in zip(actual_values, expected_values, strict=True)
    )
    error = max(errors, default=0.0)
    assert math.isfinite(error) and error <= tolerance, (
        f"{label}: maximum component error {error:.9g} exceeds {tolerance:.9g}; "
        f"actual={actual_values!r}, expected={expected_values!r}"
    )


def _assert_matrix_close(actual, expected, label: str) -> None:
    _assert_components_close(
        (value for row in actual for value in row),
        (value for row in expected for value in row),
        label,
    )


def _sample_deformation(
    asset, armature, meshes, clip_index: int, frame: int, label: str
):
    """Compare evaluated Blender data to the independent source-space oracle."""
    bpy.context.scene.frame_set(frame + 1)
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated_armature = armature.evaluated_get(depsgraph)
    animation = asset.animation
    source_poses = deformation.source_pose(animation, clip_index, frame)
    basis_inverse = deformation.inverse(_DEFORMATION_BASIS)
    source_object = (*asset.model.records[0].transform, (0.0, 0.0, 0.0, 1.0))
    expected_object = deformation.multiply(
        deformation.multiply(_DEFORMATION_BASIS, source_object), basis_inverse
    )
    _assert_matrix_close(
        evaluated_armature.matrix_world,
        expected_object,
        f"{label} armature object transform",
    )
    snapshot = []
    for bone, source_pose in zip(animation.bones, source_poses, strict=True):
        source_rest = deformation.inverse(bone.inverse_bind_matrix)
        expected_rest = deformation.multiply(
            deformation.multiply(_DEFORMATION_BASIS, deformation.transpose(source_rest)),
            basis_inverse,
        )
        target_rest = _matrix_rows(armature.data.bones[bone.name].matrix_local)
        # The rebase must use Blender's actual edit-bone rest matrix.
        _assert_components_close(
            (target_rest[index][3] for index in range(3)),
            (expected_rest[index][3] for index in range(3)),
            f"{label} {bone.name} bind head",
        )
        deformation.inverse(target_rest)
        expected_pose = deformation.rebase_target_pose(
            source_pose, source_rest, target_rest, _DEFORMATION_BASIS
        )
        actual_pose = evaluated_armature.pose.bones[bone.name].matrix
        _assert_matrix_close(actual_pose, expected_pose, f"{label} {bone.name} pose")
        _assert_matrix_close(
            evaluated_armature.matrix_world @ actual_pose,
            deformation.multiply(expected_object, expected_pose),
            f"{label} {bone.name} world pose",
        )
        snapshot.extend(float(value) for row in actual_pose for value in row)

    vertices = deformation.prepare_vertices(asset.model, animation)
    deformed = deformation.skin_vertices(
        vertices, deformation.deformation_matrices(animation, source_poses)
    )
    world_basis = deformation.transpose(
        deformation.multiply(expected_object, _DEFORMATION_BASIS)
    )
    local_basis = deformation.transpose(_DEFORMATION_BASIS)
    vertex_offset = 0
    assert len(meshes) == len(asset.model.records), label
    for obj, record in zip(meshes, asset.model.records, strict=True):
        evaluated_obj = obj.evaluated_get(depsgraph)
        _assert_matrix_close(
            evaluated_obj.matrix_world,
            expected_object,
            f"{label} {record.name} object transform",
        )
        modifiers = tuple(
            modifier for modifier in obj.modifiers if modifier.type == "ARMATURE"
        )
        assert len(modifiers) == 1 and modifiers[0].object is armature, label
        evaluated_mesh = evaluated_obj.to_mesh()
        try:
            assert len(evaluated_mesh.vertices) == len(record.positions), label
            for index, vertex in enumerate(evaluated_mesh.vertices):
                source_position = deformed[vertex_offset + index]
                expected_local = deformation.transform_point_row(source_position, local_basis)
                expected_world = deformation.transform_point_row(source_position, world_basis)
                actual_local = tuple(vertex.co)
                actual_world = tuple(evaluated_obj.matrix_world @ vertex.co)
                _assert_components_close(
                    actual_local,
                    expected_local,
                    f"{label} {record.name} vertex {index} local",
                )
                _assert_components_close(
                    actual_world,
                    expected_world,
                    f"{label} {record.name} vertex {index} world",
                )
                snapshot.extend(actual_local)
                snapshot.extend(actual_world)
        finally:
            evaluated_obj.to_mesh_clear()
        vertex_offset += len(record.positions)
    assert vertex_offset == len(deformed), label
    return tuple(snapshot)


def _sample_action(asset, armature, meshes, action, frames, label: str):
    clip_index = action["n3.animation.clip_index"]
    armature.animation_data.action = action
    samples = {}
    for frame in frames:
        sample = _sample_deformation(
            asset,
            armature,
            meshes,
            clip_index,
            frame,
            f"{label} clip {clip_index} frame {frame}",
        )
        if frame in samples:
            _assert_components_close(
                sample, samples[frame], f"{label} repeated frame {frame}", 1e-6
            )
        samples[frame] = sample
    assert set(samples) == set(range(asset.animation.clips[clip_index].frame_count)), label
    return samples


def _assert_sample_sets_close(actual, expected, label: str) -> None:
    assert actual.keys() == expected.keys(), label
    for frame in expected:
        _assert_components_close(
            actual[frame], expected[frame], f"{label} frame {frame}", 1e-6
        )


def _assert_palette_binding(asset, armature, meshes) -> None:
    actual_bones = tuple(bone.name for bone in armature.data.bones)
    assert actual_bones == tuple(bone.name for bone in asset.animation.bones)
    names_by_casefold = {name.casefold(): name for name in actual_bones}
    assert len(names_by_casefold) == len(actual_bones)
    for obj, record in zip(meshes, asset.model.records, strict=True):
        assert tuple(group.name for group in obj.vertex_groups) == tuple(
            names_by_casefold[name.casefold()] for name in record.bone_palette
        )
        assert json.loads(obj["n3.skin.palette"]) == list(record.bone_palette)


def _assert_ambiguous_skinning_fails() -> None:
    assert bpy.context.mode == "OBJECT"
    previous_active = bpy.context.view_layer.objects.active
    previous_selection = tuple(bpy.context.selected_objects)
    armature_data = bpy.data.armatures.new("Synthetic Ambiguous Armature")
    armature = bpy.data.objects.new("Synthetic Ambiguous Armature", armature_data)
    mesh_data = bpy.data.meshes.new("Synthetic Ambiguous Mesh")
    mesh = bpy.data.objects.new("Synthetic Ambiguous Mesh", mesh_data)
    bpy.context.collection.objects.link(armature)
    bpy.context.collection.objects.link(mesh)
    try:
        for selected in previous_selection:
            selected.select_set(False)
        armature.select_set(True)
        bpy.context.view_layer.objects.active = armature
        bpy.ops.object.mode_set(mode="EDIT")
        for index, name in enumerate(("B_ROOT", "b_root")):
            bone = armature_data.edit_bones.new(name)
            bone.head = (float(index), 0.0, 0.0)
            bone.tail = (float(index), 1.0, 0.0)
        bpy.ops.object.mode_set(mode="OBJECT")
        assert {bone.name for bone in armature_data.bones} == {"B_ROOT", "b_root"}
        record = SimpleNamespace(bone_palette=("B_ROOT",), skin_influences=())
        try:
            _add_skinning(mesh, record, armature)
        except N3FormatError as error:
            assert "ambiguous case-insensitive bone names" in str(error), error
        else:
            raise AssertionError("Ambiguous armature bones were silently accepted")
        assert len(mesh.vertex_groups) == 0
        assert len(mesh.modifiers) == 0
    finally:
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.data.objects.remove(mesh, do_unlink=True)
        bpy.data.objects.remove(armature, do_unlink=True)
        bpy.data.meshes.remove(mesh_data)
        bpy.data.armatures.remove(armature_data)
        for selected in previous_selection:
            selected.select_set(True)
        bpy.context.view_layer.objects.active = previous_active


def _deformation_smoke(folder: Path):
    _assert_ambiguous_skinning_fails()
    resource_data, texture_data = make_deformation_packages()
    resource_path = folder / "synthetic_deformation_char_res.pak"
    resource_path.write_bytes(resource_data)
    (folder / "synthetic_deformation_char_tex.pak").write_bytes(texture_data)
    try:
        import_character_package(bpy.context, resource_path, animation_mode="UNSUPPORTED")
    except ValueError as error:
        assert "Unsupported animation import mode" in str(error), error
    else:
        raise AssertionError("Unsupported animation import mode was silently accepted")

    persistence = []
    for name in ("Cast1", "Cast2", "Cast3"):
        asset = load_character_asset(resource_path, candidate_name=name.swapcase())
        assert asset.candidate.animation_entry.name == "CAST.Ba"
        assert asset.candidate.animation_linkage == "stripped-numeric-model-stem"
        if name == "Cast3":
            assert asset.model.records[0].bone_palette == (
                "b_side", "B_hand", "b_root", "b_Arm",
            )
            bone_names = {bone.name for bone in asset.animation.bones}
            assert any(
                palette_name not in bone_names
                for palette_name in asset.model.records[0].bone_palette
            )
        mixed = import_character_package(
            bpy.context,
            resource_path,
            candidate_name=name.swapcase(),
            animation_mode="ALL",
        )
        cold_a = import_character_package(
            bpy.context,
            resource_path,
            candidate_name=name,
            animation_mode="SELECTED",
            clip_selection="0",
        )
        cold_b = import_character_package(
            bpy.context,
            resource_path,
            candidate_name=name,
            animation_mode="SELECTED",
            clip_selection="1",
        )
        assert not mixed.warnings and not cold_a.warnings and not cold_b.warnings, name
        assert tuple(action["n3.animation.clip_index"] for action in mixed.actions) == (0, 1, 2)
        assert tuple(action["n3.animation.clip_index"] for action in cold_a.actions) == (0,)
        assert tuple(action["n3.animation.clip_index"] for action in cold_b.actions) == (1,)
        _assert_palette_binding(asset, mixed.armature, mixed.meshes)

        def sample(result, action_index, frames, phase):
            return _sample_action(
                asset,
                result.armature,
                result.meshes,
                result.actions[action_index],
                frames,
                f"{name} {phase}",
            )

        a = sample(cold_a, 0, _FORWARD_FRAMES, "cold A")
        b = sample(cold_b, 0, _REVERSE_FRAMES, "cold B")
        a_first = sample(mixed, 0, _REVERSE_FRAMES, "A")
        b_after_a = sample(mixed, 1, _FORWARD_FRAMES, "A->B")
        a_after_b = sample(mixed, 0, _FORWARD_FRAMES, "A->B->A")
        c = sample(mixed, 2, _REVERSE_FRAMES, "C")
        a_after_c = sample(mixed, 0, _REVERSE_FRAMES, "A->C->A")
        _assert_sample_sets_close(a_first, a, f"{name} cold A versus A")
        _assert_sample_sets_close(b_after_a, b, f"{name} cold B versus A->B")
        _assert_sample_sets_close(a_after_b, a, f"{name} cold A versus A->B->A")
        _assert_sample_sets_close(a_after_c, a, f"{name} cold A versus A->C->A")
        assert max(
            abs(left - right) for left, right in zip(a[2], b[2], strict=True)
        ) > 1e-3, name
        assert max(
            abs(left - right) for left, right in zip(a[2], c[2], strict=True)
        ) > 1e-3, name
        persistence.append(
            (
                asset,
                mixed.armature.name,
                tuple(obj.name for obj in mixed.meshes),
                tuple(action.name for action in mixed.actions),
                a,
                b,
            )
        )

    assert len({item[0].animation.source_sha256 for item in persistence}) == 1
    assert len({item[0].model.source_sha256 for item in persistence}) == 3
    print("Synthetic deformation Action switching and repeat-order checks passed")
    return persistence


def _check_deformation_persistence(persistence) -> None:
    for asset, armature_name, mesh_names, action_names, cold_a, cold_b in persistence:
        armature = bpy.data.objects[armature_name]
        meshes = tuple(bpy.data.objects[name] for name in mesh_names)
        actions = tuple(bpy.data.actions[name] for name in action_names)
        assert armature.animation_data.action.name == action_names[0], armature_name
        assert all(action.use_fake_user for action in actions), action_names
        _assert_palette_binding(asset, armature, meshes)
        a = _sample_action(
            asset, armature, meshes, actions[0], _FORWARD_FRAMES,
            f"{armature_name} reopened A",
        )
        b = _sample_action(
            asset, armature, meshes, actions[1], _REVERSE_FRAMES,
            f"{armature_name} reopened A->B",
        )
        again = _sample_action(
            asset, armature, meshes, actions[0], _REVERSE_FRAMES,
            f"{armature_name} reopened A->B->A",
        )
        _assert_sample_sets_close(a, cold_a, f"{armature_name} reopened A")
        _assert_sample_sets_close(b, cold_b, f"{armature_name} reopened B")
        _assert_sample_sets_close(again, cold_a, f"{armature_name} reopened A->B->A")

    print("Synthetic deformation save/reopen checks passed")


def main() -> None:
    profile_root_value = os.environ.get("N3_BLENDER_TEST_PROFILE")
    assert profile_root_value, "Blender smoke test requires an isolated profile"
    profile_root = Path(profile_root_value).resolve()
    for resource_type in ("CONFIG", "SCRIPTS", "DATAFILES"):
        resource_path = Path(
            bpy.utils.user_resource(resource_type)
        ).resolve()
        assert resource_path.is_relative_to(profile_root), (
            resource_type,
            resource_path,
            profile_root,
        )

    expected_local = Matrix(
        (
            (0.0, 0.0, 1.0, 0.0),
            (0.0, 1.0, 0.0, 0.0),
            (-1.0, 0.0, 0.0, 0.0),
            (1.0, 2.0, 3.0, 1.0),
        )
    )
    synthetic_bone = AnimationBone(
        index=0,
        name="Quaternion Orientation",
        parent_index=None,
        inverse_bind_matrix=tuple(
            tuple(row) for row in Matrix.Identity(4)
        ),
        rest_matrix=tuple(tuple(row) for row in expected_local),
        local_rest_matrix=tuple(
            tuple(row) for row in expected_local
        ),
        default_translation=(1.0, 2.0, 3.0),
        default_rotation_xyzw=(
            0.0,
            -(0.5**0.5),
            0.0,
            0.5**0.5,
        ),
        default_scale=(1.0, 1.0, 1.0),
        bind_metadata=(0.0,) * 30,
        opaque_name_field=b"",
    )
    synthetic_track = BoneTrack(
        bone_index=0,
        translation_keys=(),
        rotation_keys=(),
        scale_keys=(),
    )
    reconstructed_local = _local_source_matrix(
        synthetic_bone,
        synthetic_track,
        0,
    )
    assert max(
        abs(
            reconstructed_local[row][column]
            - expected_local[row][column]
        )
        for row in range(4)
        for column in range(4)
    ) < 1e-6
    source_rest = Matrix.Rotation(0.75, 4, "X")
    source_rest.translation = (1.0, 2.0, 3.0)
    source_pose = Matrix.Rotation(-0.4, 4, "Z") @ source_rest
    blender_rest = Matrix.Rotation(1.1, 4, "Y")
    blender_rest.translation = (-2.0, 4.0, 1.0)
    rebased_rest = _rebase_source_pose(
        source_rest,
        source_rest,
        blender_rest,
    )
    rebased_pose = _rebase_source_pose(
        source_pose,
        source_rest,
        blender_rest,
    )
    assert max(
        abs(
            rebased_rest[row][column]
            - blender_rest[row][column]
        )
        for row in range(4)
        for column in range(4)
    ) < 1e-6
    assert max(
        abs(
            (
                rebased_pose @ blender_rest.inverted()
            )[row][column]
            - (
                source_pose @ source_rest.inverted()
            )[row][column]
        )
        for row in range(4)
        for column in range(4)
    ) < 1e-6

    positions = [
        (-1.0, 0.0, 0.0),
        (1.0, 0.0, 0.0),
        (-1.0, 1.0, 0.0),
        (1.0, 1.0, 0.0),
    ]
    record = make_record(
        name="Smoke Mesh",
        positions=positions,
        indices=[0, 1, 2, 2, 1, 3],
        texture="test.dds",
    )
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary) / "data" / "Prop"
        folder.mkdir(parents=True)
        model_path = folder / "smoke.bm"
        model_data = make_bm([record])
        model_path.write_bytes(model_data)
        (folder / "test.36t").write_bytes(make_36t())

        result = import_bm(bpy.context, model_path)
        assert not result.warnings, result.warnings
        assert len(result.objects) == 1
        obj = result.objects[0]
        assert len(obj.data.vertices) == 4
        assert len(obj.data.polygons) == 2
        assert len(obj.data.uv_layers) == 1
        assert len(obj.data.materials) == 1
        assert obj.data.materials[0].node_tree is not None
        assert obj["n3.source.path"] == "data/Prop/smoke.bm"
        assert obj["n3.source.sha256"] == hashlib.sha256(
            model_data
        ).hexdigest()
        assert obj["n3.format.profile"] == BM_FORMAT_PROFILE
        image = bpy.data.images.get("test")
        assert image is not None
        assert image["n3.source.path"] == "data/Prop/test.36t"

        volume_model_path = folder / "volume.bm"
        volume_model_path.write_bytes(
            make_bm(
                [
                    make_record(
                        name="Volume Preview",
                        positions=positions,
                        indices=[0, 1, 2, 2, 1, 3],
                        texture="volume.dds",
                    )
                ]
            )
        )
        (folder / "volume.36t").write_bytes(
            make_36t_volume_rgba8()
        )
        volume_result = import_bm(bpy.context, volume_model_path)
        assert not volume_result.warnings, volume_result.warnings
        volume_image = bpy.data.images.get("volume")
        assert volume_image is not None
        assert volume_image["n3.texture.dimension"] == 2
        assert volume_image["n3.texture.depth"] == 2
        assert (
            volume_image["n3.texture.preview_layer"]
            == "volume-slice-0"
        )

        compact_path = folder / "compact.bm"
        compact_path.write_bytes(
            make_bm(
                [
                    make_record(
                        name="Compact Mesh",
                        positions=positions,
                        indices=[0, 1, 2, 2, 1, 3],
                        format7_stream=True,
                        header_size=0x18,
                    )
                ],
                header_size=0x14,
            )
        )
        compact_result = import_bm(
            bpy.context,
            compact_path,
            load_textures=False,
        )
        assert any(
            "no verified transform" in warning
            for warning in compact_result.warnings
        )
        assert not compact_result.objects[0]["n3.record.has_transform"]
        assert compact_result.objects[0]["n3.record.header_size"] == 0x18

        skin_model_path = folder / "skin_target.bm"
        skin_model_path.write_bytes(model_data)
        skin_texture_path = folder / "skin_target.36t"
        skin_texture_path.write_bytes(make_36t())
        (folder / "Diffuse.fx").write_bytes(b"")
        (folder / "Specular.fx").write_bytes(b"")
        skin_path = folder / "skin_target.skin"
        skin_path.write_bytes(
            make_skin(
                model="skin_target.bm",
                textures=("skin_target.dds",),
                pass_tail_references=(
                    "Specular.fx",
                    "skin_target.dds",
                ),
                pass_tail_parameters=(
                    ("SpecularPower", 0x1B, (8.0,)),
                ),
            )
        )
        skin_result = import_skin(bpy.context, skin_path)
        assert not skin_result.warnings, skin_result.warnings
        assert len(skin_result.objects) == 1
        assert (
            skin_result.collection["n3.skin.source.path"]
            == "data/Prop/skin_target.skin"
        )
        assert skin_result.objects[0]["n3.skin.version"] == 0x1004
        assert skin_result.collection[
            "n3.skin.pass_metadata_assigned"
        ]
        skin_material = skin_result.objects[0].data.materials[0]
        assert skin_material["n3.skin.effect"] == "Diffuse.fx"
        assert (
            skin_material["n3.skin.pass_assignment"]
            == "record-order-observed-v1"
        )
        assert (
            skin_result.objects[0]["n3.skin.pass.effect"]
            == "Diffuse.fx"
        )
        assert json.loads(
            skin_result.objects[0][
                "n3.skin.pass.tail_parameters"
            ]
        )[0]["name"] == "SpecularPower"

        multipass_model_path = folder / "multipass.bm"
        multipass_model_path.write_bytes(
            make_bm(
                [
                    make_record(
                        name="Pass Zero",
                        positions=positions,
                        indices=[0, 1, 2, 2, 1, 3],
                    ),
                    make_record(
                        name="Pass One",
                        positions=positions,
                        indices=[0, 1, 2, 2, 1, 3],
                    ),
                ]
            )
        )
        multipass_skin_path = folder / "multipass.skin"
        multipass_skin_path.write_bytes(
            make_skin(
                model="multipass.bm",
                material_passes=(
                    ("Diffuse.fx", ()),
                    ("Specular.fx", ()),
                ),
            )
        )
        multipass_result = import_skin(
            bpy.context,
            multipass_skin_path,
        )
        assert not multipass_result.warnings, multipass_result.warnings
        assert len(multipass_result.objects) == 2
        assert (
            multipass_result.objects[0]["n3.skin.pass.effect"]
            == "Diffuse.fx"
        )
        assert (
            multipass_result.objects[1]["n3.skin.pass.effect"]
            == "Specular.fx"
        )
        assert (
            multipass_result.objects[1].data.materials[0][
                "n3.skin.pass_assignment"
            ]
            == "record-order-observed-v1"
        )

        static_record = make_record(
            name="Packaged Static Mesh",
            positions=positions,
            indices=[0, 1, 2, 2, 1, 3],
            texture="crate.dds",
        )
        navigation_data = make_navigation(
            (
                (
                    (
                        (0.0, 0.0, 0.0),
                        (100.0, 50.0, 0.0),
                        (0.0, 150.0, 100.0),
                    ),
                    0,
                    (1, None, None),
                ),
                (
                    (
                        (100.0, 50.0, 0.0),
                        (100.0, 200.0, 100.0),
                        (0.0, 150.0, 100.0),
                    ),
                    1,
                    (None, 0, None),
                ),
            )
        )
        static_resource_path = folder / "map_res.pak"
        static_resource_path.write_bytes(
            make_pak(
                (
                    (
                        "MAP.BSMAP",
                        make_bsmap(
                            heights=(
                                0,
                                100,
                                200,
                                300,
                                400,
                                500,
                                600,
                                700,
                                0xFFFF,
                            ),
                            textures=(
                                "TILE_AB_00.DDS",
                                "TILE_AB_01.DDS",
                                "TILE_AB_02.DDS",
                                "TILE_AB_03.DDS",
                                "TILE_AB_04.DDS",
                                "MAP.DDS",
                            ),
                            vertex_colors=(
                                0x00FF0000,
                                0x0000FF00,
                                0x000000FF,
                                0x00FFFFFF,
                                0x00808080,
                                0x00402010,
                                0x00A0B0C0,
                                0xFFFFFFFF,
                                0x00112233,
                            ),
                            vertex_auxiliary=tuple(range(9)),
                            fine_flags=bytes((
                                0,
                                1,
                                2,
                                4,
                                8,
                                16,
                                2,
                                0,
                                0,
                                1,
                                2,
                                4,
                                8,
                                16,
                                2,
                                0,
                            )),
                            fine_auxiliary=bytes(range(16)),
                            active_skin_ids=(100, 101),
                            placement_records=(
                                make_bsmap_placement(
                                    instance_id=10,
                                    skin_id=100,
                                    position=(100.0, 150.0, 100.0),
                                    packed_yaw=64,
                                ),
                                make_bsmap_placement(
                                    instance_id=11,
                                    skin_id=101,
                                    position=(100.0, 0.0, 100.0),
                                    source_y_bits=0x4F000000,
                                ),
                            ),
                            placement_tail=b"opaque-placement-tail",
                        ),
                    ),
                    ("MAP.NAV", navigation_data),
                    (
                        "DEFAULT.CAM",
                        make_camera(
                            states=(
                                make_camera_state(
                                    eye=(0.0, 1000.0, 0.0),
                                    target=(0.0, 0.0, 0.0),
                                ),
                            ),
                        ),
                    ),
                    ("DEFAULT_.CAM", make_camera(empty=True)),
                    (
                        "USER_MAP.CAM",
                        make_camera(
                            states=(
                                make_camera_state(),
                                make_camera_state(
                                    eye=(1000.0, 2000.0, 3000.0),
                                    target=(1100.0, 2200.0, 3300.0),
                                    field_of_view=0.665,
                                ),
                            ),
                            prefix=b"camera-prefix",
                            separator=b"\0\0\0\4",
                            tail=b"camera-tail",
                        ),
                    ),
                    (
                        "SKINLIST.DAT",
                        make_skin_catalog(
                            (
                                (100, "Crate.SKIN"),
                                (101, "Missing.SKIN"),
                            )
                        ),
                    ),
                    (
                        "PROPATTR.BSATTR",
                        make_prop_attributes(
                            (
                                (
                                    "Crate.SKIN",
                                    (1, 1, 1, 1),
                                    0,
                                    bytes((
                                        0,
                                        1,
                                        0,
                                        1,
                                        2,
                                        1,
                                        0,
                                        1,
                                        0,
                                    )),
                                ),
                            )
                        ),
                    ),
                    ("Crate.BM", make_bm([static_record])),
                    (
                        "Crate.SKIN",
                        make_skin(
                            model="crate.bm",
                            textures=("crate.dds",),
                        ),
                    ),
                    ("Crate_CL.BM", make_bm([static_record])),
                )
            )
        )
        (folder / "map_tex.pak").write_bytes(
            make_pak(
                (
                    ("crate.36t", make_36t_raw()),
                    *(
                        (
                            f"TILE_AB_{index:02d}.36T",
                            make_36t_dxt3(),
                        )
                        for index in range(5)
                    ),
                    ("MAP.36T", make_36t_rgba8(size=4)),
                )
            )
        )
        static_result = import_static_resource_package(
            bpy.context,
            static_resource_path,
        )
        assert not static_result.warnings, static_result.warnings
        assert len(static_result.asset_collections) == 1
        assert len(static_result.objects) == 1
        assert len(static_result.materials) == 1
        assert (
            static_result.collection[
                "n3.resource.placement_profile"
            ]
            == "unplaced-model-library-v1"
        )
        assert not static_result.collection[
            "n3.resource.semantic_placement_applied"
        ]
        assert json.loads(
            static_result.collection[
                "n3.package.unpaired_models"
            ]
        )[0]["name"] == "Crate_CL.BM"
        assert json.loads(
            static_result.collection[
                "n3.package.opaque_members"
            ]
        )[0]["name"] == "MAP.BSMAP"
        assert (
            static_result.objects[0]["n3.package.resource_member"]
            == "Crate.BM"
        )
        static_image = bpy.data.images.get("Crate_crate")
        assert static_image is not None
        assert static_image["n3.source.member"] == "crate.36t"

        terrain_result = import_bsmap_terrain_package(
            bpy.context,
            static_resource_path,
            apply_vertex_colors=True,
        )
        assert len(terrain_result.object.data.vertices) == 9
        assert terrain_result.face_count == 3
        assert len(terrain_result.object.data.polygons) == 3
        assert (
            terrain_result.object["n3.terrain.height_semantics"]
            == "u16be-grid-placement-correlated-v1"
        )
        assert terrain_result.object[
            "n3.terrain.missing_height_count"
        ] == 1
        assert (
            terrain_result.object.data.attributes.get(
                "n3_source_height"
            )
            is not None
        )
        assert (
            terrain_result.object.data.attributes.get(
                "n3_height_valid"
            )
            is not None
        )
        vertex_color = terrain_result.object.data.color_attributes.get(
            "N3 Section 2 Vertex Color"
        )
        assert vertex_color is not None
        assert tuple(vertex_color.data[0].color) == (
            1.0,
            0.0,
            0.0,
            1.0,
        )
        assert (
            terrain_result.object.data.attributes.get(
                "n3_section_2_high_byte"
            )
            is not None
        )
        assert tuple(
            tuple(vertex.co)
            for vertex in terrain_result.object.data.vertices[:2]
        ) == (
            (0.0, 0.0, 0.0),
            (2.0, 0.0, 1.0),
        )
        assert tuple(
            layer.name for layer in terrain_result.object.data.uv_layers
        ) == (
            "N3 Terrain Global",
            "N3 Terrain Detail",
        )
        assert len(terrain_result.detail_images) == 5
        assert all(
            image.source == "FILE"
            and image.packed_file is not None
            and image.alpha_mode == "CHANNEL_PACKED"
            for image in terrain_result.detail_images
        )
        assert terrain_result.control_image.source == "FILE"
        assert terrain_result.control_image.packed_file is not None
        assert (
            terrain_result.control_image.alpha_mode
            == "CHANNEL_PACKED"
        )
        assert (
            terrain_result.control_image.colorspace_settings.name
            == "Non-Color"
        )
        assert terrain_result.material[
            "n3.terrain.texture_blending_applied"
        ]
        assert (
            terrain_result.material[
                "n3.terrain.control_dominant_match_ratio"
            ]
            >= 0.85
        )
        assert terrain_result.material.node_tree.nodes.get(
            "N3 RGBA Control"
        ) is not None
        assert terrain_result.material.node_tree.nodes.get(
            "N3 Section 2 Vertex Color Multiply"
        ) is not None
        assert len(terrain_result.auxiliary_images) == 4
        assert all(
            image.source == "FILE"
            and image.packed_file is not None
            and image.use_fake_user
            and image.alpha_mode == "CHANNEL_PACKED"
            and image.colorspace_settings.name == "Non-Color"
            for image in terrain_result.auxiliary_images
        )
        assert tuple(
            image["n3.terrain.section"]
            for image in terrain_result.auxiliary_images
        ) == (2, 3, 6, 19)
        assert any(
            "blend equation" in warning
            for warning in terrain_result.warnings
        )

        navigation_result = import_navigation_package(
            bpy.context,
            static_resource_path,
        )
        assert len(navigation_result.mesh.vertices) == 4
        assert len(navigation_result.mesh.polygons) == 2
        assert navigation_result.object.display_type == "WIRE"
        assert navigation_result.object.hide_render
        assert abs(navigation_result.object.location.z - 0.05) < 1e-6
        assert (
            navigation_result.mesh.attributes.get("n3_nav_flag")
            is not None
        )
        assert (
            navigation_result.mesh.attributes.get("n3_nav_neighbor_0")
            is not None
        )

        camera_result = import_camera_package(
            bpy.context,
            static_resource_path,
        )
        assert len(camera_result.member_collections) == 1
        assert len(camera_result.objects) == 2
        assert len(camera_result.cameras) == 2
        assert (
            camera_result.collection["n3.camera.member_selection"]
            == "user-members-only"
        )
        camera_object = camera_result.objects[0]
        assert tuple(camera_object.location) == (1.0, -3.0, 2.0)
        expected_camera_direction = Vector((3.0, -3.0, 3.0)).normalized()
        actual_camera_direction = (
            camera_object.rotation_quaternion @ Vector((0.0, 0.0, -1.0))
        ).normalized()
        assert actual_camera_direction.dot(expected_camera_direction) > (
            1.0 - 1e-6
        )
        assert abs(camera_object.data.angle - 0.505) < 1e-6
        assert camera_object.data.lens_unit == "FOV"
        assert camera_object["n3.camera.state_offset"] > 48
        assert camera_object["n3.camera.run_index"] == 0
        assert not camera_object["n3.camera.timing_assigned"]
        assert not camera_object["n3.camera.unassigned_scalars_applied"]
        assert len(camera_object["n3.camera.opaque_tail_sha256"]) == 64
        assert (
            len(
                camera_result.member_collections[0][
                    "n3.camera.opaque_ranges_manifest_sha256"
                ]
            )
            == 64
        )
        assert json.loads(
            camera_result.member_collections[0][
                "n3.camera.opaque_ranges"
            ]
        )
        all_camera_result = import_camera_package(
            bpy.context,
            static_resource_path,
            include_shared=True,
        )
        assert len(all_camera_result.member_collections) == 2
        assert len(all_camera_result.objects) == 3
        assert (
            all_camera_result.collection["n3.camera.member_selection"]
            == "all-cam-members"
        )

        level_result = import_level_package(
            bpy.context,
            static_resource_path,
            apply_vertex_colors=True,
        )
        assert len(level_result.instances) == 1
        assert len(level_result.markers) == 1
        assert len(level_result.navigation.mesh.polygons) == 2
        assert len(level_result.prop_attribute_images) == 1
        prop_attribute_image = level_result.prop_attribute_images[0]
        assert prop_attribute_image.source == "FILE"
        assert prop_attribute_image.packed_file is not None
        assert prop_attribute_image.use_fake_user
        assert (
            prop_attribute_image.colorspace_settings.name
            == "Non-Color"
        )
        assert not prop_attribute_image[
            "n3.prop_attribute.grid_runtime_semantics_assigned"
        ]
        assert (
            level_result.navigation.object[
                "n3.navigation.terrain_exact_match_ratio"
            ]
            == 1.0
        )
        assert (
            level_result.collection["n3.level.placement_count"]
            == 2
        )
        assert (
            level_result.collection[
                "n3.level.supported_placement_count"
            ]
            == 1
        )
        assert level_result.collection[
            "n3.level.vertex_color_preview_requested"
        ]
        assert level_result.terrain.material[
            "n3.terrain.vertex_color_preview_applied"
        ]
        level_instance = level_result.instances[0]
        assert level_instance.instance_type == "COLLECTION"
        assert level_instance.instance_collection is not None
        assert tuple(level_instance.location) == (1.0, -1.0, 1.5)
        assert abs(level_instance.rotation_euler.z - math.pi / 2) < 1e-6
        assert tuple(level_instance.scale) == (1.0, 1.0, 1.0)
        assert level_instance["n3.placement.skin_id"] == 100
        assert level_instance["n3.prop_attribute.available"]
        assert level_instance["n3.prop_attribute.grid_width"] == 3
        assert level_instance["n3.prop_attribute.grid_height"] == 3
        assert not level_instance["n3.prop_attribute.grid_applied"]
        assert (
            level_instance["n3.prop_attribute.diagnostic_image"]
            == prop_attribute_image.name
        )
        assert level_instance["n3.placement.inferred_yaw_applied"]
        assert level_instance["n3.placement.inferred_scale_applied"]
        level_marker = level_result.markers[0]
        assert level_marker.instance_type == "NONE"
        assert tuple(level_marker.location) == (1.0, -1.0, 2.0)
        assert level_marker["n3.placement.special_height"]
        assert not level_marker["n3.prop_attribute.available"]
        assert (
            level_marker["n3.placement.height_profile"]
            == "special-y-terrain-sampled-preview-v1"
        )
        assert any(
            "unsupported static assets" in warning
            for warning in level_result.warnings
        )

        character_record = make_record(
            name="Rigged Body",
            positions=positions,
            indices=[0, 1, 2, 2, 1, 3],
            texture="hero.dds",
            bone_palette=("B_ROOT",),
            bone_indices=[(0,)] * len(positions),
        )
        character_skin = make_skin(
            model="hero.bm",
            material_passes=(
                (
                    "Bump.fx",
                    (
                        "hero.dds",
                        "hero_spec.dds",
                        "hero_normal.dds",
                    ),
                ),
            ),
            parameter_name="SpecularPower",
            parameter_type=0x1B,
            parameter_values=(8.0,),
        )
        character_resource_path = folder / "test_char_res.pak"
        character_resource_path.write_bytes(
            make_pak(
                (
                    (
                        "Hero.BA",
                        make_ba(
                            frame_counts=(8, 8, 8),
                            include_child=True,
                        ),
                    ),
                    (
                        "Hero.BM",
                        make_bm([character_record], marker=2),
                    ),
                    ("Hero.SKIN", character_skin),
                )
            )
        )
        (folder / "test_char_tex.pak").write_bytes(
            make_pak(
                (
                    ("hero.36t", make_36t_raw()),
                    ("hero_spec.36t", make_36t_raw()),
                    ("hero_normal.36t", make_36t_raw()),
                )
            )
        )
        character_result = import_character_package(
            bpy.context,
            character_resource_path,
            representative_clip_indices=(0, 1, 2),
        )
        assert not character_result.warnings, character_result.warnings
        assert character_result.armature.type == "ARMATURE"
        assert len(character_result.armature.data.bones) == 2
        assert len(character_result.meshes) == 1
        character_mesh = character_result.meshes[0]
        assert tuple(
            group.name for group in character_mesh.vertex_groups
        ) == ("B_ROOT",)
        assert all(
            abs(
                sum(
                    membership.weight
                    for membership in vertex.groups
                )
                - 1.0
            )
            < 1e-6
            for vertex in character_mesh.data.vertices
        )
        armature_modifiers = [
            modifier
            for modifier in character_mesh.modifiers
            if modifier.type == "ARMATURE"
        ]
        assert len(armature_modifiers) == 1
        assert (
            armature_modifiers[0].object
            is character_result.armature
        )
        character_material = character_result.materials[0]
        assert (
            character_material["n3.material.preview_profile"]
            == "principled-evidence-v1"
        )
        assert (
            character_material.node_tree.nodes.get("N3 Normal Map")
            is not None
        )
        assert (
            character_material.node_tree.nodes.get(
                "N3 Specular Value"
            )
            is not None
        )
        assert (
            bpy.data.images["Hero_hero_normal"]
            .colorspace_settings.name
            == "Non-Color"
        )
        assert len(character_result.actions) == 3
        assert {
            action["n3.animation.clip_index"]
            for action in character_result.actions
        } == {0, 1, 2}
        assert all(
            action["n3.animation.frame_count"] == 8
            for action in character_result.actions
        )
        assert all(
            tuple(action.frame_range) == (1.0, 8.0)
            for action in character_result.actions
        )
        assert all(
            keyframe.interpolation == "LINEAR"
            for action in character_result.actions
            for layer in action.layers
            for strip in layer.strips
            for channelbag in strip.channelbags
            for fcurve in channelbag.fcurves
            for keyframe in fcurve.keyframe_points
        )
        assert all(
            action["n3.animation.selection_mode"] == "REPRESENTATIVE"
            for action in character_result.actions
        )
        selected_character_result = import_character_package(
            bpy.context,
            character_resource_path,
            candidate_name="Hero",
            animation_mode="SELECTED",
            clip_selection="2,0",
        )
        assert tuple(
            action["n3.animation.clip_index"]
            for action in selected_character_result.actions
        ) == (2, 0)
        assert tuple(
            action.name for action in selected_character_result.actions
        ) == ("Hero Clip_002", "Hero Clip_000")
        assert all(
            action["n3.animation.notify_markers_assigned"] is False
            for action in selected_character_result.actions
        )
        all_character_result = import_character_package(
            bpy.context,
            character_resource_path,
            candidate_name="Hero",
            animation_mode="ALL",
        )
        assert len(all_character_result.actions) == 3
        assert tuple(
            action["n3.animation.clip_index"]
            for action in all_character_result.actions
        ) == (0, 1, 2)
        character_result.armature.animation_data.action = (
            character_result.actions[0]
        )
        character_asset = load_character_asset(
            character_resource_path,
            candidate_name="Hero",
        )
        for source_frame in (0, 7):
            _sample_deformation(
                character_asset, character_result.armature, character_result.meshes,
                0, source_frame, f"Hero clip 0 frame {source_frame}",
            )
        bpy.context.scene.frame_set(1)
        first_pose = character_result.armature.pose.bones[
            "B_ROOT"
        ].matrix.copy()
        bpy.context.scene.frame_set(8)
        last_pose = character_result.armature.pose.bones[
            "B_ROOT"
        ].matrix.copy()
        assert any(
            abs(first_pose[row][column] - last_pose[row][column])
            > 1e-6
            for row in range(4)
            for column in range(4)
        )
        bpy.context.scene.frame_set(1)

        deformation_persistence = _deformation_smoke(folder)

        register()
        try:
            assert bpy.ops.import_scene.n3_bm.get_rna_type() is not None
            assert bpy.ops.import_scene.n3_skin.get_rna_type() is not None
            assert (
                bpy.ops.import_scene.n3_character_package.get_rna_type()
                is not None
            )
            assert (
                bpy.ops.import_scene.n3_static_resource_package.get_rna_type()
                is not None
            )
            assert (
                bpy.ops.import_scene.n3_bsmap_terrain_package.get_rna_type()
                is not None
            )
            assert (
                bpy.ops.import_scene.n3_level_package.get_rna_type()
                is not None
            )
            assert (
                bpy.ops.import_scene.n3_navigation_package.get_rna_type()
                is not None
            )
            assert (
                bpy.ops.import_scene.n3_camera_package.get_rna_type()
                is not None
            )
            static_operator_result = (
                bpy.ops.import_scene.n3_static_resource_package(
                    filepath=str(static_resource_path),
                )
            )
            assert static_operator_result == {
                "FINISHED"
            }, static_operator_result
            terrain_operator_result = (
                bpy.ops.import_scene.n3_bsmap_terrain_package(
                    filepath=str(static_resource_path),
                    apply_vertex_colors=True,
                )
            )
            assert terrain_operator_result == {
                "FINISHED"
            }, terrain_operator_result
            level_operator_result = (
                bpy.ops.import_scene.n3_level_package(
                    filepath=str(static_resource_path),
                    apply_vertex_colors=True,
                )
            )
            assert level_operator_result == {
                "FINISHED"
            }, level_operator_result
            navigation_operator_result = (
                bpy.ops.import_scene.n3_navigation_package(
                    filepath=str(static_resource_path),
                )
            )
            assert navigation_operator_result == {
                "FINISHED"
            }, navigation_operator_result
            camera_operator_result = (
                bpy.ops.import_scene.n3_camera_package(
                    filepath=str(static_resource_path),
                )
            )
            assert camera_operator_result == {
                "FINISHED"
            }, camera_operator_result
            operator_result = (
                bpy.ops.import_scene.n3_character_package(
                    filepath=str(character_resource_path),
                    candidate_name="Hero",
                    animation_mode="NONE",
                )
            )
            assert operator_result == {"FINISHED"}, operator_result
        finally:
            unregister()

        expected_static_pixel = tuple(static_image.pixels[:4])
        terrain_control_name = terrain_result.control_image.name
        terrain_auxiliary_names = tuple(
            image.name for image in terrain_result.auxiliary_images
        )
        prop_attribute_image_name = prop_attribute_image.name
        expected_auxiliary_pixels = {
            image.name: tuple(image.pixels[:4])
            for image in terrain_result.auxiliary_images
        }
        level_instance_name = level_instance.name
        level_marker_name = level_marker.name
        level_navigation_name = level_result.navigation.object.name
        camera_object_name = camera_object.name
        expected_control_pixel = tuple(
            terrain_result.control_image.pixels[:4]
        )
        assert static_image.source == "FILE"
        assert static_image.packed_file is not None
        saved_path = folder / "blender_smoke.blend"
        assert bpy.ops.wm.save_as_mainfile(filepath=str(saved_path)) == {"FINISHED"}
        (folder / "synthetic_deformation_char_res.pak").unlink()
        (folder / "synthetic_deformation_char_tex.pak").unlink()
        assert bpy.ops.wm.open_mainfile(filepath=str(saved_path)) == {"FINISHED"}
        persisted_image = bpy.data.images["Crate_crate"]
        assert persisted_image.source == "FILE"
        assert persisted_image.packed_file is not None
        assert max(
            abs(actual - expected)
            for actual, expected in zip(
                persisted_image.pixels[:4],
                expected_static_pixel,
                strict=True,
            )
        ) < 1e-6
        persisted_terrain = bpy.data.objects["MAP Terrain"]
        assert len(persisted_terrain.data.vertices) == 9
        assert len(persisted_terrain.data.polygons) == 3
        assert persisted_terrain[
            "n3.terrain.missing_height_count"
        ] == 1
        assert persisted_terrain[
            "n3.terrain.texture_blending_applied"
        ]
        persisted_control = bpy.data.images[terrain_control_name]
        assert persisted_control.packed_file is not None
        assert persisted_control.colorspace_settings.name == "Non-Color"
        assert max(
            abs(actual - expected)
            for actual, expected in zip(
                persisted_control.pixels[:4],
                expected_control_pixel,
                strict=True,
            )
        ) < 1e-6
        for name in terrain_auxiliary_names:
            persisted_auxiliary = bpy.data.images[name]
            assert persisted_auxiliary.packed_file is not None
            assert persisted_auxiliary.use_fake_user
            assert (
                persisted_auxiliary.colorspace_settings.name
                == "Non-Color"
            )
            assert not persisted_auxiliary[
                "n3.terrain.grid_runtime_semantics_assigned"
            ]
            assert max(
                abs(actual - expected)
                for actual, expected in zip(
                    persisted_auxiliary.pixels[:4],
                    expected_auxiliary_pixels[name],
                    strict=True,
                )
            ) < 1e-6
        persisted_instance = bpy.data.objects[level_instance_name]
        assert persisted_instance.instance_type == "COLLECTION"
        assert persisted_instance.instance_collection is not None
        assert persisted_instance["n3.placement.skin_name"] == "Crate.SKIN"
        persisted_marker = bpy.data.objects[level_marker_name]
        assert not persisted_marker["n3.placement.asset_supported"]
        assert persisted_marker["n3.placement.special_height"]
        assert not persisted_marker["n3.prop_attribute.available"]
        persisted_prop_attribute_image = bpy.data.images[
            prop_attribute_image_name
        ]
        assert persisted_prop_attribute_image.packed_file is not None
        assert persisted_prop_attribute_image.use_fake_user
        assert not persisted_prop_attribute_image[
            "n3.prop_attribute.grid_runtime_semantics_assigned"
        ]
        persisted_navigation = bpy.data.objects[level_navigation_name]
        assert len(persisted_navigation.data.polygons) == 2
        assert persisted_navigation.display_type == "WIRE"
        assert (
            persisted_navigation.data.attributes.get("n3_nav_neighbor_1")
            is not None
        )
        persisted_camera = bpy.data.objects[camera_object_name]
        assert persisted_camera.type == "CAMERA"
        assert persisted_camera.data.lens_unit == "FOV"
        assert abs(persisted_camera.data.angle - 0.505) < 1e-6
        assert persisted_camera["n3.camera.state_offset"] > 48
        assert len(
            persisted_camera["n3.camera.opaque_tail_sha256"]
        ) == 64
        persisted_camera_direction = (
            persisted_camera.rotation_quaternion
            @ Vector((0.0, 0.0, -1.0))
        ).normalized()
        assert persisted_camera_direction.dot(
            expected_camera_direction
        ) > (1.0 - 1e-6)
        _check_deformation_persistence(deformation_persistence)
    print("N3 Blender smoke test passed")


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        traceback.print_exc()
        raise SystemExit(1)
