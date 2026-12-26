"""Check that imports leak no local paths and failures leave nothing behind."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import traceback


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import bpy

from n3_blender.blender_camera import import_camera_package
from n3_blender.blender_character import import_character_package
from n3_blender.blender_import import _data_collections, import_bm
from n3_blender.blender_level import import_level_package
from n3_blender.blender_navigation import import_navigation_package
from n3_blender.blender_resource import import_static_resource_package
from n3_blender.blender_terrain import import_bsmap_terrain_package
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


def _write_character(folder: Path) -> Path:
    record = make_record(
        name="Hero",
        positions=POSITIONS,
        indices=[0, 1, 2],
        texture="hero.dds",
        bone_palette=("B_ROOT",),
        bone_indices=[(0, 0)] * 3,
        bone_weights=[(1.0, 0.0)] * 3,
    )
    resource = folder / "test_char_res.pak"
    resource.write_bytes(
        make_pak(
            (
                ("Hero.BA", make_ba(frame_counts=(8, 8, 8), include_child=True)),
                ("Hero.BM", make_bm([record], marker=2)),
                ("Hero.SKIN", make_skin(model="hero.bm", textures=("hero.dds",))),
            )
        )
    )
    (folder / "test_char_tex.pak").write_bytes(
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
