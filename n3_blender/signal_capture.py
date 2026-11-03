"""Strict, payload-free validation of the optional runtime signal probe."""

from __future__ import annotations

import math
import re
from collections import Counter

CAPACITIES = {
    "ba_load": 32,
    "as_load": 64,
    "info_load": 64,
    "setup": 64,
    "request": 32,
    "selection": 64,
    "install": 64,
    "group": 32,
    "dispatch": 96,
    "effect": 32,
}
EVENT_FIELDS = {"event_id", "parent_event_id", "begin_tick", "end_tick"}
SOURCE_FIELDS = {
    "status",
    "archive_generation",
    "archive_slot",
    "archive_content_sha256",
    "member_sha256",
    "member_index",
    "archive_size",
    "member_size",
}
ADDRESS = re.compile(r"0x[0-9a-f]{8}\Z")
HASH = re.compile(r"[0-9a-f]{64}\Z")
U64 = (1 << 64) - 1
U32 = (1 << 32) - 1


class SignalCaptureError(ValueError):
    pass


def _check(condition: bool, label: str) -> None:
    if not condition:
        raise SignalCaptureError(f"invalid signal {label}")


def _object(value, keys: set[str], label: str) -> dict:
    _check(isinstance(value, dict) and set(value) == keys, label)
    return value


def _uint(value, maximum: int, label: str) -> int:
    _check(type(value) is int and 0 <= value <= maximum, label)
    return value


def _signed(value, label: str) -> int:
    _check(type(value) is int and -(1 << 31) <= value < (1 << 31), label)
    return value


def _finite(value) -> bool:
    try:
        return (
            type(value) in (int, float)
            and math.isfinite(value)
            and abs(value) <= 3.4028236e38
        )
    except OverflowError:
        return False


def _address(value, label: str, *, nonzero: bool = False) -> None:
    _check(isinstance(value, str) and ADDRESS.fullmatch(value) is not None, label)
    _check(not nonzero or value != "0x00000000", label)


def _source(value) -> None:
    source = _object(value, SOURCE_FIELDS, "source")
    if source["status"] == "unavailable":
        _check(
            all(
                type(source[key]) is int and source[key] == 0
                for key in ("archive_generation", "archive_size", "member_size")
            )
            and all(
                source[key] is None
                for key in (
                    "archive_slot",
                    "member_index",
                    "archive_content_sha256",
                    "member_sha256",
                )
            ),
            "unavailable source",
        )
        return
    _check(source["status"] == "resolved", "source status")
    _check(
        _uint(source["archive_generation"], U64, "archive generation") > 0,
        "archive generation",
    )
    _uint(source["archive_slot"], 63, "archive slot")
    _uint(source["member_index"], 4095, "member index")
    archive = _uint(source["archive_size"], 128 * 1024 * 1024, "archive size")
    member = _uint(source["member_size"], 32 * 1024 * 1024, "member size")
    _check(archive >= 4 and 0 < member <= archive, "source bounds")
    for key in ("archive_content_sha256", "member_sha256"):
        _check(
            isinstance(source[key], str) and HASH.fullmatch(source[key]) is not None,
            key,
        )


def validate_signal_probe(trace: dict) -> list[dict]:
    probe = _object(
        trace["signal_probe"],
        {"version", "event_ids", "capacity", "counts", "losses", "samples"},
        "probe",
    )
    _check(
        type(probe["version"]) is int
        and probe["version"] == 1
        and probe["event_ids"] == "shared_trace_v3"
        and type(probe["capacity"]) is int
        and probe["capacity"] == sum(CAPACITIES.values()),
        "probe version or capacity",
    )
    counts = _object(probe["counts"], set(CAPACITIES), "counts")
    losses = _object(
        probe["losses"],
        {
            "unresolved_sources",
            "record_map_full",
            "record_map_invalid",
            "actor_registry_full",
            "asset_registry_full",
        },
        "losses",
    )
    for name, value in losses.items():
        _uint(value, U64, name)
    samples = probe["samples"]
    _check(
        isinstance(samples, list) and len(samples) <= sum(CAPACITIES.values()),
        "samples",
    )
    actual = Counter()
    common = {"type", "caller"} | EVENT_FIELDS
    identity = {
        "identity_bound",
        "instance",
        "instance_generation",
        "ba",
        "ba_generation",
        "signal",
        "signal_generation",
        "info",
        "info_generation",
    }
    row_fields = {"row_read", "row_type", "row_index", "row_attribute"}
    request_fields = {"requested_type", "requested_index", "requested_attribute"}
    for sample in samples:
        _check(
            isinstance(sample, dict)
            and isinstance(sample.get("type"), str)
            and sample["type"] in CAPACITIES,
            "sample type",
        )
        kind = sample["type"]
        actual[kind] += 1
        fields = set(common)
        if kind in {"ba_load", "as_load", "info_load"}:
            fields |= {"object", "generation", "loaded", "source"}
            if kind == "ba_load":
                fields.add("ba_handle")
        else:
            if kind != "selection":
                fields |= {"actor", "actor_generation"}
            if kind in {"setup", "group"}:
                fields |= identity
            if kind == "setup":
                fields |= {
                    "actor_vtable",
                    "instance_handle",
                    "ba_handle",
                    "signal_index",
                    "info_index",
                    "setup_key4",
                    "setup_key88",
                }
            if kind in {"request", "selection", "install"}:
                fields |= {"info", "info_generation"}
            if kind in {"selection", "install"}:
                fields |= {"selected_row"} | row_fields
            if kind in {"request", "selection"}:
                fields |= request_fields
            if kind == "install":
                fields.add("installed_row")
            if kind in {"group", "dispatch"}:
                fields |= {"group_read", "group_index"}
            if kind == "group":
                fields |= {"time_read", "actor_time", "actor_step_field"}
            if kind == "dispatch":
                fields |= {
                    "signal_generation",
                    "dispatch_path",
                    "record_read",
                    "retained_index",
                    "record_kind",
                    "record_time",
                    "record_bounded",
                    "record_word_count",
                    "source_offset",
                    "group_offset",
                    "table_offset",
                    "record_offset",
                }
            if kind == "effect":
                fields |= {"observer", "changed_slots"}
        _object(sample, fields, f"{kind} fields")
        _address(sample["caller"], "caller")
        for field in EVENT_FIELDS:
            _uint(sample[field], U64, field)
        if kind in {"ba_load", "as_load", "info_load"}:
            _check(type(sample["loaded"]) is bool, "load result")
            _address(sample["object"], "object", nonzero=sample["loaded"])
            generation = _uint(sample["generation"], U64, "load generation")
            _check(not sample["loaded"] or generation > 0, "load generation")
            if kind == "ba_load":
                _uint(sample["ba_handle"], 999, "BA handle")
            _source(sample["source"])
            continue
        if kind != "selection":
            _address(sample["actor"], "actor")
            _uint(sample["actor_generation"], U64, "actor generation")
        if kind in {"setup", "group"}:
            _check(type(sample["identity_bound"]) is bool, "identity binding")
            for name in ("instance", "ba", "signal", "info"):
                _address(sample[name], name, nonzero=sample["identity_bound"])
                _uint(sample[f"{name}_generation"], U64, f"{name} generation")
            if sample["identity_bound"]:
                generations = [sample["actor_generation"]] + [
                    sample[f"{name}_generation"]
                    for name in ("instance", "ba", "signal", "info")
                ]
                _address(sample["actor"], "bound actor", nonzero=True)
                _check(
                    all(generations) and len(set(generations)) == len(generations),
                    "bound generations",
                )
        if kind == "setup":
            _address(
                sample["actor_vtable"], "actor vtable", nonzero=sample["identity_bound"]
            )
            for name in (
                "instance_handle",
                "ba_handle",
                "signal_index",
                "info_index",
                "setup_key4",
                "setup_key88",
            ):
                _uint(sample[name], U32, name)
            _check(
                sample["ba_handle"] < 1000
                and sample["signal_index"] <= 65535
                and sample["info_index"] <= 65535,
                "setup indices",
            )
        if kind in {"request", "selection", "install"}:
            _address(sample["info"], "INFO object")
            _uint(sample["info_generation"], U64, "INFO generation")
        if kind in {"request", "selection"}:
            for name in request_fields:
                _signed(sample[name], name)
        if kind in {"selection", "install"}:
            selected = _signed(sample["selected_row"], "selected row")
            _check(type(sample["row_read"]) is bool, "row read flag")
            if sample["row_read"]:
                _check(0 <= selected < 2048, "selected row")
                for name in ("row_type", "row_index", "row_attribute"):
                    _signed(sample[name], name)
            else:
                _check(
                    all(
                        sample[name] is None
                        for name in ("row_type", "row_index", "row_attribute")
                    ),
                    "unreadable row",
                )
        if kind == "install":
            _signed(sample["installed_row"], "installed row")
        if kind in {"group", "dispatch"}:
            _check(type(sample["group_read"]) is bool, "group read flag")
            if sample["group_read"]:
                _uint(sample["group_index"], U32, "group index")
            else:
                _check(sample["group_index"] is None, "unreadable group")
        if kind == "group":
            _check(type(sample["time_read"]) is bool, "time read flag")
            for name in ("actor_time", "actor_step_field"):
                value = sample[name]
                _check(_finite(value) if sample["time_read"] else value is None, name)
        if kind == "dispatch":
            _uint(sample["signal_generation"], U64, "signal generation")
            _check(
                type(sample["dispatch_path"]) is int
                and sample["dispatch_path"] in (1, 2, 3),
                "dispatch path",
            )
            _check(
                type(sample["record_read"]) is bool
                and type(sample["source_offset"]) is bool,
                "record flags",
            )
            record_fields = (
                "retained_index",
                "record_kind",
                "record_time",
                "record_bounded",
                "record_word_count",
            )
            if sample["record_read"]:
                _check(
                    sample["group_read"] and sample["group_index"] < 2048,
                    "record group",
                )
                _uint(sample["retained_index"], 999999, "retained index")
                _uint(sample["record_kind"], U32, "record kind")
                _signed(sample["record_time"], "record time")
                _signed(sample["record_bounded"], "record bounded")
                _uint(sample["record_word_count"], U32, "record word count")
            else:
                _check(
                    all(sample[name] is None for name in record_fields),
                    "unreadable record",
                )
            offsets = ("group_offset", "table_offset", "record_offset")
            if sample["source_offset"]:
                _check(
                    sample["record_read"]
                    and sample["signal_generation"] > 0
                    and sample["record_time"] >= 0
                    and 0 <= sample["record_bounded"] < 16,
                    "mapped record",
                )
                for name in offsets:
                    _uint(sample[name], 32 * 1024 * 1024, name)
                _check(
                    sample["group_offset"] >= 520
                    and sample["group_offset"] + 4 <= sample["table_offset"]
                    and sample["table_offset"] + 8 <= sample["record_offset"],
                    "offset order",
                )
            else:
                _check(
                    all(sample[name] is None for name in offsets), "unmapped offsets"
                )
        if kind == "effect":
            _check(
                isinstance(sample["observer"], str)
                and sample["observer"]
                in {
                    "actor_byte_1056_comparison",
                    "downstream_slot_occupancy_comparison",
                },
                "observer",
            )
            _uint(
                sample["changed_slots"],
                1 if sample["observer"] == "actor_byte_1056_comparison" else 180,
                "changed slots",
            )
    missing = 0
    for name, capacity in CAPACITIES.items():
        row = _object(
            counts[name],
            {"seen", "recorded", "full", "unreadable", "skipped", "capacity"},
            "kind counts",
        )
        for key in ("seen", "recorded", "full", "unreadable", "skipped"):
            _uint(row[key], U64, key)
        _check(
            type(row["capacity"]) is int
            and row["capacity"] == capacity
            and row["recorded"] == actual[name] <= capacity,
            "kind capacity",
        )
        accounted = sum(
            row[key] for key in ("recorded", "full", "unreadable", "skipped")
        )
        _check(accounted <= row["seen"], "kind loss accounting")
        missing += row["seen"] - accounted
    _check(
        missing
        <= trace["counts"]["events_abandoned"]
        + trace["counts"]["events_inflight_at_flush"],
        "unfinished signal events",
    )
    return samples
