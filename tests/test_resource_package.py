from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
from uuid import uuid4

from n3_blender.errors import N3FormatError
from n3_blender.package import parse_pak
from n3_blender.resource_package import (
    STATIC_RESOURCE_PROFILE,
    inventory_static_resources,
    load_static_resource_library,
    load_static_resource_pair,
)
from tests.fixtures import (
    make_36t_raw,
    make_bm,
    make_pak,
    make_record,
    make_skin,
)


def _static_model(*, marker: int = 1) -> bytes:
    positions = [
        (0.0, 0.0, 0.0),
        (1.0, 0.0, 0.0),
        (0.0, 1.0, 0.0),
    ]
    return make_bm(
        [
            make_record(
                name="Static Mesh",
                positions=positions,
                indices=[0, 1, 2],
                texture="crate.dds",
                bone_palette=("B_ROOT",) if marker == 2 else None,
                bone_indices=(
                    [(0,)] * len(positions) if marker == 2 else None
                ),
            )
        ],
        marker=marker,
    )


class StaticResourceInventoryTests(unittest.TestCase):
    def test_resolves_static_dependencies_and_classifies_members(self) -> None:
        resources = parse_pak(
            make_pak(
                (
                    ("MAP.BSMAP", b"opaque map"),
                    ("Crate.BM", _static_model()),
                    (
                        "Crate.SKIN",
                        make_skin(
                            model="crate.bm",
                            textures=("crate.dds",),
                        ),
                    ),
                    ("Crate_CL.BM", _static_model()),
                )
            )
        )
        textures = parse_pak(
            make_pak((("CRATE.36T", make_36t_raw()),))
        )

        inventory = inventory_static_resources(resources, textures)

        self.assertEqual(len(inventory.candidates), 1)
        candidate = inventory.candidates[0]
        self.assertEqual(candidate.name, "Crate")
        self.assertEqual(candidate.model_entry.name, "Crate.BM")
        self.assertEqual(
            tuple(entry.name for entry in candidate.texture_entries),
            ("CRATE.36T",),
        )
        self.assertTrue(candidate.dependencies_complete)
        self.assertEqual(inventory.issues, ())
        self.assertEqual(
            tuple(
                entry.name for entry in inventory.unpaired_model_entries
            ),
            ("Crate_CL.BM",),
        )
        self.assertEqual(
            tuple(entry.name for entry in inventory.opaque_entries),
            ("MAP.BSMAP",),
        )

    def test_reports_missing_and_ambiguous_dependencies(self) -> None:
        resources = parse_pak(
            make_pak(
                (
                    (
                        "Missing.SKIN",
                        make_skin(model="missing.bm"),
                    ),
                    ("Prop.BM", _static_model()),
                    (
                        "Prop.SKIN",
                        make_skin(
                            model="prop.bm",
                            textures=(
                                "missing.dds",
                                "detail.dds",
                                "Cubemap.dds",
                            ),
                        ),
                    ),
                )
            )
        )
        textures = parse_pak(
            make_pak(
                (
                    ("detail.36t", make_36t_raw()),
                    ("DETAIL.36T", make_36t_raw()),
                )
            )
        )

        inventory = inventory_static_resources(resources, textures)

        self.assertEqual(len(inventory.candidates), 1)
        candidate = inventory.candidates[0]
        self.assertEqual(candidate.unresolved_textures, ("missing.dds",))
        self.assertEqual(candidate.ambiguous_textures, ("detail.dds",))
        self.assertEqual(
            candidate.optional_unresolved_textures,
            ("Cubemap.dds",),
        )
        self.assertFalse(candidate.dependencies_complete)
        self.assertEqual(len(inventory.issues), 1)
        self.assertEqual(inventory.issues[0].stage, "model-lookup")

    def test_separates_missing_textures_that_no_pass_uses(self) -> None:
        resources = parse_pak(
            make_pak(
                (
                    ("Prop.BM", _static_model()),
                    (
                        "Prop.SKIN",
                        make_skin(
                            model="prop.bm",
                            textures=("Used.dds",),
                            pass_tail_references=("used.dds", "older.dds"),
                        ),
                    ),
                )
            )
        )

        candidate = inventory_static_resources(
            resources, parse_pak(make_pak())
        ).candidates[0]

        self.assertEqual(
            candidate.unresolved_textures,
            ("Used.dds", "used.dds", "older.dds"),
        )
        self.assertEqual(candidate.unused_unresolved_textures, ("older.dds",))

    def test_keeps_malformed_skin_as_explicit_issue(self) -> None:
        resources = parse_pak(
            make_pak((("Broken.SKIN", b"not a skin"),))
        )
        textures = parse_pak(
            make_pak((("unused.36t", make_36t_raw()),))
        )

        inventory = inventory_static_resources(resources, textures)

        self.assertEqual(inventory.candidates, ())
        self.assertEqual(len(inventory.issues), 1)
        self.assertEqual(inventory.issues[0].stage, "skin-parse")


class StaticResourceLoadingTests(unittest.TestCase):
    def project_fixture_directory(self) -> Path:
        root = Path.cwd() / f".attachment-pair-test-{uuid4().hex}"
        root.mkdir()
        self.addCleanup(shutil.rmtree, root)
        return root

    def test_explicit_weapon_pair_loads_in_both_pure_apis(self) -> None:
        root = self.project_fixture_directory()
        resource = root / "res_weapons.pak"
        texture_dir = root / "textures"
        texture_dir.mkdir()
        texture = texture_dir / "TEX_WEAPONS.PAK"
        resource.write_bytes(
            make_pak(
                (
                    ("crate.bm", _static_model()),
                    ("crate.skin", make_skin(model="crate.bm", textures=("crate.dds",))),
                )
            )
        )
        texture.write_bytes(make_pak((("crate.36t", make_36t_raw()),)))
        selected_texture = texture_dir / "tex_weapons.pak"

        with self.assertRaisesRegex(N3FormatError, "must end in '_res.pak'"):
            load_static_resource_pair(resource)
        pair = load_static_resource_pair(resource, selected_texture)
        library = load_static_resource_library(
            resource, selected_texture, skin_members={"CRATE.SKIN"}
        )

        self.assertEqual(pair.resource_path, resource)
        self.assertEqual(pair.texture_path, texture)
        self.assertEqual(len(pair.inventory.candidates), 1)
        self.assertEqual(len(library.assets), 1)
        self.assertEqual(library.assets[0].candidate.skin_entry.name, "crate.skin")

    def test_explicit_pair_rejects_missing_ambiguous_and_same_file(self) -> None:
        root = self.project_fixture_directory()
        resource = root / "res_weapons.pak"
        resource.write_bytes(make_pak())
        texture = root / "tex_weapons.pak"

        with self.assertRaisesRegex(N3FormatError, "explicit static texture package .* is missing"):
            load_static_resource_pair(resource, texture)
        with self.assertRaisesRegex(N3FormatError, "same file"):
            load_static_resource_pair(resource, resource)
        with (
            mock.patch.object(Path, "iterdir", return_value=iter(
                (texture, root / "TEX_WEAPONS.PAK")
            )),
            mock.patch.object(Path, "is_file", return_value=True),
        ):
            with self.assertRaisesRegex(N3FormatError, "ambiguous"):
                load_static_resource_pair(resource, texture)

    def test_loads_paired_static_resource_library(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            resource_path = root / "map_res.pak"
            resource_path.write_bytes(
                make_pak(
                    (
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
                make_pak((("crate.36t", make_36t_raw()),))
            )

            library = load_static_resource_library(resource_path)

        self.assertEqual(library.format_profile, STATIC_RESOURCE_PROFILE)
        self.assertEqual(len(library.assets), 1)
        self.assertEqual(library.assets[0].candidate.name, "Crate")
        self.assertEqual(len(library.assets[0].model.records), 1)
        self.assertEqual(len(library.assets[0].textures), 1)
        self.assertEqual(library.issues, ())

    def test_reports_nonstatic_model_without_loading_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            resource_path = root / "map_res.pak"
            resource_path.write_bytes(
                make_pak(
                    (
                        ("Hero.BM", _static_model(marker=2)),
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
            (root / "map_tex.pak").write_bytes(
                make_pak((("hero.36t", make_36t_raw()),))
            )

            library = load_static_resource_library(resource_path)

        self.assertEqual(library.assets, ())
        self.assertEqual(len(library.issues), 1)
        self.assertEqual(library.issues[0].stage, "model-profile")

    def test_loads_geometry_when_pass_count_is_unproven(self) -> None:
        record = make_record(
            name="Static Mesh",
            positions=[
                (0.0, 0.0, 0.0),
                (1.0, 0.0, 0.0),
                (0.0, 1.0, 0.0),
            ],
            indices=[0, 1, 2],
            texture="crate.dds",
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            resource_path = root / "map_res.pak"
            resource_path.write_bytes(
                make_pak(
                    (
                        ("Crate.BM", make_bm([record, record])),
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
            (root / "map_tex.pak").write_bytes(
                make_pak((("crate.36t", make_36t_raw()),))
            )

            library = load_static_resource_library(resource_path)

        self.assertEqual(len(library.assets), 1)
        self.assertEqual(len(library.assets[0].model.records), 2)
        self.assertEqual(len(library.issues), 1)
        self.assertEqual(
            library.issues[0].stage,
            "material-assignment",
        )

    def test_rejects_nonresource_name_and_missing_pair(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            invalid = root / "map.pak"
            invalid.write_bytes(make_pak())
            with self.assertRaisesRegex(
                N3FormatError,
                "must end in '_res.pak'",
            ):
                load_static_resource_pair(invalid)

            resource = root / "map_res.pak"
            resource.write_bytes(make_pak())
            with self.assertRaisesRegex(
                N3FormatError,
                "texture package .* is missing",
            ):
                load_static_resource_pair(resource)


if __name__ == "__main__":
    unittest.main()
