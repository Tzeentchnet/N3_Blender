from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from n3_blender.character import (
    CharacterPackagePair,
    inventory_character_package,
    inventory_character_package_detailed,
    load_character_asset,
    load_character_candidate,
    resolve_palette_bone_names,
)
from n3_blender.errors import N3FormatError
from n3_blender.package import PackageFile, PackageLookup, parse_pak
from n3_blender.skin import parse_skin
from tests.fixtures import (
    make_36t_raw,
    make_ba,
    make_bm,
    make_pak,
    make_record,
    make_skin,
)


def _character_pair(
    resources: PackageFile,
    textures: PackageFile,
) -> CharacterPackagePair:
    return CharacterPackagePair(
        resource_path=Path("test_char_res.pak"),
        texture_path=Path("test_char_tex.pak"),
        resource_package=resources,
        texture_package=textures,
        candidates=inventory_character_package(resources, textures),
    )


class CharacterPaletteResolutionTests(unittest.TestCase):
    def test_resolves_case_variants_in_palette_order_without_mutation(self) -> None:
        palette = ["b_hand", "B_ROOT", "b_Side"]
        bones = ["B_ROOT", "B_HAND", "B_SIDE"]

        self.assertEqual(
            resolve_palette_bone_names(palette, iter(bones)),
            ("B_HAND", "B_ROOT", "B_SIDE"),
        )
        self.assertEqual(palette, ["b_hand", "B_ROOT", "b_Side"])
        self.assertEqual(bones, ["B_ROOT", "B_HAND", "B_SIDE"])
        self.assertEqual(
            resolve_palette_bone_names(("STRASSE",), ("Straße",)),
            ("Straße",),
        )

    def test_rejects_ambiguous_bones_even_for_exact_matches(self) -> None:
        for requested in ("B_ROOT", "b_root"):
            for bones in (("B_ROOT", "b_root"), ("b_root", "B_ROOT")):
                with self.subTest(requested=requested, bones=bones):
                    with self.assertRaisesRegex(
                        N3FormatError, "ambiguous case-insensitive bone names"
                    ):
                        resolve_palette_bone_names((requested,), bones)
        with self.assertRaisesRegex(
            N3FormatError, "ambiguous case-insensitive bone names"
        ):
            resolve_palette_bone_names(("STRASSE",), ("Straße", "STRASSE"))
        with self.assertRaisesRegex(
            N3FormatError, "ambiguous case-insensitive bone names"
        ):
            resolve_palette_bone_names(("B_ARM",), ("B_ARM", "B_ROOT", "b_root"))

    def test_rejects_missing_and_duplicate_palette_names(self) -> None:
        with self.assertRaisesRegex(N3FormatError, "B_MISSING.*missing from the armature"):
            resolve_palette_bone_names(("B_ROOT", "B_MISSING"), ("B_ROOT",))
        with self.assertRaisesRegex(N3FormatError, "duplicate case-insensitive bone"):
            resolve_palette_bone_names(("B_ROOT", "b_root"), ("B_ROOT",))


class CharacterInventoryTests(unittest.TestCase):
    def test_detailed_inventory_records_every_descriptor_in_source_order(
        self,
    ) -> None:
        broken_skin = make_skin(version=0xDEAD, textures=())
        resources = parse_pak(
            make_pak(
                (
                    ("Zulu.SKIN", make_skin(model="Zulu.BM", textures=())),
                    ("Broken.SKIN", broken_skin),
                    (
                        "Beta.SKIN",
                        make_skin(
                            model="Beta.BM",
                            textures=("missing.dds",),
                        ),
                    ),
                    ("Missing.SKIN", make_skin(model="Ghost.BM", textures=())),
                    (
                        "Ambiguous.SKIN",
                        make_skin(model="Shared.BM", textures=()),
                    ),
                    ("Alpha.SKIN", make_skin(model="Alpha.BM", textures=())),
                    ("alpha.skin", make_skin(model="Alpha.BM", textures=())),
                    ("Alpha.BM", make_bm([])),
                    ("Alpha.BA", make_ba()),
                    ("Beta.BM", make_bm([])),
                    ("Beta.BA", make_ba()),
                    ("Zulu.BM", make_bm([])),
                    ("Zulu.BA", make_ba()),
                    ("shared.BM", make_bm([])),
                    ("SHARED.bm", make_bm([])),
                )
            ),
            label="resources.pak",
        )
        textures = parse_pak(make_pak((("unused.36t", b"texture"),)))

        inventory = inventory_character_package_detailed(resources, textures)

        self.assertEqual(
            tuple(outcome.skin_entry.name for outcome in inventory.outcomes),
            (
                "Zulu.SKIN",
                "Broken.SKIN",
                "Beta.SKIN",
                "Missing.SKIN",
                "Ambiguous.SKIN",
                "Alpha.SKIN",
                "alpha.skin",
            ),
        )
        self.assertEqual(
            tuple(outcome.status for outcome in inventory.outcomes),
            (
                "candidate",
                "skin-parse",
                "candidate",
                "model-unresolved",
                "model-unresolved",
                "candidate",
                "candidate",
            ),
        )
        self.assertEqual(
            tuple(candidate.skin_entry.index for candidate in inventory.candidates),
            (5, 6, 0, 2),
        )
        self.assertEqual(
            inventory_character_package(resources, textures),
            inventory.candidates,
        )
        self.assertIs(inventory.outcomes[0].candidate, inventory.candidates[2])
        self.assertFalse(inventory.candidates[-1].dependencies_complete)
        self.assertEqual(
            inventory.candidates[-1].unresolved_textures,
            ("missing.dds",),
        )

        broken = inventory.outcomes[1]
        with self.assertRaises(N3FormatError) as caught:
            parse_skin(broken_skin, label="resources.pak:Broken.SKIN")
        self.assertIsNone(caught.exception.code)
        self.assertIsNone(broken.candidate)
        self.assertEqual(broken.error_code, "skin-parse")
        self.assertIsNone(broken.source_error_code)
        self.assertEqual(broken.error_message, str(caught.exception))

        missing, ambiguous = inventory.outcomes[3:5]
        self.assertEqual(missing.model_reference, "Ghost.BM")
        self.assertEqual(missing.model_lookup_status, "missing")
        self.assertEqual(missing.model_matches, ())
        self.assertEqual(
            missing.error_message,
            "Model reference 'Ghost.BM' is missing",
        )
        self.assertEqual(ambiguous.model_lookup_status, "ambiguous")
        self.assertEqual(
            tuple(entry.name for entry in ambiguous.model_matches),
            ("shared.BM", "SHARED.bm"),
        )
        self.assertIsNone(ambiguous.error_code)

    def test_inventory_preserves_a_more_specific_descriptor_error_code(
        self,
    ) -> None:
        resources = parse_pak(
            make_pak((("Broken.SKIN", make_skin()),))
        )
        textures = parse_pak(make_pak((("unused.36t", b"texture"),)))
        failure = N3FormatError("descriptor damaged", code="specific-cause")

        with patch("n3_blender.character.parse_skin", side_effect=failure):
            inventory = inventory_character_package_detailed(resources, textures)
            compatible = inventory_character_package(resources, textures)

        self.assertEqual(compatible, ())
        outcome = inventory.outcomes[0]
        self.assertEqual(outcome.status, "skin-parse")
        self.assertEqual(outcome.error_code, "skin-parse")
        self.assertEqual(outcome.source_error_code, "specific-cause")
        self.assertEqual(outcome.error_message, "descriptor damaged")

    def test_detailed_inventory_keeps_unclassified_lookup_errors(
        self,
    ) -> None:
        resources = parse_pak(
            make_pak(
                (
                    (
                        "Bad.SKIN",
                        make_skin(model="Bad.BM", textures=("bad.dds",)),
                    ),
                    ("Good.SKIN", make_skin(model="Good.BM", textures=())),
                    ("Bad.BM", make_bm([])),
                    ("Bad.BA", make_ba()),
                    ("Good.BM", make_bm([])),
                    ("Good.BA", make_ba()),
                )
            )
        )
        textures = parse_pak(make_pak((("bad.36t", b"texture"),)))
        original_lookup = PackageFile.lookup
        cases: tuple[
            tuple[str, PackageFile, str, str, str | None],
            ...,
        ] = (
            ("model", resources, "bad.bm", "model-lookup-error", None),
            (
                "texture",
                textures,
                "bad.36t",
                "dependency-lookup-error",
                "specific-lookup-code",
            ),
            (
                "animation",
                resources,
                "bad.ba",
                "dependency-lookup-error",
                None,
            ),
        )
        for stage, failing_package, failing_name, status, code in cases:
            with self.subTest(stage=stage):
                failure = N3FormatError("invalid mesh record", 42, code=code)

                def lookup(
                    package: PackageFile,
                    name: str,
                    *,
                    expected_package: PackageFile = failing_package,
                    expected_name: str = failing_name,
                    expected_failure: N3FormatError = failure,
                ) -> PackageLookup:
                    if (
                        package is expected_package
                        and name.casefold() == expected_name
                    ):
                        raise expected_failure
                    return original_lookup(package, name)

                with patch.object(PackageFile, "lookup", new=lookup):
                    inventory = inventory_character_package_detailed(
                        resources,
                        textures,
                    )
                    with self.assertRaises(N3FormatError) as caught:
                        inventory_character_package(resources, textures)

                outcome = inventory.outcomes[0]
                self.assertEqual(outcome.status, status)
                self.assertEqual(outcome.model_reference, "Bad.BM")
                self.assertEqual(outcome.error_code, code)
                self.assertEqual(outcome.error_message, str(failure))
                self.assertIs(caught.exception, failure)
                self.assertEqual(
                    inventory.outcomes[1].status,
                    "candidate",
                )
                self.assertEqual(
                    tuple(candidate.name for candidate in inventory.candidates),
                    ("Good",),
                )

    def test_records_non_bm_resolution_without_changing_legacy_result(
        self,
    ) -> None:
        resources = parse_pak(
            make_pak(
                (
                    ("Bad.SKIN", make_skin(model="Bad.BM", textures=())),
                    ("NotModel.bin", b"not a model"),
                )
            )
        )
        textures = parse_pak(make_pak((("unused.36t", b"texture"),)))
        original_lookup = PackageFile.lookup

        def lookup(package: PackageFile, name: str) -> PackageLookup:
            if package is resources and name == "Bad.BM":
                return PackageLookup("resolved", (resources.entries[1],))
            return original_lookup(package, name)

        with patch.object(PackageFile, "lookup", new=lookup):
            inventory = inventory_character_package_detailed(resources, textures)
            compatible = inventory_character_package(resources, textures)

        self.assertEqual(compatible, ())
        outcome = inventory.outcomes[0]
        self.assertEqual(outcome.status, "model-not-bm")
        self.assertEqual(outcome.model_lookup_status, "resolved")
        self.assertEqual(outcome.model_matches[0].name, "NotModel.bin")
        self.assertEqual(
            outcome.error_message,
            "Resolved model reference 'Bad.BM' is not a .bm member",
        )

    def test_detailed_inventory_without_descriptors_is_empty(self) -> None:
        package = parse_pak(make_pak((("unrelated.bin", b"data"),)))

        inventory = inventory_character_package_detailed(package, package)

        self.assertEqual(inventory.outcomes, ())
        self.assertEqual(inventory.candidates, ())
        self.assertEqual(inventory_character_package(package, package), ())

    def test_inventory_does_not_swallow_non_format_errors(self) -> None:
        resources = parse_pak(make_pak((("Broken.SKIN", make_skin()),)))
        textures = parse_pak(make_pak((("unused.36t", b"texture"),)))

        with patch(
            "n3_blender.character.parse_skin",
            side_effect=ValueError("unexpected failure"),
        ):
            for inventory in (
                inventory_character_package_detailed,
                inventory_character_package,
            ):
                with (
                    self.subTest(inventory=inventory.__name__),
                    self.assertRaisesRegex(ValueError, "unexpected failure"),
                ):
                    inventory(resources, textures)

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

    def test_public_candidate_loader_runs_complete_character_gate(self) -> None:
        record = make_record(
            name="Body",
            positions=[(0.0, 0.0, 0.0)] * 3,
            indices=[0, 1, 2],
            bone_palette=("B_ROOT",),
            bone_indices=[(0,)] * 3,
        )
        resources = parse_pak(
            make_pak(
                (
                    ("Hero.SKIN", make_skin(model="Hero.BM", textures=("hero.dds",))),
                    ("Hero.BM", make_bm([record], marker=2)),
                    ("Hero.BA", make_ba()),
                )
            )
        )
        textures = parse_pak(
            make_pak((("hero.36t", make_36t_raw()),))
        )
        pair = _character_pair(resources, textures)
        candidate = pair.candidates[0]

        asset = load_character_candidate(pair, candidate)

        self.assertIs(asset.package_pair, pair)
        self.assertIs(asset.candidate, candidate)
        self.assertEqual(asset.model.file_marker, 2)
        self.assertEqual(asset.model.records[0].bone_palette, ("B_ROOT",))
        self.assertEqual(asset.animation.bones[0].name, "B_ROOT")
        self.assertEqual(asset.textures[0].entry.name, "hero.36t")

    def test_codes_non_marker_2_character_and_preserves_selection_behavior(
        self,
    ) -> None:
        resources = parse_pak(
            make_pak(
                (
                    ("Hero.SKIN", make_skin(model="Hero.BM", textures=())),
                    ("Hero.BM", make_bm([])),
                    ("Hero.BA", make_ba()),
                )
            )
        )
        textures = parse_pak(make_pak((("unused.36t", b"texture"),)))
        pair = _character_pair(resources, textures)

        with self.assertRaises(N3FormatError) as caught:
            load_character_candidate(pair, pair.candidates[0])

        self.assertEqual(caught.exception.code, "character-non-marker-2")
        self.assertEqual(
            str(caught.exception),
            "test_char_res.pak:Hero.BM: model is not a marker-2 skinned profile",
        )
        with patch(
            "n3_blender.character.load_character_package_pair",
            return_value=pair,
        ):
            with self.assertRaises(N3FormatError) as selected:
                load_character_asset(pair.resource_path, candidate_name="Hero")
            with self.assertRaisesRegex(
                N3FormatError, "no fully recoverable character candidate"
            ) as automatic:
                load_character_asset(pair.resource_path)
        self.assertEqual(selected.exception.code, "character-non-marker-2")
        self.assertIsNone(automatic.exception.code)

    def test_other_candidate_gate_errors_remain_unclassified(self) -> None:
        record = make_record(
            name="Body",
            positions=[(0.0, 0.0, 0.0)] * 3,
            indices=[0, 1, 2],
            bone_palette=("B_MISSING",),
            bone_indices=[(0,)] * 3,
        )
        resources = parse_pak(
            make_pak(
                (
                    ("Hero.SKIN", make_skin(model="Hero.BM", textures=())),
                    ("Hero.BM", make_bm([record], marker=2)),
                    ("Hero.BA", make_ba()),
                )
            )
        )
        textures = parse_pak(make_pak((("unused.36t", b"texture"),)))
        pair = _character_pair(resources, textures)

        with self.assertRaisesRegex(
            N3FormatError, "animation bones that are missing"
        ) as caught:
            load_character_candidate(pair, pair.candidates[0])
        self.assertIsNone(caught.exception.code)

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
