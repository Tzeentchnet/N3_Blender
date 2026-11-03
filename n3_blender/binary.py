from __future__ import annotations

from dataclasses import dataclass
import struct

from .errors import N3FormatError


_U16_BE = struct.Struct(">H")
_U32_BE = struct.Struct(">I")
_F32_BE = struct.Struct(">f")


@dataclass
class BinaryReader:
    data: bytes
    offset: int = 0
    label: str = "asset"

    def require(self, size: int, field: str) -> None:
        if size < 0 or self.offset < 0 or self.offset + size > len(self.data):
            raise N3FormatError(
                f"{self.label}: truncated {field} at 0x{self.offset:X} "
                f"(need {size} bytes, file has {len(self.data)})"
            )

    def seek(self, offset: int, field: str = "offset") -> None:
        if offset < 0 or offset > len(self.data):
            raise N3FormatError(
                f"{self.label}: invalid {field} 0x{offset:X} for "
                f"{len(self.data)}-byte file"
            )
        self.offset = offset

    def read_bytes(self, size: int, field: str) -> bytes:
        self.require(size, field)
        start = self.offset
        self.offset += size
        return self.data[start : start + size]

    def read_u16(self, field: str) -> int:
        self.require(_U16_BE.size, field)
        value = _U16_BE.unpack_from(self.data, self.offset)[0]
        self.offset += _U16_BE.size
        return value

    def read_u32(self, field: str) -> int:
        self.require(_U32_BE.size, field)
        value = _U32_BE.unpack_from(self.data, self.offset)[0]
        self.offset += _U32_BE.size
        return value

    def read_f32(self, field: str) -> float:
        self.require(_F32_BE.size, field)
        value = _F32_BE.unpack_from(self.data, self.offset)[0]
        self.offset += _F32_BE.size
        return value

    def read_sized_ascii(self, field: str, *, max_size: int = 1024) -> str:
        size = self.read_u32(f"{field} length")
        if size < 1 or size > max_size:
            raise N3FormatError(
                f"{self.label}: invalid {field} length {size} at "
                f"0x{self.offset - 4:X}"
            )
        raw = self.read_bytes(size, field)
        if raw[-1] != 0:
            raise N3FormatError(
                f"{self.label}: {field} is not NUL-terminated at "
                f"0x{self.offset - size:X}"
            )
        try:
            return raw[:-1].decode("ascii")
        except UnicodeDecodeError as error:
            raise N3FormatError(
                f"{self.label}: {field} is not ASCII at "
                f"0x{self.offset - size:X}"
            ) from error


def decode_fixed_ascii(raw: bytes, field: str, label: str) -> str:
    value, separator, trailing = raw.partition(b"\0")
    if not separator:
        raise N3FormatError(f"{label}: {field} is not NUL-terminated")
    if any(trailing):
        raise N3FormatError(f"{label}: {field} has nonzero trailing bytes")
    try:
        return value.decode("ascii")
    except UnicodeDecodeError as error:
        raise N3FormatError(f"{label}: {field} is not ASCII") from error
