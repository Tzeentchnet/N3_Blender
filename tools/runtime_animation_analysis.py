"""Analyze bounded runtime-animation traces without emitting poses or asset bytes.

This source-only research tool is not an animation evaluator.  In particular,
the v2 probe records pose-call counts, not pose values, and independently
bounded streams cannot be paired by array index.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, NoReturn

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from n3_blender.animation import parse_character_ba  # noqa: E402
from n3_blender.errors import N3FormatError  # noqa: E402
from n3_blender.package import parse_pak  # noqa: E402

TRACE_SCHEMA = "n3.runtime-animation-trace"
ROUTE_SCHEMA = "n3.runtime-animation-route"
REPORT_SCHEMA = "n3.runtime-animation-analysis"
CASE_SCHEMA = "n3.animation-hypothesis-cases"
SOURCES = {
    "setup": "0x82093be8",
    "controller": "0x82080158",
    "queue": "0x82252bd8",
    "evaluation": "0x82298ff0",
    "pose_output": "0x82249628",
    "pose_return": "0x8229ad64",
}
COUNTERS = frozenset(
    {
        "setup_calls",
        "setup_accepted",
        "resource_bindings",
        "controller_calls",
        "queue_calls",
        "evaluation_calls",
        "actor_filtered",
        "clip_filtered",
        "unselected",
        "invalid",
        "reentrant",
        "concurrent",
        "after_stop",
        "lock_dropped",
        "inflight_at_flush",
        "controller_full",
        "queue_full",
        "evaluation_full",
        "pose_outputs",
        "invalid_outputs",
        "transitions",
    }
)
IDENTITY = frozenset(
    {
        "actor",
        "actor_vtable",
        "manager",
        "instance_handle",
        "instance",
        "ba",
        "ba_handle",
        "signal",
        "info",
        "setup_signal_index",
        "setup_info_index",
        "clips",
        "bones",
        "signal_groups",
        "info_rows",
        "name_length",
        "name_fnv1a64",
    }
)
ROUTE_FIELDS = frozenset(
    {
        "schema",
        "version",
        "process_id",
        "enabled",
        "trace_scope",
        "frame_rate_target",
        "audio_backend",
        "maximum_seconds",
        "elapsed_seconds",
        "input_pairs_posted",
        "foreground_observed",
        "foreground_requests",
        "window_observed",
        "input_idle_observed",
        "close_requested",
        "forced_stop",
        "exit_code",
        "capture_exists",
    }
)
ADDRESS = re.compile(r"0x[0-9a-f]{8}\Z")
FINGERPRINT = re.compile(r"0x[0-9a-f]{16}\Z")
MAX_TRACE = 96 * 1024
MAX_ROUTE = 16 * 1024
MAX_CASES = 2 * 1024 * 1024
MAX_ARCHIVE = 128 * 1024 * 1024


class AnalysisError(ValueError):
    """Malformed or unsupported research input."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AnalysisError(message)


def _object(value: Any, keys: frozenset[str] | set[str], label: str) -> dict:
    _require(isinstance(value, dict) and set(value) == keys, f"invalid {label} fields")
    return value


def _uint(value: Any, maximum: int, label: str) -> int:
    _require(type(value) is int and 0 <= value <= maximum, f"invalid {label}")
    return value


def _number(value: Any, label: str) -> float:
    try:
        valid = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        valid = False
    _require(valid, f"invalid {label}")
    return float(value)


def _address(value: Any, label: str, *, nonzero: bool = True) -> str:
    _require(
        isinstance(value, str) and ADDRESS.fullmatch(value) is not None,
        f"invalid {label}",
    )
    if nonzero:
        _require(value != "0x00000000", f"zero {label}")
    return value


def _pairs(pairs: list[tuple[str, Any]]) -> dict:
    result = {}
    for key, value in pairs:
        _require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def _no_constant(_value: str) -> NoReturn:
    raise AnalysisError("nonfinite JSON value")


def _json(raw: bytes, limit: int) -> Any:
    _require(
        isinstance(raw, bytes) and 0 < len(raw) <= limit, "input size exceeds bound"
    )
    try:
        return json.loads(
            raw.decode("utf-8-sig"),
            object_pairs_hook=_pairs,
            parse_constant=_no_constant,
        )
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise AnalysisError("invalid JSON") from error


def parse_trace(raw: bytes) -> dict:
    trace = _object(
        _json(raw, MAX_TRACE),
        {
            "schema",
            "version",
            "sources",
            "filter",
            "selected",
            "stop_reason",
            "identity",
            "counts",
            "controller",
            "queue",
            "evaluation",
        },
        "trace",
    )
    _require(
        trace["schema"] == TRACE_SCHEMA
        and type(trace["version"]) is int
        and trace["version"] == 2
        and trace["sources"] == SOURCES,
        "unsupported trace schema or probe",
    )
    _require(type(trace["selected"]) is bool, "invalid selection flag")
    _require(
        isinstance(trace["stop_reason"], str)
        and trace["stop_reason"]
        in {
            "none",
            "shutdown",
            "invalid_mapping",
            "identity_changed",
            "invalid_value",
            "concurrent_actor",
            "concurrent_shared_ba",
            "reentrant",
            "two_transitions",
        },
        "invalid stop reason",
    )
    filters = _object(trace["filter"], {"scope", "actor", "clip"}, "filter")
    _require(
        isinstance(filters["scope"], str) and filters["scope"] in {"actor", "resource"},
        "invalid scope",
    )
    if filters["scope"] == "resource":
        _require(filters["actor"] == "unbound", "resource scope cannot bind an actor")
    elif filters["actor"] != "first":
        _address(filters["actor"], "actor filter")
    if filters["clip"] != "all":
        _uint(filters["clip"], 4095, "clip filter")

    identity = _object(trace["identity"], IDENTITY, "identity")
    for field in (
        "actor",
        "actor_vtable",
        "manager",
        "instance",
        "ba",
        "signal",
        "info",
    ):
        _address(identity[field], field, nonzero=False)
    for field, maximum in (
        ("instance_handle", 65535),
        ("ba_handle", 999),
        ("setup_signal_index", 65535),
        ("setup_info_index", 65535),
        ("clips", 4096),
        ("bones", 2048),
        ("signal_groups", 4096),
        ("info_rows", 4096),
        ("name_length", 259),
    ):
        _uint(identity[field], maximum, field)
    _require(
        isinstance(identity["name_fnv1a64"], str)
        and FINGERPRINT.fullmatch(identity["name_fnv1a64"]) is not None,
        "invalid basename fingerprint",
    )
    counts = _object(trace["counts"], COUNTERS, "counters")
    for name in COUNTERS:
        _uint(counts[name], (1 << 64) - 1, name)
    for name, capacity in (("controller", 256), ("queue", 64), ("evaluation", 64)):
        _require(
            isinstance(trace[name], list) and len(trace[name]) <= capacity,
            "invalid sample count",
        )
        _require(
            len(trace[name]) <= counts[f"{name}_calls"], "sample count exceeds calls"
        )

    if not trace["selected"]:
        _require(
            not any(trace[name] for name in ("controller", "queue", "evaluation"))
            and all(
                identity[name] == "0x00000000"
                for name in (
                    "actor",
                    "actor_vtable",
                    "manager",
                    "instance",
                    "ba",
                    "signal",
                    "info",
                )
            )
            and all(
                identity[name] == 0
                for name in (
                    "instance_handle",
                    "ba_handle",
                    "setup_signal_index",
                    "setup_info_index",
                    "clips",
                    "bones",
                    "signal_groups",
                    "info_rows",
                    "name_length",
                )
            )
            and identity["name_fnv1a64"] == "0x0000000000000000"
            and counts["setup_accepted"] == 0
            and counts["resource_bindings"] == 0,
            "unselected trace claims a binding",
        )
        return trace

    for field in ("manager", "instance", "ba"):
        _address(identity[field], field)
    _require(
        identity["clips"] > 0 and identity["bones"] > 0 and identity["name_length"] > 0,
        "empty resource identity",
    )
    if filters["scope"] == "actor":
        for field in ("actor", "actor_vtable", "signal", "info"):
            _address(identity[field], field)
        _require(
            identity["actor_vtable"] in {"0x82040170", "0x82041570"},
            "unsupported actor vtable",
        )
        _require(
            filters["actor"] == "first" or filters["actor"] == identity["actor"],
            "actor filter mismatch",
        )
        _require(
            counts["setup_accepted"] == 1
            and counts["setup_calls"] >= 1
            and counts["resource_bindings"] == 0,
            "actor binding counts disagree",
        )
        clip_limit = min(
            identity["clips"], identity["signal_groups"], identity["info_rows"]
        )
        _require(clip_limit > 0, "empty actor vectors")
    else:
        _require(
            all(
                identity[name] == "0x00000000"
                for name in ("actor", "actor_vtable", "signal", "info")
            )
            and all(
                identity[name] == 0
                for name in (
                    "setup_signal_index",
                    "setup_info_index",
                    "signal_groups",
                    "info_rows",
                )
            )
            and counts["setup_accepted"] == 0
            and counts["resource_bindings"] == 1
            and counts["queue_calls"] >= 1
            and not trace["controller"],
            "resource scope claims actor linkage",
        )
        clip_limit = identity["clips"]

    def clip(value: Any, *, filtered: bool = True) -> None:
        _uint(value, clip_limit - 1, "clip")
        if filtered and filters["clip"] != "all":
            _require(value == filters["clip"], "sample violates clip filter")

    for sample in trace["controller"]:
        _object(
            sample,
            {
                "caller",
                "before_clip",
                "after_clip",
                "before_time",
                "after_time",
                "step",
            },
            "controller sample",
        )
        _address(sample["caller"], "controller return")
        clip(sample["before_clip"])
        clip(sample["after_clip"], filtered=False)
        for field in ("before_time", "after_time", "step"):
            _number(sample[field], field)
    for sample in trace["queue"]:
        _object(sample, {"caller", "clip", "frame"}, "queue sample")
        _address(sample["caller"], "queue return")
        clip(sample["clip"])
        _number(sample["frame"], "queue frame")
    for sample in trace["evaluation"]:
        _object(
            sample,
            {
                "caller",
                "clip",
                "time",
                "queue_count",
                "pose_outputs",
                "invalid_outputs",
            },
            "evaluation sample",
        )
        _address(sample["caller"], "evaluation return")
        clip(sample["clip"])
        _number(sample["time"], "evaluation time")
        _require(
            1 <= _uint(sample["queue_count"], 5, "queue count"),
            "empty evaluation queue",
        )
        for field in ("pose_outputs", "invalid_outputs"):
            _uint(sample[field], identity["bones"], field)
    _require(
        counts["pose_outputs"]
        >= sum(sample["pose_outputs"] for sample in trace["evaluation"])
        and counts["invalid_outputs"]
        >= sum(sample["invalid_outputs"] for sample in trace["evaluation"])
        and counts["invalid"] >= counts["invalid_outputs"],
        "pose counters disagree",
    )
    return trace


def parse_route(raw: bytes) -> dict:
    route = _object(_json(raw, MAX_ROUTE), ROUTE_FIELDS, "route")
    _require(
        route["schema"] == ROUTE_SCHEMA
        and type(route["version"]) is int
        and route["version"] == 3,
        "unsupported route schema",
    )
    _require(
        isinstance(route["trace_scope"], str)
        and route["trace_scope"] in {"actor", "resource"},
        "invalid route scope",
    )
    _require(
        type(route["frame_rate_target"]) is int
        and route["frame_rate_target"] in (0, 30, 40, 60),
        "invalid presentation target",
    )
    _require(
        type(route["maximum_seconds"]) is int and 20 <= route["maximum_seconds"] <= 240,
        "invalid deadline",
    )
    _require(
        0
        < _number(route["elapsed_seconds"], "elapsed seconds")
        <= route["maximum_seconds"] + 2,
        "invalid elapsed time",
    )
    _require(
        _uint(route["process_id"], (1 << 32) - 1, "process id") > 0, "zero process id"
    )
    for field in ("input_pairs_posted", "foreground_requests"):
        _uint(route[field], 60, field)
    for field in (
        "enabled",
        "foreground_observed",
        "window_observed",
        "input_idle_observed",
        "close_requested",
        "forced_stop",
        "capture_exists",
    ):
        _require(type(route[field]) is bool, "invalid route flag")
    _require(
        type(route["exit_code"]) is int
        and -(1 << 31) <= route["exit_code"] < (1 << 32),
        "invalid exit code",
    )
    _require(
        isinstance(route["audio_backend"], str)
        and route["audio_backend"] in {"default", "dummy", "directsound", "wasapi"},
        "invalid audio backend",
    )
    return route


def _histogram(samples: list[dict], field: str) -> dict[str, int]:
    result = Counter(str(sample[field]) for sample in samples)
    return {key: result[key] for key in sorted(result)}


def _stream(samples: list[dict], field: str, clip_field: str) -> dict:
    values = [_number(sample[field], field) for sample in samples]
    return {
        "count": len(values),
        "integer_inputs": sum(value.is_integer() for value in values),
        "subframe_inputs": sum(not value.is_integer() for value in values),
        "distinct_inputs": len(set(values)),
        "consecutive_equal_inputs": sum(a == b for a, b in itertools.pairwise(values)),
        "minimum_input": min(values) if values else None,
        "maximum_input": max(values) if values else None,
        "clips": _histogram(samples, clip_field),
        "return_sites": _histogram(samples, "caller"),
    }


def analyze_run(
    trace_raw: bytes, route_raw: bytes, *, sibling_paths_checked: bool = False
) -> dict:
    """Summarize one v2 capture and v3 route; never align independent arrays."""
    trace, route = parse_trace(trace_raw), parse_route(route_raw)
    reasons = []
    if not sibling_paths_checked:
        reasons.append("route_pairing_not_verified")
    if route["trace_scope"] != trace["filter"]["scope"]:
        reasons.append("scope_mismatch")
    if not route["enabled"] or not route["capture_exists"]:
        reasons.append("capture_not_enabled_or_missing")
    if not route["window_observed"] or not route["input_idle_observed"]:
        reasons.append("window_or_input_idle_not_observed")
    if route["input_pairs_posted"] and not route["foreground_observed"]:
        reasons.append("input_without_foreground_evidence")
    if not route["close_requested"] or route["forced_stop"] or route["exit_code"] != 0:
        reasons.append("ungraceful_or_unsuccessful_exit")
    if not trace["selected"]:
        reasons.append("no_validated_selection")
    if not any(trace[name] for name in ("controller", "queue", "evaluation")):
        reasons.append("no_samples")
    if trace["stop_reason"] != "shutdown":
        reasons.append("probe_stopped_before_shutdown")
    if any(
        trace["counts"][name]
        for name in (
            "invalid",
            "invalid_outputs",
            "reentrant",
            "concurrent",
            "lock_dropped",
            "inflight_at_flush",
        )
    ):
        reasons.append("invalid_concurrent_dropped_or_inflight")

    controller = _stream(trace["controller"], "before_time", "before_clip")
    controller["clip_changes_in_retained_calls"] = sum(
        sample["before_clip"] != sample["after_clip"] for sample in trace["controller"]
    )
    result = {
        "capture_sha256": hashlib.sha256(trace_raw).hexdigest(),
        "route_sha256": hashlib.sha256(route_raw).hexdigest(),
        "route_observation_eligible": not reasons,
        "exclusion_reasons": reasons,
        "route_pairing": (
            "sibling_files_only_not_cryptographic"
            if sibling_paths_checked
            else "not_verified"
        ),
        "route": {
            name: route[name]
            for name in (
                "trace_scope",
                "frame_rate_target",
                "audio_backend",
                "maximum_seconds",
                "elapsed_seconds",
                "input_pairs_posted",
                "foreground_observed",
                "window_observed",
                "input_idle_observed",
                "close_requested",
                "forced_stop",
                "exit_code",
            )
        },
        "filter": trace["filter"],
        "selected": trace["selected"],
        "identity": trace["identity"],
        "sources": SOURCES,
        "stop_reason": trace["stop_reason"],
        "counts": trace["counts"],
        "streams": {
            "controller_before": controller,
            "queue": _stream(trace["queue"], "frame", "clip"),
            "evaluation": _stream(trace["evaluation"], "time", "clip"),
        },
        "stream_completeness": {
            name: "capacity_drops"
            if trace["counts"][f"{name}_full"]
            else "not_established"
            for name in ("controller", "queue", "evaluation")
        },
        "recorded_pose_values": 0,
        "recorded_wall_or_simulation_timestamps": 0,
        "recorded_cross_stream_sequence_ids": 0,
        "interpretation": "presentation_target_is_not_source_fps",
    }
    return result


def fingerprint(name: str) -> tuple[str, int]:
    """Match the probe's case-folded ASCII basename fingerprint."""
    raw = name.replace("\\", "/").rsplit("/", 1)[-1].encode("ascii").lower()
    value = 14695981039346656037
    for byte in raw:
        value = ((value ^ byte) * 1099511628211) & ((1 << 64) - 1)
    return f"0x{value:016x}", len(raw)


def _candidate_clip(clip: Any, trace: dict) -> dict:
    channels = {}
    frames: set[int] = set()
    repeated: set[int] = set()
    for channel, field in (
        ("translation", "translation_keys"),
        ("rotation", "rotation_keys"),
        ("scale", "scale_keys"),
    ):
        total, occupied, duplicates = 0, 0, 0
        for track in clip.tracks:
            keys = getattr(track, field)
            total += len(keys)
            occupied += bool(keys)
            frames.update(key.frame for key in keys)
            for left, right in itertools.pairwise(keys):
                if left.frame == right.frame:
                    duplicates += 1
                    repeated.add(left.frame)
        channels[channel] = {
            "keys": total,
            "tracks_with_keys": occupied,
            "adjacent_repeated_keys": duplicates,
        }

    streams = {}
    for name, field in (("queue", "frame"), ("evaluation", "time")):
        values = [
            _number(sample[field], field)
            for sample in trace[name]
            if sample["clip"] == clip.index
        ]
        streams[name] = {
            "samples": len(values),
            "integer_inputs": sum(value.is_integer() for value in values),
            "subframe_inputs": sum(not value.is_integer() for value in values),
            "at_zero": sum(value == 0 for value in values),
            "at_count_minus_one": sum(
                value == clip.frame_count - 1 for value in values
            ),
            "at_count": sum(value == clip.frame_count for value in values),
            "at_any_key_frame": sum(
                value.is_integer() and int(value) in frames for value in values
            ),
            "at_any_repeated_key_frame": sum(
                value.is_integer() and int(value) in repeated for value in values
            ),
        }
    return {
        "clip_index": clip.index,
        "source_frame_count": clip.frame_count,
        "tracks": len(clip.tracks),
        "channels": channels,
        "input_coverage": streams,
    }


def analyze_archive_candidates(trace: dict, archive: Any) -> dict:
    """Examine fingerprint candidates in memory; this does not prove resolution."""
    if not trace["selected"]:
        return {"binding": "unselected", "matching_members": 0, "candidates": []}
    identity = trace["identity"]
    members = []
    for entry in archive.entries:
        try:
            match = fingerprint(entry.name) == (
                identity["name_fnv1a64"],
                identity["name_length"],
            )
        except UnicodeEncodeError:
            match = False
        if match:
            members.append(entry)
    candidates = []
    seen = set()
    rejected = 0
    for entry in members:
        payload = archive.member_bytes(entry)
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen:
            continue
        seen.add(digest)
        try:
            animation = parse_character_ba(payload, label="candidate")
        except N3FormatError:
            rejected += 1
            continue
        if (
            len(animation.bones) != identity["bones"]
            or len(animation.clips) != identity["clips"]
        ):
            rejected += 1
            continue
        used = sorted(
            {
                sample["clip"]
                for name in ("queue", "evaluation")
                for sample in trace[name]
            }
        )
        candidates.append(
            {
                "member_sha256": digest,
                "bones": len(animation.bones),
                "clips": len(animation.clips),
                "sampled_clips": [
                    _candidate_clip(animation.clips[index], trace) for index in used
                ],
            }
        )
    return {
        "binding": "candidate_fingerprint_and_counts_not_resolver_proof",
        "archive_sha256": archive.source_sha256,
        "matching_members": len(members),
        "rejected_distinct_payloads": rejected,
        "candidates": sorted(candidates, key=lambda item: item["member_sha256"]),
    }


ABS_TOLERANCE = 1e-5
REL_TOLERANCE = 1e-6
FPS_CANDIDATES = (24, 25, 30, 40, 60)
EVENT_CANDIDATES = {
    "frame_count": ("sample_count", "exclusive_end", "inclusive_end"),
    "loop": ("clamp", "wrap_at_count", "wrap_at_count_minus_one"),
    "transition": ("no_transition", "immediate_switch", "blend"),
    "completion": ("at_count_minus_one", "at_count", "after_count"),
}
EVENTS = frozenset(
    {"active", "completed", "wrapped", "transitioned", "clamped", "unknown"}
)
MAX_CASE_VALUE = 1e12


def _case_number(value: Any, label: str) -> float:
    number = _number(value, label)
    _require(abs(number) <= MAX_CASE_VALUE, f"{label} exceeds bound")
    return number


def _vector(value: Any, size: int, label: str) -> tuple[float, ...]:
    _require(
        isinstance(value, list) and len(value) == size, f"invalid {label} dimension"
    )
    return tuple(_case_number(component, label) for component in value)


def _normalize(value: tuple[float, ...]) -> tuple[float, ...] | None:
    length = math.hypot(*value)
    if length <= 1e-12:
        return None
    return tuple(component / length for component in value)


def _lerp(
    left: tuple[float, ...], right: tuple[float, ...], fraction: float
) -> tuple[float, ...]:
    return tuple(a + (b - a) * fraction for a, b in zip(left, right, strict=True))


def _slerp_unit(
    left: tuple[float, ...], right: tuple[float, ...], fraction: float
) -> tuple[float, ...] | None:
    a, b = _normalize(left), _normalize(right)
    if a is None or b is None:
        return None
    dot = max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b, strict=True))))
    if dot < -1.0 + 1e-12:
        return None
    if dot > 1.0 - 1e-12:
        return _normalize(_lerp(a, b, fraction))
    angle = math.acos(dot)
    divisor = math.sin(angle)
    result = tuple(
        (math.sin((1 - fraction) * angle) * x + math.sin(fraction * angle) * y)
        / divisor
        for x, y in zip(a, b, strict=True)
    )
    return _normalize(result)


def _quaternion_predictions(
    left: tuple[float, ...], right: tuple[float, ...], fraction: float
) -> dict[str, tuple[float, ...] | None]:
    result = {}
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    for path in ("preserve", "shortest"):
        adjusted = tuple(-v for v in right) if path == "shortest" and dot < 0 else right
        linear = _lerp(left, adjusted, fraction)
        candidates = {
            "linear_raw": linear,
            "linear_normalized": _normalize(linear),
            "slerp_unit_inputs": _slerp_unit(left, adjusted, fraction),
        }
        for method, candidate in candidates.items():
            result[f"{method}_{path}_sign_preserved"] = candidate
            result[f"{method}_{path}_w_nonnegative"] = (
                None
                if candidate is None
                else tuple(-value for value in candidate)
                if candidate[3] < 0
                else candidate
            )
    return result


def _residual(
    predicted: tuple[float, ...] | None,
    observed: tuple[float, ...],
    comparison: str,
) -> tuple[bool, float] | None:
    if predicted is None:
        return None
    if comparison == "orientation":
        predicted, normalized_observed = _normalize(predicted), _normalize(observed)
        if predicted is None or normalized_observed is None:
            return None
        observed = normalized_observed
        negated = tuple(-value for value in predicted)
        alternatives = (
            _residual(predicted, observed, "component"),
            _residual(negated, observed, "component"),
        )
        available = [item for item in alternatives if item is not None]
        return any(item[0] for item in available), min(item[1] for item in available)
    differences = [abs(a - b) for a, b in zip(predicted, observed, strict=True)]
    compatible = all(
        difference <= ABS_TOLERANCE + REL_TOLERANCE * max(abs(a), abs(b))
        for difference, a, b in zip(differences, predicted, observed, strict=True)
    )
    return compatible, max(differences)


def _fraction(case: dict) -> float:
    left = _case_number(case["left_time"], "left time")
    right = _case_number(case["right_time"], "right time")
    time = _case_number(case["sample_time"], "sample time")
    _require(left < right and left <= time <= right, "invalid interpolation interval")
    return (time - left) / (right - left)


def _candidate_observation(case: Any) -> tuple[str, dict, Any, str]:
    _require(
        isinstance(case, dict) and isinstance(case.get("kind"), str), "invalid case"
    )
    kind = case["kind"]
    if kind == "vector":
        _object(
            case,
            {
                "kind",
                "channel",
                "left_time",
                "right_time",
                "sample_time",
                "left",
                "right",
                "observed",
            },
            "vector case",
        )
        _require(
            isinstance(case["channel"], str)
            and case["channel"] in {"translation", "scale"},
            "invalid vector channel",
        )
        fraction = _fraction(case)
        left, right = (
            _vector(case["left"], 3, "left"),
            _vector(case["right"], 3, "right"),
        )
        observed = _vector(case["observed"], 3, "observed")
        predictions = {
            "linear": _lerp(left, right, fraction),
            "hold_left": right if fraction == 1 else left,
            "hold_right": left if fraction == 0 else right,
        }
        return f"vector_{case['channel']}", predictions, observed, "component"
    if kind == "quaternion":
        _object(
            case,
            {
                "kind",
                "comparison",
                "left_time",
                "right_time",
                "sample_time",
                "left",
                "right",
                "observed",
            },
            "quaternion case",
        )
        _require(
            isinstance(case["comparison"], str)
            and case["comparison"] in {"signed", "orientation"},
            "invalid quaternion comparison",
        )
        fraction = _fraction(case)
        left, right = (
            _vector(case["left"], 4, "left"),
            _vector(case["right"], 4, "right"),
        )
        observed = _vector(case["observed"], 4, "observed")
        return (
            f"quaternion_{case['comparison']}",
            _quaternion_predictions(left, right, fraction),
            observed,
            case["comparison"],
        )
    if kind == "repeated_key":
        _object(
            case,
            {
                "kind",
                "channel",
                "comparison",
                "frame",
                "sample_time",
                "keys",
                "observed",
            },
            "repeated-key case",
        )
        _require(
            isinstance(case["channel"], str)
            and case["channel"] in {"translation", "rotation", "scale"},
            "invalid repeated-key channel",
        )
        if case["channel"] == "rotation":
            _require(
                isinstance(case["comparison"], str)
                and case["comparison"] in {"signed", "orientation"},
                "invalid rotation comparison",
            )
            size = 4
        else:
            _require(case["comparison"] == "component", "invalid vector comparison")
            size = 3
        _require(
            _case_number(case["frame"], "key frame")
            == _case_number(case["sample_time"], "sample time"),
            "repeated-key case must sample the repeated frame",
        )
        _require(
            isinstance(case["keys"], list) and 2 <= len(case["keys"]) <= 64,
            "repeated-key case needs at least two keys",
        )
        keys = [_vector(value, size, "key") for value in case["keys"]]
        observed = _vector(case["observed"], size, "observed")
        return (
            f"repeated_{case['channel']}_{case['comparison']}",
            {"first_in_file": keys[0], "last_in_file": keys[-1]},
            observed,
            case["comparison"],
        )
    if kind == "fps":
        _object(
            case,
            {
                "kind",
                "simulation_seconds",
                "frame_delta",
                "speed_multiplier",
                "same_clip",
                "unwrapped",
                "no_pause_or_transition",
            },
            "fps case",
        )
        seconds = _case_number(case["simulation_seconds"], "simulation seconds")
        frames = _case_number(case["frame_delta"], "frame delta")
        speed = _case_number(case["speed_multiplier"], "speed multiplier")
        _require(
            seconds > 0
            and speed > 0
            and all(
                case[name] is True
                for name in ("same_clip", "unwrapped", "no_pause_or_transition")
            ),
            "fps case lacks a continuous measured interval",
        )
        predictions = {str(rate): (seconds * speed * rate,) for rate in FPS_CANDIDATES}
        return "source_fps", predictions, (frames,), "component"
    if kind in EVENT_CANDIDATES:
        _object(
            case,
            {
                "kind",
                "frame_count",
                "before_time",
                "after_time",
                "before_clip",
                "after_clip",
                "observed_event",
                "predictions",
            },
            "boundary case",
        )
        _require(
            _uint(case["frame_count"], 1_000_000, "frame count") > 0,
            "empty frame count",
        )
        for field in ("before_time", "after_time"):
            _case_number(case[field], field)
        for field in ("before_clip", "after_clip"):
            _uint(case[field], 4095, field)
        _require(
            isinstance(case["observed_event"], str)
            and case["observed_event"] in EVENTS,
            "invalid observed event",
        )
        predictions = _object(
            case["predictions"], set(EVENT_CANDIDATES[kind]), "event predictions"
        )
        _require(
            all(
                isinstance(value, str) and value in EVENTS
                for value in predictions.values()
            ),
            "invalid predicted event",
        )
        return kind, predictions, case["observed_event"], "event"
    raise AnalysisError("unsupported case kind")


def analyze_cases(raw: bytes) -> dict:
    """Compare explicit competing candidates; input provenance is not verified."""
    data = _object(
        _json(raw, MAX_CASES), {"schema", "version", "provenance", "cases"}, "case set"
    )
    _require(
        data["schema"] == CASE_SCHEMA
        and type(data["version"]) is int
        and data["version"] == 1,
        "unsupported case schema",
    )
    _require(
        isinstance(data["provenance"], str)
        and data["provenance"] in {"synthetic", "unverified_observation"},
        "invalid case provenance",
    )
    _require(
        isinstance(data["cases"], list) and 1 <= len(data["cases"]) <= 4096,
        "invalid case count",
    )
    groups: dict[str, dict] = {}
    for case in data["cases"]:
        group, predictions, observed, comparison = _candidate_observation(case)
        result = groups.setdefault(group, {"case_count": 0, "candidates": {}})
        result["case_count"] += 1
        for name, predicted in predictions.items():
            stats = result["candidates"].setdefault(
                name,
                {
                    "matched": 0,
                    "mismatched": 0,
                    "unavailable": 0,
                    "minimum_max_component_residual": None,
                    "maximum_max_component_residual": None,
                },
            )
            if comparison == "event":
                match = (
                    None
                    if predicted == "unknown" or observed == "unknown"
                    else predicted == observed
                )
                residual = None
            else:
                measured = _residual(predicted, observed, comparison)
                match, residual = measured if measured is not None else (None, None)
            if match is None:
                stats["unavailable"] += 1
            elif match:
                stats["matched"] += 1
            else:
                stats["mismatched"] += 1
            if residual is not None:
                low = stats["minimum_max_component_residual"]
                high = stats["maximum_max_component_residual"]
                stats["minimum_max_component_residual"] = (
                    residual if low is None else min(low, residual)
                )
                stats["maximum_max_component_residual"] = (
                    residual if high is None else max(high, residual)
                )

    for result in groups.values():
        count = result["case_count"]
        candidates = result["candidates"]
        compatible = sorted(
            name for name, stats in candidates.items() if stats["matched"] == count
        )
        unique = (
            compatible[0]
            if len(compatible) == 1
            and len(candidates) > 1
            and all(
                name == compatible[0] or stats["mismatched"] > 0
                for name, stats in candidates.items()
            )
            else None
        )
        result["compatible_with_all_cases"] = compatible
        result["unique_among_defined_candidates"] = unique
        result["candidates"] = {name: candidates[name] for name in sorted(candidates)}
    return {
        "provenance": data["provenance"],
        "provenance_verification": "not_performed",
        "evidence": "candidate_comparison_not_runtime_proof",
        "absolute_tolerance": ABS_TOLERANCE,
        "relative_tolerance": REL_TOLERANCE,
        "event_predictions": "externally_supplied_not_derived_from_frame_count",
        "groups": {name: groups[name] for name in sorted(groups)},
    }


class _Parser(argparse.ArgumentParser):
    def error(self, _message: str) -> NoReturn:
        raise AnalysisError("invalid arguments")


def _read_bounded(path: Path, maximum: int) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    _require(0 < len(raw) <= maximum, "input size exceeds bound")
    return raw


def _paired_paths(trace: Path, route: Path) -> bool:
    return (
        trace.name == "animation-trace-v2.json"
        and trace.parent.name == "user"
        and route.name == "route.json"
        and trace.parent.parent.resolve() == route.parent.resolve()
    )


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(description=__doc__)
    parser.add_argument(
        "--run", nargs=2, action="append", default=[], metavar=("TRACE", "ROUTE")
    )
    parser.add_argument(
        "--archive", action="append", default=[], metavar="CANDIDATE_PAK"
    )
    parser.add_argument("--cases", metavar="HYPOTHESIS_JSON")
    try:
        options = parser.parse_args(argv)
        _require(0 < len(options.run) <= 32 or options.cases is not None, "no inputs")
        _require(
            len(options.run) <= 32 and len(options.archive) <= 8, "too many inputs"
        )
        _require(not options.archive or options.run, "archive requires a trace")
        archives = [
            parse_pak(_read_bounded(Path(path), MAX_ARCHIVE), label="candidate")
            for path in options.archive
        ]
        runs = []
        for trace_name, route_name in options.run:
            trace_path, route_path = Path(trace_name), Path(route_name)
            _require(
                _paired_paths(trace_path, route_path),
                "trace and route are not sibling files",
            )
            trace_raw = _read_bounded(trace_path, MAX_TRACE)
            route_raw = _read_bounded(route_path, MAX_ROUTE)
            run = analyze_run(trace_raw, route_raw, sibling_paths_checked=True)
            if archives:
                trace = parse_trace(trace_raw)
                run["source_candidates"] = [
                    analyze_archive_candidates(trace, archive) for archive in archives
                ]
            runs.append(run)
        report = {
            "schema": REPORT_SCHEMA,
            "version": 1,
            "runtime_evaluator_rules": "unknown_without_linked_direct_outputs",
            "runs": runs,
            "hypothesis_comparisons": (
                analyze_cases(_read_bounded(Path(options.cases), MAX_CASES))
                if options.cases
                else None
            ),
        }
        print(json.dumps(report, sort_keys=True, indent=2, allow_nan=False))
        return 0
    except (AnalysisError, N3FormatError, OSError, UnicodeError, ValueError, TypeError):
        print("Invalid or unsupported animation research input.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
