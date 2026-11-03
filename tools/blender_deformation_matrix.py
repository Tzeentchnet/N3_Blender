"""Opt-in, aggregate-only Blender comparison for the pinned deformation matrix.

The preview basis and interpolation remain hypotheses; this is not runtime or
visual validation.  The pure planning and metric helpers are importable without
Blender.  Private package members and Blender objects remain in memory.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from n3_blender.character import load_character_package_pair  # noqa: E402, RUF100
from tools import deformation_matrix as oracle  # noqa: E402, RUF100

SNAPSHOT = PROJECT_ROOT / "docs" / "snapshots" / "deformation-matrix-v1.json"
SNAPSHOT_SHA256 = "accbc98b166999672ea628dd0bb54c33acca51ab858ee380200240f37ec7e28f"
EXPECTED_PROFILES = 6
EXPECTED_SAMPLES = 54
REPORT_SCHEMA = "n3.blender-deformation-matrix"
REPORT_VERSION = 1
REPORT_MARKER = "N3_DEFORMATION_JSON:"
CORPUS_ENV = "N3_BLENDER_DEFORMATION_CORPUS"
BONE_MAXIMUM_LIMIT = 1e-4
BONE_RMS_LIMIT = 1e-5
INVARIANT_TOLERANCE = 3e-5
WEIGHT_TOLERANCE = 1e-6
PREVIEW_BASIS = (
    (0.01, 0.0, 0.0, 0.0),
    (0.0, 0.0, -0.01, 0.0),
    (0.0, 0.01, 0.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
)
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024
_ERROR_CODES = frozenset(
    {
        "invalid-request",
        "invalid-environment",
        "invalid-snapshot",
        "snapshot-drift",
        "discovery",
        "missing-payload-pair",
        "duplicate-candidate",
        "ambiguous-candidate",
        "incomplete-candidate",
        "changed-package",
        "candidate-import",
        "count-invariant",
        "hierarchy-invariant",
        "palette-invariant",
        "weight-invariant",
        "modifier-invariant",
        "object-transform-invariant",
        "rest-invariant",
        "action-invariant",
        "sample-invariant",
        "oracle-hash-mismatch",
        "nonfinite-measurement",
        "scene-reset",
        "unexpected",
    }
)


class GateError(Exception):
    """A fixed, non-sensitive failure category."""

    def __init__(self, code: str) -> None:
        self.code = code if code in _ERROR_CODES else "unexpected"
        super().__init__(self.code)


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise GateError(code)


def _positive_int(value: Any) -> bool:
    return type(value) is int and value > 0


def _nonnegative_int(value: Any) -> bool:
    return type(value) is int and value >= 0


def _sha256(value: Any) -> bool:
    return isinstance(value, str) and _HASH.fullmatch(value) is not None


@dataclass(frozen=True, repr=False)
class Sample:
    clip_index: int
    frame: int
    pose_sha256: str
    skin_sha256: str


@dataclass(frozen=True, repr=False)
class Profile:
    animation_sha256: str
    model_sha256: str
    bone_count: int
    clip_count: int
    record_count: int
    vertex_count: int
    parent_indices_sha256: str
    palette_indices_sha256: str
    record_layouts: tuple[tuple[int, int, int], ...]
    clip_frame_counts: tuple[tuple[int, int], ...]
    samples: tuple[Sample, ...]

    @property
    def key(self) -> tuple[str, str]:
        return self.animation_sha256, self.model_sha256


@dataclass(frozen=True, repr=False)
class Plan:
    snapshot_sha256: str
    profiles: tuple[Profile, ...]
    sample_count: int


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        _require(key not in result, "invalid-snapshot")
        result[key] = value
    return result


def _invalid_constant(_value: str) -> None:
    raise GateError("invalid-snapshot")


def validate_snapshot(
    document: Any,
    snapshot_sha256: str,
    *,
    expected_profiles: int = EXPECTED_PROFILES,
    expected_samples: int = EXPECTED_SAMPLES,
) -> Plan:
    """Validate both independent lists of every selected clip/frame."""
    try:
        _require(_sha256(snapshot_sha256), "invalid-snapshot")
        _require(type(document) is dict, "invalid-snapshot")
        _require(
            document["schema"] == oracle.SCHEMA
            and type(document["version"]) is int
            and document["version"] == oracle.VERSION
            and document["complete"] is True,
            "invalid-snapshot",
        )
        rows = document["profiles"]
        _require(
            type(rows) is list
            and _positive_int(expected_profiles)
            and len(rows) == expected_profiles
            and _positive_int(expected_samples),
            "invalid-snapshot",
        )
        profiles: list[Profile] = []
        seen_pairs: set[tuple[str, str]] = set()
        for row in rows:
            _require(type(row) is dict, "invalid-snapshot")
            animation_sha = row["animation_sha256"]
            model_sha = row["model_sha256"]
            bones, clips = row["bones"], row["clips"]
            _require(
                _sha256(animation_sha)
                and _sha256(model_sha)
                and _positive_int(bones)
                and _positive_int(clips)
                and _positive_int(row["parser_eligible_candidates"])
                and row["oracle_status"] == "measured",
                "invalid-snapshot",
            )
            key = animation_sha, model_sha
            _require(key not in seen_pairs, "invalid-snapshot")
            seen_pairs.add(key)
            evidence = row["evidence"]
            mesh = evidence["mesh"]
            hierarchy = evidence["hierarchy"]
            record_count, vertex_count = mesh["records"], mesh["vertices"]
            parent_sha = hierarchy["parent_indices_sha256"]
            palette_sha = mesh["palette_indices_sha256"]
            _require(
                _positive_int(record_count)
                and _positive_int(vertex_count)
                and _sha256(parent_sha)
                and _sha256(palette_sha)
                and type(mesh["record_layouts"]) is list
                and len(mesh["record_layouts"]) == record_count,
                "invalid-snapshot",
            )
            layouts = []
            for layout in mesh["record_layouts"]:
                vertices = layout["vertices"]
                palette = layout["palette_entries"]
                used = layout["used_palette_entries"]
                _require(
                    _positive_int(vertices)
                    and _positive_int(palette)
                    and _nonnegative_int(used)
                    and used <= palette,
                    "invalid-snapshot",
                )
                layouts.append((vertices, palette, used))
            _require(
                sum(layout[0] for layout in layouts) == vertex_count,
                "invalid-snapshot",
            )

            selections = evidence["animation"]["selected_clips"]
            _require(type(selections) is list and selections, "invalid-snapshot")
            selected: set[tuple[int, int]] = set()
            clip_counts: dict[int, int] = {}
            for selection in selections:
                clip_index = selection["clip_index"]
                frame_count = selection["frame_count"]
                frames = selection["sample_frames"]
                _require(
                    _nonnegative_int(clip_index)
                    and clip_index < clips
                    and clip_index not in clip_counts
                    and _positive_int(frame_count)
                    and type(frames) is list
                    and frames,
                    "invalid-snapshot",
                )
                clip_counts[clip_index] = frame_count
                for frame in frames:
                    _require(
                        _nonnegative_int(frame)
                        and frame < frame_count
                        and (clip_index, frame) not in selected,
                        "invalid-snapshot",
                    )
                    selected.add((clip_index, frame))
            rows_of_samples = evidence["oracle"]["sampled_pose_and_skin_hashes"]
            _require(type(rows_of_samples) is list, "invalid-snapshot")
            samples: dict[tuple[int, int], Sample] = {}
            for sample in rows_of_samples:
                clip_index, frame = sample["clip_index"], sample["frame"]
                pose_sha = sample["source_global_pose_sha256"]
                skin_sha = sample["source_skinned_vertices_sha256"]
                sample_key = clip_index, frame
                _require(
                    _nonnegative_int(clip_index)
                    and _nonnegative_int(frame)
                    and sample_key in selected
                    and sample_key not in samples
                    and _sha256(pose_sha)
                    and _sha256(skin_sha),
                    "invalid-snapshot",
                )
                samples[sample_key] = Sample(clip_index, frame, pose_sha, skin_sha)
            _require(set(samples) == selected, "invalid-snapshot")
            profiles.append(
                Profile(
                    animation_sha,
                    model_sha,
                    bones,
                    clips,
                    record_count,
                    vertex_count,
                    parent_sha,
                    palette_sha,
                    tuple(layouts),
                    tuple(sorted(clip_counts.items())),
                    tuple(samples[key] for key in sorted(samples)),
                )
            )
        count = sum(len(profile.samples) for profile in profiles)
        _require(count == expected_samples, "invalid-snapshot")
        return Plan(
            snapshot_sha256, tuple(sorted(profiles, key=lambda p: p.key)), count
        )
    except GateError:
        raise
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as error:
        raise GateError("invalid-snapshot") from error


def load_snapshot(path: Path = SNAPSHOT) -> Plan:
    try:
        _require(path.stat().st_size <= _MAX_SNAPSHOT_BYTES, "invalid-snapshot")
        raw = path.read_bytes()
        normalized = raw.replace(b"\r\n", b"\n")
        _require(b"\r" not in normalized, "invalid-snapshot")
        digest = hashlib.sha256(normalized).hexdigest()
        _require(digest == SNAPSHOT_SHA256, "snapshot-drift")
        document = json.loads(
            normalized,
            object_pairs_hook=_unique_json_object,
            parse_constant=_invalid_constant,
        )
        return validate_snapshot(document, digest)
    except GateError:
        raise
    except (OSError, ValueError, UnicodeError) as error:
        raise GateError("invalid-snapshot") from error


@dataclass(frozen=True, repr=False)
class Candidate:
    animation_sha256: str
    model_sha256: str
    resource_sha256: str
    texture_sha256: str
    descriptor_index: int
    model_index: int
    animation_index: int
    resource_path: Path = field(repr=False)
    dependencies_complete: bool = True
    unique_name: bool = True

    @property
    def key(self) -> tuple[str, str]:
        return self.animation_sha256, self.model_sha256

    @property
    def identity(self) -> tuple[str, str, int, int, int]:
        return (
            self.resource_sha256,
            self.texture_sha256,
            self.descriptor_index,
            self.model_index,
            self.animation_index,
        )

    @property
    def fingerprint(self) -> str:
        _require(
            all(
                _sha256(value)
                for value in (
                    self.animation_sha256,
                    self.model_sha256,
                    self.resource_sha256,
                    self.texture_sha256,
                )
            )
            and all(
                _nonnegative_int(value) and value < 2**64 for value in self.identity[2:]
            ),
            "duplicate-candidate",
        )
        digest = hashlib.sha256(b"n3.blender-deformation-candidate-v1\0")
        digest.update(bytes.fromhex(self.resource_sha256))
        digest.update(bytes.fromhex(self.texture_sha256))
        digest.update(struct.pack(">3Q", *self.identity[2:]))
        return digest.hexdigest()


@dataclass(frozen=True, repr=False)
class Selection:
    candidate: Candidate
    fingerprint: str
    occurrences: int
    distinct_candidates: int


def _path_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def select_candidates(
    profiles: Iterable[Profile], candidates: Iterable[Candidate]
) -> dict[tuple[str, str], Selection]:
    """Rank complete identities before import; never fall back on import failure."""
    profile_rows = tuple(profiles)
    keys = {profile.key for profile in profile_rows}
    _require(len(keys) == len(profile_rows), "invalid-snapshot")
    grouped: dict[tuple[str, str], dict[str, list[Candidate]]] = {
        key: {} for key in keys
    }
    fingerprints: dict[str, tuple[tuple[str, str], tuple[str, str, int, int, int]]] = {}
    for candidate in candidates:
        if candidate.key not in grouped:
            continue
        fingerprint = candidate.fingerprint
        identity = candidate.key, candidate.identity
        _require(
            fingerprint not in fingerprints or fingerprints[fingerprint] == identity,
            "duplicate-candidate",
        )
        fingerprints[fingerprint] = identity
        copies = grouped[candidate.key].setdefault(fingerprint, [])
        _require(
            all(
                _path_key(copy.resource_path) != _path_key(candidate.resource_path)
                for copy in copies
            ),
            "duplicate-candidate",
        )
        _require(
            all(
                copy.dependencies_complete == candidate.dependencies_complete
                and copy.unique_name == candidate.unique_name
                for copy in copies
            ),
            "duplicate-candidate",
        )
        copies.append(candidate)

    selected: dict[tuple[str, str], Selection] = {}
    for key in sorted(keys):
        variants = grouped[key]
        _require(bool(variants), "missing-payload-pair")
        fingerprint = min(variants)
        copies = variants[fingerprint]
        candidate = min(copies, key=lambda value: _path_key(value.resource_path))
        _require(candidate.dependencies_complete, "incomplete-candidate")
        _require(candidate.unique_name, "ambiguous-candidate")
        selected[key] = Selection(
            candidate,
            fingerprint,
            sum(len(items) for items in variants.values()),
            len(variants),
        )
    return selected


def _member_hash(resource: Any, entry: Any, member_hashes: dict[int, str]) -> str:
    if entry.index not in member_hashes:
        member_hashes[entry.index] = resource.member_sha256(entry)
    return member_hashes[entry.index]


def discover_candidates(root: Path, profiles: Iterable[Profile]) -> list[Candidate]:
    targets = {profile.key for profile in profiles}
    animations = {key[0] for key in targets}
    try:
        discovery, paths = oracle._discover(root)
        _require(
            bool(paths)
            and not any(
                discovery[key]
                for key in (
                    "missing_resource",
                    "missing_texture",
                    "ambiguous",
                    "skipped_links",
                    "scan_errors",
                )
            ),
            "discovery",
        )
        found = []
        for path in paths:
            pair = load_character_package_pair(path)
            resource = pair.resource_package
            name_counts = Counter(
                candidate.name.casefold() for candidate in pair.candidates
            )
            member_hashes: dict[int, str] = {}

            for candidate in pair.candidates:
                animation_entry = candidate.animation_entry
                if animation_entry is None:
                    continue
                animation_sha = _member_hash(resource, animation_entry, member_hashes)
                if animation_sha not in animations:
                    continue
                model_sha = _member_hash(resource, candidate.model_entry, member_hashes)
                if (animation_sha, model_sha) not in targets:
                    continue
                found.append(
                    Candidate(
                        animation_sha,
                        model_sha,
                        resource.source_sha256,
                        pair.texture_package.source_sha256,
                        candidate.skin_entry.index,
                        candidate.model_entry.index,
                        animation_entry.index,
                        path,
                        candidate.dependencies_complete,
                        name_counts[candidate.name.casefold()] == 1,
                    )
                )
        return found
    except GateError:
        raise
    except Exception as error:
        raise GateError("discovery") from error


class Residuals:
    """Streaming per-bone and per-vertex summaries, without retaining samples."""

    def __init__(self, bone_count: int, vertex_count: int) -> None:
        _require(
            _positive_int(bone_count) and _positive_int(vertex_count),
            "count-invariant",
        )
        self.bone_count = bone_count
        self.vertex_count = vertex_count
        self.samples = 0
        self.bone_maximum = 0.0
        self.vertex_maximum = 0.0
        self.bone_squares = [0.0] * bone_count
        self.vertex_squares = [0.0] * vertex_count

    def add(
        self,
        expected_bones: Any,
        actual_bones: Any,
        expected_vertices: Any,
        actual_vertices: Any,
    ) -> None:
        _require(
            len(expected_bones) == len(actual_bones) == self.bone_count
            and len(expected_vertices) == len(actual_vertices) == self.vertex_count,
            "count-invariant",
        )
        for index, (expected, actual) in enumerate(
            zip(expected_bones, actual_bones, strict=True)
        ):
            try:
                left, right = oracle._matrix(expected), oracle._matrix(actual)
            except Exception as error:
                raise GateError("nonfinite-measurement") from error
            for left_row, right_row in zip(left, right, strict=True):
                for first, second in zip(left_row, right_row, strict=True):
                    difference = abs(first - second)
                    _require(math.isfinite(difference), "nonfinite-measurement")
                    self.bone_maximum = max(self.bone_maximum, difference)
                    self.bone_squares[index] += difference * difference
        for index, (expected, actual) in enumerate(
            zip(expected_vertices, actual_vertices, strict=True)
        ):
            try:
                distance = math.dist(
                    oracle._vector(expected, 3), oracle._vector(actual, 3)
                )
            except Exception as error:
                raise GateError("nonfinite-measurement") from error
            _require(math.isfinite(distance), "nonfinite-measurement")
            self.vertex_maximum = max(self.vertex_maximum, distance)
            self.vertex_squares[index] += distance * distance
        self.samples += 1

    def summary(self) -> tuple[dict[str, Any], dict[str, Any]]:
        _require(self.samples > 0, "sample-invariant")
        _require(
            all(
                math.isfinite(value)
                for value in (*self.bone_squares, *self.vertex_squares)
            ),
            "nonfinite-measurement",
        )
        components_per_bone = 16 * self.samples
        bone = {
            "component_count": components_per_bone * self.bone_count,
            "maximum_absolute_component_error": self.bone_maximum,
            "rms_component_error": math.sqrt(
                math.fsum(self.bone_squares) / (components_per_bone * self.bone_count)
            ),
            "maximum_per_bone_rms_component_error": math.sqrt(
                max(self.bone_squares) / components_per_bone
            ),
        }
        vertex = {
            "point_sample_count": self.samples * self.vertex_count,
            "maximum_distance": self.vertex_maximum,
            "rms_distance": math.sqrt(
                math.fsum(self.vertex_squares) / (self.samples * self.vertex_count)
            ),
            "maximum_per_vertex_rms_distance": math.sqrt(
                max(self.vertex_squares) / self.samples
            ),
        }
        return bone, vertex


def bone_threshold_passes(summary: dict[str, Any]) -> bool:
    try:
        maximum = float(summary["maximum_absolute_component_error"])
        rms = float(summary["maximum_per_bone_rms_component_error"])
        return (
            math.isfinite(maximum)
            and math.isfinite(rms)
            and 0 <= maximum <= BONE_MAXIMUM_LIMIT
            and 0 <= rms <= BONE_RMS_LIMIT
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


_REPORT_KEYS = {
    "report": {
        "schema",
        "version",
        "status",
        "failure",
        "snapshot_sha256",
        "selection_policy",
        "comparison_space",
        "vertex_units",
        "vertex_thresholds_applied",
        "metre_approved",
        "release_approved",
        "bone_thresholds",
        "counts",
        "profiles",
        "aggregate",
    },
    "counts": {
        "expected_profiles",
        "expected_samples",
        "evaluated_profiles",
        "evaluated_samples",
        "candidate_occurrences",
        "distinct_candidates",
    },
    "profile": {
        "animation_sha256",
        "model_sha256",
        "candidate_selection_sha256",
        "candidate_occurrence_count",
        "distinct_candidate_count",
        "sample_count",
        "bone_count",
        "record_count",
        "vertex_count",
        "action_count",
        "bone",
        "vertex_preview_units",
        "invariants",
        "bone_threshold_pass",
        "status",
        "failure",
    },
    "aggregate": {"bone", "vertex_preview_units"},
    "bone_thresholds": {
        "maximum_absolute_component_error",
        "maximum_per_bone_rms_component_error",
    },
    "bone": {
        "component_count",
        "maximum_absolute_component_error",
        "rms_component_error",
        "maximum_per_bone_rms_component_error",
    },
    "vertex_preview_units": {
        "point_sample_count",
        "maximum_distance",
        "rms_distance",
        "maximum_per_vertex_rms_distance",
    },
    "invariants": {
        "object_transform_maximum_component_error",
        "rest_head_maximum_component_error",
        "source_position_maximum_component_error",
        "weight_maximum_absolute_error",
    },
}
_REPORT_COUNTS = frozenset(
    {
        "version",
        "expected_profiles",
        "expected_samples",
        "evaluated_profiles",
        "evaluated_samples",
        "candidate_occurrences",
        "distinct_candidates",
        "candidate_occurrence_count",
        "distinct_candidate_count",
        "sample_count",
        "bone_count",
        "record_count",
        "vertex_count",
        "action_count",
        "component_count",
        "point_sample_count",
    }
)
_REPORT_HASHES = frozenset(
    {
        "snapshot_sha256",
        "animation_sha256",
        "model_sha256",
        "candidate_selection_sha256",
    }
)
_REPORT_ENUMS = {
    "schema": {REPORT_SCHEMA},
    "status": {
        "preview-regression-only",
        "threshold-failure",
        "incomplete",
        "measured",
    },
    "failure": _ERROR_CODES,
    "selection_policy": {"minimum-content-fingerprint"},
    "comparison_space": {"blender-world-preview"},
    "vertex_units": {"preview-units-unverified"},
}


def _validate_report_object(value: Any, kind: str) -> None:
    _require(type(value) is dict and set(value) <= _REPORT_KEYS[kind], "unexpected")
    if kind == "report":
        _require(
            {
                "schema",
                "version",
                "status",
                "vertex_thresholds_applied",
                "metre_approved",
                "release_approved",
            }
            <= set(value)
            and value["schema"] == REPORT_SCHEMA
            and type(value["version"]) is int
            and value["version"] == REPORT_VERSION
            and value["status"]
            in ("preview-regression-only", "threshold-failure", "incomplete"),
            "unexpected",
        )
    if kind == "profile":
        _require(
            {
                "animation_sha256",
                "model_sha256",
                "candidate_selection_sha256",
                "candidate_occurrence_count",
                "distinct_candidate_count",
                "status",
            }
            <= set(value),
            "unexpected",
        )
    for key, item in value.items():
        if key == "profiles":
            _require(type(item) is list, "unexpected")
            for profile in item:
                _validate_report_object(profile, "profile")
        elif key in _REPORT_KEYS and key != "report":
            _validate_report_object(item, key)
        elif key in _REPORT_HASHES:
            _require(_sha256(item), "unexpected")
        elif key in _REPORT_ENUMS:
            _require(isinstance(item, str) and item in _REPORT_ENUMS[key], "unexpected")
        elif key == "bone_threshold_pass":
            _require(type(item) is bool, "unexpected")
        elif key in {"vertex_thresholds_applied", "metre_approved", "release_approved"}:
            _require(item is False, "unexpected")
        elif key in _REPORT_COUNTS:
            _require(_nonnegative_int(item), "unexpected")
        else:
            _require(
                type(item) in (int, float) and math.isfinite(item) and item >= 0,
                "unexpected",
            )


def serialize_report(report: dict[str, Any]) -> str:
    _validate_report_object(report, "report")
    return json.dumps(
        report,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def failure_report(code: str) -> dict[str, Any]:
    return {
        "schema": REPORT_SCHEMA,
        "version": REPORT_VERSION,
        "status": "incomplete",
        "failure": code if code in _ERROR_CODES else "unexpected",
        "vertex_thresholds_applied": False,
        "metre_approved": False,
        "release_approved": False,
    }


def _candidate_from_pair(pair: Any, reference: Candidate) -> Any:
    _require(
        pair.resource_package.source_sha256 == reference.resource_sha256
        and pair.texture_package.source_sha256 == reference.texture_sha256,
        "changed-package",
    )
    matches = [
        candidate
        for candidate in pair.candidates
        if candidate.animation_entry is not None
        and candidate.skin_entry.index == reference.descriptor_index
        and candidate.model_entry.index == reference.model_index
        and candidate.animation_entry.index == reference.animation_index
    ]
    _require(len(matches) == 1, "duplicate-candidate")
    candidate = matches[0]
    _require(candidate.dependencies_complete, "incomplete-candidate")
    _require(
        sum(
            other.name.casefold() == candidate.name.casefold()
            for other in pair.candidates
        )
        == 1,
        "ambiguous-candidate",
    )
    _require(
        pair.resource_package.member_sha256(candidate.animation_entry)
        == reference.animation_sha256
        and pair.resource_package.member_sha256(candidate.model_entry)
        == reference.model_sha256,
        "changed-package",
    )
    return candidate


def _file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _load_selected(profile: Profile, selection: Selection) -> tuple[Any, Any]:
    from n3_blender.character import load_character_candidate

    reference = selection.candidate
    try:
        pair = load_character_package_pair(reference.resource_path)
        candidate = _candidate_from_pair(pair, reference)
        asset = load_character_candidate(pair, candidate)
        _require(
            (asset.animation.source_sha256, asset.model.source_sha256) == profile.key,
            "changed-package",
        )
        return asset, candidate
    except GateError:
        raise
    except Exception as error:
        raise GateError("candidate-import") from error


def _matrix_rows(value: Any) -> oracle.Matrix:
    try:
        return oracle._matrix(
            tuple(tuple(float(component) for component in row) for row in value)
        )
    except Exception as error:
        raise GateError("nonfinite-measurement") from error


def _matrix_difference(left: Any, right: Any, code: str) -> float:
    first, second = _matrix_rows(left), _matrix_rows(right)
    maximum = max(
        abs(a - b)
        for first_row, second_row in zip(first, second, strict=True)
        for a, b in zip(first_row, second_row, strict=True)
    )
    _require(math.isfinite(maximum) and maximum <= INVARIANT_TOLERANCE, code)
    return maximum


def _object_matrix(record: Any) -> oracle.Matrix:
    source = (*record.transform, (0.0, 0.0, 0.0, 1.0))
    return oracle.multiply(
        oracle.multiply(PREVIEW_BASIS, source),
        oracle.inverse(PREVIEW_BASIS),
    )


def _verify_invariants(profile: Profile, asset: Any, result: Any) -> dict[str, float]:
    """Check correspondence and evaluation prerequisites before measuring."""
    import bpy

    animation, model, armature, meshes = (
        asset.animation,
        asset.model,
        result.armature,
        result.meshes,
    )
    _require(
        (animation.source_sha256, model.source_sha256) == profile.key
        and len(animation.bones) == profile.bone_count
        and len(animation.clips) == profile.clip_count
        and len(model.records) == len(meshes) == profile.record_count
        and sum(len(record.positions) for record in model.records)
        == profile.vertex_count
        and result.collection.get("n3.animation.source.sha256")
        == profile.animation_sha256
        and result.collection.get("n3.model.source.sha256") == profile.model_sha256
        and result.collection.get("n3.skin.source.sha256")
        == asset.candidate.skin.source_sha256
        and armature.type == "ARMATURE",
        "count-invariant",
    )
    _require(
        len(armature.data.bones) == len(armature.pose.bones) == profile.bone_count,
        "count-invariant",
    )
    actual_bones = tuple(armature.data.bones)
    _require(
        tuple(bone.name for bone in actual_bones)
        == tuple(bone.name for bone in animation.bones),
        "hierarchy-invariant",
    )
    bone_lookup = {bone.name.casefold(): bone.index for bone in animation.bones}
    _require(len(bone_lookup) == profile.bone_count, "hierarchy-invariant")
    parents = tuple(bone.parent_index for bone in animation.bones)
    _require(
        oracle._int_digest(
            b"n3.deformation.parents-v1",
            (-1 if parent is None else parent for parent in parents),
        )
        == profile.parent_indices_sha256,
        "hierarchy-invariant",
    )
    reference_world = _object_matrix(model.records[0])
    transform_error = _matrix_difference(
        armature.matrix_world, reference_world, "object-transform-invariant"
    )
    basis_inverse = oracle.inverse(PREVIEW_BASIS)
    rest_head_error = 0.0
    for index, (source_bone, target_bone) in enumerate(
        zip(animation.bones, actual_bones, strict=True)
    ):
        parent = target_bone.parent
        _require(
            source_bone.index == index
            and target_bone.get("n3.bone.index") == index
            and target_bone.get("n3.bone.parent_index")
            == (-1 if source_bone.parent_index is None else source_bone.parent_index)
            and (
                (parent is None and source_bone.parent_index is None)
                or (
                    parent is not None
                    and source_bone.parent_index is not None
                    and parent == actual_bones[source_bone.parent_index]
                )
            ),
            "hierarchy-invariant",
        )
        target_rest = _matrix_rows(target_bone.matrix_local)
        source_rest = oracle.inverse(source_bone.inverse_bind_matrix)
        expected_rest = oracle.multiply(
            oracle.multiply(PREVIEW_BASIS, oracle.transpose(source_rest)), basis_inverse
        )
        error = max(
            abs(target_rest[axis][3] - expected_rest[axis][3]) for axis in range(3)
        )
        _require(
            math.isfinite(error) and error <= INVARIANT_TOLERANCE, "rest-invariant"
        )
        oracle.inverse(target_rest)
        rest_head_error = max(rest_head_error, error)

    prepared = oracle.prepare_vertices(model, animation)
    _require(len(prepared) == profile.vertex_count, "count-invariant")
    palette_codes: list[int] = []
    weight_error = 0.0
    position_error = 0.0
    local_basis = oracle.transpose(PREVIEW_BASIS)
    for record_index, (obj, record, layout) in enumerate(
        zip(meshes, model.records, profile.record_layouts, strict=True)
    ):
        _require(
            obj.type == "MESH"
            and obj.get("n3.record.index") == record_index
            and len(obj.data.vertices) == len(record.positions) == layout[0]
            and len(obj.data.polygons) == len(record.triangles())
            and len(record.bone_palette) == layout[1]
            and len(record.skin_influences) == len(record.positions),
            "count-invariant",
        )
        try:
            palette = tuple(
                bone_lookup[name.casefold()] for name in record.bone_palette
            )
            expected_names = tuple(animation.bones[index].name for index in palette)
            stored_palette = json.loads(obj["n3.skin.palette"])
        except Exception as error:
            raise GateError("palette-invariant") from error
        _require(
            len(set(palette)) == len(palette)
            and tuple(group.name for group in obj.vertex_groups) == expected_names
            and stored_palette == list(record.bone_palette),
            "palette-invariant",
        )
        palette_codes.extend((len(palette), *palette))
        used: set[int] = set()
        for vertex, position, influence in zip(
            obj.data.vertices, record.positions, record.skin_influences, strict=True
        ):
            expected_position = oracle.transform_point_row(position, local_basis)
            deviation = max(
                abs(float(actual) - expected)
                for actual, expected in zip(vertex.co, expected_position, strict=True)
            )
            _require(
                math.isfinite(deviation) and deviation <= INVARIANT_TOLERANCE,
                "count-invariant",
            )
            position_error = max(position_error, deviation)
            expected_weights: dict[int, float] = {}
            for index, weight in zip(
                influence.bone_indices, influence.weights, strict=True
            ):
                if weight > 0:
                    _require(
                        _nonnegative_int(index)
                        and index < len(palette)
                        and index not in expected_weights,
                        "weight-invariant",
                    )
                    expected_weights[index] = float(weight)
                    used.add(index)
            actual_weights = {
                membership.group: float(membership.weight)
                for membership in vertex.groups
            }
            _require(
                len(actual_weights) == len(vertex.groups)
                and set(actual_weights) == set(expected_weights),
                "weight-invariant",
            )
            for index, expected in expected_weights.items():
                deviation = abs(actual_weights[index] - expected)
                _require(
                    math.isfinite(deviation) and deviation <= WEIGHT_TOLERANCE,
                    "weight-invariant",
                )
                weight_error = max(weight_error, deviation)
        _require(len(used) == layout[2], "palette-invariant")
        _require(
            len(obj.modifiers) == 1
            and obj.modifiers[0].type == "ARMATURE"
            and obj.modifiers[0].object == armature
            and obj.modifiers[0].use_vertex_groups
            and not obj.modifiers[0].use_bone_envelopes
            and not obj.modifiers[0].use_deform_preserve_volume
            and obj.modifiers[0].show_viewport,
            "modifier-invariant",
        )
        transform_error = max(
            transform_error,
            _matrix_difference(
                obj.matrix_world, _object_matrix(record), "object-transform-invariant"
            ),
            _matrix_difference(
                obj.matrix_world, reference_world, "object-transform-invariant"
            ),
        )
    _require(
        oracle._int_digest(b"n3.deformation.palette-v1", palette_codes)
        == profile.palette_indices_sha256,
        "palette-invariant",
    )

    actions: dict[int, Any] = {}
    frame_counts = dict(profile.clip_frame_counts)
    for action in result.actions:
        index = action.get("n3.animation.clip_index")
        _require(
            _nonnegative_int(index)
            and index in frame_counts
            and index not in actions
            and action.get("n3.animation.frame_count") == frame_counts[index]
            and action.get("n3.animation.source_sha256") == profile.animation_sha256
            and action.get("n3.animation.selection_mode") == "SELECTED"
            and animation.clips[index].index == index
            and animation.clips[index].frame_count == frame_counts[index],
            "action-invariant",
        )
        actions[index] = action
    _require(set(actions) == set(frame_counts), "action-invariant")
    _require(armature.animation_data is not None, "action-invariant")
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj, record in zip(meshes, model.records, strict=True):
        evaluated = obj.evaluated_get(depsgraph)
        transform_error = max(
            transform_error,
            _matrix_difference(
                evaluated.matrix_world,
                _object_matrix(record),
                "object-transform-invariant",
            ),
        )
        mesh = evaluated.to_mesh()
        try:
            _require(
                mesh is not None
                and len(mesh.vertices) == len(record.positions)
                and len(mesh.polygons) == len(record.triangles()),
                "count-invariant",
            )
        finally:
            evaluated.to_mesh_clear()
    return {
        "object_transform_maximum_component_error": transform_error,
        "rest_head_maximum_component_error": rest_head_error,
        "source_position_maximum_component_error": position_error,
        "weight_maximum_absolute_error": weight_error,
    }


def _evaluate_profile(profile: Profile, asset: Any, result: Any) -> dict[str, Any]:
    import bpy

    invariants = _verify_invariants(profile, asset, result)
    animation, model, armature = asset.animation, asset.model, result.armature
    actions = {action["n3.animation.clip_index"]: action for action in result.actions}
    prepared = oracle.prepare_vertices(model, animation)
    source_rests = tuple(
        oracle.inverse(bone.inverse_bind_matrix) for bone in animation.bones
    )
    target_rests = tuple(
        _matrix_rows(bone.matrix_local) for bone in armature.data.bones
    )
    reference_world = _object_matrix(model.records[0])
    world_basis = oracle.transpose(oracle.multiply(reference_world, PREVIEW_BASIS))
    residuals = Residuals(profile.bone_count, profile.vertex_count)
    observed_keys: set[tuple[int, int]] = set()

    for sample in profile.samples:
        sample_key = sample.clip_index, sample.frame
        _require(sample_key not in observed_keys, "sample-invariant")
        armature.animation_data.action = actions[sample.clip_index]
        bpy.context.scene.frame_set(sample.frame + 1)
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        evaluated_armature = armature.evaluated_get(depsgraph)
        _matrix_difference(
            evaluated_armature.matrix_world,
            reference_world,
            "object-transform-invariant",
        )
        source_poses = oracle.source_pose(animation, sample.clip_index, sample.frame)
        _require(
            oracle._float_digest(
                b"n3.deformation.source-pose-v1",
                (value for matrix in source_poses for row in matrix for value in row),
            )
            == sample.pose_sha256,
            "oracle-hash-mismatch",
        )
        deformed = oracle.skin_vertices(
            prepared, oracle.deformation_matrices(animation, source_poses)
        )
        _require(
            oracle._float_digest(
                b"n3.deformation.source-skin-v1",
                (value for point in deformed for value in point),
            )
            == sample.skin_sha256,
            "oracle-hash-mismatch",
        )

        expected_bones = []
        actual_bones = []
        for bone, source_pose, source_rest, target_rest in zip(
            animation.bones, source_poses, source_rests, target_rests, strict=True
        ):
            rebased = oracle.rebase_target_pose(
                source_pose, source_rest, target_rest, PREVIEW_BASIS
            )
            expected_bones.append(oracle.multiply(reference_world, rebased))
            actual_bones.append(
                _matrix_rows(
                    evaluated_armature.matrix_world
                    @ evaluated_armature.pose.bones[bone.name].matrix
                )
            )

        expected_vertices = []
        actual_vertices = []
        vertex_offset = 0
        for obj, record in zip(result.meshes, model.records, strict=True):
            evaluated = obj.evaluated_get(depsgraph)
            _matrix_difference(
                evaluated.matrix_world,
                _object_matrix(record),
                "object-transform-invariant",
            )
            mesh = evaluated.to_mesh()
            try:
                _require(
                    mesh is not None and len(mesh.vertices) == len(record.positions),
                    "count-invariant",
                )
                for index, vertex in enumerate(mesh.vertices):
                    expected_vertices.append(
                        oracle.transform_point_row(
                            deformed[vertex_offset + index], world_basis
                        )
                    )
                    actual_vertices.append(tuple(evaluated.matrix_world @ vertex.co))
            finally:
                evaluated.to_mesh_clear()
            vertex_offset += len(record.positions)
        _require(
            vertex_offset == len(deformed) == profile.vertex_count, "count-invariant"
        )
        residuals.add(expected_bones, actual_bones, expected_vertices, actual_vertices)
        observed_keys.add(sample_key)
    _require(
        len(observed_keys) == len(profile.samples) == residuals.samples,
        "sample-invariant",
    )
    bone, vertex = residuals.summary()
    return {
        "sample_count": residuals.samples,
        "bone_count": profile.bone_count,
        "record_count": profile.record_count,
        "vertex_count": profile.vertex_count,
        "action_count": len(actions),
        "bone": bone,
        "vertex_preview_units": vertex,
        "invariants": invariants,
        "bone_threshold_pass": bone_threshold_passes(bone),
    }


def _import_selected(profile: Profile, selection: Selection) -> tuple[Any, Any]:
    import bpy

    from n3_blender.blender_character import import_character_package

    asset, candidate = _load_selected(profile, selection)
    clip_selection = ",".join(str(index) for index, _ in profile.clip_frame_counts)
    try:
        result = import_character_package(
            bpy.context,
            selection.candidate.resource_path,
            candidate_name=candidate.name,
            scale=0.01,
            animation_mode="SELECTED",
            clip_selection=clip_selection,
        )
        _require(
            _file_sha256(asset.package_pair.resource_path)
            == selection.candidate.resource_sha256
            and _file_sha256(asset.package_pair.texture_path)
            == selection.candidate.texture_sha256,
            "changed-package",
        )
        return asset, result
    except GateError:
        raise
    except Exception as error:
        raise GateError("candidate-import") from error


def _aggregate(completed: list[dict[str, Any]]) -> dict[str, Any]:
    bone_components = sum(item["bone"]["component_count"] for item in completed)
    vertex_samples = sum(
        item["vertex_preview_units"]["point_sample_count"] for item in completed
    )
    if not bone_components or not vertex_samples:
        return {}
    return {
        "bone": {
            "component_count": bone_components,
            "maximum_absolute_component_error": max(
                item["bone"]["maximum_absolute_component_error"] for item in completed
            ),
            "rms_component_error": math.sqrt(
                math.fsum(
                    item["bone"]["rms_component_error"] ** 2
                    * item["bone"]["component_count"]
                    for item in completed
                )
                / bone_components
            ),
            "maximum_per_bone_rms_component_error": max(
                item["bone"]["maximum_per_bone_rms_component_error"]
                for item in completed
            ),
        },
        "vertex_preview_units": {
            "point_sample_count": vertex_samples,
            "maximum_distance": max(
                item["vertex_preview_units"]["maximum_distance"] for item in completed
            ),
            "rms_distance": math.sqrt(
                math.fsum(
                    item["vertex_preview_units"]["rms_distance"] ** 2
                    * item["vertex_preview_units"]["point_sample_count"]
                    for item in completed
                )
                / vertex_samples
            ),
            "maximum_per_vertex_rms_distance": max(
                item["vertex_preview_units"]["maximum_per_vertex_rms_distance"]
                for item in completed
            ),
        },
    }


def run_in_blender(plan: Plan, corpus_root: Path) -> tuple[dict[str, Any], int]:
    """Import the hash-ranked candidates in memory and compare every sample."""
    import bpy

    try:
        candidates = discover_candidates(corpus_root, plan.profiles)
        selections = select_candidates(plan.profiles, candidates)
    except GateError as error:
        report = failure_report(error.code)
        report["snapshot_sha256"] = plan.snapshot_sha256
        report["counts"] = {
            "expected_profiles": len(plan.profiles),
            "expected_samples": plan.sample_count,
            "evaluated_profiles": 0,
            "evaluated_samples": 0,
        }
        return report, 2

    reports: list[dict[str, Any]] = []
    completed: list[dict[str, Any]] = []
    reset_failed = False
    for profile in plan.profiles:
        selection = selections[profile.key]
        row: dict[str, Any] = {
            "animation_sha256": profile.animation_sha256,
            "model_sha256": profile.model_sha256,
            "candidate_selection_sha256": selection.fingerprint,
            "candidate_occurrence_count": selection.occurrences,
            "distinct_candidate_count": selection.distinct_candidates,
        }
        try:
            asset, imported = _import_selected(profile, selection)
            measured = _evaluate_profile(profile, asset, imported)
            _require(
                measured.get("sample_count") == len(profile.samples), "sample-invariant"
            )
            measured["bone_threshold_pass"] = bone_threshold_passes(measured["bone"])
            row.update(measured)
            row["status"] = "measured"
            completed.append(measured)
        except GateError as error:
            row["status"] = "incomplete"
            row["failure"] = error.code
        except Exception:  # noqa: BLE001
            row["status"] = "incomplete"
            row["failure"] = "unexpected"
        finally:
            asset = imported = None
            try:
                if bpy.ops.wm.read_factory_settings(use_empty=True) != {"FINISHED"}:
                    reset_failed = True
            except Exception:  # noqa: BLE001
                reset_failed = True
        reports.append(row)
        if reset_failed:
            break
    samples = sum(item["sample_count"] for item in completed)
    complete = (
        not reset_failed
        and len(completed) == len(plan.profiles)
        and samples == plan.sample_count
    )
    bones_passed = complete and all(item["bone_threshold_pass"] for item in completed)
    status = (
        "preview-regression-only"
        if bones_passed
        else "threshold-failure"
        if complete
        else "incomplete"
    )
    report = {
        "schema": REPORT_SCHEMA,
        "version": REPORT_VERSION,
        "status": status,
        "snapshot_sha256": plan.snapshot_sha256,
        "selection_policy": "minimum-content-fingerprint",
        "comparison_space": "blender-world-preview",
        "vertex_units": "preview-units-unverified",
        "vertex_thresholds_applied": False,
        "metre_approved": False,
        "release_approved": False,
        "bone_thresholds": {
            "maximum_absolute_component_error": BONE_MAXIMUM_LIMIT,
            "maximum_per_bone_rms_component_error": BONE_RMS_LIMIT,
        },
        "counts": {
            "expected_profiles": len(plan.profiles),
            "expected_samples": plan.sample_count,
            "evaluated_profiles": len(completed),
            "evaluated_samples": samples,
            "candidate_occurrences": sum(
                selection.occurrences for selection in selections.values()
            ),
            "distinct_candidates": sum(
                selection.distinct_candidates for selection in selections.values()
            ),
        },
        "profiles": reports,
        "aggregate": _aggregate(completed),
    }
    if reset_failed:
        report["failure"] = "scene-reset"
    return report, 1 if complete and not bones_passed else 2


def _private_main(arguments: list[str]) -> tuple[dict[str, Any], int]:
    try:
        _require(arguments == ["--private"], "invalid-request")
        root = os.environ.get(CORPUS_ENV)
        _require(bool(root), "invalid-request")
        import bpy

        from tools.blender_extension_smoke import check_environment

        _require(
            bpy.app.background
            and tuple(bpy.app.version) == (5, 2, 2)
            and not bpy.data.filepath,
            "invalid-environment",
        )
        try:
            check_environment()
        except Exception as error:
            raise GateError("invalid-environment") from error
        return run_in_blender(load_snapshot(), Path(root))
    except GateError as error:
        return failure_report(error.code), 2
    except Exception:  # noqa: BLE001
        return failure_report("unexpected"), 2


def _entrypoint() -> None:
    # Suppress incidental Python/native diagnostics while private data is live.
    # The wrapper independently filters Blender's startup and shutdown output.
    from contextlib import redirect_stderr, redirect_stdout

    args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    saved_stdout, saved_stderr = os.dup(1), os.dup(2)
    null_fd = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(null_fd, 1)
        os.dup2(null_fd, 2)
        with (
            open(os.devnull, "w", encoding="utf-8") as sink,
            redirect_stdout(sink),
            redirect_stderr(sink),
        ):
            try:
                report, exit_code = _private_main(args)
                encoded = serialize_report(report)
            except BaseException:  # noqa: BLE001
                encoded, exit_code = serialize_report(failure_report("unexpected")), 2
    finally:
        os.dup2(saved_stdout, 1)
        os.dup2(saved_stderr, 2)
        os.close(saved_stdout)
        os.close(saved_stderr)
        os.close(null_fd)
    print(REPORT_MARKER + encoded, flush=True)
    os._exit(exit_code)


if __name__ == "__main__":
    _entrypoint()
