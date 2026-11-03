from __future__ import annotations

import copy
import importlib.util
import json
import os
import subprocess
import unittest
from pathlib import Path

from n3_blender.signal_capture import CAPACITIES
from tests.test_runtime_animation_analysis import _encoded, _route, _route_v4, _trace_v3
from tests.test_signal_runtime_analysis import (
    _archive_fixture,
    _capture,
    _with_selected_clip,
)
from tests.test_signal_runtime_analysis import _route as _signal_route
from tools import runtime_animation_analysis as analysis

PROVENANCE = {
    "runtime_dll": "rexruntime.dll",
    "gpu_dll": "rexgpu-xenos.dll",
    "host_executable": "a" * 64,
    "host_runtime_library": "b" * 64,
    "host_gpu_plugin": "c" * 64,
}


def _capture_with_both_probes() -> tuple[dict, dict]:
    archive, _ = _archive_fixture()
    trace = _with_selected_clip(_capture(archive), archive)
    trace["evaluation"] = [
        {
            "caller": "0x8229ea98",
            "clip": 0,
            "time": 0.25,
            "queue_count": 1,
            "pose_outputs": 1,
            "invalid_outputs": 0,
            "event_id": 13,
            "parent_event_id": 7,
            "begin_tick": 162,
            "end_tick": 168,
        }
    ]
    trace["counts"].update(evaluation_calls=1, pose_outputs=1, events_started=14)
    trace["quaternion_probe"] = {
        "version": 1,
        "helper": "0x8229ca98",
        "component_order": "guest_vmx_lanes_0_to_3",
        "capacity": 128,
        "per_evaluation_capacity": 8,
        "counts": {
            "seen": 1,
            "invalid_context": 0,
            "invalid_input": 0,
            "invalid_output": 0,
            "per_evaluation_full": 0,
            "total_full": 0,
            "parent_dropped": 0,
        },
        "samples": [
            {
                "caller": "0x8229a214",
                "bone": 0,
                "factor": 0.25,
                "left": [1, 0, 0, 0],
                "right": [0, 1, 0, 0],
                "result": [0.75, 0.25, 0, 0],
                "event_id": 14,
                "parent_event_id": 13,
                "begin_tick": 163,
                "end_tick": 167,
            }
        ],
    }
    route = _signal_route()
    route.update(quaternion_probe=True, binary_provenance=dict(PROVENANCE))
    return trace, route


def _reference_module():
    root = os.environ.get("N3_RECOMP_ROOT")
    if not root:
        return None
    path = Path(root) / "tools" / "animation_trace_manifest.py"
    spec = importlib.util.spec_from_file_location("n3_recomp_manifest_parity", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load recomp reader: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TraceReaderParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reference = _reference_module()

    def compare_readers(self, trace, route, expected, reason=None):
        report = analysis.analyze_run(
            _encoded(trace), _encoded(route), sibling_paths_checked=True
        )
        self.assertEqual(report["correlation"]["eligible"], expected)
        self.assertEqual(report["host_clock_timing"]["correlation_eligible"], expected)
        if "quaternion_probe" in trace:
            self.assertEqual(
                report["quaternion_probe"]["correlation_eligible"], expected
            )
        if reason is not None:
            self.assertIn(reason, report["correlation"]["exclusion_reasons"])
        if self.reference is not None:
            hashes = {"capture": "d" * 64, "route": "e" * 64}
            if "binary_provenance" in route:
                hashes.update(
                    {
                        name: route["binary_provenance"][name]
                        for name in analysis.BINARY_PROVENANCE_HASH_FIELDS
                    }
                )
            other = self.reference.aggregate(
                trace,
                hashes,
                [],
                rate=route["frame_rate_target"],
                seconds=route["maximum_seconds"],
                audio=route["audio_backend"],
                route=route,
            )
            self.assertEqual(other["correlation"]["eligible"], expected)
            self.assertEqual(
                report["correlation"]["events"], other["correlation"]["events"]
            )
            return report, other
        return report, None

    @unittest.skipUnless(
        os.environ.get("N3_RECOMP_ROOT"), "local recomp reader not requested"
    )
    def test_explicit_recomp_reader_is_available(self):
        self.assertIsNotNone(self.reference)

    def test_current_historical_and_legacy_routes(self):
        trace, current = _capture_with_both_probes()
        report, other = self.compare_readers(trace, current, True)
        self.assertEqual(report["route"]["binary_provenance"], PROVENANCE)
        self.assertEqual(
            report["route"]["binary_provenance_status"],
            "recorded_not_independently_verified",
        )
        self.assertNotIn("C:\\Users\\PRIVATE", json.dumps(report))
        if other is not None:
            self.assertEqual(other["route"]["binary_provenance"], PROVENANCE)
            self.assertEqual(
                other["build"]["binary_provenance_status"], "matched_route_hashes"
            )
        selection = next(
            event
            for event in report["correlation"]["events"]
            if event["stream"] == "signal_selection"
        )
        self.assertEqual(
            (selection["actor"], selection["actor_generation"]),
            (trace["identity"]["actor"], trace["identity"]["actor_generation"]),
        )

        historical = copy.deepcopy(current)
        del historical["binary_provenance"]
        report, other = self.compare_readers(trace, historical, True)
        self.assertEqual(
            report["route"]["binary_provenance_status"],
            "unverified_historical_v4_route",
        )
        self.assertNotIn("binary_provenance", report["route"])
        if other is not None:
            self.assertEqual(
                other["build"]["binary_provenance_status"],
                "unverified_historical_v4_route",
            )

        report, other = self.compare_readers(
            _trace_v3(), _route(), False, "route_clock_mode_not_recorded"
        )
        self.assertEqual(
            report["route"]["binary_provenance_status"], "unverified_legacy_route"
        )
        if other is not None:
            self.assertEqual(
                other["build"]["binary_provenance_status"], "unverified_legacy_route"
            )

    def test_present_provenance_is_exact_and_strict(self):
        _, route = _capture_with_both_probes()
        for runtime, gpu in analysis.RUNTIME_PLUGINS.items():
            valid = copy.deepcopy(route)
            valid["binary_provenance"].update(runtime_dll=runtime, gpu_dll=gpu)
            with self.subTest(runtime=runtime):
                self.assertEqual(analysis.parse_route(_encoded(valid)), valid)
                if self.reference is not None:
                    self.assertEqual(
                        self.reference.validate_route(
                            _encoded(valid),
                            rate=0,
                            seconds=120,
                            audio="dummy",
                            scope="actor",
                        ),
                        valid,
                    )

        mutations = [
            ("missing provenance member", lambda p: p.pop("gpu_dll")),
            (
                "extra private path",
                lambda p: p.update(host_path="C:\\Users\\PRIVATE\\n3.exe"),
            ),
            (
                "runtime private path",
                lambda p: p.update(runtime_dll="C:\\Users\\PRIVATE\\rexruntime.dll"),
            ),
            (
                "unmatched build variant",
                lambda p: p.update(gpu_dll="rexgpu-xenosd.dll"),
            ),
            ("non-object provenance", None),
        ]
        for field in analysis.BINARY_PROVENANCE_HASH_FIELDS:
            for value in ("0" * 63, "0" * 65, "A" * 64, "g" * 64, None, 123):
                mutations.append(
                    (f"{field}={value!r}", lambda p, k=field, v=value: p.update({k: v}))
                )
        for label, mutate in mutations:
            broken = copy.deepcopy(route)
            if mutate is None:
                broken["binary_provenance"] = None
            else:
                mutate(broken["binary_provenance"])
            with self.subTest(label=label), self.assertRaises(analysis.AnalysisError):
                analysis.parse_route(_encoded(broken))
            if self.reference is not None:
                with self.subTest(reference=label), self.assertRaises(ValueError):
                    self.reference.validate_route(
                        _encoded(broken),
                        rate=0,
                        seconds=120,
                        audio="dummy",
                        scope="actor",
                    )

        legacy = _route()
        legacy["binary_provenance"] = dict(PROVENANCE)
        with self.assertRaises(analysis.AnalysisError):
            analysis.parse_route(_encoded(legacy))
        if self.reference is not None:
            with self.assertRaises(ValueError):
                self.reference.validate_route(
                    _encoded(legacy),
                    rate=30,
                    seconds=120,
                    audio="dummy",
                    scope="resource",
                )

    def test_recorded_hashes_are_not_independent_runtime_attestation(self):
        trace, route = _capture_with_both_probes()
        report, _ = self.compare_readers(trace, route, True)
        self.assertEqual(
            report["route"]["binary_provenance_status"],
            "recorded_not_independently_verified",
        )
        if self.reference is not None:
            for name in analysis.BINARY_PROVENANCE_HASH_FIELDS:
                hashes = {"capture": "d" * 64, "route": "e" * 64} | {
                    field: route["binary_provenance"][field]
                    for field in analysis.BINARY_PROVENANCE_HASH_FIELDS
                }
                hashes[name] = "f" * 64
                with (
                    self.subTest(field=name),
                    self.assertRaisesRegex(ValueError, "binary provenance disagree"),
                ):
                    self.reference.aggregate(
                        trace,
                        hashes,
                        [],
                        rate=0,
                        seconds=120,
                        audio="dummy",
                        route=route,
                    )

    @unittest.skipUnless(
        os.environ.get("N3_ANIMATION_TRACE_MODEL_TEST"),
        "native synthetic emitter not requested",
    )
    def test_full_size_native_synthetic_trace_is_valid_in_both_readers(self):
        result = subprocess.run(
            [os.environ["N3_ANIMATION_TRACE_MODEL_TEST"], "--emit-full-probe-v3"],
            capture_output=True,
            check=True,
        )
        self.assertGreater(len(result.stdout), 350_000)
        self.assertLess(len(result.stdout), analysis.MAX_TRACE)
        trace = analysis.parse_trace(result.stdout)
        self.assertEqual(len(trace["quaternion_probe"]["samples"]), 128)
        self.assertEqual(
            len(trace["signal_probe"]["samples"]), sum(CAPACITIES.values())
        )
        if self.reference is not None:
            self.reference.validate_trace(trace)
        route = _signal_route()
        route["quaternion_probe"] = True
        self.compare_readers(trace, route, False)

    def test_every_trace_loss_and_inflight_counter(self):
        base, route = _capture_with_both_probes()
        losses = (
            *analysis.TRACE_INTEGRITY_LOSS_COUNTERS,
            *analysis.TRACE_EVENT_IDENTITY_LOSS_COUNTERS,
        )
        for name in losses:
            trace = copy.deepcopy(base)
            counts = trace["counts"]
            counts[name] = 1
            if name in {"controller_full", "queue_full", "evaluation_full"}:
                counts["events_abandoned"] = 1
                counts["events_started"] += 1
            elif name == "events_abandoned":
                counts["events_started"] += 1
            elif name == "events_inflight_at_flush":
                counts["events_started"] += 1
                counts["inflight_at_flush"] = 1
            elif name == "invalid_outputs":
                counts["invalid"] = 1
            with self.subTest(counter=name):
                self.compare_readers(trace, route, False)

    def test_every_signal_probe_loss(self):
        base, route = _capture_with_both_probes()
        for kind in CAPACITIES:
            for field in ("full", "unreadable", "skipped"):
                trace = copy.deepcopy(base)
                counts = trace["signal_probe"]["counts"][kind]
                counts[field] += 1
                counts["seen"] += 1
                with self.subTest(kind=kind, counter=field):
                    self.compare_readers(trace, route, False, "signal_probe_loss")
        for field in base["signal_probe"]["losses"]:
            trace = copy.deepcopy(base)
            trace["signal_probe"]["losses"][field] = 1
            with self.subTest(counter=field):
                self.compare_readers(trace, route, False, "signal_probe_loss")

    def test_every_quaternion_probe_loss(self):
        base, route = _capture_with_both_probes()
        for field in base["quaternion_probe"]["counts"]:
            if field == "seen":
                continue
            trace = copy.deepcopy(base)
            counts = trace["quaternion_probe"]["counts"]
            counts[field] = 1
            counts["seen"] += 1
            with self.subTest(counter=field):
                self.compare_readers(trace, route, False, "quaternion_probe_loss")

    def test_actor_and_signal_identity_mismatches(self):
        base, route = _capture_with_both_probes()
        reason = "signal_actor_identity_incomplete_or_mismatched"
        for kind in ("setup", "request", "install", "group", "dispatch", "effect"):
            for field, value in (("actor", "0x0000aaaa"), ("actor_generation", 100)):
                trace = copy.deepcopy(base)
                sample = next(
                    item
                    for item in trace["signal_probe"]["samples"]
                    if item["type"] == kind
                )
                sample[field] = value
                with self.subTest(kind=kind, field=field):
                    self.compare_readers(trace, route, False, reason)
        trace = copy.deepcopy(base)
        trace["identity"]["actor_generation"] = 100
        self.compare_readers(trace, route, False, reason)

        trace = copy.deepcopy(base)
        route_resource = copy.deepcopy(route)
        trace["filter"].update(scope="resource", actor="unbound")
        route_resource["trace_scope"] = "resource"
        for field in ("actor", "actor_vtable", "signal", "info"):
            trace["identity"][field] = "0x00000000"
        for field in (
            "actor_generation",
            "signal_groups",
            "info_rows",
            "setup_signal_index",
            "setup_info_index",
        ):
            trace["identity"][field] = 0
        trace["counts"].update(setup_calls=0, setup_accepted=0, resource_bindings=1)
        self.compare_readers(trace, route_resource, False, reason)

        trace = copy.deepcopy(base)
        selection = next(
            item
            for item in trace["signal_probe"]["samples"]
            if item["type"] == "selection"
        )
        selection["parent_event_id"] = 0
        report, _ = self.compare_readers(trace, route, False, reason)
        event = next(
            item
            for item in report["correlation"]["events"]
            if item["stream"] == "signal_selection"
        )
        self.assertNotIn("actor", event)

        for kind in ("setup", "group"):
            for field in (
                "instance",
                "instance_generation",
                "ba",
                "ba_generation",
                "signal",
                "info",
            ):
                trace = copy.deepcopy(base)
                sample = next(
                    item
                    for item in trace["signal_probe"]["samples"]
                    if item["type"] == kind
                )
                sample[field] = 100 if field.endswith("_generation") else "0x0000aaaa"
                with self.subTest(kind=kind, field=field):
                    self.compare_readers(trace, route, False, reason)
            trace = copy.deepcopy(base)
            next(
                item
                for item in trace["signal_probe"]["samples"]
                if item["type"] == kind
            )["identity_bound"] = False
            with self.subTest(kind=kind, field="identity_bound"):
                self.compare_readers(trace, route, False, reason)

        for kind in ("request", "selection", "install"):
            for field, value in (("info", "0x0000aaaa"), ("info_generation", 0)):
                trace = copy.deepcopy(base)
                sample = next(
                    item
                    for item in trace["signal_probe"]["samples"]
                    if item["type"] == kind
                )
                sample[field] = value
                with self.subTest(kind=kind, field=field):
                    self.compare_readers(trace, route, False, reason)

    def test_global_loads_do_not_claim_actor_identity(self):
        source, _ = _capture_with_both_probes()
        trace = _trace_v3()
        probe = copy.deepcopy(source["signal_probe"])
        load = next(
            sample for sample in probe["samples"] if sample["type"] == "ba_load"
        )
        load.update(event_id=9, parent_event_id=0, begin_tick=410, end_tick=411)
        probe["samples"] = [load]
        for count in probe["counts"].values():
            count.update(seen=0, recorded=0, full=0, unreadable=0, skipped=0)
        probe["counts"]["ba_load"].update(seen=1, recorded=1)
        trace["signal_probe"] = probe
        trace["counts"]["events_started"] = 9
        route = _route_v4()
        route["signal_probe"] = True
        report, _ = self.compare_readers(trace, route, True)
        event = next(
            item
            for item in report["correlation"]["events"]
            if item["stream"] == "signal_ba_load"
        )
        self.assertNotIn("actor", event)

    def test_unreadable_group_and_dispatch_block_correlation(self):
        base, route = _capture_with_both_probes()
        reason = "signal_actor_identity_incomplete_or_mismatched"
        for kind, field in (
            ("group", "group_read"),
            ("group", "time_read"),
            ("dispatch", "group_read"),
            ("dispatch", "record_read"),
        ):
            trace = copy.deepcopy(base)
            sample = next(
                item
                for item in trace["signal_probe"]["samples"]
                if item["type"] == kind
            )
            sample[field] = False
            if field == "group_read":
                sample["group_index"] = None
            if field == "time_read":
                sample["actor_time"] = sample["actor_step_field"] = None
            if kind == "dispatch":
                sample["record_read"] = sample["source_offset"] = False
                for name in (
                    "retained_index",
                    "record_kind",
                    "record_time",
                    "record_bounded",
                    "record_word_count",
                    "group_offset",
                    "table_offset",
                    "record_offset",
                ):
                    sample[name] = None
            with self.subTest(kind=kind, field=field):
                self.compare_readers(trace, route, False, reason)


if __name__ == "__main__":
    unittest.main()
