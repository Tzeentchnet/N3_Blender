"""Reduce an opt-in attachment resolver experiment without retaining game data."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
from collections import Counter, defaultdict
from pathlib import Path, PurePath
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from n3_blender.attachment_graph import (  # noqa: E402, RUF100
    ArchiveIdentity,
    MemberIdentity,
    member_locator,
)
from n3_blender.corpus_report import _is_link, _read_package, _root_has_link  # noqa: E402, RUF100
from n3_blender.errors import N3FormatError  # noqa: E402, RUF100
from tools import attachment_binding_report as binding  # noqa: E402, RUF100
from tools import runtime_animation_analysis as runtime  # noqa: E402, RUF100

KINDS = (
    "character_table",
    "item_table",
    "hero_table",
    "descriptor",
    "model",
    "animation",
)
OUTCOMES = (
    "verified",
    "no_resolver",
    "read_failed",
    "unreadable",
    "mismatch",
    "changed",
    "unresolved",
    "skipped",
    "full",
)
STOPS = {
    "none",
    "invalid_mapping",
    "identity_changed",
    "invalid_value",
    "concurrent_actor",
    "concurrent_shared_ba",
    "reentrant",
    "two_transitions",
    "shutdown",
    "untracked_lifetime",
    "registry_full",
    "counter_overflow",
    "clock_failure",
    "concurrent_probe",
}
MAX_ARCHIVES = 1024
MAX_DIRECTORIES = 4096
MAX_U64 = (1 << 64) - 1
REPORT_SCHEMA = "n3.attachment-runtime-analysis"
PROVISIONAL_GATES = {
    "minimum_noncommuting_motion_samples": 2,
    "minimum_excursion_degrees": 45.0,
    "maximum_translation_drift_m": 1e-5,
    "maximum_angular_drift_degrees": 0.01,
    "maximum_relative_scale_drift": 1e-4,
    "maximum_reconstruction_residual": 1e-5,
    "maximum_shear": 1e-5,
}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise runtime.AnalysisError(message)


def _object(value: object, keys: set[str], label: str) -> dict:
    _require(isinstance(value, dict) and set(value) == keys, f"invalid {label}")
    return value


def _uint(value: object, maximum: int, label: str, *, nonzero: bool = False) -> int:
    _require(
        type(value) is int and int(nonzero) <= value <= maximum, f"invalid {label}"
    )
    return value


def parse_attachment_trace(raw: bytes) -> dict:
    trace = runtime.parse_trace(raw)
    _require(trace["version"] == 3, "attachment analysis requires a v3 animation trace")
    return trace


def _sibling_capture_paths(probe: PurePath, trace: PurePath, route: PurePath) -> bool:
    return (
        probe.name == "attachment-probe-v1.json"
        and trace.name == "animation-trace-v3.json"
        and route.name == "route.json"
        and probe.parent == trace.parent
        and probe.parent.name == "user"
        and probe.parent.parent == route.parent
    )


def parse_probe(raw: bytes) -> dict:
    """Validate the aggregate schema and reject any extra or matrix-bearing fields."""
    doc = _object(
        runtime._json(raw, runtime.MAX_TRACE),
        {
            "schema",
            "version",
            "scope",
            "read_hook",
            "resolver_hook",
            "stop_reason",
            "classification",
            "limits",
            "sequence_count",
            "resolver",
            "losses",
            "reads",
            "observations",
            "actor_item_socket_lifecycle",
            "synchronized_transforms",
            "binding_is_proven",
        },
        "attachment aggregate",
    )
    _require(
        doc["schema"] == "n3.runtime-attachment-probe"
        and type(doc["version"]) is int
        and doc["version"] == 1
        and doc["scope"] == "bounded-file-read-and-mounted-archive-resolver"
        and doc["read_hook"] == "0x82273000"
        and doc["resolver_hook"] == "0x82272c40"
        and isinstance(doc["stop_reason"], str)
        and doc["stop_reason"] in STOPS
        and doc["classification"] == "request-basename-or-extension-only"
        and doc["binding_is_proven"] is False,
        "unsupported attachment aggregate",
    )
    limits = doc["limits"]
    _require(isinstance(limits, dict), "invalid limits")
    budgeted = "hash_bytes" in limits
    expected_limits = (
        {"per_kind": 128, "observations": 768, "hash_bytes": 1 << 30}
        if budgeted
        else {"per_kind": 8, "observations": 48}
    )
    _require(
        set(limits) == set(expected_limits)
        and all(
            type(limits[key]) is int and limits[key] == value
            for key, value in expected_limits.items()
        ),
        "unsupported attachment bounds",
    )
    sequence = _uint(doc["sequence_count"], MAX_U64, "sequence")
    resolver_keys = {"calls", "returned_handles", "verified_sources"}
    if budgeted:
        resolver_keys.add("hash_bytes")
    resolver = _object(doc["resolver"], resolver_keys, "resolver")
    for key in resolver:
        _uint(resolver[key], MAX_U64, key)
    _require(
        resolver["verified_sources"]
        <= resolver["returned_handles"]
        <= resolver["calls"],
        "invalid resolver accounting",
    )
    if budgeted:
        _require(resolver["hash_bytes"] <= limits["hash_bytes"], "hash budget exceeded")
    loss_keys = {
        "request_unreadable",
        "reentrant",
        "concurrent",
        "read_inflight_at_flush",
    }
    if budgeted:
        loss_keys.add("hash_budget_full")
    losses = _object(
        doc["losses"],
        loss_keys,
        "losses",
    )
    for key in losses:
        _uint(losses[key], MAX_U64, key)
    reads = _object(doc["reads"], set(KINDS), "reads")
    for kind in KINDS:
        counts = _object(reads[kind], {"seen", "unfinished", *OUTCOMES}, "read counts")
        for key in counts:
            _uint(counts[key], MAX_U64, key)
        _require(
            sum(counts[key] for key in OUTCOMES) + counts["unfinished"]
            == counts["seen"],
            "invalid read accounting",
        )
        _require(
            counts["verified"] <= limits["per_kind"], "per-kind capture limit exceeded"
        )
    _require(
        sum(reads[kind]["seen"] for kind in KINDS) == sequence,
        "invalid attachment sequence count",
    )
    _require(
        sum(reads[kind]["verified"] for kind in KINDS) <= resolver["verified_sources"],
        "verified reads exceed resolver evidence",
    )
    observations = doc["observations"]
    _require(
        isinstance(observations, list) and len(observations) <= limits["observations"],
        "invalid observation count",
    )
    observed = Counter()
    identities: set[tuple] = set()
    for entry in observations:
        entry = _object(
            entry,
            {
                "kind",
                "read_caller",
                "archive_generation",
                "archive_slot",
                "archive_size",
                "archive_sha256",
                "member_index",
                "member_size",
                "member_sha256",
                "first_sequence",
                "last_sequence",
                "count",
            },
            "observation",
        )
        kind = entry["kind"]
        _require(isinstance(kind, str) and kind in KINDS, "invalid observation kind")
        runtime._address(entry["read_caller"], "read caller")
        _uint(entry["archive_generation"], MAX_U64, "archive generation", nonzero=True)
        _uint(entry["archive_slot"], 63, "archive slot")
        _uint(entry["archive_size"], 128 * 1024 * 1024, "archive size", nonzero=True)
        _uint(entry["member_index"], 4095, "member index")
        _uint(entry["member_size"], 32 * 1024 * 1024, "member size", nonzero=True)
        _require(entry["member_size"] <= entry["archive_size"], "invalid member size")
        for key in ("archive_sha256", "member_sha256"):
            _require(
                isinstance(entry[key], str)
                and runtime.SHA256.fullmatch(entry[key]) is not None,
                "invalid source digest",
            )
        first = _uint(entry["first_sequence"], sequence, "first sequence", nonzero=True)
        last = _uint(entry["last_sequence"], sequence, "last sequence", nonzero=True)
        count = _uint(
            entry["count"], limits["per_kind"], "observation count", nonzero=True
        )
        _require(
            first <= last and count <= last - first + 1, "invalid observation sequence"
        )
        identity = tuple(
            entry[key]
            for key in (
                "kind",
                "read_caller",
                "archive_generation",
                "archive_slot",
                "archive_size",
                "archive_sha256",
                "member_index",
                "member_size",
                "member_sha256",
            )
        )
        _require(identity not in identities, "duplicate aggregate identity")
        identities.add(identity)
        observed[kind] += count
    _require(
        all(observed[kind] == reads[kind]["verified"] for kind in KINDS),
        "observation counts disagree",
    )
    if budgeted:
        required_hash_bytes = sum(
            entry["count"] * (entry["archive_size"] + 2 * entry["member_size"])
            for entry in observations
        )
        _require(
            resolver["hash_bytes"] >= required_hash_bytes,
            "insufficient hash budget for verified observations",
        )
    lifecycle = _object(
        doc["actor_item_socket_lifecycle"],
        {"instrumented", "verified_cases"},
        "lifecycle",
    )
    transforms = _object(
        doc["synchronized_transforms"],
        {"instrumented", "samples", "residual"},
        "transforms",
    )
    _require(
        lifecycle["instrumented"] is False
        and type(lifecycle["verified_cases"]) is int
        and lifecycle["verified_cases"] == 0
        and transforms["instrumented"] is False
        and type(transforms["samples"]) is int
        and transforms["samples"] == 0
        and transforms["residual"] is None,
        "unsupported attachment evidence",
    )
    return doc


def _inventory_keys(value: object, result: set[tuple]) -> None:
    if isinstance(value, dict):
        key = binding._member_key(value)
        if key is not None:
            result.add(key)
        for child in value.values():
            _inventory_keys(child, result)
    elif isinstance(value, list):
        for child in value:
            _inventory_keys(child, result)


class ArchiveInventory:
    """Match decompressed runtime content to every local file occurrence."""

    def __init__(self, probe: dict, selected: dict):
        self.targets = {
            (
                entry["archive_sha256"],
                entry["archive_size"],
                entry["member_index"],
                entry["member_size"],
                entry["member_sha256"],
            )
            for entry in probe["observations"]
        }
        self.matches: dict[tuple, set[tuple]] = defaultdict(set)
        self.locators: dict[tuple, dict] = {}
        self.selected_keys: set[tuple] = set()
        _inventory_keys(selected, self.selected_keys)
        self.archives_seen = self.archives_parsed = self.archives_rejected = 0
        self.scan_errors = self.skipped_links = 0
        self.selected_complete = bool(selected.get("complete"))
        self.selected_pairs = len(
            selected.get("occurrence_inventory", {}).get("pairs", ())
        )

    def consume(self, relative: str, archive: Any) -> None:
        self.archives_seen += 1
        self.archives_parsed += 1
        for target in self.targets:
            digest, size, index, member_size, member_digest = target
            if (archive.decompressed_sha256, archive.decompressed_size) != (
                digest,
                size,
            ):
                continue
            if index >= len(archive.entries):
                continue
            entry = archive.entries[index]
            if (
                entry.size != member_size
                or archive.member_sha256(entry) != member_digest
            ):
                continue
            archive_id = ArchiveIdentity(relative, archive.source_sha256)
            member_id = MemberIdentity(
                archive_id, entry.index, entry.name, entry.size, member_digest
            )
            locator = member_locator(member_id)
            key = binding._member_key(locator)
            assert key is not None
            self.locators[key] = locator
            self.matches[target].add(key)

    def reject(self) -> None:
        self.archives_seen += 1
        self.archives_rejected += 1

    def scan(self, root: Path) -> None:
        _require(
            root.is_absolute() and not _root_has_link(root) and root.is_dir(),
            "invalid archive root",
        )
        pending = [root]
        paths: list[Path] = []
        directories = 0
        while pending:
            directory = pending.pop()
            directories += 1
            _require(directories <= MAX_DIRECTORIES, "directory count exceeds bound")
            try:
                with os.scandir(directory) as stream:
                    entries = sorted(stream, key=lambda e: (e.name.casefold(), e.name))
                for entry in entries:
                    info = entry.stat(follow_symlinks=False)
                    if _is_link(info):
                        self.skipped_links += 1
                    elif stat.S_ISDIR(info.st_mode):
                        pending.append(Path(entry.path))
                    elif (
                        stat.S_ISREG(info.st_mode)
                        and Path(entry.name).suffix.casefold() == ".pak"
                    ):
                        paths.append(Path(entry.path))
                        _require(
                            len(paths) <= MAX_ARCHIVES, "archive count exceeds bound"
                        )
            except OSError:
                self.scan_errors += 1
        for path in sorted(paths, key=lambda item: (str(item).casefold(), str(item))):
            try:
                archive = _read_package(root, path)
            except (OSError, N3FormatError, ValueError):
                self.reject()
                continue
            self.consume(path.relative_to(root).as_posix(), archive)

    def source(self, entry: dict) -> dict:
        target = tuple(
            entry[key]
            for key in (
                "archive_sha256",
                "archive_size",
                "member_index",
                "member_size",
                "member_sha256",
            )
        )
        keys = sorted(self.matches.get(target, ()))
        return {
            "runtime_mount_and_returned_content": "verified",
            "local_file_occurrence_candidates": [
                {
                    **self.locators[key],
                    "in_selected_occurrence_inventory": key in self.selected_keys,
                }
                for key in keys
            ],
            "file_path_winner": "unproven-no-runtime-mount-path",
            "candidate_count": len(keys),
        }

    def summary(self) -> dict:
        return {
            "archives_seen": self.archives_seen,
            "archives_parsed": self.archives_parsed,
            "archives_rejected": self.archives_rejected,
            "scan_errors": self.scan_errors,
            "skipped_links": self.skipped_links,
            "scope_complete": not (
                self.archives_rejected or self.scan_errors or self.skipped_links
            ),
            "selected_occurrence_inventory_version": 2,
            "selected_inventory_complete": self.selected_complete,
            "selected_pairs": self.selected_pairs,
        }


def analyze(
    probe_raw: bytes,
    route_raw: bytes,
    trace_raw: bytes,
    inventory: ArchiveInventory,
    *,
    sibling_paths_checked: bool = False,
    executable_sha256: str | None = None,
    runtime_sha256: str | None = None,
) -> dict:
    probe = parse_probe(probe_raw)
    route = runtime.parse_route(route_raw)
    trace = parse_attachment_trace(trace_raw)
    _require(
        route["version"] == 4
        and route.get("attachment_probe") is True
        and route["trace_scope"] == trace["filter"]["scope"],
        "attachment route and trace disagree",
    )
    for digest in (executable_sha256, runtime_sha256):
        _require(
            digest is None
            or (
                isinstance(digest, str) and runtime.SHA256.fullmatch(digest) is not None
            ),
            "invalid binary identity",
        )
    route_ok = bool(
        sibling_paths_checked
        and route["enabled"]
        and route["capture_exists"]
        and route["attachment_capture_exists"]
        and route["window_observed"]
        and route["input_idle_observed"]
        and route["close_requested"]
        and not route["forced_stop"]
        and route["exit_code"] == 0
        and probe["stop_reason"] == "shutdown"
        and trace["stop_reason"] == "shutdown"
        and probe["losses"]["read_inflight_at_flush"] == 0
        and (not route["input_pairs_posted"] or route["foreground_observed"])
    )
    observations = []
    for entry in probe["observations"]:
        observations.append({**entry, "occurrence_match": inventory.source(entry)})
    observations.sort(
        key=lambda item: (
            item["kind"],
            item["archive_sha256"],
            item["member_index"],
            item["read_caller"],
            item["archive_generation"],
            item["first_sequence"],
        )
    )
    counts = trace["counts"]
    trace_losses = {
        key: counts[key]
        for key in (
            "invalid",
            "reentrant",
            "concurrent",
            "lock_dropped",
            "inflight_at_flush",
            "events_abandoned",
            "events_inflight_at_flush",
            "registry_full",
            "counter_saturated",
        )
    }
    return {
        "schema": REPORT_SCHEMA,
        "version": 1,
        "capture_sha256": hashlib.sha256(probe_raw).hexdigest(),
        "animation_trace_sha256": hashlib.sha256(trace_raw).hexdigest(),
        "route_sha256": hashlib.sha256(route_raw).hexdigest(),
        "binary_identities": {
            "executable_sha256": executable_sha256,
            "runtime_sha256": runtime_sha256,
            "attestation": "caller-supplied-not-runtime-attested",
        },
        "route": {
            key: route[key]
            for key in (
                "process_id",
                "attachment_attempt",
                "trace_scope",
                "frame_rate_target",
                "clock_mode",
                "audio_backend",
                "maximum_seconds",
                "elapsed_seconds",
                "input_pairs_posted",
                "directional_keys_posted",
                "foreground_observed",
                "foreground_requests",
                "window_observed",
                "input_idle_observed",
                "close_requested",
                "forced_stop",
                "exit_code",
            )
        }
        | {
            "paired_and_graceful": route_ok,
            "capture_pairing": "same-run-directory-not-runtime-attested",
        },
        "limits": probe["limits"],
        "resolver": probe["resolver"],
        "reads": probe["reads"],
        "losses": {"attachment": probe["losses"], "animation_trace": trace_losses},
        "stop_reason": probe["stop_reason"],
        "static_code_evidence": {
            "item_table_loader": "0x821079b0",
            "item_table_vector": "0x825da0b8",
            "item_table_consumer_candidate": "0x82084db8",
            "limitation": "row indexing is not an equipped-item, actor, or attachment association",
        },
        "animation_context": {
            "selected": trace["selected"],
            "scope": trace["filter"]["scope"],
            "setup_calls": counts["setup_calls"],
            "setup_accepted": counts["setup_accepted"],
            "resource_bindings": counts["resource_bindings"],
            "pose_output_calls": counts["pose_outputs"],
            "actor_character_or_loadout_validated": False,
        },
        "source_occurrences": observations,
        "inventory": inventory.summary(),
        "lifecycle": {
            "instrumented": False,
            "actor_create_resolve_destroy": None,
            "attachment_create_resolve_sample_destroy": None,
            "verified_cases": 0,
        },
        "transforms": {
            "instrumented": False,
            "synchronized_samples": 0,
            "rest_like_samples": 0,
            "motion_samples": 0,
            "residuals": None,
            "basis_units_and_local_handoff": "unknown",
            "provisional_gate_status": "unmeasured-not-applied",
            "provisional_gates": dict(PROVISIONAL_GATES),
        },
        "control": {
            "attempt": route["attachment_attempt"],
            "verified_empty_or_different_weapon": False,
            "independent_second_character_or_loadout": False,
        },
        "binding_is_proven": False,
        "imports": "detached",
        "gaps": [
            "file resolver requests do not identify the equipped item row, loadout, or character",
            "runtime mount path and local file occurrence are not independently linked",
            "actor and attachment instance creation, resolution, generation and destruction are unobserved",
            "socket ordinal, model pivot, state offset, basis and units are unverified",
            "no synchronized actor, bone and attachment transforms or independent reconstruction residual",
            "navigation attempts do not establish an empty or alternate slot or a second character",
        ],
    }


def _read(path: Path, maximum: int) -> bytes:
    path = Path(os.path.abspath(path))
    before = path.lstat()
    _require(
        not _root_has_link(path)
        and stat.S_ISREG(before.st_mode)
        and before.st_size <= maximum,
        "unsafe input",
    )
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as stream:
        opened = os.fstat(stream.fileno())
        raw = stream.read(maximum + 1)
        final = os.fstat(stream.fileno())
    _require(
        not _is_link(opened)
        and stat.S_ISREG(opened.st_mode)
        and (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
        == (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns)
        == (final.st_dev, final.st_ino, final.st_size, final.st_mtime_ns)
        and 0 < len(raw) <= maximum,
        "input changed or exceeds bound",
    )
    return raw


def _safe_output(path: Path, root: Path, inputs: tuple[Path, ...]) -> Path:
    _require(not path.is_absolute(), "report output must be relative")
    destination = Path(os.path.abspath(path))
    cwd = Path(os.path.abspath(Path.cwd()))
    _require(
        destination.is_relative_to(cwd)
        and not destination.is_relative_to(root)
        and destination not in {Path(os.path.abspath(item)) for item in inputs}
        and destination.parent.is_dir()
        and not _root_has_link(destination.parent)
        and not os.path.lexists(destination),
        "unsafe report destination",
    )
    parts = tuple(part.casefold() for part in destination.parts)
    _require(
        not any(parts[i : i + 2] == ("out", "game") for i in range(len(parts) - 1)),
        "report destination overlaps staged game",
    )
    return destination


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", type=Path, action="append", required=True)
    parser.add_argument("--trace", type=Path, action="append", required=True)
    parser.add_argument("--route", type=Path, action="append", required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--executable", type=Path)
    parser.add_argument("--runtime-library", type=Path)
    parser.add_argument("--binary-run-index", type=int)
    parser.add_argument("--output", type=Path, action="append", required=True)
    args = parser.parse_args(argv)
    try:
        count = len(args.probe)
        _require(
            1 <= count <= 8
            and len(args.trace) == count
            and len(args.route) == count
            and len(args.output) == count,
            "attachment batch sizes disagree",
        )
        has_binary = args.executable is not None or args.runtime_library is not None
        binary_index = args.binary_run_index
        if has_binary and binary_index is None and count == 1:
            binary_index = 0
        _require(
            (not has_binary and binary_index is None)
            or (has_binary and type(binary_index) is int and 0 <= binary_index < count),
            "binary identity requires an explicit batch index",
        )
        cases = []
        for probe_path, trace_path, route_path, output_path in zip(
            args.probe, args.trace, args.route, args.output, strict=True
        ):
            probe_raw = _read(probe_path, runtime.MAX_TRACE)
            trace_raw = _read(trace_path, runtime.MAX_TRACE)
            route_raw = _read(route_path, runtime.MAX_ROUTE)
            probe = parse_probe(probe_raw)
            parse_attachment_trace(trace_raw)
            runtime.parse_route(route_raw)
            cases.append(
                (
                    probe_path,
                    trace_path,
                    route_path,
                    output_path,
                    probe_raw,
                    trace_raw,
                    route_raw,
                    probe,
                )
            )
        root = Path(os.path.abspath(args.archive_root))
        _require(not _root_has_link(root) and root.is_dir(), "invalid archive root")
        inputs = tuple(
            path
            for path in (
                *args.probe,
                *args.trace,
                *args.route,
                args.executable,
                args.runtime_library,
            )
            if path is not None
        )
        destinations = [_safe_output(path, root, inputs) for path in args.output]
        _require(len(set(destinations)) == count, "duplicate report destinations")
        binary = {
            "executable_sha256": hashlib.sha256(
                _read(args.executable, 128 * 1024 * 1024)
            ).hexdigest()
            if args.executable
            else None,
            "runtime_sha256": hashlib.sha256(
                _read(args.runtime_library, 128 * 1024 * 1024)
            ).hexdigest()
            if args.runtime_library
            else None,
        }
        selected = binding.build_corpus_report(root)
        inventory = ArchiveInventory(
            {
                "observations": [
                    entry for case in cases for entry in case[7]["observations"]
                ]
            },
            selected,
        )
        inventory.scan(root)

        def encode(value: object) -> bytes:
            return (
                json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n"
            ).encode("utf-8")

        results = []
        for index, case in enumerate(cases):
            probe_path, trace_path, route_path = (
                Path(os.path.abspath(path)) for path in case[:3]
            )
            probe_raw, trace_raw, route_raw = case[4:7]
            sibling = _sibling_capture_paths(probe_path, trace_path, route_path)
            options = {"sibling_paths_checked": sibling}
            if index == binary_index:
                options.update(binary)
            report = analyze(probe_raw, route_raw, trace_raw, inventory, **options)
            data = encode(report)
            _require(
                data
                == encode(
                    analyze(probe_raw, route_raw, trace_raw, inventory, **options)
                ),
                "nondeterministic report",
            )
            results.append((report, data))
        for destination, (report, data) in zip(destinations, results, strict=True):
            with destination.open("xb") as stream:
                stream.write(data)
            print(
                json.dumps(
                    {
                        "report_sha256": hashlib.sha256(data).hexdigest(),
                        "archives_seen": inventory.archives_seen,
                        "resolver_calls": report["resolver"]["calls"],
                        "verified_reads": sum(
                            report["reads"][kind]["verified"] for kind in KINDS
                        ),
                        "paired_and_graceful": report["route"]["paired_and_graceful"],
                        "deterministic_comparison": "byte_identical",
                    },
                    sort_keys=True,
                )
            )
    except (OSError, ValueError, RecursionError) as error:
        print(f"attachment analysis failed: {type(error).__name__}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
