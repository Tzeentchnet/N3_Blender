from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import math
from pathlib import Path
import struct
import zlib

from .errors import N3FormatError


_HEADER_SIZE = 0x1000
_MAX_CACHED_BLOCKS = 65536
_HEADER_VERSION = 0x00030001
_MAX_UNCOMPRESSED_SIZE = 512 * 1024 * 1024
_FETCH = struct.Struct(">6I")

_FORMAT_R8 = 2
_FORMAT_RGBA8 = 6
_FORMAT_RG8 = 10
_FORMAT_DXT1 = 18
_FORMAT_DXT3 = 19
_FORMAT_DXT5 = 20

TEXTURE_FORMAT_PROFILE = "n3.36t.read-v3"
TEXTURE_BYTE_ORDER = "big-endian"


@dataclass(frozen=True)
class TextureFetch:
    dwords: tuple[int, int, int, int, int, int]

    @property
    def resource_type(self) -> int:
        return self.dwords[0] & 3

    @property
    def tiled(self) -> bool:
        return bool(self.dwords[0] >> 31)

    @property
    def pitch(self) -> int:
        return ((self.dwords[0] >> 22) & 0x1FF) << 5

    @property
    def format(self) -> int:
        return self.dwords[1] & 0x3F

    @property
    def endian(self) -> int:
        return (self.dwords[1] >> 6) & 3

    @property
    def width(self) -> int:
        mask = 0x7FF if self.dimension == 2 else 0x1FFF
        return (self.dwords[2] & mask) + 1

    @property
    def height(self) -> int:
        if self.dimension == 2:
            return ((self.dwords[2] >> 11) & 0x7FF) + 1
        return ((self.dwords[2] >> 13) & 0x1FFF) + 1

    @property
    def depth(self) -> int:
        if self.dimension == 2:
            return ((self.dwords[2] >> 22) & 0x3FF) + 1
        return 1

    @property
    def swizzle(self) -> int:
        return (self.dwords[3] >> 1) & 0xFFF

    @property
    def dimension(self) -> int:
        return (self.dwords[5] >> 9) & 3

    @property
    def packed_mips(self) -> bool:
        return bool((self.dwords[5] >> 11) & 1)


@dataclass(frozen=True)
class TextureImage:
    width: int
    height: int
    rgba: bytes
    format_id: int
    source_label: str
    dimension: int = 1
    depth: int = 1
    preview_layer: str = "2d"
    source_size: int = 0
    source_sha256: str = ""
    format_profile: str = TEXTURE_FORMAT_PROFILE
    byte_order: str = TEXTURE_BYTE_ORDER
    payload_mode: str = "zlib"
    source_bytes: bytes = field(default=b"", repr=False, compare=False)

    @property
    def has_transparency(self) -> bool:
        return any(alpha != 255 for alpha in self.rgba[3::4])


def _tiled_offset_outer(
    y: int, width: int, log2_bytes_per_block: int
) -> int:
    macro = (
        ((y >> 5) * (width >> 5)) << (log2_bytes_per_block + 7)
    )
    micro = ((y & 6) << 2) << log2_bytes_per_block
    return (
        macro
        + ((micro & ~0xF) << 1)
        + (micro & 0xF)
        + ((y & 8) << (3 + log2_bytes_per_block))
        + ((y & 1) << 4)
    )


def _tiled_offset_inner(
    x: int,
    y: int,
    log2_bytes_per_block: int,
    base_offset: int,
) -> int:
    macro = (x >> 5) << (log2_bytes_per_block + 7)
    micro = (x & 7) << log2_bytes_per_block
    offset = (
        base_offset
        + macro
        + ((micro & ~0xF) << 1)
        + (micro & 0xF)
    )
    return (
        ((offset & ~0x1FF) << 3)
        + ((offset & 0x1C0) << 2)
        + (offset & 0x3F)
        + ((y & 16) << 7)
        + (((((y & 8) >> 2) + (x >> 3)) & 3) << 6)
    )


def _tiled_offset_3d(
    x: int,
    y: int,
    z: int,
    pitch_aligned: int,
    height_aligned: int,
    log2_bytes_per_block: int,
) -> int:
    outer_blocks = (
        (
            (
                (z >> 2) * (height_aligned >> 4)
                + (y >> 4)
            )
            * (pitch_aligned >> 5)
            + (x >> 5)
        )
        << 7
    )
    inner_blocks = (
        ((z & 3) << 5)
        | (((y >> 1) & 3) << 3)
        | (x & 7)
    )
    outer_inner_bytes = (
        (outer_blocks | inner_blocks) << log2_bytes_per_block
    )
    bank = ((y >> 3) ^ (z >> 2)) & 1
    pipe = ((x >> 3) & 3) ^ (bank << 1)
    return (
        ((y & 1) << 4)
        | (pipe << 6)
        | (bank << 11)
        | (outer_inner_bytes & 0xF)
        | (((outer_inner_bytes >> 4) & 1) << 5)
        | (((outer_inner_bytes >> 5) & 7) << 8)
        | ((outer_inner_bytes >> 8) << 12)
    )


def _swap_endian(raw: bytes, mode: int) -> bytes:
    data = bytearray(raw)
    if mode == 1:
        for index in range(0, len(data) - 1, 2):
            data[index], data[index + 1] = (
                data[index + 1],
                data[index],
            )
    elif mode == 2:
        for index in range(0, len(data) - 3, 4):
            data[index : index + 4] = reversed(data[index : index + 4])
    elif mode == 3:
        for index in range(0, len(data) - 3, 4):
            data[index], data[index + 2] = (
                data[index + 2],
                data[index],
            )
            data[index + 1], data[index + 3] = (
                data[index + 3],
                data[index + 1],
            )
    elif mode != 0:
        raise N3FormatError(f"Unsupported Xenos endian mode {mode}")
    return bytes(data)


def _rgb565(color: int) -> tuple[int, int, int, int]:
    return (
        ((color >> 11) & 31) * 255 // 31,
        ((color >> 5) & 63) * 255 // 63,
        (color & 31) * 255 // 31,
        255,
    )


def _decode_color_block(block: bytes, *, bc1: bool) -> bytes:
    """Decode one BC color block to sixteen row-major RGBA8 pixels."""
    color0 = block[0] | (block[1] << 8)
    color1 = block[2] | (block[3] << 8)
    first = _rgb565(color0)
    second = _rgb565(color1)
    if color0 > color1 or not bc1:
        third = (
            *((2 * a + b) // 3 for a, b in zip(first[:3], second[:3])),
            255,
        )
        fourth = (
            *((a + 2 * b) // 3 for a, b in zip(first[:3], second[:3])),
            255,
        )
    else:
        third = (
            *((a + b) // 2 for a, b in zip(first[:3], second[:3])),
            255,
        )
        fourth = (0, 0, 0, 0)
    palette = (bytes(first), bytes(second), bytes(third), bytes(fourth))

    selectors = int.from_bytes(block[4:8], "little")
    return b"".join(
        [palette[(selectors >> shift) & 3] for shift in range(0, 32, 2)]
    )


def _decode_alpha_block(block: bytes) -> list[int]:
    palette = [block[0], block[1]]
    if palette[0] > palette[1]:
        palette.extend(
            (
                (7 - weight) * palette[0] + weight * palette[1]
            )
            // 7
            for weight in range(1, 7)
        )
    else:
        palette.extend(
            (
                (5 - weight) * palette[0] + weight * palette[1]
            )
            // 5
            for weight in range(1, 5)
        )
        palette.extend((0, 255))
    selectors = int.from_bytes(block[2:8], "little")
    return [
        palette[(selectors >> (pixel * 3)) & 7]
        for pixel in range(16)
    ]


def _decode_block(format_id: int, block: bytes) -> bytes:
    """Decode one block to row-major RGBA8 pixels."""
    if format_id == _FORMAT_R8:
        return bytes((block[0], block[0], block[0], 255))
    if format_id == _FORMAT_RGBA8:
        return block
    if format_id == _FORMAT_RG8:
        return bytes((block[0], block[1], 0, 255))
    if format_id == _FORMAT_DXT1:
        return _decode_color_block(block, bc1=True)
    pixels = bytearray(_decode_color_block(block[8:16], bc1=False))
    if format_id == _FORMAT_DXT3:
        pixels[3::4] = bytes(
            ((block[pixel // 2] >> ((pixel & 1) * 4)) & 15) * 17
            for pixel in range(16)
        )
        return bytes(pixels)
    if format_id == _FORMAT_DXT5:
        pixels[3::4] = bytes(_decode_alpha_block(block[:8]))
        return bytes(pixels)
    raise N3FormatError(f"Unsupported 36T texture format {format_id}")


def _packed_mip_offset(
    fetch: TextureFetch,
    block_size: int,
) -> tuple[int, int]:
    if not fetch.packed_mips:
        return 0, 0
    width_log = math.ceil(math.log2(fetch.width))
    height_log = math.ceil(math.log2(fetch.height))
    if min(width_log, height_log) > 4:
        return 0, 0
    if width_log > height_log:
        return 0, 16 // block_size
    return 16 // block_size, 0


def _decode_texture(
    source: bytes, fetch: TextureFetch, label: str
) -> TextureImage:
    if fetch.resource_type != 2:
        raise N3FormatError(
            f"{label}: unsupported Xenos resource type "
            f"{fetch.resource_type}"
        )
    if fetch.dimension not in {1, 2, 3}:
        raise N3FormatError(
            f"{label}: unsupported Xenos texture dimension "
            f"{fetch.dimension}"
        )
    if fetch.format not in {
        _FORMAT_R8,
        _FORMAT_RGBA8,
        _FORMAT_RG8,
        _FORMAT_DXT1,
        _FORMAT_DXT3,
        _FORMAT_DXT5,
    }:
        raise N3FormatError(
            f"{label}: unsupported 36T format {fetch.format}"
        )
    if not 1 <= fetch.width <= 8192 or not 1 <= fetch.height <= 8192:
        raise N3FormatError(
            f"{label}: invalid texture dimensions "
            f"{fetch.width}x{fetch.height}"
        )
    if not 1 <= fetch.depth <= 1024:
        raise N3FormatError(
            f"{label}: invalid texture depth {fetch.depth}"
        )

    if fetch.format == _FORMAT_R8:
        block_size = 1
        block_bytes = 1
        log2_bytes = 0
    elif fetch.format == _FORMAT_RG8:
        block_size = 1
        block_bytes = 2
        log2_bytes = 1
    elif fetch.format == _FORMAT_RGBA8:
        block_size = 1
        block_bytes = 4
        log2_bytes = 2
    else:
        block_size = 4
        block_bytes = 8 if fetch.format == _FORMAT_DXT1 else 16
        log2_bytes = 3 if block_bytes == 8 else 4
    blocks_x = (fetch.width + block_size - 1) // block_size
    blocks_y = (fetch.height + block_size - 1) // block_size
    pitch_blocks = max(fetch.pitch // block_size, blocks_x)
    if fetch.tiled or fetch.dimension == 2:
        pitch_blocks = (pitch_blocks + 31) & ~31
    height_blocks = (blocks_y + 31) & ~31
    pack_x, pack_y = (
        (0, 0)
        if fetch.dimension == 2
        else _packed_mip_offset(fetch, block_size)
    )

    # Fetch fields decode on every access, so read them once for the loop.
    width = fetch.width
    height = fetch.height
    format_id = fetch.format
    endian = fetch.endian
    tiled = fetch.tiled
    volume = fetch.dimension == 2
    row_bytes = block_size * 4
    decoded: dict[bytes, bytes] = {}
    rgba = bytearray(width * height * 4)
    for block_y in range(blocks_y):
        row_offset = (
            _tiled_offset_outer(
                block_y + pack_y, pitch_blocks, log2_bytes
            )
            if tiled
            else 0
        )
        for block_x in range(blocks_x):
            if volume and tiled:
                source_offset = _tiled_offset_3d(
                    block_x,
                    block_y,
                    0,
                    pitch_blocks,
                    height_blocks,
                    log2_bytes,
                )
            elif volume:
                source_offset = (
                    block_y * pitch_blocks + block_x
                ) * block_bytes
            elif tiled:
                tiled_offset = _tiled_offset_inner(
                    block_x + pack_x,
                    block_y + pack_y,
                    log2_bytes,
                    row_offset,
                )
                source_offset = (tiled_offset >> log2_bytes) * block_bytes
            else:
                source_offset = (
                    (block_y + pack_y) * pitch_blocks
                    + block_x
                    + pack_x
                ) * block_bytes
            if source_offset + block_bytes > len(source):
                raise N3FormatError(
                    f"{label}: texture block at 0x{source_offset:X} "
                    "exceeds the decompressed payload"
                )
            block = source[source_offset : source_offset + block_bytes]
            pixels = decoded.get(block)
            if pixels is None:
                pixels = _decode_block(format_id, _swap_endian(block, endian))
                if len(decoded) < _MAX_CACHED_BLOCKS:
                    decoded[block] = pixels
            x = block_x * block_size
            visible = min(row_bytes, (width - x) * 4)
            for row in range(min(block_size, height - block_y * block_size)):
                destination = ((block_y * block_size + row) * width + x) * 4
                rgba[destination : destination + visible] = pixels[
                    row * row_bytes : row * row_bytes + visible
                ]

    if fetch.swizzle != 0x688:
        original = bytes(rgba)
        for channel in range(4):
            selector = (fetch.swizzle >> (channel * 3)) & 7
            rgba[channel::4] = (
                original[selector::4]
                if selector < 4
                else (b"\xff" if selector == 5 else b"\0") * (width * height)
            )

    return TextureImage(
        width=fetch.width,
        height=fetch.height,
        rgba=bytes(rgba),
        format_id=fetch.format,
        source_label=label,
        dimension=fetch.dimension,
        depth=fetch.depth,
        preview_layer=(
            "volume-slice-0"
            if fetch.dimension == 2
            else "cube-face-0"
            if fetch.dimension == 3
            else "2d"
        ),
    )


def parse_36t(data: bytes, *, label: str = "36T asset") -> TextureImage:
    if len(data) < _HEADER_SIZE:
        raise N3FormatError(
            f"{label}: file is shorter than the 36T header"
        )
    uncompressed_size, compressed_size, version = struct.unpack_from(
        ">3I", data
    )
    if version != _HEADER_VERSION:
        raise N3FormatError(
            f"{label}: unsupported 36T header version 0x{version:08X}"
        )
    if not 1 <= uncompressed_size <= _MAX_UNCOMPRESSED_SIZE:
        raise N3FormatError(
            f"{label}: invalid decompressed size {uncompressed_size}"
        )
    if (
        compressed_size < 1
        or _HEADER_SIZE + compressed_size > len(data)
    ):
        raise N3FormatError(
            f"{label}: compressed payload size {compressed_size} "
            "exceeds the file"
        )

    fetch = TextureFetch(_FETCH.unpack_from(data, 0x18))
    payload = data[_HEADER_SIZE : _HEADER_SIZE + compressed_size]
    if compressed_size == uncompressed_size:
        source = payload
        payload_mode = "raw"
    else:
        # Never call flush() here: it inflates unconsumed input without a limit.
        decompressor = zlib.decompressobj()
        try:
            source = decompressor.decompress(
                payload, uncompressed_size + 1
            )
        except zlib.error as error:
            raise N3FormatError(
                f"{label}: invalid zlib texture payload: {error}"
            ) from error
        if (
            not decompressor.eof
            or decompressor.unused_data
            or decompressor.unconsumed_tail
            or len(source) != uncompressed_size
        ):
            raise N3FormatError(
                f"{label}: zlib payload produced {len(source)} bytes; "
                f"expected {uncompressed_size}"
            )
        payload_mode = "zlib"
    return replace(
        _decode_texture(source, fetch, label),
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
        source_bytes=data,
        payload_mode=payload_mode,
    )


def load_36t(path: str | Path) -> TextureImage:
    source = Path(path)
    try:
        data = source.read_bytes()
    except OSError as error:
        raise OSError(f"Could not read N3 texture {source}: {error}") from error
    return parse_36t(data, label=str(source))
