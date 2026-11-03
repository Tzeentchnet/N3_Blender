"""Aggregate-only root-channel inventory and explicitly hypothetical pose models.

This source-checkout research tool never writes inputs or emits asset names,
paths, key values, matrices, or retail payloads. Its row-vector models are
algebraic experiments, not an implementation of the game's motion policy.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import struct
import sys
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from n3_blender.animation import parse_character_ba  # noqa: E402
from n3_blender.errors import BA_INVERSE_BIND_PROFILE, BA_TRAILING_DATA, N3FormatError  # noqa: E402
from n3_blender.package import load_pak  # noqa: E402
from tools import deformation_matrix as matrix  # noqa: E402
from tools import runtime_animation_analysis as runtime_trace  # noqa: E402


SCHEMA = "n3.root-motion-inventory"
VERSION = 1
TRACE_SCHEMA = "n3.root-motion-trace-summary"
TRANSLATION_EPSILON = 1e-6
ROTATION_EPSILON = 1e-6
QUATERNION_EPSILON = 1e-12
MAX_SNAPSHOT_BYTES = 16 * 1024 * 1024
MAX_TRACE_BYTES = runtime_trace.MAX_TRACE
CHANNELS = ("translation", "rotation", "scale")
COUNT_KEYS = (
    "profiles",
    "bones",
    "clips",
    "root_bones",
    "root_tracks",
    "root_frame_slots",
    "rotation_unusable_quaternion_keys",
    *(
        f"{channel}_{suffix}"
        for channel in CHANNELS
        for suffix in (
            "keys",
            "tracks_with_keys",
            "tracks_without_keys",
            "tracks_with_both_boundary_frames",
            "repeated_frame_adjacent_pairs",
            "repeated_frame_groups",
            "repeated_frame_raw_unequal_pairs",
            "repeated_frame_motion_pairs",
            "boundary_repeated_pairs",
            "tracks_with_repeated_frames",
            "varying_tracks",
            "unmeasurable_segments",
            "unmeasurable_first_last_keys",
            "first_last_key_delta_above_tolerance",
            "boundary_key_delta_above_tolerance",
        )
    ),
)
REJECTIONS = (BA_TRAILING_DATA, BA_INVERSE_BIND_PROFILE, "unclassified")
TRACE_COUNTERS = (
    "setup_calls",
    "setup_accepted",
    "resource_bindings",
    "controller_calls",
    "queue_calls",
    "evaluation_calls",
    "pose_outputs",
    "invalid_outputs",
    "transitions",
    "invalid",
    "lock_dropped",
    "reentrant",
    "concurrent",
    "inflight_at_flush",
    "controller_full",
    "queue_full",
    "evaluation_full",
)


class ResearchError(ValueError):
    """A research input or a hypothetical matrix comparison is invalid."""


def _rounded(value: float) -> float:
    if not math.isfinite(value):
        raise ResearchError("nonfinite aggregate")
    return 0.0 if value == 0 else float(f"{value:.12g}")


class Statistics:
    """Mergeable counts and distributions; no individual key is retained."""

    def __init__(self) -> None:
        self.counts: Counter[str] = Counter({name: 0 for name in COUNT_KEYS})
        self.ranges: dict[str, list[float | int]] = {}

    def observe(self, name: str, value: float) -> None:
        value = float(value)
        if not math.isfinite(value):
            raise ResearchError("nonfinite observation")
        if name not in self.ranges:
            self.ranges[name] = [0, value, value, 0.0, 0.0]
        item = self.ranges[name]
        item[0] += 1
        item[1] = min(item[1], value)
        item[2] = max(item[2], value)
        item[3] += value
        item[4] += value * value

    def merge(self, other: Statistics, weight: int = 1) -> None:
        if type(weight) is not int or weight < 1:
            raise ResearchError("invalid population weight")
        for key, value in other.counts.items():
            self.counts[key] += value * weight
        for name, source in other.ranges.items():
            if name not in self.ranges:
                self.ranges[name] = [0, source[1], source[2], 0.0, 0.0]
            target = self.ranges[name]
            target[0] += source[0] * weight
            target[1] = min(target[1], source[1])
            target[2] = max(target[2], source[2])
            target[3] += source[3] * weight
            target[4] += source[4] * weight

    def report(self) -> dict[str, Any]:
        ranges = {}
        for name, (count, minimum, maximum, total, square_total) in sorted(self.ranges.items()):
            ranges[name] = {
                "count": count,
                "minimum": _rounded(minimum),
                "maximum": _rounded(maximum),
                "mean": _rounded(total / count),
                "rms": _rounded(math.sqrt(square_total / count)),
            }
        return {"counts": dict(sorted(self.counts.items())), "distributions": ranges}


def _quaternion_distance(left: tuple[float, ...], right: tuple[float, ...]) -> float | None:
    left_norm, right_norm = math.hypot(*left), math.hypot(*right)
    if left_norm <= QUATERNION_EPSILON or right_norm <= QUATERNION_EPSILON:
        return None
    dot = abs(sum((a / left_norm) * (b / right_norm) for a, b in zip(left, right, strict=True)))
    if dot >= 1.0 - 1e-15:
        return 0.0
    return 2.0 * math.acos(min(1.0, dot))


def _distance(channel: str, left: tuple[float, ...], right: tuple[float, ...]) -> float | None:
    if channel == "rotation":
        return _quaternion_distance(left, right)
    return math.dist(left, right)


def _put_uint(digest: Any, value: int) -> None:
    if type(value) is not int or not 0 <= value < 2**64:
        raise ResearchError("invalid fingerprint integer")
    digest.update(struct.pack(">Q", value))


def _put_values(digest: Any, values: Any, dimensions: int) -> tuple[float, ...]:
    result = tuple(float(value) for value in values)
    if len(result) != dimensions or not all(math.isfinite(value) for value in result):
        raise ResearchError("invalid channel value")
    for value in result:
        digest.update(struct.pack(">d", value))
    return result


def _track_statistics(
    stats: Statistics, digest: Any, channel: str, keys: Any, frame_count: int
) -> None:
    dimensions = 4 if channel == "rotation" else 3
    epsilon = ROTATION_EPSILON if channel == "rotation" else TRANSLATION_EPSILON
    _put_uint(digest, len(keys))
    stats.counts[f"{channel}_keys"] += len(keys)
    stats.counts[f"{channel}_tracks_with_keys" if keys else f"{channel}_tracks_without_keys"] += 1
    values = []
    previous_frame = -1
    for key in keys:
        if type(key.frame) is not int or not 0 <= key.frame < frame_count or key.frame < previous_frame:
            raise ResearchError("invalid source key order")
        previous_frame = key.frame
        _put_uint(digest, key.frame)
        value = _put_values(digest, key.value, dimensions)
        values.append(value)
        for component, number in enumerate(value):
            stats.observe(f"{channel}_component_{component}", number)
        if channel == "rotation":
            norm = math.hypot(*value)
            stats.observe("rotation_quaternion_norm", norm)
            stats.counts["rotation_unusable_quaternion_keys"] += norm <= QUATERNION_EPSILON
    if not keys:
        return

    first, last = keys[0], keys[-1]
    covers_boundaries = first.frame == 0 and last.frame == frame_count - 1
    stats.counts[f"{channel}_tracks_with_both_boundary_frames"] += covers_boundaries
    repeated_frames: set[int] = set()
    path = 0.0
    valid_segments = 0
    varied = False
    for index in range(1, len(keys)):
        before, after = keys[index - 1], keys[index]
        distance = _distance(channel, values[index - 1], values[index])
        if distance is not None:
            path += distance
            valid_segments += 1
            varied |= distance > epsilon
        else:
            stats.counts[f"{channel}_unmeasurable_segments"] += 1
        if before.frame == after.frame:
            stats.counts[f"{channel}_repeated_frame_adjacent_pairs"] += 1
            repeated_frames.add(before.frame)
            stats.counts[f"{channel}_repeated_frame_raw_unequal_pairs"] += values[index - 1] != values[index]
            if distance is not None:
                stats.counts[f"{channel}_repeated_frame_motion_pairs"] += distance > epsilon
            if before.frame in (0, frame_count - 1):
                stats.counts[f"{channel}_boundary_repeated_pairs"] += 1
    stats.counts[f"{channel}_repeated_frame_groups"] += len(repeated_frames)
    stats.counts[f"{channel}_tracks_with_repeated_frames"] += bool(repeated_frames)
    stats.counts[f"{channel}_varying_tracks"] += varied
    if len(keys) >= 2 and valid_segments == len(keys) - 1:
        stats.observe(f"{channel}_authored_path_length", path)
    endpoint = _distance(channel, values[0], values[-1])
    if endpoint is None:
        stats.counts[f"{channel}_unmeasurable_first_last_keys"] += 1
        return
    stats.observe(f"{channel}_first_to_last_authored_key_delta", endpoint)
    stats.counts[f"{channel}_first_last_key_delta_above_tolerance"] += endpoint > epsilon
    if covers_boundaries:
        stats.observe(f"{channel}_boundary_key_delta", endpoint)
        stats.counts[f"{channel}_boundary_key_delta_above_tolerance"] += endpoint > epsilon
        if channel != "rotation":
            for component, (a, b) in enumerate(zip(values[0], values[-1], strict=True)):
                stats.observe(f"{channel}_boundary_signed_delta_component_{component}", b - a)


def analyze_animation(animation: Any) -> tuple[Statistics, str]:
    """Analyze every parentless bone/clip track without sampling interpolation."""
    roots = [bone for bone in animation.bones if bone.parent_index is None]
    if not roots or not animation.clips:
        raise ResearchError("animation has no roots or clips")
    stats = Statistics()
    stats.counts.update(
        profiles=1,
        bones=len(animation.bones),
        clips=len(animation.clips),
        root_bones=len(roots),
        root_tracks=len(roots) * len(animation.clips),
    )
    digest = hashlib.sha256(b"n3.root-motion.channels-v1\0")
    _put_uint(digest, len(roots))
    _put_uint(digest, len(animation.clips))
    for bone in roots:
        if type(bone.index) is not int or not 0 <= bone.index < len(animation.bones):
            raise ResearchError("invalid parentless bone index")
        _put_uint(digest, bone.index)
        for channel, default in (
            ("translation", bone.default_translation),
            ("rotation", bone.default_rotation_xyzw),
            ("scale", bone.default_scale),
        ):
            dimensions = 4 if channel == "rotation" else 3
            values = _put_values(digest, default, dimensions)
            for component, value in enumerate(values):
                stats.observe(f"default_{channel}_component_{component}", value)
        for clip_number, clip in enumerate(animation.clips):
            if (
                clip.index != clip_number
                or type(clip.frame_count) is not int
                or clip.frame_count < 1
                or len(clip.tracks) != len(animation.bones)
            ):
                raise ResearchError("invalid source clip")
            track = clip.tracks[bone.index]
            if track.bone_index != bone.index or track.interpolation_mode != 2:
                raise ResearchError("invalid root track")
            _put_uint(digest, clip.index)
            _put_uint(digest, clip.frame_count)
            stats.counts["root_frame_slots"] += clip.frame_count
            for channel, keys in (
                ("translation", track.translation_keys),
                ("rotation", track.rotation_keys),
                ("scale", track.scale_keys),
            ):
                _track_statistics(stats, digest, channel, keys, clip.frame_count)
    return stats, digest.hexdigest()


def _cluster(stats: Statistics) -> tuple[str, str, bool]:
    def channel_class(channel: str) -> str:
        if not stats.counts[f"{channel}_tracks_with_keys"]:
            return "unkeyed"
        if stats.counts[f"{channel}_varying_tracks"]:
            return "varying"
        return "keyed-no-measured-variation"

    return (
        channel_class("translation"),
        channel_class("rotation"),
        any(stats.counts[f"{channel}_repeated_frame_adjacent_pairs"] for channel in CHANNELS),
    )


def _fingerprint_occurrences(records: list[tuple[str, int, str]]) -> str:
    digest = hashlib.sha256(b"n3.root-motion.member-occurrences-v1\0")
    for package_hash, index, payload_hash in sorted(records):
        digest.update(bytes.fromhex(package_hash))
        _put_uint(digest, index)
        digest.update(bytes.fromhex(payload_hash))
    return digest.hexdigest()


def build_report(root: str | Path) -> dict[str, Any]:
    """Scan all BA members of discovered character package pairs read-only."""
    discovery, paths = matrix._discover(Path(root))
    classifications: Counter[str] = Counter()
    occurrence_classifications: Counter[str] = Counter()
    cache: dict[str, tuple[str, Statistics | None, str | None]] = {}
    occurrences: Counter[str] = Counter()
    occurrence_records: list[tuple[str, int, str]] = []
    package_failures = 0
    analysis_failures = 0
    for path in paths:
        try:
            package = load_pak(path)
        except Exception:  # noqa: BLE001
            package_failures += 1
            continue
        for entry in package.entries:
            if not entry.name.casefold().endswith(".ba"):
                continue
            payload = package.member_bytes(entry)
            identity = hashlib.sha256(payload).hexdigest()
            occurrences[identity] += 1
            occurrence_records.append((package.source_sha256, entry.index, identity))
            if identity not in cache:
                try:
                    animation = parse_character_ba(payload, label="animation")
                except N3FormatError as error:
                    category = error.code if error.code in REJECTIONS else "unclassified"
                    cache[identity] = (category, None, None)
                except Exception:  # noqa: BLE001
                    cache[identity] = ("unclassified", None, None)
                else:
                    try:
                        stats, channel_hash = analyze_animation(animation)
                    except Exception:  # noqa: BLE001
                        analysis_failures += 1
                        cache[identity] = ("analysis-failed", None, None)
                    else:
                        cache[identity] = ("accepted", stats, channel_hash)
                classifications[cache[identity][0]] += 1
            occurrence_classifications[cache[identity][0]] += 1

    unique_stats, occurrence_stats = Statistics(), Statistics()
    profiles = []
    clusters: dict[tuple[str, str, bool], dict[str, Any]] = {}
    for identity, (category, stats, channel_hash) in sorted(cache.items()):
        if category != "accepted":
            continue
        assert stats is not None and channel_hash is not None
        weight = occurrences[identity]
        unique_stats.merge(stats)
        occurrence_stats.merge(stats, weight)
        group_key = _cluster(stats)
        group = clusters.setdefault(
            group_key,
            {
                "translation": group_key[0],
                "rotation": group_key[1],
                "repeated_frame_keys": group_key[2],
                "unique_profiles": 0,
                "member_occurrences": 0,
                "profile_sha256": [],
            },
        )
        group["unique_profiles"] += 1
        group["member_occurrences"] += weight
        group["profile_sha256"].append(identity)
        profiles.append(
            {
                "source_sha256": identity,
                "root_channels_sha256": channel_hash,
                "member_occurrences": weight,
                "cluster": {
                    "translation": group_key[0],
                    "rotation": group_key[1],
                    "repeated_frame_keys": group_key[2],
                },
                "statistics": stats.report(),
            }
        )

    complete = bool(
        discovery["paired"]
        and occurrences
        and classifications["accepted"]
        and not package_failures
        and not analysis_failures
        and not classifications["unclassified"]
        and not discovery["scan_errors"]
        and not discovery["skipped_links"]
        and not discovery["missing_resource"]
        and not discovery["missing_texture"]
        and not discovery["ambiguous"]
    )
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "complete": complete,
        "method": {
            "population": "all BA members in discovered character resource/texture pairs",
            "hierarchy": "parentless indices from strict bind-composition reader",
            "unique_identity": "SHA-256 of the entire input animation member",
            "channel_fingerprint": "SHA-256 domain-separated big-endian float64 defaults and ordered indexed root keys",
            "occurrence_fingerprint": "SHA-256 domain-separated sorted archive hash, member index and animation hash",
            "translation_variation_epsilon_source_units": TRANSLATION_EPSILON,
            "scale_variation_epsilon": TRANSLATION_EPSILON,
            "rotation_variation_epsilon_radians": ROTATION_EPSILON,
            "rotation_distance": "shortest angle between normalized nonzero XYZW quaternions; sign invariant",
            "endpoint": "first listed and last listed keys, not a sampled or proven loop",
            "float_output": "12 significant decimal digits; count, minimum, maximum, mean and RMS",
        },
        "discovery": discovery,
        "classification": {
            "resource_packages_loaded": len(paths) - package_failures,
            "resource_package_failures": package_failures,
            "analysis_failures": analysis_failures,
            "unique_payloads": len(cache),
            "member_occurrences": len(occurrence_records),
            "unique_by_status": {
                category: classifications[category] for category in ("accepted", *REJECTIONS, "analysis-failed")
            },
            "occurrences_by_status": {
                category: occurrence_classifications[category] for category in ("accepted", *REJECTIONS, "analysis-failed")
            },
            "member_occurrences_sha256": _fingerprint_occurrences(occurrence_records),
        },
        "unique_statistics": unique_stats.report(),
        "occurrence_statistics": occurrence_stats.report(),
        "clusters": [clusters[key] for key in sorted(clusters)],
        "profiles": profiles,
    }


def _power(value: matrix.Matrix, count: int) -> matrix.Matrix:
    if type(count) is not int or count < 0:
        raise ResearchError("invalid completed-loop count")
    result = matrix.IDENTITY
    while count:
        if count & 1:
            result = matrix.multiply(result, value)
        count >>= 1
        if count:
            value = matrix.multiply(value, value)
    return result


def _affine(value: Any) -> matrix.Matrix:
    value = matrix._matrix(value)
    if any(abs(value[index][3] - expected) > 1e-9 for index, expected in enumerate((0, 0, 0, 1))):
        raise ResearchError("matrix is not row-affine")
    return value


def predict_hypotheses(
    *,
    source_root: matrix.Matrix,
    reference_root: matrix.Matrix,
    endpoint_root: matrix.Matrix,
    intervening_parent: matrix.Matrix,
    actor_base: matrix.Matrix,
    child_local: matrix.Matrix,
    completed_loops: int,
) -> dict[str, dict[str, matrix.Matrix]]:
    """Predict observables for competing, explicitly chosen row-vector models.

    ``actor_base`` excludes animation-root transfer; it must be independently
    observed or controlled. ``endpoint_root`` and completed loops must be
    established as actual wrap facts, not guessed from a file's frame count.
    """
    source_root = _affine(source_root)
    reference_root = _affine(reference_root)
    endpoint_root = _affine(endpoint_root)
    parent = _affine(intervening_parent)
    actor_base = _affine(actor_base)
    child_local = _affine(child_local)
    parent_inverse = matrix.inverse(parent)
    reference_inverse = matrix.inverse(reference_root)
    delta = matrix.multiply(reference_inverse, source_root)
    cycle = matrix.multiply(reference_inverse, endpoint_root)
    carried = _power(cycle, completed_loops)
    accumulated = matrix.multiply(delta, carried)
    accumulated_parent_first = matrix.multiply(carried, delta)

    def actor_with_transfer(displacement: matrix.Matrix) -> matrix.Matrix:
        return matrix.multiply(
            matrix.multiply(matrix.multiply(parent_inverse, displacement), parent),
            actor_base,
        )

    transferred = actor_with_transfer(delta)
    definitions = {
        "retain": (source_root, actor_base),
        "remove": (reference_root, actor_base),
        "consume": (reference_root, transferred),
        "accumulate": (reference_root, actor_with_transfer(accumulated)),
        "accumulate_parent_first": (reference_root, actor_with_transfer(accumulated_parent_first)),
        "reset": (reference_root, transferred),
        "double_apply": (source_root, transferred),
    }
    predictions = {}
    for name, (root_local, actor_world) in definitions.items():
        root_global = matrix.multiply(matrix.multiply(root_local, parent), actor_world)
        predictions[name] = {
            "actor_world": actor_world,
            "root_local": root_local,
            "root_global": root_global,
            "child_global": matrix.multiply(child_local, root_global),
        }
    return predictions


def _proper_rotation(value: matrix.Matrix) -> bool:
    rows = [row[:3] for row in value[:3]]
    for i, row in enumerate(rows):
        for j, other in enumerate(rows):
            if abs(sum(a * b for a, b in zip(row, other, strict=True)) - (1 if i == j else 0)) > 1e-6:
                return False
    determinant = (
        rows[0][0] * (rows[1][1] * rows[2][2] - rows[1][2] * rows[2][1])
        - rows[0][1] * (rows[1][0] * rows[2][2] - rows[1][2] * rows[2][0])
        + rows[0][2] * (rows[1][0] * rows[2][1] - rows[1][1] * rows[2][0])
    )
    return abs(determinant - 1.0) <= 1e-6


def residual_metrics(predicted: Any, observed: Any) -> dict[str, Any]:
    """Compare corresponding matrices without assuming metres or an axis."""
    predicted, observed = tuple(predicted), tuple(observed)
    if not predicted or len(predicted) != len(observed):
        raise ResearchError("comparisons need equally sized nonempty sequences")
    components, distances, angles = [], [], []
    rotation_comparable = True
    for candidate, actual in zip(predicted, observed, strict=True):
        candidate, actual = _affine(candidate), _affine(actual)
        components.extend(
            candidate[row][column] - actual[row][column]
            for row in range(4)
            for column in range(4)
        )
        distances.append(math.dist(candidate[3][:3], actual[3][:3]))
        if not (_proper_rotation(candidate) and _proper_rotation(actual)):
            rotation_comparable = False
            continue
        cosine = (
            sum(candidate[row][column] * actual[row][column] for row in range(3) for column in range(3))
            - 1.0
        ) / 2.0
        angles.append(0.0 if cosine >= 1.0 - 1e-15 else math.acos(max(-1.0, min(1.0, cosine))))

    def rms(values: list[float]) -> float:
        return math.sqrt(sum(value * value for value in values) / len(values))

    return {
        "samples": len(predicted),
        "maximum_absolute_matrix_component_error": max(map(abs, components)),
        "rms_matrix_component_error": rms(components),
        "maximum_translation_distance_source_units": max(distances),
        "rms_translation_distance_source_units": rms(distances),
        "maximum_rotation_angle_radians": max(angles) if rotation_comparable else None,
        "rms_rotation_angle_radians": rms(angles) if rotation_comparable else None,
    }


def compare_hypotheses(
    predictions: Any, observations: Any
) -> dict[str, dict[str, Any]]:
    """Report separate actor/root/child residuals; never invent missing fields."""
    predictions, observations = tuple(predictions), tuple(observations)
    if not predictions or len(predictions) != len(observations):
        raise ResearchError("missing matched prediction or observation")
    results = {}
    for model in (
        "retain", "remove", "consume", "accumulate", "accumulate_parent_first",
        "reset", "double_apply",
    ):
        results[model] = {}
        for field in ("actor_world", "root_local", "root_global", "child_global"):
            if any(field not in observation or observation[field] is None for observation in observations):
                results[model][field] = None
            else:
                results[model][field] = residual_metrics(
                    [prediction[model][field] for prediction in predictions],
                    [observation[field] for observation in observations],
                )
    return results


def _object_no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ResearchError("duplicate JSON field")
        result[key] = value
    return result


def _finite_number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def summarize_trace_bytes(raw: bytes) -> dict[str, Any]:
    """Summarize v2/v3 coverage, without publishing addresses or pose samples."""
    if not 0 < len(raw) <= MAX_TRACE_BYTES:
        raise ResearchError("trace exceeds bounds")
    try:
        trace = json.loads(
            raw,
            object_pairs_hook=_object_no_duplicates,
            parse_constant=lambda _value: (_ for _ in ()).throw(ResearchError("nonfinite JSON")),
        )
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ResearchError("invalid trace JSON") from error
    if (
        not isinstance(trace, dict)
        or trace.get("schema") != "n3.runtime-animation-trace"
        or type(trace.get("version")) is not int
        or trace["version"] not in (2, 3)
        or type(trace.get("selected")) is not bool
        or not isinstance(trace.get("filter"), dict)
        or trace["filter"].get("scope") not in ("actor", "resource")
        or not isinstance(trace.get("identity"), dict)
        or not isinstance(trace.get("counts"), dict)
        or trace.get("stop_reason") not in {
            "shutdown", "invalid_mapping", "identity_changed", "invalid_value",
            "concurrent_actor", "concurrent_shared_ba", "reentrant", "two_transitions",
            "untracked_lifetime", "registry_full", "counter_overflow",
            "clock_failure", "concurrent_probe",
        }
    ):
        raise ResearchError("unsupported trace envelope")
    if trace["version"] == 2 and trace["stop_reason"] in {
        "untracked_lifetime", "registry_full", "counter_overflow",
        "clock_failure", "concurrent_probe",
    }:
        raise ResearchError("unsupported trace envelope")
    if trace["version"] == 3:
        try:
            trace = runtime_trace.parse_trace(raw)
        except runtime_trace.AnalysisError as error:
            raise ResearchError("invalid version 3 trace") from error
    counts = trace["counts"]
    if any(type(counts.get(key)) is not int or counts[key] < 0 for key in TRACE_COUNTERS):
        raise ResearchError("invalid trace counters")
    samples = {}
    for name, field, clip_field, capacity in (
        ("controller", "before_time", "before_clip", 256),
        ("queue", "frame", "clip", 64),
        ("evaluation", "time", "clip", 64),
    ):
        rows = trace.get(name)
        if not isinstance(rows, list) or len(rows) > capacity or counts[f"{name}_calls"] < len(rows):
            raise ResearchError("invalid bounded trace samples")
        if any(
            not isinstance(row, dict)
            or not _finite_number(row.get(field))
            or type(row.get(clip_field)) is not int
            or not 0 <= row[clip_field] < 4096
            for row in rows
        ):
            raise ResearchError("invalid sampled time or clip")
        values = [row[field] for row in rows]
        clips = [row[clip_field] for row in rows]
        samples[name] = {
            "count": len(rows),
            "capacity": capacity,
            "distinct_clip_indices": sorted(set(clips)),
            "time_minimum": min(values) if values else None,
            "time_maximum": max(values) if values else None,
            "adjacent_clip_index_changes": sum(a != b for a, b in zip(clips, clips[1:])),
            "same_clip_adjacent_time_decreases": sum(
                left[clip_field] == right[clip_field] and left[field] > right[field]
                for left, right in zip(rows, rows[1:])
            ),
        }
    identity = trace["identity"]
    if any(type(identity.get(key)) is not int or identity[key] < 0 for key in ("bones", "clips")):
        raise ResearchError("invalid bounded identity dimensions")
    return {
        "schema": TRACE_SCHEMA,
        "version": VERSION,
        "capture_sha256": hashlib.sha256(raw).hexdigest(),
        "validation": (
            "version 3 structural, correlation and loss validation; source matching is separate"
            if trace["version"] == 3 else
            "bounded structural summary only; validate selected captures with the recomp manifest"
        ),
        "scope": trace["filter"]["scope"],
        "selected": trace["selected"],
        "stop_reason": trace["stop_reason"],
        "identity_dimensions": {"bones": identity["bones"], "clips": identity["clips"]},
        "counts": {key: counts[key] for key in TRACE_COUNTERS},
        "samples": samples,
        "root_motion_comparison": {
            "status": "unavailable",
            "matched_transform_samples": 0,
            "hypothesis_residuals": {
                model: None for model in (
                    "retain", "remove", "consume", "accumulate", "accumulate_parent_first",
                    "reset", "double_apply",
                )
            },
            "missing_fields": [
                "proven source package/member hash and indexed clip binding",
                "actor identity and timestamped actor world transform",
                "indexed source root local and evaluated root local/global matrices",
                "indexed child local/global transforms and hierarchy/basis",
                "independently observed actor base before any root transfer",
                "input/state events, sampling phase, monotonic timestamp and clip transition",
                "true loop flag, wrap count, endpoint rules and two observed boundaries",
            ],
        },
    }


def _serialize(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False, ensure_ascii=True) + "\n").encode("ascii")


def _read_bounded(path: str, limit: int) -> bytes:
    source = Path(path)
    if source.stat().st_size > limit:
        raise ResearchError("input exceeds bounds")
    data = source.read_bytes()
    if len(data) > limit:
        raise ResearchError("input exceeds bounds")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Produce aggregate-only root-motion research evidence.")
    parser.add_argument("root", nargs="?", help="Read-only corpus directory")
    parser.add_argument("--check", metavar="SNAPSHOT", help="Compare the inventory against a snapshot")
    parser.add_argument("--trace", action="append", default=[], metavar="TRACE", help="Summarize a private v2 or v3 trace")
    options = parser.parse_args(argv)
    try:
        if options.trace:
            if options.root or options.check:
                raise ResearchError("trace and corpus modes cannot be combined")
            output = {"schema": "n3.root-motion-trace-set", "version": VERSION, "captures": [
                summarize_trace_bytes(_read_bounded(path, MAX_TRACE_BYTES)) for path in options.trace
            ]}
            code = 0
        else:
            if not options.root:
                raise ResearchError("corpus root is required")
            report = build_report(options.root)
            if not report["complete"]:
                output, code = report, 2
            elif options.check:
                raw = _read_bounded(options.check, MAX_SNAPSHOT_BYTES)
                snapshot = json.loads(raw, object_pairs_hook=_object_no_duplicates)
                match = snapshot == report
                output = {"schema": "n3.root-motion-snapshot-comparison", "version": VERSION,
                          "status": "match" if match else "drift"}
                code = 0 if match else 1
            else:
                output, code = report, 0
        data = _serialize(output)
        if hasattr(sys.stdout, "buffer"):
            sys.stdout.buffer.write(data)
        else:
            sys.stdout.write(data.decode("ascii"))
        return code
    except (OSError, ValueError, TypeError, OverflowError, json.JSONDecodeError):
        print("Invalid or incomplete root-motion research request.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
