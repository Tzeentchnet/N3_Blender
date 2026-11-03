from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math
from pathlib import Path
import struct

from .bsmap import TerrainHeightGrid
from .errors import N3FormatError
from .package import PackageEntry, PackageFile, load_pak


NAVIGATION_FORMAT_PROFILE = "n3.nav.triangle-adjacency-v1"
NAVIGATION_BYTE_ORDER = "big-endian"
NAVIGATION_HEADER_RESERVED = (0, 0, 0, 0)
NAVIGATION_MISSING_NEIGHBOR = 0xFFFFFFFF

_NAVIGATION_HEADER_SIZE = 20
_NAVIGATION_FACE_SIZE = 40
_NAVIGATION_ADJACENCY_SIZE = 12
_NAVIGATION_TAIL_RECORD_SIZE = 8
_MAX_SOURCE_SIZE = 16 * 1024 * 1024
_MAX_FACE_COUNT = 1_000_000
_MAX_TAIL_RECORD_COUNT = 1_000_000


@dataclass(frozen=True)
class NavigationFace:
    index: int
    vertices: tuple[
        tuple[float, float, float],
        tuple[float, float, float],
        tuple[float, float, float],
    ]
    flag: int
    neighbors: tuple[int | None, int | None, int | None]


@dataclass(frozen=True)
class NavigationTailRecord:
    first: int
    second: int


@dataclass(frozen=True)
class NavigationMesh:
    faces: tuple[NavigationFace, ...]
    tail_records: tuple[NavigationTailRecord, ...]
    source_label: str
    source_size: int
    source_sha256: str
    format_profile: str
    byte_order: str
    source_bytes: bytes = field(repr=False, compare=False)

    @property
    def face_count(self) -> int:
        return len(self.faces)

    @property
    def unique_vertex_count(self) -> int:
        return len(
            {
                vertex
                for face in self.faces
                for vertex in face.vertices
            }
        )

    @property
    def boundary_edge_count(self) -> int:
        return sum(
            neighbor is None
            for face in self.faces
            for neighbor in face.neighbors
        )

    @property
    def flag_one_count(self) -> int:
        return sum(face.flag == 1 for face in self.faces)


@dataclass(frozen=True)
class PackagedNavigation:
    package_path: Path
    package: PackageFile
    entry: PackageEntry
    navigation: NavigationMesh


@dataclass(frozen=True)
class NavigationTerrainCorrelation:
    sample_count: int
    exact_match_count: int
    mean_absolute_error: float
    percentile_95_absolute_error: float
    maximum_absolute_error: float

    @property
    def exact_match_ratio(self) -> float:
        return self.exact_match_count / self.sample_count


def _nondegenerate(
    vertices: tuple[
        tuple[float, float, float],
        tuple[float, float, float],
        tuple[float, float, float],
    ],
) -> bool:
    a, b, c = vertices
    ab = tuple(b[index] - a[index] for index in range(3))
    ac = tuple(c[index] - a[index] for index in range(3))
    cross = (
        ab[1] * ac[2] - ab[2] * ac[1],
        ab[2] * ac[0] - ab[0] * ac[2],
        ab[0] * ac[1] - ab[1] * ac[0],
    )
    return sum(value * value for value in cross) > 1e-12


def parse_navigation(
    data: bytes,
    *,
    label: str = "NAV asset",
) -> NavigationMesh:
    if len(data) > _MAX_SOURCE_SIZE:
        raise N3FormatError(
            f"{label}: NAV file exceeds {_MAX_SOURCE_SIZE} bytes"
        )
    if len(data) < _NAVIGATION_HEADER_SIZE + 4:
        raise N3FormatError(
            f"{label}: NAV file is shorter than its header"
        )
    reserved = struct.unpack_from(">4I", data)
    if reserved != NAVIGATION_HEADER_RESERVED:
        raise N3FormatError(
            f"{label}: unsupported NAV reserved header {reserved}"
        )
    face_count = struct.unpack_from(">I", data, 16)[0]
    if not 1 <= face_count <= _MAX_FACE_COUNT:
        raise N3FormatError(
            f"{label}: invalid NAV face count {face_count}"
        )
    faces_end = (
        _NAVIGATION_HEADER_SIZE
        + face_count * _NAVIGATION_FACE_SIZE
    )
    adjacency_end = (
        faces_end
        + face_count * _NAVIGATION_ADJACENCY_SIZE
    )
    if adjacency_end + 4 > len(data):
        raise N3FormatError(
            f"{label}: NAV face or adjacency arrays exceed the "
            f"{len(data)}-byte file"
        )
    tail_count = struct.unpack_from(">I", data, adjacency_end)[0]
    if tail_count > _MAX_TAIL_RECORD_COUNT:
        raise N3FormatError(
            f"{label}: NAV tail record count {tail_count} exceeds "
            f"{_MAX_TAIL_RECORD_COUNT}"
        )
    expected_size = (
        adjacency_end
        + 4
        + tail_count * _NAVIGATION_TAIL_RECORD_SIZE
    )
    if len(data) != expected_size:
        raise N3FormatError(
            f"{label}: NAV file has {len(data)} bytes; expected "
            f"{expected_size} from its declared counts"
        )

    face_values = []
    for index in range(face_count):
        offset = _NAVIGATION_HEADER_SIZE + index * _NAVIGATION_FACE_SIZE
        unpacked = struct.unpack_from(">9fI", data, offset)
        coordinates = unpacked[:9]
        if not all(math.isfinite(value) for value in coordinates):
            raise N3FormatError(
                f"{label}: NAV face {index} has a non-finite vertex"
            )
        vertices = (
            tuple(coordinates[0:3]),
            tuple(coordinates[3:6]),
            tuple(coordinates[6:9]),
        )
        if not _nondegenerate(vertices):
            raise N3FormatError(
                f"{label}: NAV face {index} is degenerate"
            )
        flag = unpacked[9]
        if flag not in {0, 1}:
            raise N3FormatError(
                f"{label}: NAV face {index} has unsupported flag {flag}"
            )
        face_values.append((vertices, flag))

    adjacency_values = []
    for index in range(face_count):
        offset = faces_end + index * _NAVIGATION_ADJACENCY_SIZE
        raw_neighbors = struct.unpack_from(">3I", data, offset)
        neighbors = tuple(
            None
            if neighbor == NAVIGATION_MISSING_NEIGHBOR
            else neighbor
            for neighbor in raw_neighbors
        )
        present = tuple(
            neighbor for neighbor in neighbors if neighbor is not None
        )
        if len(set(present)) != len(present):
            raise N3FormatError(
                f"{label}: NAV face {index} repeats an adjacency"
            )
        for neighbor in present:
            if neighbor >= face_count:
                raise N3FormatError(
                    f"{label}: NAV face {index} references out-of-range "
                    f"neighbor {neighbor}"
                )
            if neighbor == index:
                raise N3FormatError(
                    f"{label}: NAV face {index} references itself"
                )
        adjacency_values.append(neighbors)

    for index, neighbors in enumerate(adjacency_values):
        vertices = set(face_values[index][0])
        for neighbor in neighbors:
            if neighbor is None:
                continue
            if index not in adjacency_values[neighbor]:
                raise N3FormatError(
                    f"{label}: NAV adjacency {index}->{neighbor} is "
                    "not reciprocal"
                )
            shared_vertices = vertices.intersection(
                face_values[neighbor][0]
            )
            if len(shared_vertices) != 2:
                raise N3FormatError(
                    f"{label}: NAV adjacent faces {index} and "
                    f"{neighbor} do not share one exact edge"
                )

    faces = tuple(
        NavigationFace(
            index=index,
            vertices=vertices,
            flag=flag,
            neighbors=adjacency_values[index],
        )
        for index, (vertices, flag) in enumerate(face_values)
    )
    tail_records = tuple(
        NavigationTailRecord(
            *struct.unpack_from(
                ">2I",
                data,
                adjacency_end
                + 4
                + index * _NAVIGATION_TAIL_RECORD_SIZE,
            )
        )
        for index in range(tail_count)
    )
    return NavigationMesh(
        faces=faces,
        tail_records=tail_records,
        source_label=label,
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
        format_profile=NAVIGATION_FORMAT_PROFILE,
        byte_order=NAVIGATION_BYTE_ORDER,
        source_bytes=data,
    )


def correlate_navigation_terrain(
    navigation: NavigationMesh,
    terrain: TerrainHeightGrid,
) -> NavigationTerrainCorrelation:
    errors = []
    for face in navigation.faces:
        for vertex in face.vertices:
            source_x, source_y, source_z = vertex
            terrain_height = terrain.sample_height(source_x, source_z)
            if terrain_height is None:
                raise N3FormatError(
                    f"{navigation.source_label}: NAV face {face.index} "
                    f"vertex ({source_x}, {source_z}) cannot be sampled "
                    "from the paired terrain"
                )
            errors.append(abs(source_y - terrain_height))
    ordered = sorted(errors)
    percentile_index = int(0.95 * (len(ordered) - 1))
    return NavigationTerrainCorrelation(
        sample_count=len(errors),
        exact_match_count=sum(error <= 1e-6 for error in errors),
        mean_absolute_error=sum(errors) / len(errors),
        percentile_95_absolute_error=ordered[percentile_index],
        maximum_absolute_error=ordered[-1],
    )


def navigation_from_package(
    package_path: str | Path,
    package: PackageFile,
) -> PackagedNavigation:
    source = Path(package_path)
    entries = tuple(
        entry
        for entry in package.entries
        if entry.name.casefold().endswith(".nav")
    )
    if not entries:
        raise N3FormatError(f"{source}: package has no .NAV member")
    if len(entries) > 1:
        raise N3FormatError(
            f"{source}: package has {len(entries)} .NAV members; "
            "selection is ambiguous"
        )
    entry = entries[0]
    navigation = parse_navigation(
        package.member_bytes(entry),
        label=f"{source}:{entry.name}",
    )
    return PackagedNavigation(source, package, entry, navigation)


def load_navigation(path: str | Path) -> NavigationMesh:
    source = Path(path)
    try:
        if source.stat().st_size > _MAX_SOURCE_SIZE:
            raise N3FormatError(
                f"{source}: NAV file exceeds {_MAX_SOURCE_SIZE} bytes"
            )
        data = source.read_bytes()
    except OSError as error:
        raise OSError(f"Could not read N3 NAV {source}: {error}") from error
    return parse_navigation(data, label=str(source))


def load_packaged_navigation(
    path: str | Path,
) -> PackagedNavigation:
    source = Path(path)
    return navigation_from_package(source, load_pak(source))
