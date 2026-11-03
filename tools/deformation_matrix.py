"""Sanitized character-deformation evidence and a Blender-independent oracle.

The oracle uses the currently hypothesized source row-vector convention.  Its
outputs are structural research evidence, not runtime or visual validation.
"""

from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import struct
import sys
from typing import Any, NoReturn

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from n3_blender.animation import parse_character_ba  # noqa: E402
from n3_blender.character import (  # noqa: E402
    inventory_character_package_detailed,
    load_character_candidate,
    load_character_package_pair,
)
from n3_blender.errors import (  # noqa: E402
    BA_INVERSE_BIND_PROFILE,
    BA_TRAILING_DATA,
    BM_INVALID_MESH_RECORD,
    BM_UNSUPPORTED_HEADER,
    BM_WEIGHTS_WITHOUT_BONE_INDICES,
    CHARACTER_NON_MARKER_2,
    N3FormatError,
)


SCHEMA = "n3.deformation-evidence-matrix"
VERSION = 1
DEFAULT_SHAPES = ((75, 162), (91, 43), (91, 45), (94, 117))
FORMAT_REJECTIONS = frozenset(
    (
        BA_INVERSE_BIND_PROFILE,
        BA_TRAILING_DATA,
        BM_INVALID_MESH_RECORD,
        BM_UNSUPPORTED_HEADER,
        BM_WEIGHTS_WITHOUT_BONE_INDICES,
        CHARACTER_NON_MARKER_2,
    )
)
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024
_MATRIX_EPSILON = 1e-12

Matrix = tuple[tuple[float, ...], ...]
Point = tuple[float, float, float]
PreparedVertex = tuple[Point, tuple[tuple[int, float], ...]]
IDENTITY: Matrix = (
    (1.0, 0.0, 0.0, 0.0),
    (0.0, 1.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
)


class OracleError(ValueError):
    """The supplied pose, hierarchy, palette, or comparison is invalid."""


def _matrix(value: Any) -> Matrix:
    if len(value) != 4 or any(len(row) != 4 for row in value):
        raise OracleError("a matrix must have four rows of four components")
    result = tuple(tuple(float(component) for component in row) for row in value)
    if not all(math.isfinite(component) for row in result for component in row):
        raise OracleError("a matrix contains a non-finite component")
    return result


def multiply(left: Matrix, right: Matrix) -> Matrix:
    left, right = _matrix(left), _matrix(right)
    return tuple(
        tuple(sum(left[i][k] * right[k][j] for k in range(4)) for j in range(4))
        for i in range(4)
    )


def transpose(matrix: Matrix) -> Matrix:
    matrix = _matrix(matrix)
    return tuple(tuple(matrix[j][i] for j in range(4)) for i in range(4))


def inverse(matrix: Matrix) -> Matrix:
    """Invert an arbitrary finite 4x4 matrix by scaled-pivot Gauss-Jordan."""
    matrix = _matrix(matrix)
    rows = [list(row) + list(identity) for row, identity in zip(matrix, IDENTITY)]
    scales = [max(abs(component) for component in row[:4]) for row in rows]
    if any(scale == 0.0 for scale in scales):
        raise OracleError("singular matrix")
    for column in range(4):
        pivot = max(
            range(column, 4), key=lambda row: abs(rows[row][column]) / scales[row]
        )
        if abs(rows[pivot][column]) <= _MATRIX_EPSILON * scales[pivot]:
            raise OracleError("singular or numerically singular matrix")
        rows[column], rows[pivot] = rows[pivot], rows[column]
        scales[column], scales[pivot] = scales[pivot], scales[column]
        divisor = rows[column][column]
        rows[column] = [component / divisor for component in rows[column]]
        for row in range(4):
            if row != column:
                factor = rows[row][column]
                rows[row] = [
                    component - factor * pivot_component
                    for component, pivot_component in zip(rows[row], rows[column])
                ]
    return _matrix(tuple(tuple(row[4:]) for row in rows))


def _vector(value: Any, dimensions: int) -> tuple[float, ...]:
    if len(value) != dimensions:
        raise OracleError("incorrect vector dimensions")
    result = tuple(float(component) for component in value)
    if not all(math.isfinite(component) for component in result):
        raise OracleError("non-finite vector")
    return result


def _quaternion(value: Any) -> tuple[float, float, float, float]:
    values = _vector(value, 4)
    length = math.hypot(*values)
    if length <= _MATRIX_EPSILON:
        raise OracleError("zero-length quaternion")
    return tuple(component / length for component in values)  # type: ignore[return-value]


def local_matrix(translation: Any, rotation_xyzw: Any, scale: Any) -> Matrix:
    """Compose the hypothesized source scale, rotation, and translation."""
    tx, ty, tz = _vector(translation, 3)
    x, y, z, w = _quaternion(rotation_xyzw)
    sx, sy, sz = _vector(scale, 3)
    # This is the transpose of the standard column-vector XYZW rotation.
    rotation = (
        (1 - 2 * (y * y + z * z), 2 * (x * y + z * w), 2 * (x * z - y * w)),
        (2 * (x * y - z * w), 1 - 2 * (x * x + z * z), 2 * (y * z + x * w)),
        (2 * (x * z + y * w), 2 * (y * z - x * w), 1 - 2 * (x * x + y * y)),
    )
    return (
        (*(sx * component for component in rotation[0]), 0.0),
        (*(sy * component for component in rotation[1]), 0.0),
        (*(sz * component for component in rotation[2]), 0.0),
        (tx, ty, tz, 1.0),
    )


def _slerp(left: Any, right: Any, factor: float) -> tuple[float, ...]:
    left, right = _quaternion(left), _quaternion(right)
    dot = sum(a * b for a, b in zip(left, right))
    if dot < 0:
        right, dot = tuple(-value for value in right), -dot
    dot = min(1.0, max(-1.0, dot))
    if dot > 0.9995:
        return _quaternion(tuple(a + factor * (b - a) for a, b in zip(left, right)))
    angle = math.acos(dot)
    denominator = math.sin(angle)
    first = math.sin((1.0 - factor) * angle) / denominator
    second = math.sin(factor * angle) / denominator
    return _quaternion(tuple(first * a + second * b for a, b in zip(left, right)))


def sample_keys(
    keys: Any,
    frame: float,
    default: Any,
    *,
    quaternion: bool = False,
) -> tuple[float, ...]:
    """Sample the preview hypothesis, including last-key-wins duplicates."""
    if not math.isfinite(frame):
        raise OracleError("non-finite frame")
    dimensions = 4 if quaternion else len(default)
    default_value = _vector(default, dimensions)
    previous = -1
    for key in keys:
        if (
            not isinstance(key.frame, int)
            or isinstance(key.frame, bool)
            or key.frame < 0
            or key.frame < previous
        ):
            raise OracleError("keys are not in source frame order")
        _vector(key.value, dimensions)
        previous = key.frame
    if not keys or frame < keys[0].frame:
        return _quaternion(default_value) if quaternion else default_value
    right = bisect_right(keys, frame, key=lambda key: key.frame)
    if right == len(keys):
        value = _vector(keys[-1].value, dimensions)
        return _quaternion(value) if quaternion else value
    first, second = keys[right - 1], keys[right]
    factor = (frame - first.frame) / (second.frame - first.frame)
    if quaternion:
        return _slerp(first.value, second.value, factor)
    return tuple(
        a + factor * (b - a)
        for a, b in zip(first.value, second.value, strict=True)
    )


def hierarchical_globals(local_matrices: Any, parents: Any) -> tuple[Matrix, ...]:
    if len(local_matrices) != len(parents) or not parents:
        raise OracleError("hierarchy has inconsistent bone counts")
    result: list[Matrix] = []
    for index, (local, parent) in enumerate(zip(local_matrices, parents, strict=True)):
        local = _matrix(local)
        if parent is None:
            result.append(local)
        elif not isinstance(parent, int) or isinstance(parent, bool) or not 0 <= parent < index:
            raise OracleError("hierarchy parent must be an earlier bone")
        else:
            result.append(multiply(local, result[parent]))
    return tuple(result)


def source_pose(animation: Any, clip_index: int, frame: float) -> tuple[Matrix, ...]:
    if not 0 <= clip_index < len(animation.clips):
        raise OracleError("clip index is out of range")
    clip = animation.clips[clip_index]
    if not 0 <= frame < clip.frame_count or len(clip.tracks) != len(animation.bones):
        raise OracleError("invalid pose frame or track count")
    locals_: list[Matrix] = []
    for index, (bone, track) in enumerate(zip(animation.bones, clip.tracks, strict=True)):
        if bone.index != index or track.bone_index != index or track.interpolation_mode != 2:
            raise OracleError("unsupported or misordered animation track")
        locals_.append(
            local_matrix(
                sample_keys(track.translation_keys, frame, bone.default_translation),
                sample_keys(
                    track.rotation_keys, frame, bone.default_rotation_xyzw, quaternion=True
                ),
                sample_keys(track.scale_keys, frame, bone.default_scale),
            )
        )
    return hierarchical_globals(locals_, tuple(bone.parent_index for bone in animation.bones))


def rebase_target_pose(
    source_pose_row: Matrix,
    source_rest_row: Matrix,
    target_rest_column: Matrix,
    source_to_target_column: Matrix,
) -> Matrix:
    """Return a target-space column pose using explicit basis and actual rest."""
    basis_inverse = inverse(source_to_target_column)
    converted_pose = multiply(
        multiply(source_to_target_column, transpose(source_pose_row)), basis_inverse
    )
    converted_rest = multiply(
        multiply(source_to_target_column, transpose(source_rest_row)), basis_inverse
    )
    return multiply(multiply(converted_pose, inverse(converted_rest)), target_rest_column)


def transform_point_row(point: Any, matrix: Matrix) -> Point:
    x, y, z = _vector(point, 3)
    matrix = _matrix(matrix)
    if any(abs(matrix[index][3] - expected) > 1e-9 for index, expected in enumerate((0, 0, 0, 1))):
        raise OracleError("point transform must be affine")
    return tuple(
        x * matrix[0][column]
        + y * matrix[1][column]
        + z * matrix[2][column]
        + matrix[3][column]
        for column in range(3)
    )  # type: ignore[return-value]


def prepare_vertices(model: Any, animation: Any) -> tuple[PreparedVertex, ...]:
    """Resolve each record-local palette; never infer missing bones."""
    bones: dict[str, int] = {}
    for index, bone in enumerate(animation.bones):
        if bone.index != index or bone.name.casefold() in bones:
            raise OracleError("duplicate or misordered animation bone")
        bones[bone.name.casefold()] = index
    vertices: list[PreparedVertex] = []
    for record in model.records:
        try:
            palette = tuple(bones[name.casefold()] for name in record.bone_palette)
        except KeyError as error:
            raise OracleError("palette bone is missing") from error
        if len(record.positions) != len(record.skin_influences):
            raise OracleError("mesh influences do not match its vertices")
        for position, influence in zip(
            record.positions, record.skin_influences, strict=True
        ):
            if len(influence.bone_indices) != len(influence.weights) or not influence.weights:
                raise OracleError("invalid influence arity")
            weights = _vector(influence.weights, len(influence.weights))
            if any(weight < 0 for weight in weights) or not math.isclose(
                sum(weights), 1.0, rel_tol=0.0, abs_tol=1e-6
            ):
                raise OracleError("weights must be nonnegative and normalized")
            resolved: list[tuple[int, float]] = []
            for index, weight in zip(influence.bone_indices, weights, strict=True):
                if weight == 0:
                    continue
                if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(palette):
                    raise OracleError("weighted palette index is out of range")
                resolved.append((palette[index], weight))
            vertices.append((_vector(position, 3), tuple(resolved)))  # type: ignore[arg-type]
    return tuple(vertices)


def deformation_matrices(animation: Any, globals_: Any) -> tuple[Matrix, ...]:
    if len(animation.bones) != len(globals_):
        raise OracleError("pose bone count does not match the binds")
    return tuple(
        multiply(bone.inverse_bind_matrix, pose)
        for bone, pose in zip(animation.bones, globals_, strict=True)
    )


def skin_vertices(vertices: Any, matrices: Any) -> tuple[Point, ...]:
    """Linear-blend row-vector skinning in the common source mesh space."""
    matrices = tuple(_matrix(matrix) for matrix in matrices)
    result: list[Point] = []
    for position, influences in vertices:
        point = _vector(position, 3)
        total = [0.0, 0.0, 0.0]
        for bone_index, weight in influences:
            if not 0 <= bone_index < len(matrices):
                raise OracleError("bone index is out of range")
            transformed = transform_point_row(point, matrices[bone_index])
            for component in range(3):
                total[component] += weight * transformed[component]
        result.append(tuple(total))  # type: ignore[arg-type]
    return tuple(result)


def matrix_error_metrics(expected: Any, observed: Any, *, per_bone: bool = True) -> dict[str, Any]:
    """Per bone: max absolute entry and RMS over all 16 entries and frames."""
    if not expected or len(expected) != len(observed) or not expected[0]:
        raise OracleError("matrix comparisons need equally sized nonempty frames")
    bone_count = len(expected[0])
    maxima = [0.0] * bone_count
    squares = [0.0] * bone_count
    for left_frame, right_frame in zip(expected, observed, strict=True):
        if len(left_frame) != bone_count or len(right_frame) != bone_count:
            raise OracleError("matrix comparison bone counts differ")
        for index, (left, right) in enumerate(zip(left_frame, right_frame, strict=True)):
            left, right = _matrix(left), _matrix(right)
            for row in range(4):
                for column in range(4):
                    difference = abs(left[row][column] - right[row][column])
                    maxima[index] = max(maxima[index], difference)
                    squares[index] += difference * difference
    components_per_bone = 16 * len(expected)
    rms_values = [math.sqrt(value / components_per_bone) for value in squares]
    result: dict[str, Any] = {
        "frames": len(expected),
        "bones": bone_count,
        "components": components_per_bone * bone_count,
        "maximum_absolute_component_error": max(maxima),
        "rms_component_error": math.sqrt(sum(squares) / (components_per_bone * bone_count)),
        "maximum_per_bone_rms_component_error": max(rms_values),
    }
    if per_bone:
        result["per_bone"] = [
            {"bone_index": index, "maximum_absolute_component_error": maximum, "rms_component_error": rms}
            for index, (maximum, rms) in enumerate(zip(maxima, rms_values, strict=True))
        ]
    return result


def vertex_error_metrics(expected: Any, observed: Any, *, per_vertex: bool = True) -> dict[str, Any]:
    """Per vertex: max and RMS Euclidean distance across sampled frames."""
    if not expected or len(expected) != len(observed) or not expected[0]:
        raise OracleError("vertex comparisons need equally sized nonempty frames")
    vertex_count = len(expected[0])
    maxima = [0.0] * vertex_count
    squares = [0.0] * vertex_count
    for left_frame, right_frame in zip(expected, observed, strict=True):
        if len(left_frame) != vertex_count or len(right_frame) != vertex_count:
            raise OracleError("vertex comparison counts differ")
        for index, (left, right) in enumerate(zip(left_frame, right_frame, strict=True)):
            distance = math.dist(_vector(left, 3), _vector(right, 3))
            maxima[index] = max(maxima[index], distance)
            squares[index] += distance * distance
    rms_values = [math.sqrt(value / len(expected)) for value in squares]
    result: dict[str, Any] = {
        "frames": len(expected),
        "vertices": vertex_count,
        "point_samples": len(expected) * vertex_count,
        "maximum_distance": max(maxima),
        "rms_distance": math.sqrt(sum(squares) / (len(expected) * vertex_count)),
        "maximum_per_vertex_rms_distance": max(rms_values),
    }
    if per_vertex:
        result["per_vertex"] = [
            {"vertex_index": index, "maximum_distance": maximum, "rms_distance": rms}
            for index, (maximum, rms) in enumerate(zip(maxima, rms_values, strict=True))
        ]
    return result


def _quaternion_distance(left: Any, right: Any) -> float:
    left, right = _quaternion(left), _quaternion(right)
    dot = abs(sum(a * b for a, b in zip(left, right, strict=True)))
    if dot >= 1.0 - 1e-15:
        return 0.0
    return 2.0 * math.acos(min(1.0, dot))


def clip_coverage(animation: Any) -> tuple[dict[str, Any], ...]:
    """Choose metric-described clips, without assigning semantic names."""
    roots = {bone.index for bone in animation.bones if bone.parent_index is None}
    statistics: list[dict[str, Any]] = []
    for clip in animation.clips:
        root_path = 0.0
        root_rotation_travel = 0.0
        rotation_travel = 0.0
        repeats = Counter({"translation": 0, "rotation": 0, "scale": 0})
        repeated_frames: set[int] = set()
        root_keys = Counter({"translation": 0, "rotation": 0, "scale": 0})
        for track in clip.tracks:
            for channel, keys in (
                ("translation", track.translation_keys),
                ("rotation", track.rotation_keys),
                ("scale", track.scale_keys),
            ):
                if track.bone_index in roots:
                    root_keys[channel] += len(keys)
                for first, second in zip(keys, keys[1:]):
                    if first.frame == second.frame:
                        repeats[channel] += 1
                        repeated_frames.add(first.frame)
                    if channel == "rotation":
                        distance = _quaternion_distance(first.value, second.value)
                        rotation_travel += distance
                        if track.bone_index in roots:
                            root_rotation_travel += distance
                    elif channel == "translation" and track.bone_index in roots:
                        root_path += math.dist(first.value, second.value)
        denominator = max(clip.frame_count - 1, 1)
        statistics.append(
            {
                "clip_index": clip.index,
                "frame_count": clip.frame_count,
                "rotation_travel_radians": rotation_travel,
                "rotation_travel_per_bone_frame": rotation_travel / denominator / len(animation.bones),
                "root_translation_path_source_units": root_path,
                "root_translation_path_per_frame": root_path / denominator,
                "root_rotation_travel_radians": root_rotation_travel,
                "root_rotation_travel_per_frame": root_rotation_travel / denominator,
                "root_keys": dict(root_keys),
                "repeated_keys": dict(repeats),
                "_repeated_frames": sorted(repeated_frames),
            }
        )
    if not statistics:
        raise OracleError("animation has no clips")
    chosen: dict[int, set[str]] = defaultdict(set)
    high = max(statistics, key=lambda item: (item["rotation_travel_per_bone_frame"], -item["clip_index"]))
    root = max(
        statistics,
        key=lambda item: (
            item["root_translation_path_per_frame"],
            item["root_keys"]["translation"],
            item["root_keys"]["rotation"],
            -item["clip_index"],
        ),
    )
    root_rotation = max(
        statistics,
        key=lambda item: (item["root_rotation_travel_per_frame"], -item["clip_index"]),
    )
    repeated = max(statistics, key=lambda item: (sum(item["repeated_keys"].values()), -item["clip_index"]))
    chosen[high["clip_index"]].add("high-rotation-travel")
    chosen[root["clip_index"]].add("root-translation-coverage")
    if root_rotation["root_rotation_travel_radians"] > 0:
        chosen[root_rotation["clip_index"]].add("root-rotation-travel")
    if sum(repeated["repeated_keys"].values()):
        chosen[repeated["clip_index"]].add("repeated-source-key")
    selected = []
    for item in statistics:
        roles = chosen.get(item["clip_index"])
        if not roles:
            continue
        frames = {0, item["frame_count"] - 1, item["frame_count"] // 2}
        duplicate = None
        if "repeated-source-key" in roles:
            duplicate = item["_repeated_frames"][0]
            frames.update(frame for frame in (duplicate - 1, duplicate, duplicate + 1) if 0 <= frame < item["frame_count"])
        selected.append(
            {
                **{key: value for key, value in item.items() if not key.startswith("_")},
                "roles": sorted(roles),
                "sample_frames": sorted(frames),
                "sampled_repeated_frame": duplicate,
            }
        )
    return tuple(selected)


def _float_digest(domain: bytes, values: Any) -> str:
    digest = hashlib.sha256(domain + b"\0")
    for value in values:
        if not math.isfinite(value):
            raise OracleError("oracle output is not finite")
        digest.update(struct.pack(">d", 0.0 if value == 0 else value))
    return digest.hexdigest()


def _int_digest(domain: bytes, values: Any) -> str:
    digest = hashlib.sha256(domain + b"\0")
    for value in values:
        digest.update(struct.pack(">q", value))
    return digest.hexdigest()


def _asset_evidence(asset: Any) -> dict[str, Any]:
    animation, model = asset.animation, asset.model
    parents = tuple(bone.parent_index for bone in animation.bones)
    depths: list[int] = []
    children = [0] * len(parents)
    for index, parent in enumerate(parents):
        if parent is None:
            depths.append(0)
        elif not 0 <= parent < index:
            raise OracleError("invalid parent index")
        else:
            children[parent] += 1
            depths.append(depths[parent] + 1)
    prepared = prepare_vertices(model, animation)
    if not prepared:
        raise OracleError("model has no weighted vertices")
    used_bones = {index for _, influences in prepared for index, _ in influences}
    bone_lookup = {bone.name.casefold(): bone.index for bone in animation.bones}
    layouts = []
    palette_codes: list[int] = []
    arities: Counter[int] = Counter()
    positive_arities: Counter[int] = Counter()
    unused_palette = 0
    for record in model.records:
        palette = [bone_lookup[name.casefold()] for name in record.bone_palette]
        palette_codes.extend((len(palette), *palette))
        used = {
            index
            for influence in record.skin_influences
            for index, weight in zip(influence.bone_indices, influence.weights, strict=True)
            if weight > 0
        }
        unused_palette += len(palette) - len(used)
        for influence in record.skin_influences:
            arities[len(influence.weights)] += 1
            positive_arities[sum(weight > 0 for weight in influence.weights)] += 1
        layouts.append(
            {
                "vertices": len(record.positions),
                "palette_entries": len(palette),
                "used_palette_entries": len(used),
            }
        )
    reference = model.records[0].transform
    transform_difference = max(
        abs(component - expected)
        for record in model.records
        for row, reference_row in zip(record.transform, reference, strict=True)
        for component, expected in zip(row, reference_row, strict=True)
    )
    key_counts = Counter({"translation": 0, "rotation": 0, "scale": 0})
    repeats = Counter({"translation": 0, "rotation": 0, "scale": 0})
    root_keys = Counter({"translation": 0, "rotation": 0, "scale": 0})
    for clip in animation.clips:
        for track in clip.tracks:
            for channel, keys in (
                ("translation", track.translation_keys),
                ("rotation", track.rotation_keys),
                ("scale", track.scale_keys),
            ):
                key_counts[channel] += len(keys)
                repeats[channel] += sum(a.frame == b.frame for a, b in zip(keys, keys[1:]))
                if parents[track.bone_index] is None:
                    root_keys[channel] += len(keys)

    rest_globals = hierarchical_globals(
        tuple(bone.local_rest_matrix for bone in animation.bones), parents
    )
    reader_rest = tuple(bone.rest_matrix for bone in animation.bones)
    independently_inverted = tuple(inverse(bone.inverse_bind_matrix) for bone in animation.bones)
    rest_deformations = deformation_matrices(animation, rest_globals)
    rest_positions = tuple(vertex[0] for vertex in prepared)
    skinned_rest = skin_vertices(prepared, rest_deformations)
    closure = {
        "inverse_bind_vs_reader_rest": matrix_error_metrics(
            (independently_inverted,), (reader_rest,), per_bone=False
        ),
        "composed_hierarchy_vs_reader_rest": matrix_error_metrics(
            (rest_globals,), (reader_rest,), per_bone=False
        ),
        "bind_deformation_vs_identity": matrix_error_metrics(
            ((IDENTITY,) * len(animation.bones),), (rest_deformations,), per_bone=False
        ),
        "skinned_bind_vs_source_vertices": vertex_error_metrics(
            (rest_positions,), (skinned_rest,), per_vertex=False
        ),
    }
    selections = clip_coverage(animation)
    samples = []
    for selection in selections:
        for frame in selection["sample_frames"]:
            pose = source_pose(animation, selection["clip_index"], frame)
            skinned = skin_vertices(prepared, deformation_matrices(animation, pose))
            samples.append(
                {
                    "clip_index": selection["clip_index"],
                    "frame": frame,
                    "source_global_pose_sha256": _float_digest(
                        b"n3.deformation.source-pose-v1",
                        (value for matrix in pose for row in matrix for value in row),
                    ),
                    "source_skinned_vertices_sha256": _float_digest(
                        b"n3.deformation.source-skin-v1",
                        (value for point in skinned for value in point),
                    ),
                }
            )
    return {
        "hierarchy": {
            "roots": sum(parent is None for parent in parents),
            "edges": sum(parent is not None for parent in parents),
            "maximum_depth": max(depths),
            "depth_histogram": {
                str(depth): count for depth, count in sorted(Counter(depths).items())
            },
            "leaf_bones": sum(count == 0 for count in children),
            "maximum_children": max(children),
            "parent_indices_sha256": _int_digest(
                b"n3.deformation.parents-v1",
                (-1 if parent is None else parent for parent in parents),
            ),
            "weighted_bones": len(used_bones),
            "unweighted_bones": len(parents) - len(used_bones),
            "weighted_roots": sum(index in used_bones for index, parent in enumerate(parents) if parent is None),
        },
        "mesh": {
            "records": len(model.records),
            "vertices": len(prepared),
            "record_layouts": layouts,
            "palette_indices_sha256": _int_digest(b"n3.deformation.palette-v1", palette_codes),
            "unused_palette_entries": unused_palette,
            "influence_arity_histogram": {
                str(arity): count for arity, count in sorted(arities.items())
            },
            "positive_influence_arity_histogram": {
                str(arity): count for arity, count in sorted(positive_arities.items())
            },
            "maximum_record_transform_component_difference": transform_difference,
            "record_transforms_within_importer_tolerance": transform_difference <= 1e-5,
        },
        "animation": {
            "frame_slots": sum(clip.frame_count for clip in animation.clips),
            "keys": dict(key_counts),
            "root_keys": dict(root_keys),
            "repeated_keys": dict(repeats),
            "coverage_available": {
                "nonzero_rotation_travel": any(
                    selection["rotation_travel_radians"] > 0 for selection in selections
                ),
                "nonzero_root_translation_travel": any(
                    selection["root_translation_path_source_units"] > 0
                    for selection in selections
                ),
                "nonzero_root_rotation_travel": any(
                    selection["root_rotation_travel_radians"] > 0
                    for selection in selections
                ),
                "root_translation_keys": bool(root_keys["translation"]),
                "root_rotation_keys": bool(root_keys["rotation"]),
                "repeated_source_key": any(repeats.values()),
                "source_scale_keys": bool(key_counts["scale"]),
            },
            "selected_clips": selections,
        },
        "oracle": {
            "bind_self_consistency_source_space": closure,
            "sampled_pose_and_skin_hashes": samples,
            "blender_matrix_comparison": None,
            "blender_vertex_comparison": None,
        },
    }


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & _REPARSE_POINT
    )


def _discover(root: Path) -> tuple[dict[str, int], list[Path]]:
    root = Path(os.path.abspath(root))
    if any(_is_link(path.lstat()) for path in (root, *root.parents)) or not root.is_dir():
        raise OSError("unsafe corpus root")
    counts = {
        "directories": 0,
        "families": 0,
        "paired": 0,
        "missing_resource": 0,
        "missing_texture": 0,
        "ambiguous": 0,
        "skipped_links": 0,
        "scan_errors": 0,
    }
    groups: dict[tuple[Path, str], list[list[Path]]] = {}
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as stream:
                entries = sorted(stream, key=lambda entry: (entry.name.casefold(), entry.name))
            counts["directories"] += 1
        except OSError:
            counts["scan_errors"] += 1
            continue
        for entry in entries:
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                counts["scan_errors"] += 1
                continue
            if _is_link(info):
                counts["skipped_links"] += 1
            elif stat.S_ISDIR(info.st_mode):
                pending.append(Path(entry.path))
            elif stat.S_ISREG(info.st_mode):
                folded = entry.name.casefold()
                for role, suffix in enumerate(("_char_res.pak", "_char_tex.pak")):
                    if folded.endswith(suffix):
                        key = (directory, folded[: -len(suffix)])
                        groups.setdefault(key, [[], []])[role].append(Path(entry.path))
                        break
    paths = []
    for resources, textures in groups.values():
        counts["families"] += 1
        if len(resources) > 1 or len(textures) > 1:
            counts["ambiguous"] += 1
        elif not resources:
            counts["missing_resource"] += 1
        elif not textures:
            counts["missing_texture"] += 1
        else:
            counts["paired"] += 1
            paths.append(resources[0])
    return counts, sorted(paths, key=lambda path: (str(path).casefold(), str(path)))


def _format_rejection(error: N3FormatError) -> str:
    return error.code if error.code in FORMAT_REJECTIONS else "other-format-rejection"


def _declared_shape(payload: bytes) -> tuple[int, int] | None:
    if len(payload) < 24:
        return None
    _, _, _, clips, bones, _ = struct.unpack_from(">6I", payload)
    return bones, clips


def _strict_animation(payload: bytes) -> dict[str, Any]:
    try:
        animation = parse_character_ba(payload, label="animation")
        return {"status": "accepted", "bones": len(animation.bones), "clips": len(animation.clips)}
    except N3FormatError as error:
        return {"status": _format_rejection(error), "bones": None, "clips": None}
    except Exception:  # noqa: BLE001
        return {"status": "unexpected", "bones": None, "clips": None}


def build_matrix(root: str | Path, *, shapes: Any = DEFAULT_SHAPES) -> dict[str, Any]:
    targets = tuple(sorted(set(tuple(shape) for shape in shapes)))
    if not targets or any(
        len(shape) != 2
        or any(not isinstance(value, int) or isinstance(value, bool) or value <= 0 for value in shape)
        for shape in targets
    ):
        raise ValueError("invalid requested shapes")
    discovery, paths = _discover(Path(root))
    counts = {
        "pairs_loaded": 0,
        "pair_failures": 0,
        "descriptors": 0,
        "candidates": 0,
        "linked_candidates": 0,
        "shared_members": 0,
        "shared_member_candidates": 0,
        "unclassified_animation_payloads": 0,
        "unclassified_candidate_rejections": 0,
        "unexpected_errors": 0,
    }
    descriptor_statuses: Counter[str] = Counter()
    links: Counter[str] = Counter()
    target_gates: Counter[str] = Counter()
    gate_cache: dict[Any, str] = {}
    animation_cache: dict[str, dict[str, Any]] = {}
    cases: dict[tuple[str, str], dict[str, Any]] = {}
    target_rejections: dict[tuple[Any, ...], dict[str, Any]] = {}
    shared: dict[str, dict[str, Any]] = {}

    for pair_number, path in enumerate(paths):
        try:
            pair = load_character_package_pair(path)
        except Exception:  # noqa: BLE001
            counts["pair_failures"] += 1
            continue
        counts["pairs_loaded"] += 1
        resource, texture = pair.resource_package, pair.texture_package
        try:
            inventory = inventory_character_package_detailed(resource, texture)
            if len(inventory.candidates) != len(pair.candidates):
                raise OracleError("inconsistent descriptor inventories")
            counts["descriptors"] += len(inventory.outcomes)
            descriptor_statuses.update(outcome.status for outcome in inventory.outcomes)
        except Exception:  # noqa: BLE001
            counts["unexpected_errors"] += 1
            continue
        counts["candidates"] += len(pair.candidates)
        by_member: dict[int, list[Any]] = defaultdict(list)
        for candidate in pair.candidates:
            links[candidate.animation_linkage] += 1
            if candidate.animation_entry is not None:
                counts["linked_candidates"] += 1
                by_member[candidate.animation_entry.index].append(candidate)
        for member_index, candidates in sorted(by_member.items()):
            entry = candidates[0].animation_entry
            payload = resource.member_bytes(entry)
            shape = _declared_shape(payload)
            is_target = shape in targets
            is_shared = len(candidates) > 1
            if not is_target and not is_shared:
                continue
            animation_sha = resource.member_sha256(entry)
            if animation_sha not in animation_cache:
                animation_cache[animation_sha] = _strict_animation(payload)
                if animation_cache[animation_sha]["status"] == "unexpected":
                    counts["unexpected_errors"] += 1
                elif animation_cache[animation_sha]["status"] == "other-format-rejection":
                    counts["unclassified_animation_payloads"] += 1
            animation_profile = animation_cache[animation_sha]
            group = None
            member_outcomes: Counter[str] = Counter()
            if is_shared:
                counts["shared_members"] += 1
                counts["shared_member_candidates"] += len(candidates)
                group = shared.setdefault(
                    animation_sha,
                    {
                        "animation_sha256": animation_sha,
                        "animation_parser": animation_profile,
                        "member_occurrences": 0,
                        "_links": Counter(),
                        "_gates": Counter(),
                        "_models": set(),
                        "_mixes": Counter(),
                    },
                )
                group["member_occurrences"] += 1
            for candidate in candidates:
                model_sha = resource.member_sha256(candidate.model_entry)
                gate_key = (
                    model_sha,
                    animation_sha,
                    candidate.skin.material_slot_count,
                    tuple(sorted(texture.member_sha256(item) for item in candidate.texture_entries)),
                    candidate.dependencies_complete,
                )
                asset = None
                if gate_key not in gate_cache:
                    if not candidate.dependencies_complete:
                        gate_cache[gate_key] = "not-attempted-incomplete-dependencies"
                    else:
                        try:
                            asset = load_character_candidate(pair, candidate)
                            gate_cache[gate_key] = "accepted"
                        except N3FormatError as error:
                            gate_cache[gate_key] = _format_rejection(error)
                        except Exception:  # noqa: BLE001
                            gate_cache[gate_key] = "unexpected"
                            counts["unexpected_errors"] += 1
                gate = gate_cache[gate_key]
                if gate == "other-format-rejection":
                    counts["unclassified_candidate_rejections"] += 1
                if group is not None:
                    group["_links"][candidate.animation_linkage] += 1
                    group["_gates"][gate] += 1
                    group["_models"].add(model_sha)
                    member_outcomes[gate] += 1
                if not is_target:
                    continue
                target_gates[gate] += 1
                case_key = (animation_sha, model_sha)
                if gate == "accepted":
                    if case_key not in cases:
                        try:
                            if asset is None:
                                asset = load_character_candidate(pair, candidate)
                            if (len(asset.animation.bones), len(asset.animation.clips)) != shape:
                                raise OracleError("header and parsed profile differ")
                            evidence = _asset_evidence(asset)
                            oracle_status = "measured"
                        except Exception:  # noqa: BLE001
                            evidence = None
                            oracle_status = "unexpected"
                            counts["unexpected_errors"] += 1
                        cases[case_key] = {
                            "animation_sha256": animation_sha,
                            "model_sha256": model_sha,
                            "bones": shape[0],
                            "clips": shape[1],
                            "parser_eligible_candidates": 0,
                            "_links": Counter(),
                            "_members": set(),
                            "oracle_status": oracle_status,
                            "evidence": evidence,
                        }
                    case = cases[case_key]
                    case["parser_eligible_candidates"] += 1
                    case["_links"][candidate.animation_linkage] += 1
                    case["_members"].add((pair_number, member_index))
                else:
                    rejection_key = (shape, animation_sha, model_sha, gate)
                    rejection = target_rejections.setdefault(
                        rejection_key,
                        {
                            "declared_bones": shape[0],
                            "declared_clips": shape[1],
                            "animation_sha256": animation_sha,
                            "model_sha256": model_sha,
                            "animation_parser": animation_profile,
                            "candidate_gate": gate,
                            "candidates": 0,
                            "_links": Counter(),
                        },
                    )
                    rejection["candidates"] += 1
                    rejection["_links"][candidate.animation_linkage] += 1
            if group is not None:
                group["_mixes"][tuple(sorted(member_outcomes.items()))] += 1

    case_rows = []
    for case in cases.values():
        case_rows.append(
            {
                **{key: value for key, value in case.items() if not key.startswith("_")},
                "linkage": dict(sorted(case["_links"].items())),
                "linked_member_occurrences": len(case["_members"]),
            }
        )
    case_rows.sort(key=lambda row: (row["bones"], row["clips"], row["animation_sha256"], row["model_sha256"]))
    rejection_rows = []
    for rejection in target_rejections.values():
        rejection_rows.append(
            {
                **{key: value for key, value in rejection.items() if not key.startswith("_")},
                "linkage": dict(sorted(rejection["_links"].items())),
            }
        )
    rejection_rows.sort(key=lambda row: (row["declared_bones"], row["declared_clips"], row["animation_sha256"], row["model_sha256"], row["candidate_gate"]))
    shared_rows = []
    for group in shared.values():
        shared_rows.append(
            {
                **{key: value for key, value in group.items() if not key.startswith("_")},
                "linkage": dict(sorted(group["_links"].items())),
                "candidate_gates": dict(sorted(group["_gates"].items())),
                "unique_model_payloads": len(group["_models"]),
                "member_outcome_mixes": [
                    {"candidate_gates": dict(mix), "member_occurrences": count}
                    for mix, count in sorted(group["_mixes"].items())
                ],
            }
        )
    shared_rows.sort(key=lambda row: row["animation_sha256"])
    covered_shapes = {(row["bones"], row["clips"]) for row in case_rows}
    complete = (
        bool(paths)
        and not any(discovery[key] for key in ("missing_resource", "missing_texture", "ambiguous", "skipped_links", "scan_errors"))
        and counts["pair_failures"] == 0
        and counts["unexpected_errors"] == 0
        and counts["unclassified_animation_payloads"] == 0
        and counts["unclassified_candidate_rejections"] == 0
        and set(targets) <= covered_shapes
    )
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "complete": complete,
        "scope": {
            "requested_shapes": [{"bones": bones, "clips": clips} for bones, clips in targets],
            "covered_shapes": [{"bones": bones, "clips": clips} for bones, clips in sorted(covered_shapes)],
            "meaning": "parser-eligible and source-space oracle only; Blender and runtime unverified",
        },
        "discovery": discovery,
        "counts": counts,
        "descriptor_statuses": dict(sorted(descriptor_statuses.items())),
        "candidate_linkage": dict(sorted(links.items())),
        "target_candidate_gates": dict(sorted(target_gates.items())),
        "comparison_contract": {
            "scope": "proposed regression/evidence targets, not runtime or visual proof",
            "alignment": "matching bone indices and record/vertex order in one explicitly converted space",
            "bone_matrix": {
                "per_bone_maximum": "largest absolute component difference over all 16 entries and sampled frames",
                "per_bone_rms": "square root of the mean squared component difference over all 16 entries and sampled frames",
                "maximum_absolute_component_error_target": 1e-4,
                "rms_component_error_target": 1e-5,
                "units": "mixed dimensionless matrix components and explicitly converted translation units",
            },
            "vertex": {
                "per_vertex_maximum": "largest Euclidean position distance over sampled frames",
                "per_vertex_rms": "square root of the mean squared Euclidean position distance over sampled frames",
                "maximum_distance_target_metres": 1e-4,
                "rms_distance_target_metres": 1e-5,
                "units": "metres only after an explicitly justified source-to-metre conversion",
            },
            "evaluated_against_blender": False,
            "evaluated_against_runtime": False,
        },
        "profiles": case_rows,
        "target_rejections": rejection_rows,
        "shared_animation_members": shared_rows,
    }


def _serialize(value: Any) -> bytes:
    return (
        json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False)
        + "\n"
    ).encode("ascii")


class _InvalidArguments(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, _message: str) -> NoReturn:
        raise _InvalidArguments


def _shape(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"([1-9][0-9]{0,5}):([1-9][0-9]{0,5})", value)
    if not match:
        raise _InvalidArguments
    return int(match.group(1)), int(match.group(2))


def _emit(value: Any) -> None:
    data = _serialize(value)
    if hasattr(sys.stdout, "buffer"):
        sys.stdout.buffer.write(data)
    else:
        sys.stdout.write(data.decode("ascii"))


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="deformation_matrix", add_help=False)
    parser.add_argument("root", nargs="?")
    parser.add_argument("--shape", action="append", type=_shape)
    parser.add_argument("--check")
    parser.add_argument("-h", "--help", action="store_true")
    try:
        options = parser.parse_args(argv)
        if options.help:
            print(parser.format_help(), file=sys.stderr, end="")
            _emit({"schema": SCHEMA, "version": VERSION, "status": "help"})
            return 0
        if not options.root:
            raise _InvalidArguments
        report = build_matrix(options.root, shapes=options.shape or DEFAULT_SHAPES)
        if not report["complete"]:
            print("Deformation evidence classification is incomplete.", file=sys.stderr)
            _emit(report)
            return 2
        if options.check:
            path = Path(options.check)
            if path.stat().st_size > _MAX_SNAPSHOT_BYTES:
                raise _InvalidArguments
            matches = path.read_bytes() == _serialize(report)
            _emit(
                {
                    "schema": "n3.deformation-evidence-comparison",
                    "version": VERSION,
                    "status": "match" if matches else "drift",
                }
            )
            return 0 if matches else 1
        _emit(report)
        return 0
    except Exception:  # noqa: BLE001
        print("Invalid or incomplete deformation evidence request.", file=sys.stderr)
        _emit({"schema": SCHEMA, "version": VERSION, "status": "invalid"})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
