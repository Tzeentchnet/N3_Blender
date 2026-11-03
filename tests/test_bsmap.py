from __future__ import annotations

import hashlib
from pathlib import Path
import struct
import tempfile
import unittest

from n3_blender.bsmap import (
    BSMAP_FORMAT_PROFILE,
    MISSING_HEIGHT,
    TERRAIN_CELL_SIZE,
    load_packaged_bsmap,
    parse_bsmap,
)
from n3_blender.errors import N3FormatError
from tests.fixtures import (
    make_bsmap,
    make_bsmap_placement,
    make_pak,
)


class BSMapTests(unittest.TestCase):
    def test_parses_texture_references_and_height_grid(self) -> None:
        data = make_bsmap(
            width=2,
            height=1,
            heights=(0, 100, 200, 200, 300, MISSING_HEIGHT),
            textures=("tile_00.dds", "tile_01.DDS"),
            vertex_colors=(
                0xFFFFFFFF,
                0x00FFFFFF,
                0x00112233,
                0x00445566,
                0x00778899,
                0x00AABBCC,
            ),
            vertex_auxiliary=(0, 1, 2, 3, 4, 5),
            fine_flags=bytes((0, 1, 2, 4, 8, 16, 2, 0)),
            fine_auxiliary=bytes((0, 1, 2, 3, 4, 17, 18, 20)),
        )

        map_file = parse_bsmap(data)

        self.assertEqual(
            map_file.texture_references,
            ("tile_00.dds", "tile_01.DDS"),
        )
        self.assertEqual(len(map_file.texture_section_tail), 16)
        self.assertEqual(len(map_file.sections), 20)
        self.assertEqual(map_file.terrain.cell_width, 2)
        self.assertEqual(map_file.terrain.cell_height, 1)
        self.assertEqual(map_file.terrain.vertex_count, 6)
        self.assertEqual(map_file.terrain.missing_height_count, 1)
        self.assertEqual(map_file.terrain.cell_size, TERRAIN_CELL_SIZE)
        self.assertEqual(map_file.terrain.height(1, 1), 300)
        self.assertAlmostEqual(
            map_file.terrain.sample_height(100.0, 100.0),
            150.0,
        )
        self.assertIsNone(
            map_file.terrain.sample_height(300.0, 100.0)
        )
        self.assertIsNone(
            map_file.terrain.sample_height(400.0, 100.0)
        )
        self.assertEqual(
            (
                map_file.vertex_color_grid.width,
                map_file.vertex_color_grid.height,
            ),
            (3, 2),
        )
        self.assertEqual(
            map_file.vertex_color_grid.value(2, 1),
            0x00AABBCC,
        )
        self.assertEqual(
            map_file.vertex_color_grid.unique_values,
            (
                0x00112233,
                0x00445566,
                0x00778899,
                0x00AABBCC,
                0x00FFFFFF,
                0xFFFFFFFF,
            ),
        )
        self.assertEqual(
            map_file.vertex_auxiliary_grid.value(1, 1),
            4,
        )
        self.assertEqual(
            (
                map_file.fine_flag_grid.kind,
                map_file.fine_flag_grid.width,
                map_file.fine_flag_grid.height,
            ),
            (1, 4, 2),
        )
        self.assertEqual(
            map_file.fine_flag_grid.unique_values,
            (0, 1, 2, 4, 8, 16),
        )
        self.assertEqual(map_file.fine_auxiliary_grid.value(3, 1), 20)
        self.assertEqual(
            (map_file.material_indices.width,
             map_file.material_indices.height),
            (4, 4),
        )
        self.assertEqual(
            map_file.material_indices.unique_material_ids,
            (0,),
        )
        self.assertEqual(
            map_file.material_indices.material_id(3, 3),
            0,
        )
        self.assertEqual(
            len(map_file.material_indices.trailing_data),
            20,
        )
        self.assertEqual(map_file.format_profile, BSMAP_FORMAT_PROFILE)
        self.assertEqual(
            map_file.source_sha256,
            hashlib.sha256(data).hexdigest(),
        )
        self.assertIs(map_file.source_bytes, data)

    def test_rejects_header_and_section_table_damage(self) -> None:
        data = bytearray(make_bsmap())
        data[:4] = b"NOPE"
        with self.assertRaisesRegex(
            N3FormatError,
            "unsupported BSMAP magic",
        ):
            parse_bsmap(bytes(data))

        data = bytearray(make_bsmap())
        first_offset = struct.unpack_from(">I", data, 16)[0]
        struct.pack_into(">I", data, 20, first_offset)
        with self.assertRaisesRegex(
            N3FormatError,
            "does not strictly follow",
        ):
            parse_bsmap(bytes(data))

    def test_rejects_height_payload_size_mismatch(self) -> None:
        data = bytearray(make_bsmap())
        terrain_offset = struct.unpack_from(">I", data, 20)[0]
        declared_size = struct.unpack_from(
            ">I",
            data,
            terrain_offset + 8,
        )[0]
        struct.pack_into(
            ">I",
            data,
            terrain_offset + 8,
            declared_size + 2,
        )

        with self.assertRaisesRegex(
            N3FormatError,
            "terrain payload declares",
        ):
            parse_bsmap(bytes(data))

    def test_rejects_material_map_size_mismatch(self) -> None:
        data = bytearray(make_bsmap())
        material_offset = struct.unpack_from(">I", data, 16 + 16 * 4)[0]
        struct.pack_into(">I", data, material_offset + 4, 5)

        with self.assertRaisesRegex(
            N3FormatError,
            "material-map section has",
        ):
            parse_bsmap(bytes(data))

    def test_rejects_auxiliary_grid_shape_damage(self) -> None:
        data = bytearray(make_bsmap())
        vertex_color_offset = struct.unpack_from(
            ">I",
            data,
            16 + 2 * 4,
        )[0]
        struct.pack_into(">I", data, vertex_color_offset, 99)
        with self.assertRaisesRegex(
            N3FormatError,
            "section 2 vertex-grid dimensions",
        ):
            parse_bsmap(bytes(data))

        data = bytearray(make_bsmap())
        vertex_auxiliary_offset = struct.unpack_from(
            ">I",
            data,
            16 + 3 * 4,
        )[0]
        struct.pack_into(
            ">I",
            data,
            vertex_auxiliary_offset + 8,
            1,
        )
        with self.assertRaisesRegex(
            N3FormatError,
            "section 3 vertex-grid payload declares",
        ):
            parse_bsmap(bytes(data))

        data = bytearray(make_bsmap())
        fine_flag_offset = struct.unpack_from(
            ">I",
            data,
            16 + 6 * 4,
        )[0]
        struct.pack_into(">I", data, fine_flag_offset, 2)
        with self.assertRaisesRegex(
            N3FormatError,
            "section 6 fine-grid kind 2",
        ):
            parse_bsmap(bytes(data))

        data = bytearray(make_bsmap())
        fine_auxiliary_offset = struct.unpack_from(
            ">I",
            data,
            16 + 19 * 4,
        )[0]
        struct.pack_into(">I", data, fine_auxiliary_offset + 4, 99)
        with self.assertRaisesRegex(
            N3FormatError,
            "section 19 fine-grid dimensions",
        ):
            parse_bsmap(bytes(data))

    def test_parses_active_skins_and_prop_placements(self) -> None:
        normal = make_bsmap_placement(
            instance_id=10,
            skin_id=100,
            position=(100.0, 150.0, 200.0),
            packed_yaw=64,
            packed_scale=(50, 60, 70),
            spatial_key=(1, 2),
        )
        special = make_bsmap_placement(
            instance_id=11,
            skin_id=101,
            source_y_bits=0x4F000000,
            parent_id=10,
            packed_scale=(0, 0, 0),
        )

        map_file = parse_bsmap(
            make_bsmap(
                active_skin_ids=(100, 101),
                placement_records=(normal, special),
                placement_tail=b"opaque-placement-tail",
            )
        )

        self.assertEqual(map_file.active_skins.skin_ids, (100, 101))
        placements = map_file.prop_placements
        self.assertEqual(placements.count, 2)
        self.assertEqual(placements.linked_parent_count, 1)
        self.assertEqual(placements.special_height_count, 1)
        self.assertEqual(placements.zero_scale_count, 1)
        self.assertEqual(
            placements.trailing_data,
            b"opaque-placement-tail",
        )
        first = placements.records[0]
        self.assertIsNone(first.parent_id)
        self.assertEqual(first.instance_id, 10)
        self.assertEqual(first.skin_id, 100)
        self.assertEqual(first.source_position, (100.0, 150.0, 200.0))
        self.assertEqual(first.packed_yaw, 64)
        self.assertEqual(first.packed_scale, (50, 60, 70))
        self.assertEqual(first.spatial_key, (1, 2))
        self.assertAlmostEqual(first.inferred_yaw_turns, 0.25)
        self.assertEqual(first.inferred_source_scale, (1.0, 1.2, 1.4))
        self.assertEqual(placements.records[1].parent_id, 10)
        self.assertTrue(placements.records[1].uses_special_height)
        self.assertEqual(
            placements.records[1].source_y_bits,
            0x4F000000,
        )

    def test_rejects_invalid_prop_placement_relationships(self) -> None:
        with self.assertRaisesRegex(
            N3FormatError,
            "absent from section 15",
        ):
            parse_bsmap(
                make_bsmap(
                    active_skin_ids=(100,),
                    placement_records=(
                        make_bsmap_placement(
                            instance_id=1,
                            skin_id=101,
                        ),
                    ),
                )
            )

        duplicate = make_bsmap_placement(
            instance_id=1,
            skin_id=100,
        )
        with self.assertRaisesRegex(
            N3FormatError,
            "instance ID 1 is duplicated",
        ):
            parse_bsmap(
                make_bsmap(
                    active_skin_ids=(100,),
                    placement_records=(duplicate, duplicate),
                )
            )

    def test_loads_one_bsmap_member_from_package(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "level_res.pak"
            path.write_bytes(
                make_pak(
                    (
                        ("LEVEL.BSMAP", make_bsmap()),
                        ("opaque.bin", b"opaque"),
                    )
                )
            )

            asset = load_packaged_bsmap(path)

        self.assertEqual(asset.entry.name, "LEVEL.BSMAP")
        self.assertEqual(asset.map.terrain.cell_width, 2)

    def test_rejects_missing_or_ambiguous_bsmap_members(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            missing = root / "missing_res.pak"
            missing.write_bytes(make_pak())
            with self.assertRaisesRegex(
                N3FormatError,
                "no .BSMAP member",
            ):
                load_packaged_bsmap(missing)

            ambiguous = root / "ambiguous_res.pak"
            ambiguous.write_bytes(
                make_pak(
                    (
                        ("one.bsmap", make_bsmap()),
                        ("two.bsmap", make_bsmap()),
                    )
                )
            )
            with self.assertRaisesRegex(
                N3FormatError,
                "selection is ambiguous",
            ):
                load_packaged_bsmap(ambiguous)


if __name__ == "__main__":
    unittest.main()
