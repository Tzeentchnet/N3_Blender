from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math
from pathlib import Path
import struct

from .errors import N3FormatError
from .package import PackageEntry, PackageFile, load_pak


CAMERA_FORMAT_PROFILE = "n3.cam.generic-v2-bounded-state-v1"
CAMERA_BYTE_ORDER = "big-endian"
CAMERA_MAGIC_PREFIX = b"GenericCamVer2.00\0"
CAMERA_VERSION = 100
CAMERA_EMPTY_VERSION = 0
CAMERA_CATEGORY_COUNT = 6
CAMERA_STATE_SIZE = 109

_CAMERA_BASE_HEADER_SIZE = 24
_CAMERA_HEADER_SIZE = 48
_MAX_SOURCE_SIZE = 16 * 1024 * 1024
_MAX_CATEGORY_ENTRIES = 1_000_000
_MAX_ABSOLUTE_VALUE = 2_000_000.0
_MIN_FIELD_OF_VIEW = 0.05
_MAX_FIELD_OF_VIEW = 1.5
_FIELD_OF_VIEW_STEP = 0.005
_FIELD_OF_VIEW_TOLERANCE = 2e-5


@dataclass(frozen=True)
class CameraState:
    index: int
    offset: int
    run_index: int
    index_in_run: int
    eye_position: tuple[float, float, float]
    target_position: tuple[float, float, float]
    field_of_view: float
    control_values: tuple[int, int, int]
    unassigned_scalars: tuple[float, float]
    opaque_data: bytes = field(repr=False)

    @property
    def raw_bytes(self) -> bytes:
        return (
            struct.pack(
                ">7f3I2f",
                *self.eye_position,
                *self.target_position,
                self.field_of_view,
                *self.control_values,
                *self.unassigned_scalars,
            )
            + self.opaque_data
        )

    @property
    def opaque_tail(self) -> bytes:
        return self.opaque_data

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.raw_bytes).hexdigest()

    @property
    def opaque_tail_sha256(self) -> str:
        return hashlib.sha256(self.opaque_data).hexdigest()


@dataclass(frozen=True)
class CameraOpaqueRange:
    offset: int
    data: bytes = field(repr=False)

    @property
    def size(self) -> int:
        return len(self.data)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


@dataclass(frozen=True)
class CameraFile:
    header_padding: bytes = field(repr=False)
    category_counts: tuple[int, int, int, int, int, int]
    states: tuple[CameraState, ...]
    opaque_ranges: tuple[CameraOpaqueRange, ...]
    empty: bool
    source_label: str
    source_size: int
    source_sha256: str
    format_profile: str
    byte_order: str
    source_bytes: bytes = field(repr=False, compare=False)

    @property
    def state_count(self) -> int:
        return len(self.states)

    @property
    def run_count(self) -> int:
        if not self.states:
            return 0
        return self.states[-1].run_index + 1

    @property
    def payload_size(self) -> int:
        return 0 if self.empty else self.source_size - _CAMERA_HEADER_SIZE

    @property
    def recognized_state_bytes(self) -> int:
        return self.state_count * CAMERA_STATE_SIZE

    @property
    def opaque_bytes(self) -> int:
        return sum(item.size for item in self.opaque_ranges)

    @property
    def recognized_state_ratio(self) -> float:
        if not self.payload_size:
            return 1.0
        return self.recognized_state_bytes / self.payload_size


@dataclass(frozen=True)
class PackagedCamera:
    package_path: Path
    package: PackageFile
    entry: PackageEntry
    camera: CameraFile


@dataclass(frozen=True)
class PackagedCameraSet:
    package_path: Path
    package: PackageFile
    cameras: tuple[PackagedCamera, ...]

    @property
    def user_cameras(self) -> tuple[PackagedCamera, ...]:
        return tuple(
            item
            for item in self.cameras
            if item.entry.name.casefold().startswith("user_")
        )


def _quantized_field_of_view(value: float) -> bool:
    quantized = round(value / _FIELD_OF_VIEW_STEP) * _FIELD_OF_VIEW_STEP
    return abs(value - quantized) <= _FIELD_OF_VIEW_TOLERANCE


def _camera_state_values(
    data: bytes,
    offset: int,
) -> tuple[
    tuple[float, float, float],
    tuple[float, float, float],
    float,
    tuple[int, int, int],
    tuple[float, float],
] | None:
    if offset + CAMERA_STATE_SIZE > len(data):
        return None
    values = struct.unpack_from(">7f3I2f", data, offset)
    floats = values[:7]
    if not all(
        math.isfinite(value) and abs(value) <= _MAX_ABSOLUTE_VALUE
        for value in floats
    ):
        return None
    field_of_view = floats[6]
    if not (
        _MIN_FIELD_OF_VIEW <= field_of_view <= _MAX_FIELD_OF_VIEW
        and _quantized_field_of_view(field_of_view)
    ):
        return None
    eye_position = tuple(floats[:3])
    target_position = tuple(floats[3:6])
    if math.dist(eye_position, target_position) <= 1e-4:
        return None
    control_values = tuple(values[7:10])
    if (
        control_values[0] > 9
        or control_values[1] > 9
        or control_values[2] > 2
    ):
        return None
    unassigned_scalars = tuple(values[10:12])
    if not all(
        math.isfinite(value) and abs(value) <= _MAX_ABSOLUTE_VALUE
        for value in unassigned_scalars
    ):
        return None
    if struct.unpack_from(">I", data, offset + 52)[0] > 1:
        return None
    if data[offset + 56] not in {0, 1}:
        return None
    if data[offset + 57] not in {0, 1}:
        return None
    if data[offset + 58 : offset + 89] != bytes(31):
        return None
    return (
        eye_position,
        target_position,
        field_of_view,
        control_values,
        unassigned_scalars,
    )


def parse_camera(
    data: bytes,
    *,
    label: str = "CAM asset",
) -> CameraFile:
    if len(data) > _MAX_SOURCE_SIZE:
        raise N3FormatError(
            f"{label}: CAM file exceeds {_MAX_SOURCE_SIZE} bytes"
        )
    if len(data) < _CAMERA_BASE_HEADER_SIZE:
        raise N3FormatError(
            f"{label}: CAM file is shorter than its header"
        )
    if data[:18] != CAMERA_MAGIC_PREFIX:
        raise N3FormatError(
            f"{label}: unsupported CAM magic {data[:18]!r}"
        )
    header_padding = data[18:20]
    version = struct.unpack_from(">I", data, 20)[0]
    if version == CAMERA_EMPTY_VERSION:
        if len(data) != _CAMERA_BASE_HEADER_SIZE:
            raise N3FormatError(
                f"{label}: empty CAM profile has {len(data)} bytes; "
                f"expected {_CAMERA_BASE_HEADER_SIZE}"
            )
        return CameraFile(
            header_padding=header_padding,
            category_counts=(0, 0, 0, 0, 0, 0),
            states=(),
            opaque_ranges=(),
            empty=True,
            source_label=label,
            source_size=len(data),
            source_sha256=hashlib.sha256(data).hexdigest(),
            format_profile=CAMERA_FORMAT_PROFILE,
            byte_order=CAMERA_BYTE_ORDER,
            source_bytes=data,
        )
    if version != CAMERA_VERSION:
        raise N3FormatError(
            f"{label}: unsupported CAM version {version}"
        )
    if len(data) < _CAMERA_HEADER_SIZE + CAMERA_STATE_SIZE:
        raise N3FormatError(
            f"{label}: nonempty CAM file is too short for its header "
            "and one bounded state"
        )
    category_counts = struct.unpack_from(
        f">{CAMERA_CATEGORY_COUNT}I",
        data,
        _CAMERA_BASE_HEADER_SIZE,
    )
    if sum(category_counts) > _MAX_CATEGORY_ENTRIES:
        raise N3FormatError(
            f"{label}: CAM category entries exceed "
            f"{_MAX_CATEGORY_ENTRIES}"
        )

    states = []
    opaque_ranges = []
    scan_offset = _CAMERA_HEADER_SIZE
    consumed_offset = _CAMERA_HEADER_SIZE
    previous_state_end = None
    run_index = -1
    index_in_run = 0
    while scan_offset + CAMERA_STATE_SIZE <= len(data):
        values = _camera_state_values(data, scan_offset)
        if values is None:
            scan_offset += 1
            continue
        if scan_offset > consumed_offset:
            opaque_ranges.append(
                CameraOpaqueRange(
                    offset=consumed_offset,
                    data=data[consumed_offset:scan_offset],
                )
            )
        if previous_state_end != scan_offset:
            run_index += 1
            index_in_run = 0
        else:
            index_in_run += 1
        (
            eye_position,
            target_position,
            field_of_view,
            control_values,
            unassigned_scalars,
        ) = values
        states.append(
            CameraState(
                index=len(states),
                offset=scan_offset,
                run_index=run_index,
                index_in_run=index_in_run,
                eye_position=eye_position,
                target_position=target_position,
                field_of_view=field_of_view,
                control_values=control_values,
                unassigned_scalars=unassigned_scalars,
                opaque_data=data[
                    scan_offset + 48 : scan_offset + CAMERA_STATE_SIZE
                ],
            )
        )
        scan_offset += CAMERA_STATE_SIZE
        consumed_offset = scan_offset
        previous_state_end = scan_offset
    if consumed_offset < len(data):
        opaque_ranges.append(
            CameraOpaqueRange(
                offset=consumed_offset,
                data=data[consumed_offset:],
            )
        )
    if not states:
        raise N3FormatError(
            f"{label}: nonempty CAM file has no bounded 109-byte states"
        )
    if states[0].offset < _CAMERA_HEADER_SIZE:
        raise AssertionError("CAM state precedes its header")
    return CameraFile(
        header_padding=header_padding,
        category_counts=category_counts,
        states=tuple(states),
        opaque_ranges=tuple(opaque_ranges),
        empty=False,
        source_label=label,
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
        format_profile=CAMERA_FORMAT_PROFILE,
        byte_order=CAMERA_BYTE_ORDER,
        source_bytes=data,
    )


def camera_set_from_package(
    package_path: str | Path,
    package: PackageFile,
) -> PackagedCameraSet:
    source = Path(package_path)
    entries = tuple(
        entry
        for entry in package.entries
        if entry.name.casefold().endswith(".cam")
    )
    if not entries:
        raise N3FormatError(f"{source}: package has no .CAM members")
    cameras = tuple(
        PackagedCamera(
            package_path=source,
            package=package,
            entry=entry,
            camera=parse_camera(
                package.member_bytes(entry),
                label=f"{source}:{entry.name}",
            ),
        )
        for entry in entries
    )
    return PackagedCameraSet(source, package, cameras)


def load_camera(path: str | Path) -> CameraFile:
    source = Path(path)
    try:
        if source.stat().st_size > _MAX_SOURCE_SIZE:
            raise N3FormatError(
                f"{source}: CAM file exceeds {_MAX_SOURCE_SIZE} bytes"
            )
        data = source.read_bytes()
    except OSError as error:
        raise OSError(f"Could not read N3 CAM {source}: {error}") from error
    return parse_camera(data, label=str(source))


def load_packaged_cameras(path: str | Path) -> PackagedCameraSet:
    source = Path(path)
    return camera_set_from_package(source, load_pak(source))
