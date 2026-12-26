from __future__ import annotations

import hashlib
import struct
import unittest

from n3_blender.errors import N3FormatError
from n3_blender.skin import SKIN_FORMAT_PROFILE, parse_skin
from tests.fixtures import make_skin


class SkinTests(unittest.TestCase):
    def test_parses_dependencies_parameters_and_opaque_ranges(self) -> None:
        data = make_skin()
        skin = parse_skin(data)

        self.assertEqual(skin.model_reference, "test.bm")
        self.assertEqual(
            [(reference.kind, reference.path) for reference in skin.references],
            [
                ("model", "test.bm"),
                ("effect", "Diffuse.fx"),
                ("texture", "test.dds"),
            ],
        )
        self.assertEqual(skin.parameters[0].name, "MaterialDiffuse")
        self.assertEqual(skin.parameters[0].type_code, 0x19)
        self.assertEqual(skin.parameters[0].values, (1.0, 1.0, 1.0, 1.0))
        self.assertEqual(skin.group_count, 1)
        self.assertEqual(skin.material_slot_count, 1)
        self.assertEqual(len(skin.passes), 1)
        self.assertEqual(skin.passes[0].effect, "Diffuse.fx")
        self.assertEqual(skin.passes[0].textures, ("test.dds",))
        self.assertEqual(
            skin.passes[0].parameters[0].name,
            "MaterialDiffuse",
        )
        self.assertTrue(skin.opaque_ranges)
        self.assertEqual(skin.source_sha256, hashlib.sha256(data).hexdigest())
        self.assertEqual(skin.format_profile, SKIN_FORMAT_PROFILE)

    def test_rejects_unsafe_model_reference(self) -> None:
        with self.assertRaisesRegex(N3FormatError, "safe .bm path"):
            parse_skin(make_skin(model="../test.bm"))

    def test_rejects_unknown_version(self) -> None:
        data = bytearray(make_skin())
        struct.pack_into(">I", data, 4, 0xDEAD)
        with self.assertRaisesRegex(N3FormatError, "unsupported SKIN version"):
            parse_skin(bytes(data))

    def test_parses_multiple_primary_passes(self) -> None:
        skin = parse_skin(
            make_skin(
                material_passes=(
                    ("Diffuse.fx", ("diffuse.dds",)),
                    ("Specular.fx", ("specular.dds",)),
                )
            )
        )

        self.assertEqual(skin.material_slot_count, 2)
        self.assertEqual(
            tuple(skin_pass.effect for skin_pass in skin.passes),
            ("Diffuse.fx", "Specular.fx"),
        )

    def test_ignores_passes_left_over_from_an_earlier_save(self) -> None:
        current = make_skin(effect="Ambient.fx", textures=("new.dds",))
        older = make_skin(
            material_passes=(
                ("Diffuse.fx", ("old.dds",)),
                ("Specular.fx", ("older.dds",)),
            ),
            parameter_name="MaterialAmbient",
        )
        nan = struct.pack(">f", float("nan"))
        damaged = older.replace(struct.pack(">f", 1.0), nan)

        for leftover in (older[8:], damaged[8:]):
            # Only the header may name a model, so skip the older one's name.
            skin = parse_skin(current + leftover[4 + len("test.bm") + 1 :])

            self.assertEqual(
                [(item.effect, item.textures) for item in skin.passes],
                [("Ambient.fx", ("new.dds",))],
            )

    def test_rejects_non_finite_values_in_a_declared_pass(self) -> None:
        with self.assertRaisesRegex(N3FormatError, "non-finite"):
            parse_skin(
                make_skin(parameter_values=(float("nan"), 1.0, 1.0, 1.0))
            )

    def test_reads_the_smaller_state_block_of_the_older_version(self) -> None:
        skin = parse_skin(make_skin(version=0x1003))

        self.assertEqual(skin.version, 0x1003)
        self.assertEqual(skin.passes[0].opaque_tail.size, 24)

    def test_rejects_a_truncated_pass_state_block(self) -> None:
        with self.assertRaisesRegex(N3FormatError, "parsed 0 material passes"):
            parse_skin(make_skin()[:-40])

    def test_groups_recognized_tail_metadata_by_pass(self) -> None:
        skin = parse_skin(
            make_skin(
                pass_tail_references=(
                    "Specular.fx",
                    "detail.dds",
                ),
                pass_tail_parameters=(
                    ("SpecularPower", 0x1B, (8.0,)),
                ),
            )
        )

        skin_pass = skin.passes[0]
        self.assertEqual(
            tuple(
                (reference.kind, reference.path)
                for reference in skin_pass.tail_references
            ),
            (
                ("effect", "Specular.fx"),
                ("texture", "detail.dds"),
            ),
        )
        self.assertEqual(
            tuple(
                parameter.name
                for parameter in skin_pass.tail_parameters
            ),
            ("SpecularPower",),
        )


if __name__ == "__main__":
    unittest.main()
