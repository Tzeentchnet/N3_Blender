from __future__ import annotations

import hashlib
import struct
import tracemalloc
import unittest
import zlib

from n3_blender.errors import N3FormatError
from n3_blender.texture import (
    TEXTURE_BYTE_ORDER,
    TEXTURE_FORMAT_PROFILE,
    parse_36t,
)
from tests.fixtures import (
    make_36t,
    make_36t_dxt3,
    make_36t_raw,
    make_36t_rgba8,
    make_36t_volume_rgba8,
)


class TextureTests(unittest.TestCase):
    def test_rejects_decompression_bomb_without_inflating_it(self) -> None:
        payload = zlib.compress(bytes(32 * 1024 * 1024), 9)
        header = bytearray(make_36t()[:0x1000])
        struct.pack_into(">2I", header, 0, 4096, len(payload))
        tracemalloc.start()
        try:
            with self.assertRaisesRegex(N3FormatError, "zlib payload"):
                parse_36t(bytes(header) + payload)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 4 * 1024 * 1024)

    def test_decodes_tiled_dxt1_texture(self) -> None:
        data = make_36t()
        texture = parse_36t(data)

        self.assertEqual((texture.width, texture.height), (4, 4))
        self.assertEqual(texture.format_id, 18)
        self.assertEqual(
            texture.rgba,
            bytes((255, 0, 0, 255)) * 16,
        )
        self.assertFalse(texture.has_transparency)
        self.assertEqual(texture.source_size, len(data))
        self.assertEqual(
            texture.source_sha256,
            hashlib.sha256(data).hexdigest(),
        )
        self.assertEqual(texture.format_profile, TEXTURE_FORMAT_PROFILE)
        self.assertEqual(texture.byte_order, TEXTURE_BYTE_ORDER)
        self.assertIs(texture.source_bytes, data)
        self.assertEqual(texture.payload_mode, "zlib")

    def test_decodes_raw_packed_texture_payload(self) -> None:
        data = make_36t_raw()

        texture = parse_36t(data)

        self.assertEqual((texture.width, texture.height), (4, 4))
        self.assertEqual(
            texture.rgba,
            bytes((255, 0, 0, 255)) * 16,
        )
        self.assertEqual(texture.payload_mode, "raw")

    def test_rejects_truncated_compressed_payload(self) -> None:
        data = bytearray(make_36t())
        compressed_size = struct.unpack_from(">I", data, 4)[0]
        struct.pack_into(">I", data, 4, compressed_size + 100)
        with self.assertRaisesRegex(
            N3FormatError, "compressed payload size"
        ):
            parse_36t(bytes(data))

    def test_decodes_tiled_rgba8_texture(self) -> None:
        texture = parse_36t(make_36t_rgba8())

        self.assertEqual((texture.width, texture.height), (1, 1))
        self.assertEqual(texture.format_id, 6)
        self.assertEqual(texture.rgba, bytes((0, 255, 0, 255)))

    def test_decodes_tiled_dxt3_texture(self) -> None:
        texture = parse_36t(make_36t_dxt3())

        self.assertEqual((texture.width, texture.height), (4, 4))
        self.assertEqual(texture.format_id, 19)
        self.assertEqual(
            texture.rgba,
            bytes((255, 0, 0, 255)) * 16,
        )

    def test_rejects_unsupported_texture_format(self) -> None:
        data = bytearray(make_36t())
        struct.pack_into(">I", data, 0x1C, 5)
        with self.assertRaisesRegex(N3FormatError, "unsupported 36T format"):
            parse_36t(bytes(data))

    def test_decodes_first_volume_slice(self) -> None:
        texture = parse_36t(make_36t_volume_rgba8())

        self.assertEqual((texture.width, texture.height), (2, 2))
        self.assertEqual(texture.depth, 2)
        self.assertEqual(texture.dimension, 2)
        self.assertEqual(texture.preview_layer, "volume-slice-0")
        self.assertEqual(
            texture.rgba,
            bytes(
                (
                    255,
                    0,
                    0,
                    255,
                    0,
                    255,
                    0,
                    255,
                    0,
                    0,
                    255,
                    255,
                    255,
                    255,
                    255,
                    255,
                )
            ),
        )


if __name__ == "__main__":
    unittest.main()
