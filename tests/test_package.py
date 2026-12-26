from __future__ import annotations

import struct
import tracemalloc
import unittest
import zlib

from n3_blender.errors import N3FormatError
from n3_blender.package import PACKAGE_FORMAT_PROFILE, parse_pak
from tests.fixtures import make_pak


class PackageTests(unittest.TestCase):
    def test_parses_members_and_resolves_case_insensitively(self) -> None:
        data = make_pak(
            (
                ("Models/Hero.BM", b"model"),
                ("Textures/Hero.36T", b"texture"),
            )
        )

        package = parse_pak(data)
        resolution = package.lookup(r"models\hero.bm")

        self.assertEqual(package.format_profile, PACKAGE_FORMAT_PROFILE)
        self.assertEqual(len(package.entries), 2)
        self.assertEqual(resolution.status, "resolved")
        self.assertEqual(
            package.member_bytes(resolution.candidates[0]),
            b"model",
        )
        self.assertEqual(package.lookup("missing.bin").status, "missing")

    def test_reports_duplicate_names_as_ambiguous(self) -> None:
        package = parse_pak(
            make_pak(
                (
                    ("Hero.BM", b"first"),
                    ("hero.bm", b"second"),
                )
            )
        )

        resolution = package.lookup("HERO.BM")

        self.assertEqual(resolution.status, "ambiguous")
        self.assertEqual(len(resolution.candidates), 2)

    def test_rejects_unsafe_member_path(self) -> None:
        with self.assertRaisesRegex(N3FormatError, "unsafe package member"):
            parse_pak(make_pak((("../escape.bm", b"model"),)))

    def test_rejects_nonzero_reserved_header(self) -> None:
        data = bytearray(make_pak())
        data[4] = 1
        with self.assertRaisesRegex(
            N3FormatError,
            "unsupported PAK header profile",
        ):
            parse_pak(bytes(data))

    def test_rejects_overlapping_members(self) -> None:
        data = make_pak(
            (
                ("one.bin", b"first"),
                ("two.bin", b"second"),
            )
        )
        decompressed = bytearray(zlib.decompress(data[0x800:]))
        first_offset = struct.unpack_from(">I", decompressed, 4 + 0x104)[0]
        struct.pack_into(
            ">I",
            decompressed,
            4 + 0x10C + 0x104,
            first_offset,
        )
        compressed = zlib.compress(decompressed)
        damaged = bytearray(0x800)
        struct.pack_into(">I", damaged, 0, len(decompressed))
        damaged += compressed
        damaged += bytes((-len(damaged)) % 0x800)

        with self.assertRaisesRegex(N3FormatError, "overlap"):
            parse_pak(bytes(damaged))

    def test_rejects_decompression_bomb_without_inflating_it(self) -> None:
        payload = zlib.compress(bytes(32 * 1024 * 1024), 9)
        data = bytearray(0x800)
        struct.pack_into(">I", data, 0, 4096)
        data += payload
        data += bytes(-len(data) % 0x800)
        tracemalloc.start()
        try:
            with self.assertRaisesRegex(N3FormatError, "exceeds declared"):
                parse_pak(bytes(data))
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 4 * 1024 * 1024)

    def test_rejects_declared_output_size_mismatch(self) -> None:
        data = bytearray(make_pak())
        expected = struct.unpack_from(">I", data)[0]
        struct.pack_into(">I", data, 0, expected + 1)
        with self.assertRaisesRegex(
            N3FormatError,
            "produced .* expected",
        ):
            parse_pak(bytes(data))


if __name__ == "__main__":
    unittest.main()
