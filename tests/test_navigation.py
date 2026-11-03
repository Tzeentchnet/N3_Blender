from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest

from n3_blender.bsmap import parse_bsmap
from n3_blender.errors import N3FormatError
from n3_blender.navigation import (
    NAVIGATION_FORMAT_PROFILE,
    correlate_navigation_terrain,
    load_packaged_navigation,
    parse_navigation,
)
from tests.fixtures import make_bsmap, make_navigation, make_pak


class NavigationTests(unittest.TestCase):
    def test_parses_faces_adjacency_and_tail_records(self) -> None:
        data = make_navigation(tail_records=((10, 2),))

        navigation = parse_navigation(data)

        self.assertEqual(
            navigation.format_profile,
            NAVIGATION_FORMAT_PROFILE,
        )
        self.assertEqual(navigation.face_count, 2)
        self.assertEqual(navigation.unique_vertex_count, 4)
        self.assertEqual(navigation.boundary_edge_count, 4)
        self.assertEqual(navigation.flag_one_count, 1)
        self.assertEqual(navigation.faces[0].neighbors, (1, None, None))
        self.assertEqual(navigation.faces[1].neighbors, (None, 0, None))
        self.assertEqual(navigation.tail_records[0].first, 10)
        self.assertEqual(navigation.tail_records[0].second, 2)
        self.assertIs(navigation.source_bytes, data)

        terrain = parse_bsmap(
            make_bsmap()
        ).terrain
        correlation = correlate_navigation_terrain(
            navigation,
            terrain,
        )
        self.assertEqual(correlation.sample_count, 6)
        self.assertEqual(correlation.exact_match_count, 6)
        self.assertEqual(correlation.exact_match_ratio, 1.0)
        self.assertEqual(correlation.mean_absolute_error, 0.0)
        self.assertEqual(correlation.maximum_absolute_error, 0.0)

    def test_rejects_header_face_and_size_damage(self) -> None:
        damaged = bytearray(make_navigation())
        struct.pack_into(">I", damaged, 0, 1)
        with self.assertRaisesRegex(
            N3FormatError,
            "unsupported NAV reserved header",
        ):
            parse_navigation(bytes(damaged))

        damaged = bytearray(make_navigation())
        struct.pack_into(">I", damaged, 20 + 36, 2)
        with self.assertRaisesRegex(
            N3FormatError,
            "unsupported flag 2",
        ):
            parse_navigation(bytes(damaged))

        with self.assertRaisesRegex(N3FormatError, "expected"):
            parse_navigation(make_navigation() + b"\0")

    def test_rejects_invalid_adjacency(self) -> None:
        damaged = bytearray(make_navigation())
        adjacency_offset = 20 + 2 * 40
        struct.pack_into(">I", damaged, adjacency_offset, 2)
        with self.assertRaisesRegex(
            N3FormatError,
            "out-of-range neighbor 2",
        ):
            parse_navigation(bytes(damaged))

        nonreciprocal = make_navigation(
            (
                (
                    (
                        (0.0, 0.0, 0.0),
                        (1.0, 0.0, 0.0),
                        (0.0, 0.0, 1.0),
                    ),
                    0,
                    (1, None, None),
                ),
                (
                    (
                        (1.0, 0.0, 0.0),
                        (1.0, 0.0, 1.0),
                        (0.0, 0.0, 1.0),
                    ),
                    0,
                    (None, None, None),
                ),
            )
        )
        with self.assertRaisesRegex(N3FormatError, "not reciprocal"):
            parse_navigation(nonreciprocal)

        no_shared_edge = make_navigation(
            (
                (
                    (
                        (0.0, 0.0, 0.0),
                        (1.0, 0.0, 0.0),
                        (0.0, 0.0, 1.0),
                    ),
                    0,
                    (1, None, None),
                ),
                (
                    (
                        (2.0, 0.0, 0.0),
                        (3.0, 0.0, 0.0),
                        (2.0, 0.0, 1.0),
                    ),
                    0,
                    (0, None, None),
                ),
            )
        )
        with self.assertRaisesRegex(
            N3FormatError,
            "do not share one exact edge",
        ):
            parse_navigation(no_shared_edge)

    def test_loads_one_navigation_member_from_package(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "map_res.pak"
            path.write_bytes(
                make_pak(
                    (
                        ("MAP.NAV", make_navigation()),
                        ("opaque.bin", b"opaque"),
                    )
                )
            )

            packaged = load_packaged_navigation(path)

        self.assertEqual(packaged.entry.name, "MAP.NAV")
        self.assertEqual(packaged.navigation.face_count, 2)


if __name__ == "__main__":
    unittest.main()
