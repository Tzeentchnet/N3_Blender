from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from n3_blender.errors import N3FormatError
from n3_blender.terrain_material import (
    TERRAIN_MATERIAL_FORMAT_PROFILE,
    load_terrain_material_asset,
    terrain_material_id,
)
from tests.fixtures import (
    make_36t_dxt3,
    make_36t_rgba8,
    make_bsmap,
    make_pak,
)


_DETAIL_REFERENCES = tuple(
    f"TILE_AB_{index:02d}.DDS" for index in range(5)
)
_CONTROL_REFERENCE = "MAP.DDS"


def _write_terrain_pair(
    root: Path,
    *,
    material_ids: bytes = bytes(16),
    include_last_detail: bool = True,
    control_data: bytes | None = None,
) -> Path:
    resource_path = root / "map_res.pak"
    resource_path.write_bytes(
        make_pak(
            (
                (
                    "MAP.BSMAP",
                    make_bsmap(
                        textures=(
                            *_DETAIL_REFERENCES,
                            _CONTROL_REFERENCE,
                        ),
                        material_ids=material_ids,
                    ),
                ),
            )
        )
    )
    detail_count = 5 if include_last_detail else 4
    entries = [
        (
            f"TILE_AB_{index:02d}.36T",
            make_36t_dxt3(),
        )
        for index in range(detail_count)
    ]
    entries.append(
        (
            "MAP.36T",
            control_data
            if control_data is not None
            else make_36t_rgba8(size=4),
        )
    )
    (root / "map_tex.pak").write_bytes(make_pak(tuple(entries)))
    return resource_path


class TerrainMaterialTests(unittest.TestCase):
    def test_loads_five_detail_layers_and_control_map(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            asset = load_terrain_material_asset(
                _write_terrain_pair(Path(temporary))
            )

        self.assertEqual(
            tuple(layer.material_id for layer in asset.detail_textures),
            (0, 1, 2, 3, 4),
        )
        self.assertEqual(
            tuple(
                layer.image.format_id
                for layer in asset.detail_textures
            ),
            (19, 19, 19, 19, 19),
        )
        self.assertEqual(asset.control_texture.image.format_id, 6)
        self.assertGreaterEqual(asset.dominant_match_ratio, 0.85)
        self.assertEqual(
            asset.format_profile,
            TERRAIN_MATERIAL_FORMAT_PROFILE,
        )

    def test_rejects_missing_detail_texture(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = _write_terrain_pair(
                Path(temporary),
                include_last_detail=False,
            )
            with self.assertRaisesRegex(
                N3FormatError,
                "TILE_AB_04.DDS.*missing",
            ):
                load_terrain_material_asset(path)

    def test_rejects_material_control_disagreement(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = _write_terrain_pair(
                Path(temporary),
                material_ids=bytes((4,)) * 16,
            )
            with self.assertRaisesRegex(
                N3FormatError,
                "control dominance matches only",
            ):
                load_terrain_material_asset(path)

    def test_maps_observed_global_tile_ids(self) -> None:
        self.assertEqual(terrain_material_id("TILE_AB_00.DDS"), 0)
        self.assertEqual(terrain_material_id("TILE_CS_04.DDS"), 9)
        self.assertEqual(terrain_material_id("TILE_PL_04.DDS"), 39)
        self.assertEqual(terrain_material_id("TILE_VF_02.DDS"), 40)
        with self.assertRaisesRegex(
            N3FormatError,
            "Unsupported terrain detail texture name",
        ):
            terrain_material_id("terrain.dds")


if __name__ == "__main__":
    unittest.main()
