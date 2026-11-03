"""Analyze bounded runtime-animation traces without emitting poses or asset bytes.

This source-only research tool is not an animation evaluator. Optional private
quaternion-helper values are reduced to residuals; streams are correlated by
event IDs, never paired by array index.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import re
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any, NoReturn

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from n3_blender.animation import parse_character_ba  # noqa: E402, RUF100
from n3_blender.errors import N3FormatError  # noqa: E402, RUF100
from n3_blender.package import parse_pak  # noqa: E402, RUF100
from n3_blender.signal_capture import SignalCaptureError, validate_signal_probe  # noqa: E402, RUF100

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
SOURCES_V3 = {
    **SOURCES,
    "archive_load": "0x822733b8",
    "archive_raw_load": "0x82273000",
    "archive_mount": "0x82272af0",
    "archive_release": "0x82272f58",
    "resolver": "0x82272c40",
    "ba_load": "0x8224e6f0",
    "ba_decode": "0x82298e78",
    "ba_collect": "0x8224e9b0",
    "instance_create": "0x8229cf30",
    "instance_submit": "0x8224ac98",
    "instance_release_direct": "0x82251d38",
    "instance_reset": "0x8224e0b8",
    "manager_destroy": "0x82249fb0",
}
SOURCES_V3_LEGACY = {
    **{key: value for key, value in SOURCES_V3.items() if key != "instance_submit"},
    "instance_release": "0x8224ac98",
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
COUNTERS_V3 = COUNTERS | {
    "events_started", "events_abandoned", "events_inflight_at_flush",
    "cache_hits", "cache_untracked", "registry_full", "counter_saturated",
}
TRACE_INTEGRITY_LOSS_COUNTERS = (
    "invalid", "invalid_outputs", "reentrant", "concurrent", "lock_dropped",
    "inflight_at_flush",
)
TRACE_EVENT_IDENTITY_LOSS_COUNTERS = (
    "controller_full", "queue_full", "evaluation_full", "events_abandoned",
    "events_inflight_at_flush", "registry_full", "cache_untracked", "counter_saturated",
)
IDENTITY_V3 = IDENTITY | {"actor_generation", "instance_generation", "ba_generation", "source"}
EVENT_FIELDS = {"event_id", "parent_event_id", "begin_tick", "end_tick"}
DISPATCH_WRAPPERS = {"0x820a4648", "0x820af768", "0x8208d878", "0x820aafb0", "0x820a2968"}
QUATERNION_CALLERS = {"0x8229a214", "0x8229a5d0", "0x8229a6a4", "0x8229a868"}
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
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
RUNTIME_PLUGINS = {
    "rexruntime.dll": "rexgpu-xenos.dll",
    "rexruntimed.dll": "rexgpu-xenosd.dll",
    "rexruntimerd.dll": "rexgpu-xenosrd.dll",
}
BINARY_PROVENANCE_HASH_FIELDS = (
    "host_executable",
    "host_runtime_library",
    "host_gpu_plugin",
)
MAX_TRACE = 512 * 1024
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
    except (UnicodeError, ValueError, RecursionError) as error:
        raise AnalysisError("invalid JSON") from error


def _validate_v3(trace: dict) -> None:
    limit = (1 << 64) - 1
    if "dispatch" in trace:
        dispatch = _object(trace["dispatch"], {
            "version", "resource_hook", "setup_wrapper_calls", "resource_calls",
            "flag_zero", "handle_minus_one", "eligible", "unreadable",
        } | ({name for name in ("setup_rejections", "setup_vtables") if name in trace["dispatch"]}
             if isinstance(trace["dispatch"], dict) else set()), "dispatch")
        _require(type(dispatch["version"]) is int and dispatch["version"] == 1
                 and dispatch["resource_hook"] == "0x8217ad08", "unsupported dispatch probe")
        wrappers = _object(dispatch["setup_wrapper_calls"], DISPATCH_WRAPPERS, "setup wrappers")
        for value in wrappers.values():
            _uint(value, limit, "setup wrapper calls")
        if "setup_rejections" in dispatch:
            setup = _object(dispatch["setup_rejections"], {
                "scope_skipped", "filter_mismatch", "vtable_unreadable", "vtable_unsupported",
                "input_invalid", "candidates", "post_identity_failed", "other_after_selection",
                "repeat_selected",
            }, "setup rejections")
            for name, value in setup.items():
                _uint(value, limit, name)
            if not trace["counts"]["inflight_at_flush"]:
                _require(setup["post_identity_failed"] <= setup["candidates"] and
                         sum(value for name, value in setup.items() if name != "post_identity_failed") <=
                         trace["counts"]["setup_calls"], "setup rejection accounting disagrees")
        if "setup_vtables" in dispatch:
            _require("setup_rejections" in dispatch, "vtable histogram lacks rejection counts")
            histogram = _object(dispatch["setup_vtables"], {
                "capacity", "full", "zero", "getter_unreadable", "entries",
            }, "setup vtables")
            _require(type(histogram["capacity"]) is int and histogram["capacity"] == 16
                     and isinstance(histogram["entries"], list) and len(histogram["entries"]) <= 16,
                     "invalid vtable histogram capacity")
            for name in ("full", "zero", "getter_unreadable"):
                _uint(histogram[name], limit, name)
            keys = set()
            total = histogram["full"] + histogram["zero"]
            for entry in histogram["entries"]:
                _object(entry, {"vtable", "getter", "calls"}, "vtable entry")
                key = (_address(entry["vtable"], "vtable", nonzero=False),
                       _address(entry["getter"], "getter", nonzero=False))
                _require(key != ("0x00000000", "0x00000000") and key not in keys
                         and _uint(entry["calls"], limit, "vtable calls") > 0, "invalid vtable entry")
                keys.add(key)
                total += entry["calls"]
            if not trace["counts"]["inflight_at_flush"]:
                _require(total == setup["vtable_unsupported"]
                         and histogram["getter_unreadable"] <= total, "vtable accounting disagrees")
        for name in ("resource_calls", "flag_zero", "handle_minus_one", "eligible", "unreadable"):
            _uint(dispatch[name], limit, name)
        branches = sum(dispatch[name] for name in
                       ("flag_zero", "handle_minus_one", "eligible", "unreadable"))
        _require(abs(dispatch["resource_calls"] - branches) <= trace["counts"]["inflight_at_flush"],
                 "dispatch loss accounting disagrees")
    quaternion = []
    if "quaternion_probe" in trace:
        probe = _object(trace["quaternion_probe"], {
            "version", "helper", "component_order", "capacity", "per_evaluation_capacity",
            "counts", "samples",
        }, "quaternion probe")
        _require(type(probe["version"]) is int and probe["version"] == 1
                 and probe["helper"] == "0x8229ca98"
                 and probe["component_order"] == "guest_vmx_lanes_0_to_3"
                 and type(probe["capacity"]) is int and probe["capacity"] == 128
                 and type(probe["per_evaluation_capacity"]) is int
                 and probe["per_evaluation_capacity"] == 8, "unsupported quaternion probe")
        qc = _object(probe["counts"], {
            "seen", "invalid_context", "invalid_input", "invalid_output",
            "per_evaluation_full", "total_full", "parent_dropped",
        }, "quaternion counts")
        for name, value in qc.items():
            _uint(value, limit, name)
        quaternion = probe["samples"]
        _require(isinstance(quaternion, list) and len(quaternion) <= 128,
                 "invalid quaternion sample count")
        _require(abs(qc["seen"] - (len(quaternion) + sum(
            qc[name] for name in qc if name != "seen"))) <=
            9 * trace["counts"]["inflight_at_flush"], "quaternion loss accounting disagrees")
        evaluations = {sample["event_id"]: sample for sample in trace["evaluation"]}
        per_parent = Counter()
        for sample in quaternion:
            _object(sample, {"caller", "bone", "factor", "left", "right", "result"} |
                    EVENT_FIELDS, "quaternion sample")
            _require(isinstance(sample["caller"], str) and sample["caller"] in QUATERNION_CALLERS
                     and _uint(sample["parent_event_id"], limit, "quaternion parent") in evaluations,
                     "unbound quaternion sample")
            _uint(sample["bone"], trace["identity"]["bones"] - 1, "quaternion bone")
            _require(abs(_number(sample["factor"], "quaternion factor")) <= 3.4028236e38,
                     "quaternion factor exceeds float32")
            for name in ("left", "right", "result"):
                _require(isinstance(sample[name], list) and len(sample[name]) == 4,
                         "invalid quaternion vector")
                for component in sample[name]:
                    _require(abs(_number(component, "quaternion component")) <= 3.4028236e38,
                             "quaternion component exceeds float32")
            per_parent[sample["parent_event_id"]] += 1
        _require(all(count <= 8 for count in per_parent.values()), "per-evaluation capacity exceeded")
    signal = []
    if "signal_probe" in trace:
        try:
            signal = validate_signal_probe(trace)
        except SignalCaptureError as error:
            raise AnalysisError(str(error)) from error
    clock = _object(trace["clock"], {"kind", "frequency"}, "clock")
    _require(clock["kind"] == "performance_counter" and
             _uint(clock["frequency"], limit, "clock frequency") > 0, "invalid clock")
    identity, counts = trace["identity"], trace["counts"]
    generations = [
        _uint(identity[name], limit, name)
        for name in ("actor_generation", "instance_generation", "ba_generation")
    ]
    if trace["selected"]:
        actor, instance, ba = generations
        _require(instance > 0 and ba > 0 and instance != ba, "invalid resource generations")
        if trace["filter"]["scope"] == "actor":
            _require(actor > 0 and actor not in (instance, ba), "invalid actor generation")
        else:
            _require(actor == 0, "resource scope claims actor generation")
    else:
        _require(not any(generations), "unselected trace claims generations")

    source = _object(identity["source"], {
        "status", "archive_generation", "archive_slot", "archive_content_sha256", "member_sha256",
        "member_index", "archive_size", "member_size",
    }, "source")
    _require(source["status"] in ("resolved", "unavailable"), "invalid source status")
    if source["status"] == "unavailable":
        _require(source["archive_generation"] == source["archive_size"] == source["member_size"] == 0
                 and all(type(source[name]) is int for name in (
                     "archive_generation", "archive_size", "member_size"))
                 and source["archive_content_sha256"] is None
                 and source["archive_slot"] is None
                 and source["member_sha256"] is None and source["member_index"] is None,
                 "unavailable source claims provenance")
    else:
        generation = _uint(source["archive_generation"], limit, "archive generation")
        _uint(source["archive_slot"], 63, "archive slot")
        archive_size = _uint(source["archive_size"], MAX_ARCHIVE, "archive size")
        member_size = _uint(source["member_size"], 32 * 1024 * 1024, "member size")
        _uint(source["member_index"], 4095, "member index")
        _require(trace["selected"] and generation > 0 and generation not in generations
                 and 4 <= archive_size and 0 < member_size <= archive_size,
                 "invalid source bounds or generation")
        for name in ("archive_content_sha256", "member_sha256"):
            _require(isinstance(source[name], str) and SHA256.fullmatch(source[name]) is not None,
                     f"invalid {name}")

    _require(counts["counter_saturated"] <= 1, "invalid saturation flag")
    events = {}
    for samples in (trace["controller"], trace["queue"], trace["evaluation"], quaternion, signal):
        for sample in samples:
            event_id = _uint(sample["event_id"], limit, "event id")
            parent = _uint(sample["parent_event_id"], limit, "parent event id")
            begin = _uint(sample["begin_tick"], limit, "begin tick")
            end = _uint(sample["end_tick"], limit, "end tick")
            _require(0 < event_id <= counts["events_started"] and parent < event_id
                     and begin <= end and event_id not in events, "invalid or duplicate event")
            events[event_id] = (parent, begin, end)
    abandoned = counts["events_abandoned"]
    inflight = counts["events_inflight_at_flush"]
    _require(counts["events_started"] == len(events) + abandoned + inflight
             and inflight <= counts["inflight_at_flush"]
             and abandoned >= sum(counts[f"{name}_full"] for name in (
                 "controller", "queue", "evaluation")), "event loss accounting disagrees")
    missing_parents = set()
    for parent, begin, end in events.values():
        if not parent:
            continue
        if parent not in events:
            missing_parents.add(parent)
        else:
            _, parent_begin, parent_end = events[parent]
            _require(parent_begin <= begin <= end <= parent_end, "event outside parent interval")
    _require(len(missing_parents) <= abandoned + inflight, "missing event parents exceed loss")


def parse_trace(raw: bytes) -> dict:
    value = _json(raw, MAX_TRACE)
    _require(isinstance(value, dict) and type(value.get("version")) is int
             and value["version"] in (2, 3), "unsupported trace schema or probe")
    version = value["version"]
    trace = _object(
        value,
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
        } | ({"clock"} if version == 3 else set())
        | ({"dispatch"} if version == 3 and "dispatch" in value else set())
        | ({"quaternion_probe"} if version == 3 and "quaternion_probe" in value else set())
        | ({"signal_probe"} if version == 3 and "signal_probe" in value else set()),
        "trace",
    )
    _require(
        trace["schema"] == TRACE_SCHEMA
        and type(trace["version"]) is int
        and (trace["sources"] in (SOURCES_V3, SOURCES_V3_LEGACY)
             if version == 3 else trace["sources"] == SOURCES),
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
            *({"untracked_lifetime", "registry_full", "counter_overflow",
               "clock_failure", "concurrent_probe"} if version == 3 else set()),
        },
        "invalid stop reason",
    )
    _require(version != 3 or trace["stop_reason"] != "none", "incomplete trace")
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

    identity = _object(trace["identity"], IDENTITY_V3 if version == 3 else IDENTITY, "identity")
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
    counts = _object(trace["counts"], COUNTERS_V3 if version == 3 else COUNTERS, "counters")
    for name in counts:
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
        if version == 3:
            _validate_v3(trace)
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
            } | (EVENT_FIELDS if version == 3 else set()),
            "controller sample",
        )
        _address(sample["caller"], "controller return")
        clip(sample["before_clip"])
        clip(sample["after_clip"], filtered=False)
        for field in ("before_time", "after_time", "step"):
            _number(sample[field], field)
    for sample in trace["queue"]:
        _object(sample, {"caller", "clip", "frame"} | (EVENT_FIELDS if version == 3 else set()), "queue sample")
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
            } | (EVENT_FIELDS if version == 3 else set()),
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
    if version == 3:
        _validate_v3(trace)
    return trace


def parse_route(raw: bytes) -> dict:
    value = _json(raw, MAX_ROUTE)
    _require(isinstance(value, dict) and type(value.get("version")) is int
             and value["version"] in (3, 4), "unsupported route schema")
    route = _object(
        value,
        ROUTE_FIELDS
        | ({"clock_mode"} if value["version"] == 4 else set())
        | (
            {"binary_provenance"}
            if value["version"] == 4 and "binary_provenance" in value
            else set()
        )
        | (
            {"quaternion_probe"}
            if value["version"] == 4 and "quaternion_probe" in value
            else set()
        )
        | (
            {"signal_probe"}
            if value["version"] == 4 and "signal_probe" in value
            else set()
        )
        | (
            {
                "attachment_probe",
                "attachment_attempt",
                "directional_keys_posted",
                "attachment_capture_exists",
            }
            if value["version"] == 4 and "attachment_probe" in value
            else set()
        ),
        "route",
    )
    _require(
        route["schema"] == ROUTE_SCHEMA
        and type(route["version"]) is int
        and route["version"] in (3, 4),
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
    if route["version"] == 4:
        _require(route["clock_mode"] == ("original" if route["frame_rate_target"] == 0
                                         else "presentation_target"), "invalid clock mode")
        if "binary_provenance" in route:
            provenance = _object(
                route["binary_provenance"],
                {"runtime_dll", "gpu_dll", *BINARY_PROVENANCE_HASH_FIELDS},
                "binary provenance",
            )
            runtime = provenance["runtime_dll"]
            _require(
                isinstance(runtime, str)
                and runtime in RUNTIME_PLUGINS
                and provenance["gpu_dll"] == RUNTIME_PLUGINS[runtime],
                "invalid runtime/GPU pair",
            )
            for name in BINARY_PROVENANCE_HASH_FIELDS:
                _require(
                    isinstance(provenance[name], str)
                    and SHA256.fullmatch(provenance[name]) is not None,
                    "invalid binary provenance hash",
                )
        if "quaternion_probe" in route:
            _require(route["quaternion_probe"] is True, "invalid quaternion opt-in")
        if "signal_probe" in route:
            _require(route["signal_probe"] is True, "invalid signal opt-in")
        if "attachment_probe" in route:
            _require(
                route["attachment_probe"] is True
                and type(route["attachment_capture_exists"]) is bool
                and isinstance(route["attachment_attempt"], str)
                and route["attachment_attempt"] in {
                    "candidate", "alternate-weapon-control", "second-character"
                },
                "invalid attachment attempt",
            )
            _uint(route["directional_keys_posted"], 1, "directional input count")
            _require(
                not route["directional_keys_posted"]
                or (route["foreground_observed"] is True
                    and route["attachment_attempt"] != "candidate"),
                "attachment input lacks foreground ownership",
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


def trace_has_integrity_loss(trace: dict) -> bool:
    return any(trace["counts"][name] for name in TRACE_INTEGRITY_LOSS_COUNTERS)


def trace_has_event_identity_loss(trace: dict) -> bool:
    return trace["version"] != 3 or any(
        trace["counts"][name] for name in TRACE_EVENT_IDENTITY_LOSS_COUNTERS
    )


def _probe_losses(trace: dict) -> tuple[bool, bool]:
    signal = trace.get("signal_probe")
    signal_loss = bool(
        signal
        and (
            any(signal["losses"].values())
            or any(
                count[field]
                for count in signal["counts"].values()
                for field in ("full", "unreadable", "skipped")
            )
        )
    )
    quaternion = trace.get("quaternion_probe")
    quaternion_loss = bool(
        quaternion
        and any(value for name, value in quaternion["counts"].items() if name != "seen")
    )
    return signal_loss, quaternion_loss


def _correlation_events(trace: dict) -> tuple[list[dict], bool]:
    events = []
    actor_identity = None
    if trace["selected"] and trace["filter"]["scope"] == "actor":
        actor_identity = (
            trace["identity"]["actor"],
            trace["identity"]["actor_generation"],
        )
    for stream in ("controller", "queue", "evaluation"):
        for sample in trace[stream]:
            event = {
                "stream": stream,
                **{
                    name: sample[name]
                    for name in (
                        "event_id",
                        "parent_event_id",
                        "begin_tick",
                        "end_tick",
                        "caller",
                    )
                },
            }
            if stream == "controller":
                event.update(
                    before_clip=sample["before_clip"], after_clip=sample["after_clip"]
                )
            else:
                event["clip"] = sample["clip"]
            if actor_identity:
                event["actor"], event["actor_generation"] = actor_identity
            events.append(event)
    for sample in trace.get("quaternion_probe", {}).get("samples", []):
        event = {
            "stream": "quaternion",
            **{
                name: sample[name]
                for name in (
                    "event_id",
                    "parent_event_id",
                    "begin_tick",
                    "end_tick",
                    "caller",
                    "bone",
                )
            },
        }
        if actor_identity:
            event["actor"], event["actor_generation"] = actor_identity
        events.append(event)
    signal_samples = trace.get("signal_probe", {}).get("samples", [])
    for sample in signal_samples:
        event = {
            "stream": "signal_" + sample["type"],
            **{
                name: sample[name]
                for name in (
                    "event_id",
                    "parent_event_id",
                    "begin_tick",
                    "end_tick",
                    "caller",
                )
            },
        }
        if "actor" in sample:
            event.update(
                actor=sample["actor"], actor_generation=sample["actor_generation"]
            )
        events.append(event)
    events.sort(key=lambda event: event["event_id"])
    event_by_id = {event["event_id"]: event for event in events}
    signal_identity_complete = True
    for sample in signal_samples:
        kind = sample["type"]
        if kind in {"ba_load", "as_load", "info_load"}:
            continue
        event = event_by_id[sample["event_id"]]
        if kind == "selection":
            parent = event["parent_event_id"]
            while parent and parent in event_by_id:
                ancestor = event_by_id[parent]
                if ancestor["stream"] == "signal_request":
                    event.update(
                        actor=ancestor["actor"],
                        actor_generation=ancestor["actor_generation"],
                    )
                    break
                parent = ancestor["parent_event_id"]
        signal_identity_complete &= (
            actor_identity is not None
            and (event.get("actor"), event.get("actor_generation")) == actor_identity
        )
        if kind in {"setup", "group"}:
            signal_identity_complete &= sample["identity_bound"] and all(
                sample[field] == trace["identity"][field]
                for field in (
                    "instance",
                    "instance_generation",
                    "ba",
                    "ba_generation",
                    "signal",
                    "info",
                )
            )
        if kind in {"request", "selection", "install"}:
            signal_identity_complete &= (
                sample["info"] == trace["identity"]["info"]
                and sample["info_generation"] > 0
            )
        if kind == "group":
            signal_identity_complete &= sample["group_read"] and sample["time_read"]
        if kind == "dispatch":
            signal_identity_complete &= sample["group_read"] and sample["record_read"]
    return events, signal_identity_complete


def trace_has_correlation_loss(trace: dict) -> bool:
    if trace_has_integrity_loss(trace) or trace_has_event_identity_loss(trace):
        return True
    signal_loss, quaternion_loss = _probe_losses(trace)
    return signal_loss or quaternion_loss or not _correlation_events(trace)[1]


def route_binary_provenance_status(route: dict) -> str:
    if "binary_provenance" in route:
        return "recorded_not_independently_verified"
    if route["version"] == 4:
        return "unverified_historical_v4_route"
    return "unverified_legacy_route"


def analyze_run(
    trace_raw: bytes, route_raw: bytes, *, sibling_paths_checked: bool = False
) -> dict:
    """Summarize a bounded capture and route; never align arrays by position."""
    trace, route = parse_trace(trace_raw), parse_route(route_raw)
    reasons = []
    if not sibling_paths_checked:
        reasons.append("route_pairing_not_verified")
    if route["trace_scope"] != trace["filter"]["scope"]:
        reasons.append("scope_mismatch")
    if route.get("quaternion_probe", False) != ("quaternion_probe" in trace):
        reasons.append("quaternion_opt_in_mismatch")
    if route.get("signal_probe", False) != ("signal_probe" in trace):
        reasons.append("signal_opt_in_mismatch")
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
    if trace_has_integrity_loss(trace):
        reasons.append("invalid_concurrent_dropped_or_inflight")
    correlation_reasons = list(reasons)
    events = None
    if trace["version"] == 2:
        correlation_reasons.append("legacy_trace_has_no_shared_event_ids")
    else:
        if trace_has_event_identity_loss(trace):
            correlation_reasons.append("event_or_identity_loss")
        if route["version"] != 4:
            correlation_reasons.append("route_clock_mode_not_recorded")
        events, signal_identity_complete = _correlation_events(trace)
        signal_loss, quaternion_loss = _probe_losses(trace)
        if signal_loss:
            correlation_reasons.append("signal_probe_loss")
        if quaternion_loss:
            correlation_reasons.append("quaternion_probe_loss")
        if not signal_identity_complete:
            correlation_reasons.append("signal_actor_identity_incomplete_or_mismatched")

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
        "sources": trace["sources"],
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
        "recorded_pose_values": len(trace.get("quaternion_probe", {}).get("samples", [])),
        "recorded_wall_or_simulation_timestamps": 0,
        "recorded_cross_stream_sequence_ids": (
            sum(len(trace[name]) for name in ("controller", "queue", "evaluation"))
            + len(trace.get("quaternion_probe", {}).get("samples", []))
            + len(trace.get("signal_probe", {}).get("samples", []))
            if trace["version"] == 3 else 0
        ),
        "interpretation": "presentation_target_is_not_source_fps",
    }
    result["route"]["binary_provenance_status"] = route_binary_provenance_status(route)
    if "binary_provenance" in route:
        result["route"]["binary_provenance"] = dict(route["binary_provenance"])
    if route["version"] == 4:
        result["route"]["clock_mode"] = route["clock_mode"]
    result["correlation"] = {
        "eligible": not correlation_reasons,
        "exclusion_reasons": correlation_reasons,
        "event_ids": "shared_sequence" if trace["version"] == 3 else "unavailable",
        "nested_events": (
            sum(bool(sample["parent_event_id"]) for name in ("controller", "queue", "evaluation")
                for sample in trace[name])
            + sum(bool(sample["parent_event_id"])
                  for sample in trace.get("quaternion_probe", {}).get("samples", []))
            + sum(bool(sample["parent_event_id"])
                  for sample in trace.get("signal_probe", {}).get("samples", []))
            if trace["version"] == 3 else 0
        ),
        "events": events,
        "clock": (
            {"kind": "performance_counter", "frequency": trace["clock"]["frequency"],
             "interpretation": "host_ticks_not_simulation_time"}
            if trace["version"] == 3 else None
        ),
    }
    if trace["version"] == 3:
        result["host_clock_timing"] = _analyze_host_clock_timing(trace, not correlation_reasons)
    if "dispatch" in trace:
        dispatch = trace["dispatch"]
        result["dispatch"] = {key: value for key, value in dispatch.items() if key != "setup_vtables"}
        if "setup_vtables" in dispatch:
            vtable_summary = dispatch["setup_vtables"]
            result["dispatch"]["setup_vtables"] = {
                key: vtable_summary[key] for key in ("capacity", "full", "zero", "getter_unreadable")
            } | {"distinct": len(vtable_summary["entries"]),
                 "recorded_calls": sum(entry["calls"] for entry in vtable_summary["entries"])}
    if "quaternion_probe" in trace:
        result["quaternion_probe"] = _analyze_quaternion_probe(trace, not correlation_reasons)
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


def _source_quaternion_correlations(trace: dict, animation: Any) -> dict:
    """Compare bounded helper inputs with source keys without emitting either."""
    evaluations = {sample["event_id"]: sample for sample in trace["evaluation"]}
    counts = Counter({
        "samples": 0, "blend_site_skipped": 0, "missing_rotation_track": 0,
        "key_limit_exceeded": 0, "candidate_pair_limit_exceeded": 0,
        "both_inputs_signed_matched": 0, "both_inputs_sign_equivalent_matched": 0,
        "factor_and_bracket_consistent": 0, "ambiguous_consistent_pairs": 0,
    })
    maximum_input_residual = None
    maximum_best_factor_residual = None
    for sample in trace["quaternion_probe"]["samples"]:
        counts["samples"] += 1
        if sample["caller"] == "0x8229a6a4":
            counts["blend_site_skipped"] += 1
            continue
        evaluation = evaluations[sample["parent_event_id"]]
        clip = animation.clips[evaluation["clip"]]
        track = next((track for track in clip.tracks if track.bone_index == sample["bone"]), None)
        if track is None or not track.rotation_keys:
            counts["missing_rotation_track"] += 1
            continue
        if len(track.rotation_keys) > 8192:
            counts["key_limit_exceeded"] += 1
            continue
        matches = []
        signed = []
        best_errors = []
        for side in ("left", "right"):
            value = sample[side]
            hits = []
            signed_hit = False
            best = None
            for key in track.rotation_keys:
                direct = max(abs(value[i] - key.value[i]) for i in range(4))
                flipped = max(abs(value[i] + key.value[i]) for i in range(4))
                error = min(direct, flipped)
                best = error if best is None else min(best, error)
                signed_hit |= direct <= 1e-4
                if error <= 1e-4:
                    hits.append(key.frame)
            matches.append(hits)
            signed.append(signed_hit)
            best_errors.append(best)
        if all(signed):
            counts["both_inputs_signed_matched"] += 1
        if not all(matches):
            continue
        counts["both_inputs_sign_equivalent_matched"] += 1
        maximum_input_residual = max(
            max(best_errors), maximum_input_residual if maximum_input_residual is not None else 0)
        if len(matches[0]) * len(matches[1]) > 4096:
            counts["candidate_pair_limit_exceeded"] += 1
            continue
        time, factor = evaluation["time"], sample["factor"]
        differences = [
            abs((time - left) / (right - left) - factor)
            for left in matches[0] for right in matches[1]
            if left < right and left <= time <= right
        ]
        if differences:
            best = min(differences)
            maximum_best_factor_residual = max(
                best, maximum_best_factor_residual
                if maximum_best_factor_residual is not None else 0)
            consistent = sum(value <= 1e-4 for value in differences)
            counts["factor_and_bracket_consistent"] += consistent > 0
            counts["ambiguous_consistent_pairs"] += consistent > 1
    return {
        "scope": "verified_member_only_not_actor_or_runtime_rule",
        "component_order": "guest_vmx_lanes_0_to_3_vs_parser_xyzw_candidate",
        "input_component_tolerance": 1e-4, "factor_tolerance": 1e-4,
        "counts": dict(counts),
        "maximum_best_input_component_residual": maximum_input_residual,
        "maximum_best_factor_residual": maximum_best_factor_residual,
    }


def analyze_archive_candidates(trace: dict, archive: Any) -> dict:
    """Examine candidates and verify any resolver-reported content identity."""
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
    result = {
        "binding": "candidate_fingerprint_and_counts_not_resolver_proof",
        "archive_sha256": archive.source_sha256,
        "matching_members": len(members),
        "rejected_distinct_payloads": rejected,
        "candidates": sorted(candidates, key=lambda item: item["member_sha256"]),
    }
    if trace["version"] == 3 and identity["source"]["status"] == "resolved":
        source = identity["source"]
        result["archive_content_sha256"] = archive.decompressed_sha256
        if archive.decompressed_sha256 != source["archive_content_sha256"]:
            result["resolver_comparison"] = "archive_content_hash_mismatch"
        else:
            index = source["member_index"]
            _require(archive.decompressed_size == source["archive_size"]
                     and index < len(archive.entries), "resolver archive metadata mismatch")
            entry = archive.entries[index]
            try:
                selected_name = entry.name.encode("ascii").lower()
                earlier = any(previous.name.encode("ascii").lower() == selected_name
                              for previous in archive.entries[:index])
                name_matches = fingerprint(entry.name) == (
                    identity["name_fnv1a64"], identity["name_length"])
            except UnicodeEncodeError as error:
                raise AnalysisError("non-ASCII resolver member identity") from error
            _require(entry.index == index and entry.size == source["member_size"]
                     and hashlib.sha256(archive.member_bytes(entry)).hexdigest() == source["member_sha256"]
                     and name_matches and not earlier, "resolver member identity mismatch")
            try:
                animation = parse_character_ba(archive.member_bytes(entry), label="resolver source")
            except N3FormatError as error:
                raise AnalysisError("resolver member failed structural validation") from error
            _require(len(animation.bones) == identity["bones"]
                     and len(animation.clips) == identity["clips"],
                     "resolver member structure mismatch")
            result["binding"] = "resolver_observed_and_content_matched"
            result["resolver_comparison"] = "content_and_member_index_matched"
            result["resolver_archive_slot"] = source["archive_slot"]
            result["resolver_member_index"] = index
            if "quaternion_probe" in trace:
                result["source_quaternion_correlations"] = _source_quaternion_correlations(
                    trace, animation)
    return result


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


def _analyze_host_clock_timing(trace: dict, correlation_eligible: bool) -> dict:
    evaluations = sorted(trace["evaluation"], key=lambda sample: sample["event_id"])
    skipped = {"clip_or_caller_changed": 0, "overlap_or_clock_reversal": 0, "frame_reversal": 0}
    pairs = []
    for previous, current in itertools.pairwise(evaluations):
        if previous["clip"] != current["clip"] or previous["caller"] != current["caller"]:
            skipped["clip_or_caller_changed"] += 1
        elif (previous["end_tick"] > current["begin_tick"]
              or previous["begin_tick"] >= current["begin_tick"]):
            skipped["overlap_or_clock_reversal"] += 1
        elif current["time"] < previous["time"]:
            skipped["frame_reversal"] += 1
        else:
            elapsed = (current["begin_tick"] - previous["begin_tick"]) / trace["clock"]["frequency"]
            pairs.append((elapsed, current["time"] - previous["time"]))
    candidates = {}
    for fps in FPS_CANDIDATES:
        errors = [abs(frames - fps * elapsed) for elapsed, frames in pairs]
        candidates[str(fps)] = {
            "tested": len(errors),
            "median_frame_residual": statistics.median(errors) if errors else None,
            "maximum_frame_residual": max(errors) if errors else None,
            "rms_frame_residual": math.sqrt(math.fsum(error * error for error in errors) / len(errors))
            if errors else None,
        }
    return {
        "status": "observed" if pairs else "unavailable",
        "clock": "host_performance_counter_not_simulation_time",
        "interpretation": "evaluator_frame_delta_vs_candidate_rate_times_host_elapsed_not_source_fps",
        "correlation_eligible": correlation_eligible,
        "observed_pairs": len(pairs),
        "skipped_pairs": skipped,
        "median_host_interval_seconds": statistics.median(elapsed for elapsed, _ in pairs) if pairs else None,
        "candidates": candidates,
        "discriminating_pairs": {
            f"{left}_vs_{right}": sum(
                abs((left - right) * elapsed) > 10 * ABS_TOLERANCE for elapsed, _ in pairs
            )
            for left, right in itertools.combinations(FPS_CANDIDATES, 2)
        },
        "conclusion": "unknown_requires_simulation_clock_and_two_independently_bound_profiles",
    }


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


def _analyze_quaternion_probe(trace: dict, correlation_eligible: bool) -> dict:
    probe = trace["quaternion_probe"]
    evaluations = {sample["event_id"]: sample for sample in trace["evaluation"]}
    groups: dict[str, dict] = {}
    for sample in probe["samples"]:
        caller = sample["caller"]
        group = groups.setdefault(caller, {
            "role": "post_evaluation_blend" if caller == "0x8229a6a4"
                    else "candidate_key_interpolation",
            "samples": 0, "integer_evaluation_inputs": 0, "quarter_evaluation_inputs": 0,
            "three_quarter_evaluation_inputs": 0, "other_fractional_inputs": 0,
            "integer_factors": 0, "quarter_factors": 0, "three_quarter_factors": 0,
            "other_fractional_factors": 0, "negative_input_dots": 0,
            "discriminating_pairs": {}, "candidates": {},
        })
        group["samples"] += 1
        frame = float(evaluations[sample["parent_event_id"]]["time"])
        fraction = frame - math.floor(frame)
        key = ("integer_evaluation_inputs" if fraction == 0 else
               "quarter_evaluation_inputs" if fraction == 0.25 else
               "three_quarter_evaluation_inputs" if fraction == 0.75 else
               "other_fractional_inputs")
        group[key] += 1
        left, right, observed = (tuple(float(value) for value in sample[name])
                                 for name in ("left", "right", "result"))
        factor = float(sample["factor"])
        factor_fraction = factor - math.floor(factor)
        factor_key = ("integer_factors" if factor_fraction == 0 else
                      "quarter_factors" if factor_fraction == 0.25 else
                      "three_quarter_factors" if factor_fraction == 0.75 else
                      "other_fractional_factors")
        group[factor_key] += 1
        group["negative_input_dots"] += sum(a * b for a, b in zip(left, right, strict=True)) < 0
        predictions = {
            "hold_left": left,
            "hold_right": right,
            **{name: value for name, value in _quaternion_predictions(left, right, factor).items()
               if name.endswith("_sign_preserved")},
        }
        for name, predicted in predictions.items():
            stats = group["candidates"].setdefault(name, {
                "tested": 0, "component_matches": 0,
                "minimum_component_residual": None, "maximum_component_residual": None,
                "maximum_orientation_residual": None, "_squared_residual_sum": 0.0,
            })
            component = _residual(predicted, observed, "component")
            orientation = _residual(predicted, observed, "orientation")
            if component is not None:
                stats["tested"] += 1
                stats["component_matches"] += component[0]
                previous = stats["maximum_component_residual"]
                low = stats["minimum_component_residual"]
                stats["minimum_component_residual"] = (
                    component[1] if low is None else min(low, component[1]))
                stats["maximum_component_residual"] = (
                    component[1] if previous is None else max(previous, component[1]))
                stats["_squared_residual_sum"] += component[1] ** 2
            if orientation is not None:
                previous = stats["maximum_orientation_residual"]
                stats["maximum_orientation_residual"] = (
                    orientation[1] if previous is None else max(previous, orientation[1]))
        for left_name, right_name in (
            ("hold_left", "linear_raw_preserve_sign_preserved"),
            ("linear_raw_preserve_sign_preserved", "linear_normalized_preserve_sign_preserved"),
            ("linear_normalized_preserve_sign_preserved", "slerp_unit_inputs_preserve_sign_preserved"),
            ("linear_raw_preserve_sign_preserved", "linear_raw_shortest_sign_preserved"),
        ):
            a, b = predictions[left_name], predictions[right_name]
            pair = f"{left_name}_vs_{right_name}"
            group["discriminating_pairs"].setdefault(pair, 0)
            if a is not None and b is not None:
                difference = max(abs(x - y) for x, y in zip(a, b, strict=True))
                group["discriminating_pairs"][pair] += difference > 10 * ABS_TOLERANCE
    for group in groups.values():
        for stats in group["candidates"].values():
            squared = stats.pop("_squared_residual_sum")
            stats["rms_max_component_residual"] = (
                math.sqrt(squared / stats["tested"]) if stats["tested"] else None)
    return {
        "counts": probe["counts"], "sample_count": len(probe["samples"]),
        "component_order": probe["component_order"],
        "absolute_tolerance": ABS_TOLERANCE, "relative_tolerance": REL_TOLERANCE,
        "discrimination_threshold": 10 * ABS_TOLERANCE,
        "correlation_eligible": correlation_eligible,
        "sites": {key: groups[key] for key in sorted(groups)},
        "conclusion": "unknown_requires_discrimination_and_two_independently_bound_profiles",
    }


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
        trace.name in {"animation-trace-v2.json", "animation-trace-v3.json"}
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
            _require(trace_path.name == f"animation-trace-v{parse_trace(trace_raw)['version']}.json",
                     "trace filename does not match schema version")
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
