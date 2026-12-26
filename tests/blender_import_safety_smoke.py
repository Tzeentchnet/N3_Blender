"""Check import privacy, failure cleanup, and rig usability."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import traceback
from types import SimpleNamespace


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import bpy
from mathutils import Matrix, Quaternion, Vector

from n3_blender.blender_camera import import_camera_package
from n3_blender.blender_character import (
    _SOURCE_BONE_TO_BLENDER,
    _action_fcurves,
    _source_matrix_to_blender,
    import_character_package,
)
from n3_blender.blender_import import (
    _data_collections,
    _diffuse_reference,
    import_bm,
)
from n3_blender.blender_level import import_level_package
from n3_blender.blender_navigation import import_navigation_package
from n3_blender.blender_resource import import_static_resource_package
from n3_blender.blender_terrain import import_bsmap_terrain_package
from n3_blender.character import load_character_asset
from n3_blender.errors import N3FormatError
from tests.fixtures import (
    make_36t_dxt3,
    make_36t_raw,
    make_36t_rgba8,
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


PRIVATE_FOLDER = "Private Person"
POSITIONS = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]


def _write_level(folder: Path) -> Path:
    model = make_bm(
        [
            make_record(
                name="Crate",
                positions=POSITIONS,
                indices=[0, 1, 2],
                texture="crate.dds",
            )
        ]
    )
    triangle = ((0.0, 0.0, 0.0), (100.0, 0.0, 0.0), (0.0, 0.0, 100.0))
    resource = folder / "map_res.pak"
    resource.write_bytes(
        make_pak(
            (
                (
                    "MAP.BSMAP",
                    make_bsmap(
                        textures=(
                            *(f"TILE_AB_{index:02d}.DDS" for index in range(5)),
                            "MAP.DDS",
                        ),
                        active_skin_ids=(0x80000001, 0xFFFFFFF0),
                        placement_records=(
                            make_bsmap_placement(
                                instance_id=0x80000000,
                                skin_id=0x80000001,
                                position=(100.0, 0.0, 100.0),
                            ),
                            make_bsmap_placement(
                                instance_id=11,
                                skin_id=0xFFFFFFF0,
                                position=(100.0, 0.0, 100.0),
                                parent_id=0x80000000,
                            ),
                        ),
                    ),
                ),
                ("MAP.NAV", make_navigation(((triangle, 0, (None,) * 3),))),
                ("USER_MAP.CAM", make_camera(states=(make_camera_state(),))),
                (
                    "SKINLIST.DAT",
                    make_skin_catalog(
                        ((0x80000001, "Crate.SKIN"), (0xFFFFFFF0, "Broken.SKIN"))
                    ),
                ),
                (
                    "PROPATTR.BSATTR",
                    make_prop_attributes(
                        (("Crate.SKIN", (0, 0, 0, 0), 0xFFFFFFFF, b"\0"),)
                    ),
                ),
                ("Crate.BM", model),
                (
                    "Crate.SKIN",
                    make_skin(model="crate.bm", textures=("crate.dds",)),
                ),
                ("Broken.BM", b"not a model"),
                (
                    "Broken.SKIN",
                    make_skin(model="broken.bm", textures=("crate.dds",)),
                ),
            )
        )
    )
    (folder / "map_tex.pak").write_bytes(
        make_pak(
            (
                ("crate.36t", make_36t_raw()),
                *(
                    (f"TILE_AB_{index:02d}.36T", make_36t_dxt3())
                    for index in range(5)
                ),
                ("MAP.36T", make_36t_rgba8(size=4)),
            )
        )
    )
    return resource


def _write_character(
    folder: Path,
    name: str = "test",
    frame_counts: tuple[int, ...] = (8, 8, 8),
) -> Path:
    record = make_record(
        name="Hero",
        positions=POSITIONS,
        indices=[0, 1, 2],
        texture="hero.dds",
        bone_palette=("B_ROOT",),
        bone_indices=[(0, 0)] * 3,
        bone_weights=[(1.0, 0.0)] * 3,
    )
    resource = folder / f"{name}_char_res.pak"
    resource.write_bytes(
        make_pak(
            (
                ("Hero.BA", make_ba(frame_counts=frame_counts, include_child=True)),
                ("Hero.BM", make_bm([record], marker=2)),
                ("Hero.SKIN", make_skin(model="hero.bm", textures=("hero.dds",))),
            )
        )
    )
    (folder / f"{name}_char_tex.pak").write_bytes(
        make_pak((("hero.36t", make_36t_raw()),))
    )
    return resource


def _counts() -> dict[str, int]:
    return {name: len(blocks) for name, blocks in _data_collections().items()}


def _leaks() -> list[str]:
    leaks = []
    for blocks in _data_collections().values():
        for block in blocks:
            values = {key: block[key] for key in block.keys()}
            if isinstance(block, bpy.types.Image):
                values["filepath"] = block.filepath_raw
            leaks.extend(
                f"{block.name}: {key}"
                for key, value in values.items()
                if PRIVATE_FOLDER in str(value)
            )
    return leaks


def _check_texture_roles() -> None:
    for textures, expected in (
        (("body_normal.dds", "face_new.dds"), "face_new.dds"),
        (("cubemap01.dds", "arm_nail.dds"), "arm_nail.dds"),
        (("body_mask.dds", "body.dds"), "body.dds"),
        (("wave_N.dds",), None),
    ):
        assert _diffuse_reference(SimpleNamespace(textures=textures)) == expected


def _world_vertices(meshes) -> list:
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    points = []
    for obj in meshes:
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        points.extend(evaluated.matrix_world @ vertex.co for vertex in mesh.vertices)
        evaluated.to_mesh_clear()
    return points


def _check_record_transform(folder: Path) -> None:
    """A record's matrix is metadata: it must not scale or turn the model."""
    matrix = ((0.0, -50.0, 0.0, 7.0), (50.0, 0.0, 0.0, 8.0), (0.0, 0.0, 50.0, 9.0))
    path = folder / "transform.bm"
    path.write_bytes(
        make_bm(
            [
                make_record(
                    name="Turned",
                    positions=POSITIONS,
                    indices=[0, 1, 2],
                    transform=matrix,
                )
            ]
        )
    )
    result = import_bm(bpy.context, path, load_textures=False)
    obj = result.objects[0]
    assert json.loads(obj["n3.record.source_transform"]) == [list(r) for r in matrix]
    bpy.context.view_layer.update()
    for vertex, (x, y, z) in zip(obj.data.vertices, POSITIONS, strict=True):
        expected = Vector((x, -z, y)) * 0.01
        assert (obj.matrix_world @ vertex.co - expected).length < 1e-6


def _check_rig(folder: Path) -> None:
    resource = folder / "rig_char_res.pak"
    resource_data, texture_data = make_deformation_packages()
    resource.write_bytes(resource_data)
    (folder / "rig_char_tex.pak").write_bytes(texture_data)
    asset = load_character_asset(resource, candidate_name="Cast1")

    # The user's timeline is extended, never shortened or moved.
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 10, 500
    scene.frame_set(77)
    result = import_character_package(
        bpy.context, resource, candidate_name="Cast1", animation_mode="ALL"
    )
    assert (scene.frame_start, scene.frame_end, scene.frame_current) == (1, 500, 77)

    # Rest bones keep the source orientation, apart from the fixed axis swap.
    for bone in asset.animation.bones:
        expected = (
            _source_matrix_to_blender(bone.rest_matrix, 0.01)
            @ _SOURCE_BONE_TO_BLENDER
        )
        actual = result.armature.data.bones[bone.name].matrix_local
        error = max(
            abs(actual[row][column] - expected[row][column])
            for row in range(4)
            for column in range(4)
        )
        assert error < 1e-5, (bone.name, error)

    # Adjacent rotation keys share a sign, so subframes take the short way.
    for action in result.actions:
        channels: dict[str, dict[int, object]] = {}
        for curve in _action_fcurves(action):
            if curve.data_path.endswith("rotation_quaternion"):
                channels.setdefault(curve.data_path, {})[curve.array_index] = curve
        assert channels, action.name
        for curves in channels.values():
            keys = [
                Quaternion([curves[i].keyframe_points[k].co[1] for i in range(4)])
                for k in range(len(curves[0].keyframe_points))
            ]
            assert all(a.dot(b) >= 0.0 for a, b in zip(keys, keys[1:]))

    # Moving the posed armature carries the whole character rigidly.
    scene.frame_set(3)
    before = _world_vertices(result.meshes)
    move = Matrix.Translation((5.0, -2.0, 1.0)) @ Matrix.Rotation(1.0, 4, "Z")
    result.armature.matrix_world = move @ result.armature.matrix_world
    after = _world_vertices(result.meshes)
    assert max((b - move @ a).length for a, b in zip(before, after, strict=True)) < 1e-4


def _expect_clean_failure(error_type, function, *args, **kwargs) -> None:
    before = _counts()
    try:
        function(*args, **kwargs)
    except error_type:
        pass
    else:
        raise AssertionError(f"{function.__name__} unexpectedly succeeded")
    assert _counts() == before, (function.__name__, before, _counts())


def main() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary) / PRIVATE_FOLDER
        folder.mkdir()
        level_path = _write_level(folder)
        character_path = _write_character(folder)
        context = bpy.context

        # Unsigned 32-bit source values must fit Blender's signed properties.
        level = import_level_package(context, level_path)
        placed = {
            obj["n3.placement.instance_id"]: obj
            for obj in (*level.instances, *level.markers)
        }
        assert set(placed) == {-0x80000000, 11}, set(placed)
        crate = placed[-0x80000000]
        assert crate["n3.placement.skin_id"] == -0x7FFFFFFF
        assert crate["n3.placement.parent_id"] == -1
        assert crate["n3.prop_attribute.unassigned_value"] == "0xFFFFFFFF"
        assert placed[11]["n3.placement.parent_id"] == -0x80000000
        assert "Broken.BM" in placed[11]["n3.placement.issues"]
        assert "Broken.BM" in level.collection["n3.package.issues"]

        import_static_resource_package(context, level_path)
        import_bsmap_terrain_package(context, level_path)
        import_navigation_package(context, level_path)
        import_camera_package(context, level_path)
        import_character_package(context, character_path, animation_mode="ALL")
        assert not _leaks(), _leaks()

        # Importing must not change which existing objects are selected.
        mesh_objects = [obj for obj in context.scene.objects if obj.type == "MESH"]
        first, second = mesh_objects[:2]
        for obj in tuple(context.selected_objects):
            obj.select_set(False)
        first.select_set(True)
        context.view_layer.objects.active = second
        import_character_package(context, character_path, animation_mode="NONE")
        assert list(context.selected_objects) == [first]
        assert context.view_layer.objects.active == second

        # Too few clips for representative mode still gives a usable import.
        short_path = _write_character(folder, name="short", frame_counts=(8, 8))
        short = import_character_package(context, short_path)
        assert [
            action["n3.animation.clip_index"] for action in short.actions
        ] == [0, 1]
        assert any("source clips instead" in text for text in short.warnings)

        _check_texture_roles()
        _check_record_transform(folder)
        _check_rig(folder)

        # Failures must remove everything they created.
        for selection in ("99", ""):
            _expect_clean_failure(
                (N3FormatError, ValueError),
                import_character_package,
                context,
                character_path,
                animation_mode="SELECTED",
                clip_selection=selection,
            )
        model_path = folder / "loose.bm"
        model_path.write_bytes(
            make_bm(
                [
                    make_record(
                        name=name,
                        positions=POSITIONS,
                        indices=[0, 1, 2],
                        texture=texture,
                    )
                    for name, texture in (("Good", "good.dds"), ("Bad", "bad.dds"))
                ]
            )
        )
        (folder / "good.36t").write_bytes(make_36t_raw())
        (folder / "bad.36t").write_bytes(b"not a texture")
        _expect_clean_failure(N3FormatError, import_bm, context, model_path)
    print("N3 import safety smoke test passed")


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        traceback.print_exc()
        raise SystemExit(1)
