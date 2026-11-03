from __future__ import annotations

import struct
import unittest

from n3_blender.animation import (
    parse_ba,
    parse_character_ba,
    parse_clip_selection,
)
from n3_blender.errors import N3FormatError
from tests.fixtures import make_ba


class AnimationCompanionTests(unittest.TestCase):
    def test_classifies_ba_header_and_text_markers(self) -> None:
        companion = parse_ba(make_ba())

        self.assertEqual(companion.header_words[:3], (0x18, 0x244D, 0x0C))
        self.assertEqual(companion.text_markers[0].value, "B_ROOT")

    def test_rejects_unknown_ba_signature(self) -> None:
        data = bytearray(make_ba())
        struct.pack_into(">I", data, 4, 0xDEAD)
        with self.assertRaisesRegex(N3FormatError, "unsupported BA header"):
            parse_ba(bytes(data))

    def test_codes_unexplained_character_animation_trailing_data(
        self,
    ) -> None:
        with self.assertRaises(N3FormatError) as caught:
            parse_character_ba(make_ba() + b"\x01\x02", label="sample.ba")

        self.assertEqual(caught.exception.code, "ba-trailing-data")
        self.assertEqual(
            str(caught.exception),
            "sample.ba: 2 trailing bytes remain after the character animation",
        )

    def test_codes_each_unsupported_inverse_bind_profile(self) -> None:
        inverse_offset = 24 + 4 + 255 * 2
        cases = (
            (
                "non-affine",
                ((3, 1.0),),
                "sample.ba: bone 0 inverse bind is not an affine matrix",
            ),
            (
                "non-normalized",
                ((0, 2.0),),
                "sample.ba: bone 0 inverse bind rotation row 0 is not normalized",
            ),
            (
                "non-orthogonal",
                ((4, 0.6), (5, 0.8)),
                "sample.ba: bone 0 inverse bind rotation rows are not orthogonal",
            ),
        )
        for name, changes, message in cases:
            with self.subTest(profile=name):
                data = bytearray(make_ba())
                for index, value in changes:
                    struct.pack_into(">f", data, inverse_offset + index * 4, value)
                with self.assertRaises(N3FormatError) as caught:
                    parse_character_ba(bytes(data), label="sample.ba")

                self.assertEqual(caught.exception.code, "ba-inverse-bind-profile")
                self.assertEqual(str(caught.exception), message)

    def test_other_animation_errors_are_not_misclassified(self) -> None:
        data = bytearray(make_ba())
        struct.pack_into(">f", data, 24 + 4 + 255 * 2, float("nan"))

        for payload, message in (
            (b"", "file is shorter than the BA header"),
            (bytes(data), "inverse bind is non-finite"),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(N3FormatError, message) as caught:
                    parse_character_ba(payload)
                self.assertIsNone(caught.exception.code)

    def test_parses_character_skeleton_and_tracks(self) -> None:
        animation = parse_character_ba(make_ba())

        self.assertEqual(len(animation.bones), 1)
        self.assertEqual(animation.bones[0].name, "B_ROOT")
        self.assertIsNone(animation.bones[0].parent_index)
        self.assertIsNone(animation.bones[0].parent_name)
        self.assertEqual(animation.bones[0].default_scale, (1.0, 1.0, 1.0))
        self.assertEqual(len(animation.clips), 1)
        self.assertEqual(animation.clips[0].frame_count, 8)
        self.assertEqual(
            tuple(
                key.frame
                for key in animation.clips[0].tracks[0].translation_keys
            ),
            (0, 7),
        )
        self.assertEqual(
            animation.clips[0].tracks[0].rotation_keys[0].value,
            (0.0, 0.0, 0.0, 1.0),
        )

    def test_parses_parent_names_opaque_tails_and_scale_keys(self) -> None:
        animation = parse_character_ba(
            make_ba(
                include_child=True,
                name_field_tail=b"stale-name-bytes",
                parent_name_field_tail=b"stale-parent-bytes",
                include_scale_keys=True,
            )
        )

        self.assertEqual(animation.bones[1].parent_name, "B_ROOT")
        self.assertEqual(animation.bones[1].parent_index, 0)
        self.assertEqual(
            animation.bones[0].name_field_tail,
            b"stale-name-bytes" + bytes(232),
        )
        self.assertEqual(
            animation.bones[0].parent_name_field_tail,
            b"stale-parent-bytes" + bytes(236),
        )
        self.assertEqual(
            animation.clips[0].tracks[1].scale_keys[0].value,
            (1.0, 1.0, 1.0),
        )

    def test_accepts_more_keys_than_frames_when_frames_repeat(self) -> None:
        animation = parse_character_ba(
            make_ba(
                frame_counts=(3,),
                rotation_frames=(0, 1, 1, 2),
            )
        )

        self.assertEqual(
            tuple(
                key.frame
                for key in animation.clips[0].tracks[0].rotation_keys
            ),
            (0, 1, 1, 2),
        )

    def test_rejects_parent_name_that_disagrees_with_bind_hierarchy(
        self,
    ) -> None:
        data = bytearray(make_ba(include_child=True))
        child_parent_offset = (
            24
            + 4
            + 255 * 2
            + 64
            + 120
            + 4
            + (4 + 2 * 16)
            + (4 + 2 * 20)
            + 4
            + 255
        )
        data[child_parent_offset : child_parent_offset + 7] = b"B_OTHER"

        with self.assertRaisesRegex(N3FormatError, "parent field"):
            parse_character_ba(bytes(data))


class ClipSelectionTests(unittest.TestCase):
    def test_parses_indices_and_inclusive_ranges_in_source_order(self) -> None:
        self.assertEqual(
            parse_clip_selection("3, 0-2, 5", 6),
            (3, 0, 1, 2, 5),
        )

    def test_rejects_duplicate_descending_and_out_of_range_indices(
        self,
    ) -> None:
        with self.assertRaisesRegex(ValueError, "more than once"):
            parse_clip_selection("0-2,2", 4)
        with self.assertRaisesRegex(ValueError, "descending"):
            parse_clip_selection("3-1", 4)
        with self.assertRaisesRegex(ValueError, "out of range"):
            parse_clip_selection("4", 4)
        with self.assertRaisesRegex(ValueError, "empty"):
            parse_clip_selection("", 4)


if __name__ == "__main__":
    unittest.main()
