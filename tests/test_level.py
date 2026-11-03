from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from n3_blender.errors import N3FormatError
from n3_blender.level import (
    LEVEL_FORMAT_PROFILE,
    SKIN_CATALOG_FORMAT_PROFILE,
    load_level_asset,
    parse_skin_catalog,
)
from tests.fixtures import (
    make_36t_dxt3,
    make_36t_raw,
    make_36t_rgba8,
    make_bm,
    make_bsmap,
    make_bsmap_placement,
    make_navigation,
    make_pak,
    make_prop_attributes,
    make_record,
    make_skin,
    make_skin_catalog,
)


def _static_model() -> bytes:
    return make_bm(
        [
            make_record(
                name="Crate Mesh",
                positions=[
                    (0.0, 0.0, 0.0),
                    (1.0, 0.0, 0.0),
                    (0.0, 1.0, 0.0),
                ],
                indices=[0, 1, 2],
                texture="crate.dds",
            )
        ]
    )


class SkinCatalogTests(unittest.TestCase):
    def test_parses_fixed_catalog_and_preserves_metadata(self) -> None:
        data = make_skin_catalog(
            ((100, "Crate.SKIN"),),
            opaque_by_id={100: b"opaque"},
        )

        catalog = parse_skin_catalog(data)

        self.assertEqual(
            catalog.format_profile,
            SKIN_CATALOG_FORMAT_PROFILE,
        )
        self.assertEqual(len(catalog.entries), 749)
        self.assertEqual(catalog.entries[0].skin_id, 100)
        self.assertEqual(catalog.entries[0].skin_name, "Crate.SKIN")
        self.assertTrue(
            catalog.entries[0].opaque_metadata.startswith(b"opaque")
        )
        self.assertEqual(catalog.entry_for_id(100), catalog.entries[0])

    def test_rejects_damaged_duplicate_and_unsafe_catalogs(self) -> None:
        with self.assertRaisesRegex(N3FormatError, "expected 137820"):
            parse_skin_catalog(make_skin_catalog()[:-1])

        duplicate = make_skin_catalog(
            (
                (100, "Crate.SKIN"),
                (100, "Barrel.SKIN"),
            )
        )
        with self.assertRaisesRegex(N3FormatError, "ID 100 is duplicated"):
            parse_skin_catalog(duplicate)

        unsafe = make_skin_catalog(((100, "../Crate.SKIN"),))
        with self.assertRaisesRegex(N3FormatError, "unsafe skin name"):
            parse_skin_catalog(unsafe)


class LevelAssetTests(unittest.TestCase):
    def test_resolves_supported_props_and_retains_unsupported_props(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            resource_path = root / "map_res.pak"
            resource_path.write_bytes(
                make_pak(
                    (
                        (
                            "MAP.BSMAP",
                            make_bsmap(
                                textures=(
                                    "TILE_AB_00.DDS",
                                    "TILE_AB_01.DDS",
                                    "TILE_AB_02.DDS",
                                    "TILE_AB_03.DDS",
                                    "TILE_AB_04.DDS",
                                    "MAP.DDS",
                                ),
                                active_skin_ids=(100, 101),
                                placement_records=(
                                    make_bsmap_placement(
                                        instance_id=10,
                                        skin_id=100,
                                        packed_yaw=64,
                                    ),
                                    make_bsmap_placement(
                                        instance_id=11,
                                        skin_id=101,
                                        source_y_bits=0x4F000000,
                                    ),
                                ),
                                placement_tail=b"opaque-tail",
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
                                        bytes((0, 1, 0, 1, 2, 1, 0, 1, 0)),
                                    ),
                                )
                            ),
                        ),
                        ("MAP.NAV", make_navigation()),
                        ("Crate.BM", _static_model()),
                        (
                            "Crate.SKIN",
                            make_skin(
                                model="crate.bm",
                                textures=("crate.dds",),
                            ),
                        ),
                    )
                )
            )
            (root / "MAP_TEX.PAK").write_bytes(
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

            level = load_level_asset(resource_path)

        self.assertEqual(level.format_profile, LEVEL_FORMAT_PROFILE)
        self.assertEqual(level.placement_count, 2)
        self.assertEqual(level.supported_placement_count, 1)
        self.assertEqual(level.unsupported_placement_count, 1)
        self.assertEqual(level.navigation.navigation.face_count, 2)
        self.assertEqual(
            level.navigation_terrain.exact_match_ratio,
            1.0,
        )
        self.assertEqual(len(level.static_library.assets), 1)
        self.assertEqual(
            level.static_library.assets[0].candidate.name,
            "Crate",
        )
        self.assertTrue(level.skin_assets[0].is_supported)
        self.assertFalse(level.skin_assets[1].is_supported)
        self.assertIsNotNone(level.skin_assets[0].prop_attribute)
        self.assertIsNone(level.skin_assets[1].prop_attribute)
        self.assertEqual(level.prop_attribute_placement_count, 1)
        self.assertEqual(level.prop_attribute_skin_count, 1)
        self.assertEqual(
            level.prop_attributes.entry.name,
            "PROPATTR.BSATTR",
        )
        self.assertTrue(level.skin_assets[1].issues)
        self.assertEqual(
            level.terrain_material.map_asset.map.prop_placements.trailing_data,
            b"opaque-tail",
        )
        self.assertEqual(
            level.terrain_material.map_asset.map.prop_placements.special_height_count,
            1,
        )


if __name__ == "__main__":
    unittest.main()
