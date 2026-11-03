from __future__ import annotations

import unittest

from n3_blender.character import (
    inventory_character_package,
    load_character_asset,
)
from n3_blender.package import parse_pak
from tests.fixtures import (
    make_36t_raw,
    make_ba,
    make_bm,
    make_pak,
    make_record,
    make_skin,
)


class CharacterInventoryTests(unittest.TestCase):
    def test_resolves_complete_character_dependencies(self) -> None:
        resources = parse_pak(
            make_pak(
                (
                    ("Hero.BA", make_ba()),
                    ("Hero.BM", make_bm([])),
                    (
                        "Hero.SKIN",
                        make_skin(
                            model="hero.bm",
                            textures=("hero.dds",),
                        ),
                    ),
                )
            )
        )
        textures = parse_pak(
            make_pak((("HERO.36T", b"texture"),))
        )

        candidates = inventory_character_package(resources, textures)

        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate.name, "Hero")
        self.assertEqual(candidate.model_entry.name, "Hero.BM")
        self.assertEqual(candidate.animation_entry.name, "Hero.BA")
        self.assertEqual(
            candidate.animation_linkage,
            "exact-model-stem",
        )
        self.assertEqual(
            tuple(entry.name for entry in candidate.texture_entries),
            ("HERO.36T",),
        )
        self.assertTrue(candidate.dependencies_complete)
        self.assertEqual(candidate.optional_unresolved_textures, ())

    def test_reports_missing_and_ambiguous_textures(self) -> None:
        resources = parse_pak(
            make_pak(
                (
                    ("Hero.BA", make_ba()),
                    ("Hero.BM", make_bm([])),
                    (
                        "Hero.SKIN",
                        make_skin(
                            model="hero.bm",
                            textures=("missing.dds", "detail.dds"),
                        ),
                    ),
                )
            )
        )
        textures = parse_pak(
            make_pak(
                (
                    ("detail.36t", b"one"),
                    ("DETAIL.36T", b"two"),
                )
            )
        )

        candidate = inventory_character_package(
            resources,
            textures,
        )[0]

        self.assertEqual(candidate.unresolved_textures, ("missing.dds",))
        self.assertEqual(candidate.ambiguous_textures, ("detail.dds",))
        self.assertFalse(candidate.dependencies_complete)

    def test_environment_cubemap_is_optional_for_preview(self) -> None:
        resources = parse_pak(
            make_pak(
                (
                    ("Hero.BA", make_ba()),
                    ("Hero.BM", make_bm([])),
                    (
                        "Hero.SKIN",
                        make_skin(
                            model="hero.bm",
                            textures=("hero.dds", "Cubemap.dds"),
                        ),
                    ),
                )
            )
        )
        textures = parse_pak(
            make_pak((("hero.36t", b"texture"),))
        )

        candidate = inventory_character_package(
            resources,
            textures,
        )[0]

        self.assertEqual(candidate.unresolved_textures, ())
        self.assertEqual(
            candidate.optional_unresolved_textures,
            ("Cubemap.dds",),
        )
        self.assertTrue(candidate.dependencies_complete)

    def test_loads_first_fully_recoverable_character(self) -> None:
        positions = [(0.0, 0.0, 0.0)] * 3
        model = make_bm(
            [
                make_record(
                    name="Body",
                    positions=positions,
                    indices=[0, 1, 2],
                    bone_palette=("B_ROOT",),
                    bone_indices=[(0,)] * 3,
                )
            ],
            marker=2,
        )
        resources = make_pak(
            (
                ("Hero.BA", make_ba()),
                ("Hero.BM", model),
                (
                    "Hero.SKIN",
                    make_skin(
                        model="hero.bm",
                        textures=("hero.dds",),
                    ),
                ),
            )
        )
        textures = make_pak((("hero.36t", make_36t_raw()),))

        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as directory:
            root = Path(directory)
            resource_path = root / "test_char_res.pak"
            resource_path.write_bytes(resources)
            (root / "test_char_tex.pak").write_bytes(textures)

            asset = load_character_asset(resource_path)

        self.assertEqual(asset.candidate.name, "Hero")
        self.assertEqual(len(asset.model.records), 1)
        self.assertEqual(len(asset.animation.bones), 1)
        self.assertEqual(len(asset.textures), 1)

    def test_records_numeric_suffix_animation_fallback(self) -> None:
        resources = parse_pak(
            make_pak(
                (
                    ("Hero.BA", make_ba()),
                    ("Hero1.BM", make_bm([])),
                    (
                        "Hero.SKIN",
                        make_skin(
                            model="Hero1.BM",
                            textures=("hero.dds",),
                        ),
                    ),
                )
            )
        )
        textures = parse_pak(
            make_pak((("hero.36t", b"texture"),))
        )

        candidate = inventory_character_package(
            resources,
            textures,
        )[0]

        self.assertEqual(candidate.animation_entry.name, "Hero.BA")
        self.assertEqual(
            candidate.animation_linkage,
            "stripped-numeric-model-stem",
        )

    def test_rejects_ambiguous_animation_without_using_fallback(
        self,
    ) -> None:
        resources = parse_pak(
            make_pak(
                (
                    ("Hero1.BA", make_ba()),
                    ("HERO1.ba", make_ba()),
                    ("Hero.BA", make_ba()),
                    ("Hero1.BM", make_bm([])),
                    (
                        "Hero.SKIN",
                        make_skin(
                            model="Hero1.BM",
                            textures=("hero.dds",),
                        ),
                    ),
                )
            )
        )
        textures = parse_pak(
            make_pak((("hero.36t", b"texture"),))
        )

        candidate = inventory_character_package(
            resources,
            textures,
        )[0]

        self.assertIsNone(candidate.animation_entry)
        self.assertEqual(
            candidate.animation_linkage,
            "ambiguous-exact-model-stem",
        )
        self.assertFalse(candidate.dependencies_complete)


if __name__ == "__main__":
    unittest.main()
