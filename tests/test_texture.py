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
    TextureFetch,
    _decode_texture,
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

    def test_clips_partial_blocks_and_applies_swizzle(self) -> None:
        colors = {
            (0, 0): (0xF800, (255, 0, 0)),
            (1, 0): (0x07E0, (0, 255, 0)),
            (0, 1): (0x001F, (0, 0, 255)),
            (1, 1): (0xFFFF, (255, 255, 255)),
        }
        source = bytearray(4096)
        for (block_x, block_y), (rgb565, _) in colors.items():
            # Linear DXT1 with a 32-texel pitch stores eight blocks per row.
            offset = (block_y * 8 + block_x) * 8
            struct.pack_into("<2HI", source, offset, rgb565, 0, 0)
        # Swap red and blue, keep green, and force alpha to one.
        swizzle = 2 | (1 << 3) | (0 << 6) | (5 << 9)
        fetch = TextureFetch(
            (1 << 22 | 2, 18, (6 - 1) | ((5 - 1) << 13), swizzle << 1, 0, 1 << 9)
        )

        texture = _decode_texture(bytes(source), fetch, "partial.36t")

        self.assertEqual((texture.width, texture.height), (6, 5))
        expected = bytearray()
        for y in range(5):
            for x in range(6):
                red, green, blue = colors[x // 4, y // 4][1]
                expected += bytes((blue, green, red, 255))
        self.assertEqual(texture.rgba, bytes(expected))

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
