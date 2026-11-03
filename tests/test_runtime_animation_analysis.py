from __future__ import annotations

import copy
import hashlib
import io
import json
import math
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from n3_blender.package import parse_pak
from tests.fixtures import make_ba, make_pak
from tools import runtime_animation_analysis as analysis

PRIVATE = "PRIVATE_DO_NOT_EMIT"


def _encoded(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _trace() -> dict:
    counts = dict.fromkeys(analysis.COUNTERS, 0)
    counts.update(
        resource_bindings=1, queue_calls=4, evaluation_calls=4, pose_outputs=4
    )
    fingerprint, length = analysis.fingerprint(PRIVATE + ".ba")
    return {
        "schema": analysis.TRACE_SCHEMA,
        "version": 2,
        "sources": dict(analysis.SOURCES),
        "filter": {"scope": "resource", "actor": "unbound", "clip": "all"},
        "selected": True,
        "stop_reason": "shutdown",
        "identity": {
            "actor": "0x00000000",
            "actor_vtable": "0x00000000",
            "manager": "0x00001000",
            "instance_handle": 2,
            "instance": "0x00002000",
            "ba": "0x00003000",
            "ba_handle": 1,
            "signal": "0x00000000",
            "info": "0x00000000",
            "setup_signal_index": 0,
            "setup_info_index": 0,
            "clips": 1,
            "bones": 1,
            "signal_groups": 0,
            "info_rows": 0,
            "name_length": length,
            "name_fnv1a64": fingerprint,
        },
        "counts": counts,
        "controller": [],
        "queue": [
            {"caller": "0x8217ad4c", "clip": 0, "frame": value}
            for value in (0, 1, 3.5, 7)
        ],
        "evaluation": [
            {
                "caller": "0x8229ea98",
                "clip": 0,
                "time": value,
                "queue_count": 1,
                "pose_outputs": 1,
                "invalid_outputs": 0,
            }
            for value in (1, 3.5, 7, 8)
        ],
    }


def _route(rate: int = 30) -> dict:
    return {
        "schema": analysis.ROUTE_SCHEMA,
        "version": 3,
        "process_id": 1234,
        "enabled": True,
        "trace_scope": "resource",
        "frame_rate_target": rate,
        "audio_backend": "dummy",
        "maximum_seconds": 120,
        "elapsed_seconds": 112.5,
        "input_pairs_posted": 4,
        "foreground_observed": True,
        "foreground_requests": 1,
        "window_observed": True,
        "input_idle_observed": True,
        "close_requested": True,
        "forced_stop": False,
        "exit_code": 0,
        "capture_exists": True,
    }


def _trace_v3() -> dict:
    trace = _trace()
    trace.update(version=3, sources=dict(analysis.SOURCES_V3),
                 clock={"kind": "performance_counter", "frequency": 10_000_000})
    trace["identity"].update(
        actor_generation=0, instance_generation=2, ba_generation=3,
        source={"status": "unavailable", "archive_generation": 0, "archive_slot": None,
                "archive_content_sha256": None, "member_sha256": None,
                "member_index": None, "archive_size": 0, "member_size": 0},
    )
    trace["counts"].update({name: 0 for name in analysis.COUNTERS_V3 - analysis.COUNTERS})
    trace["counts"]["events_started"] = 8
    for index, (queue, evaluation) in enumerate(zip(trace["queue"], trace["evaluation"])):
        base = index * 100
        queue.update(event_id=index * 2 + 1, parent_event_id=0,
                     begin_tick=base + 10, end_tick=base + 90)
        evaluation.update(event_id=index * 2 + 2, parent_event_id=index * 2 + 1,
                          begin_tick=base + 20, end_tick=base + 80)
    return trace


def _route_v4(rate: int = 0) -> dict:
    route = _route(rate)
    route.update(version=4, clock_mode="original" if rate == 0 else "presentation_target")
    return route


def _cases(cases: list[dict], provenance: str = "synthetic") -> bytes:
    return _encoded(
        {
            "schema": analysis.CASE_SCHEMA,
            "version": 1,
            "provenance": provenance,
            "cases": cases,
        }
    )


def _vector_case(**changes) -> dict:
    case = {
        "kind": "vector",
        "channel": "translation",
        "left_time": 0,
        "right_time": 4,
        "sample_time": 1,
        "left": [0, 2, 4],
        "right": [8, 6, 0],
        "observed": [2, 3, 3],
    }
    case.update(changes)
    return case


def _quaternion_case(**changes) -> dict:
    case = {
        "kind": "quaternion",
        "comparison": "signed",
        "left_time": 0,
        "right_time": 4,
        "sample_time": 1,
        "left": [0, 0, 0, 1],
        "right": [0, 0, -0.8, -0.6],
        "observed": [0, 0, 0.2, 0.9],
    }
    case.update(changes)
    return case


def _repeated_case(**changes) -> dict:
    case = {
        "kind": "repeated_key",
        "channel": "translation",
        "comparison": "component",
        "frame": 1,
        "sample_time": 1,
        "keys": [[1, 2, 3], [4, 5, 6]],
        "observed": [4, 5, 6],
    }
    case.update(changes)
    return case


def _fps_case(**changes) -> dict:
    case = {
        "kind": "fps",
        "simulation_seconds": 0.025,
        "frame_delta": 0.75,
        "speed_multiplier": 1,
        "same_clip": True,
        "unwrapped": True,
        "no_pause_or_transition": True,
    }
    case.update(changes)
    return case


def _boundary_case(**changes) -> dict:
    case = {
        "kind": "frame_count",
        "frame_count": 8,
        "before_time": 7,
        "after_time": 8,
        "before_clip": 0,
        "after_clip": 0,
        "observed_event": "completed",
        "predictions": {
            "sample_count": "completed",
            "exclusive_end": "completed",
            "inclusive_end": "active",
        },
    }
    case.update(changes)
    return case


class TraceAnalysisTests(unittest.TestCase):
    def test_host_clock_timing_compares_rates_without_claiming_source_fps(self) -> None:
        trace = _trace_v3()
        trace["clock"]["frequency"] = 1000
        for index, (queue, evaluation) in enumerate(zip(trace["queue"], trace["evaluation"])):
            base = index * 40
            queue.update(begin_tick=base + 1, end_tick=base + 30)
            evaluation.update(time=index, begin_tick=base + 5, end_tick=base + 25)
        summary = analysis.analyze_run(_encoded(trace), _encoded(_route_v4()), sibling_paths_checked=True)
        timing = summary["host_clock_timing"]
        self.assertEqual(timing["observed_pairs"], 3)
        self.assertEqual(timing["clock"], "host_performance_counter_not_simulation_time")
        self.assertEqual(timing["candidates"]["25"]["maximum_frame_residual"], 0)
        self.assertAlmostEqual(timing["candidates"]["30"]["median_frame_residual"], 0.2)
        self.assertEqual(timing["discriminating_pairs"]["25_vs_30"], 3)
        self.assertTrue(timing["correlation_eligible"])
        self.assertIn("unknown", timing["conclusion"])
        altered = copy.deepcopy(trace)
        altered["evaluation"][1]["caller"] = "0x11111111"
        altered["evaluation"][3]["time"] = 0
        comparison = analysis._analyze_host_clock_timing(altered, False)
        self.assertEqual(comparison["observed_pairs"], 0)
        self.assertEqual(comparison["skipped_pairs"]["clip_or_caller_changed"], 2)
        self.assertEqual(comparison["skipped_pairs"]["frame_reversal"], 1)
        self.assertFalse(comparison["correlation_eligible"])

    def test_quaternion_probe_is_correlated_bounded_and_sanitized(self) -> None:
        trace = _trace_v3()
        trace["evaluation"][0]["time"] = 0.25
        trace["counts"]["events_started"] = 9
        trace["quaternion_probe"] = {
            "version": 1, "helper": "0x8229ca98",
            "component_order": "guest_vmx_lanes_0_to_3",
            "capacity": 128, "per_evaluation_capacity": 8,
            "counts": {"seen": 1, "invalid_context": 0, "invalid_input": 0,
                       "invalid_output": 0, "per_evaluation_full": 0,
                       "total_full": 0, "parent_dropped": 0},
            "samples": [{
                "caller": "0x8229a214", "bone": 0, "factor": 0.25,
                "left": [1, 0, 0, 0], "right": [0, 1, 0, 0],
                "result": [0.75, 0.25, 0, 0], "event_id": 9,
                "parent_event_id": 2, "begin_tick": 30, "end_tick": 40,
            }],
        }
        route = _route_v4()
        route["quaternion_probe"] = True
        summary = analysis.analyze_run(_encoded(trace), _encoded(route), sibling_paths_checked=True)
        site = summary["quaternion_probe"]["sites"]["0x8229a214"]
        self.assertEqual(site["quarter_evaluation_inputs"], 1)
        self.assertEqual(site["candidates"]["linear_raw_preserve_sign_preserved"]
                         ["maximum_component_residual"], 0)
        self.assertGreater(site["candidates"]["linear_normalized_preserve_sign_preserved"]
                           ["maximum_component_residual"], 0)
        self.assertEqual(summary["recorded_cross_stream_sequence_ids"], 9)
        self.assertNotIn('"left"', json.dumps(summary))
        self.assertNotIn('"result"', json.dumps(summary))
        mutations = (
            lambda t: t["quaternion_probe"]["counts"].update(seen=2),
            lambda t: t["quaternion_probe"]["samples"][0].update(parent_event_id=7),
            lambda t: t["quaternion_probe"]["samples"][0].update(bone=1),
            lambda t: t["quaternion_probe"]["samples"][0].update(caller="0xdeadbeef"),
            lambda t: t["quaternion_probe"]["samples"][0].update(end_tick=81),
            lambda t: t["quaternion_probe"]["samples"][0].update(left=[1, 2, 3]),
        )
        for mutate in mutations:
            broken = copy.deepcopy(trace)
            mutate(broken)
            with self.subTest(mutation=mutate), self.assertRaises(analysis.AnalysisError):
                analysis.parse_trace(_encoded(broken))
        route.pop("quaternion_probe")
        mismatch = analysis.analyze_run(_encoded(trace), _encoded(route), sibling_paths_checked=True)
        self.assertIn("quaternion_opt_in_mismatch", mismatch["exclusion_reasons"])

    def test_legacy_source_label_and_dispatch_extension(self) -> None:
        trace = _trace_v3()
        trace["sources"] = dict(analysis.SOURCES_V3_LEGACY)
        self.assertEqual(analysis.parse_trace(_encoded(trace)), trace)
        trace["dispatch"] = {
            "version": 1, "resource_hook": "0x8217ad08",
            "setup_wrapper_calls": dict.fromkeys(analysis.DISPATCH_WRAPPERS, 0),
            "resource_calls": 5, "flag_zero": 1, "handle_minus_one": 1,
            "eligible": 3, "unreadable": 0,
            "setup_rejections": {
                "scope_skipped": 0, "filter_mismatch": 0, "vtable_unreadable": 0,
                "vtable_unsupported": 0, "input_invalid": 0, "candidates": 0,
                "post_identity_failed": 0, "other_after_selection": 0, "repeat_selected": 0,
            },
            "setup_vtables": {
                "capacity": 16, "full": 0, "zero": 0, "getter_unreadable": 0, "entries": [],
            },
        }
        self.assertEqual(analysis.parse_trace(_encoded(trace))["dispatch"]["eligible"], 3)
        trace["counts"]["setup_calls"] = 2
        trace["dispatch"]["setup_rejections"]["vtable_unsupported"] = 2
        entry = {"vtable": "0xdeadbeef", "getter": "0xcafef00d", "calls": 2}
        trace["dispatch"]["setup_vtables"]["entries"] = [entry]
        summary = analysis.analyze_run(_encoded(trace), _encoded(_route_v4()), sibling_paths_checked=True)
        self.assertEqual(summary["dispatch"]["setup_vtables"]["recorded_calls"], 2)
        self.assertNotIn("0xdeadbeef", json.dumps(summary))
        broken = copy.deepcopy(trace)
        broken["dispatch"]["setup_vtables"]["entries"] = [entry, entry]
        with self.assertRaises(analysis.AnalysisError):
            analysis.parse_trace(_encoded(broken))
        broken = copy.deepcopy(trace)
        broken["dispatch"]["setup_vtables"]["full"] = 1
        with self.assertRaises(analysis.AnalysisError):
            analysis.parse_trace(_encoded(broken))
        trace["dispatch"]["eligible"] = 4
        with self.assertRaises(analysis.AnalysisError):
            analysis.parse_trace(_encoded(trace))

    def test_v3_correlates_nested_events_without_claiming_simulation_time(self) -> None:
        summary = analysis.analyze_run(
            _encoded(_trace_v3()), _encoded(_route_v4()), sibling_paths_checked=True
        )
        self.assertTrue(summary["route_observation_eligible"])
        self.assertTrue(summary["correlation"]["eligible"])
        self.assertEqual(summary["correlation"]["nested_events"], 4)
        self.assertEqual(summary["recorded_cross_stream_sequence_ids"], 8)
        events = summary["correlation"]["events"]
        self.assertEqual([event["event_id"] for event in events], list(range(1, 9)))
        self.assertEqual((events[1]["stream"], events[1]["parent_event_id"],
                          events[1]["begin_tick"], events[1]["end_tick"]),
                         ("evaluation", 1, 20, 80))
        self.assertEqual(summary["correlation"]["clock"]["interpretation"],
                         "host_ticks_not_simulation_time")
        self.assertEqual(summary["route"]["clock_mode"], "original")
        self.assertEqual(summary["route"]["frame_rate_target"], 0)
        self.assertEqual(summary["recorded_wall_or_simulation_timestamps"], 0)
        self.assertNotIn(PRIVATE, json.dumps(summary))

    def test_v3_rejects_malformed_generations_events_and_loss(self) -> None:
        mutations = (
            lambda t: t.update(stop_reason="none"),
            lambda t: t["identity"].update(instance_generation=3),
            lambda t: t["identity"].update(actor_generation=7),
            lambda t: t["identity"]["source"].update(archive_size=1),
            lambda t: t["identity"]["source"].update(archive_slot=0),
            lambda t: t["identity"]["source"].update(status="resolved"),
            lambda t: t["clock"].update(frequency=0),
            lambda t: t["queue"][1].update(event_id=1),
            lambda t: t["evaluation"][0].update(parent_event_id=0, begin_tick=81, end_tick=80),
            lambda t: t["evaluation"][0].update(begin_tick=9),
            lambda t: t["evaluation"][1].update(parent_event_id=2),
            lambda t: t["counts"].update(events_started=9),
            lambda t: t["counts"].update(events_abandoned=1),
            lambda t: t["counts"].update(queue_full=1),
            lambda t: t["counts"].update(counter_saturated=2),
            lambda t: t["counts"].update(events_started=1 << 64),
            lambda t: t["queue"][0].update(event_id=True),
        )
        for mutate in mutations:
            trace = _trace_v3()
            mutate(trace)
            with self.subTest(mutation=mutate), self.assertRaises(analysis.AnalysisError):
                analysis.parse_trace(_encoded(trace))
        route = _route_v4()
        route["clock_mode"] = "presentation_target"
        with self.assertRaises(analysis.AnalysisError):
            analysis.parse_route(_encoded(route))

    def test_v3_loss_and_legacy_route_are_ineligible_for_correlation(self) -> None:
        trace = _trace_v3()
        trace["queue"].pop(0)
        trace["counts"].update(queue_full=1, events_abandoned=1)
        summary = analysis.analyze_run(_encoded(trace), _encoded(_route_v4()),
                                       sibling_paths_checked=True)
        self.assertFalse(summary["correlation"]["eligible"])
        self.assertIn("event_or_identity_loss", summary["correlation"]["exclusion_reasons"])
        trace = _trace_v3()
        trace["queue"] = trace["queue"][2:]
        trace["counts"].update(queue_full=2, events_abandoned=2)
        analysis.parse_trace(_encoded(trace))
        trace["counts"].update(events_started=7, queue_full=1, events_abandoned=1)
        with self.assertRaises(analysis.AnalysisError):
            analysis.parse_trace(_encoded(trace))
        legacy_route = analysis.analyze_run(_encoded(_trace_v3()), _encoded(_route()),
                                            sibling_paths_checked=True)
        self.assertFalse(legacy_route["correlation"]["eligible"])
        self.assertIn("route_clock_mode_not_recorded", legacy_route["correlation"]["exclusion_reasons"])
        legacy_trace = analysis.analyze_run(_encoded(_trace()), _encoded(_route()),
                                            sibling_paths_checked=True)
        self.assertIsNone(legacy_trace["correlation"]["events"])
        self.assertIn("legacy_trace_has_no_shared_event_ids",
                      legacy_trace["correlation"]["exclusion_reasons"])

    def test_v3_matches_decompressed_archive_and_exact_member_index(self) -> None:
        ba = make_ba(frame_counts=(8,))
        archive = parse_pak(make_pak((("other.bin", b"synthetic"), (PRIVATE + ".ba", ba))))
        trace = _trace_v3()
        trace["identity"]["source"] = {
            "status": "resolved", "archive_generation": 1, "archive_slot": 3,
            "archive_content_sha256": archive.decompressed_sha256,
            "member_sha256": hashlib.sha256(ba).hexdigest(),
            "member_index": 1, "archive_size": archive.decompressed_size, "member_size": len(ba),
        }
        trace = analysis.parse_trace(_encoded(trace))
        report = analysis.analyze_archive_candidates(trace, archive)
        self.assertEqual(report["binding"], "resolver_observed_and_content_matched")
        self.assertEqual(report["resolver_member_index"], 1)
        self.assertEqual(report["resolver_archive_slot"], 3)
        with_probe = copy.deepcopy(trace)
        with_probe["evaluation"][0]["time"] = 1.75
        with_probe["counts"]["events_started"] = 9
        with_probe["quaternion_probe"] = {
            "version": 1, "helper": "0x8229ca98",
            "component_order": "guest_vmx_lanes_0_to_3",
            "capacity": 128, "per_evaluation_capacity": 8,
            "counts": {"seen": 1, "invalid_context": 0, "invalid_input": 0,
                       "invalid_output": 0, "per_evaluation_full": 0,
                       "total_full": 0, "parent_dropped": 0},
            "samples": [{
                "caller": "0x8229a214", "bone": 0, "factor": 0.25,
                "left": [0, 0, 0, 1], "right": [0, 0, 0, 1],
                "result": [0, 0, 0, 1], "event_id": 9,
                "parent_event_id": 2, "begin_tick": 30, "end_tick": 40,
            }],
        }
        linked = analysis.analyze_archive_candidates(
            analysis.parse_trace(_encoded(with_probe)), archive)["source_quaternion_correlations"]
        self.assertEqual(linked["counts"]["both_inputs_signed_matched"], 1)
        self.assertEqual(linked["counts"]["factor_and_bracket_consistent"], 1)
        self.assertEqual(linked["maximum_best_factor_residual"], 0)
        self.assertNotIn('"left"', json.dumps(linked))
        invalid_slot = copy.deepcopy(trace)
        invalid_slot["identity"]["source"]["archive_slot"] = 64
        with self.assertRaises(analysis.AnalysisError):
            analysis.parse_trace(_encoded(invalid_slot))
        self.assertNotIn(PRIVATE, json.dumps(report))
        wrong_index = copy.deepcopy(trace)
        wrong_index["identity"]["source"]["member_index"] = 0
        with self.assertRaises(analysis.AnalysisError):
            analysis.analyze_archive_candidates(wrong_index, archive)
        other = parse_pak(make_pak(((PRIVATE + ".ba", ba),)))
        self.assertEqual(analysis.analyze_archive_candidates(trace, other)["resolver_comparison"],
                         "archive_content_hash_mismatch")
        duplicates = parse_pak(make_pak(((PRIVATE + ".ba", ba), (PRIVATE.lower() + ".BA", ba))))
        duplicated = copy.deepcopy(trace)
        duplicated["identity"]["source"].update(
            archive_content_sha256=duplicates.decompressed_sha256,
            archive_size=duplicates.decompressed_size, member_index=1,
        )
        with self.assertRaises(analysis.AnalysisError):
            analysis.analyze_archive_candidates(duplicated, duplicates)

    def test_summary_separates_streams_and_presentation_clock(self) -> None:
        trace = _trace()
        trace["counts"]["queue_full"] = 9
        summary = analysis.analyze_run(
            _encoded(trace), _encoded(_route(40)), sibling_paths_checked=True
        )

        self.assertTrue(summary["route_observation_eligible"])
        self.assertEqual(summary["route"]["frame_rate_target"], 40)
        self.assertEqual(
            summary["interpretation"], "presentation_target_is_not_source_fps"
        )
        self.assertEqual(summary["streams"]["queue"]["integer_inputs"], 3)
        self.assertEqual(summary["streams"]["queue"]["subframe_inputs"], 1)
        self.assertEqual(summary["streams"]["evaluation"]["integer_inputs"], 3)
        self.assertEqual(summary["recorded_cross_stream_sequence_ids"], 0)
        self.assertEqual(summary["recorded_pose_values"], 0)
        self.assertEqual(summary["recorded_wall_or_simulation_timestamps"], 0)
        self.assertEqual(summary["stream_completeness"]["queue"], "capacity_drops")
        self.assertEqual(
            summary["stream_completeness"]["evaluation"], "not_established"
        )
        self.assertNotIn(PRIVATE, json.dumps(summary))

    def test_original_target_zero_is_supported_not_interpreted_as_source_rate(
        self,
    ) -> None:
        summary = analysis.analyze_run(
            _encoded(_trace()), _encoded(_route(0)), sibling_paths_checked=True
        )
        self.assertEqual(summary["route"]["frame_rate_target"], 0)
        self.assertTrue(summary["route_observation_eligible"])
        self.assertNotIn("source_fps", summary)

    def test_in_memory_trace_and_route_are_not_assumed_to_be_paired(self) -> None:
        summary = analysis.analyze_run(_encoded(_trace()), _encoded(_route()))
        self.assertFalse(summary["route_observation_eligible"])
        self.assertEqual(summary["route_pairing"], "not_verified")
        self.assertIn("route_pairing_not_verified", summary["exclusion_reasons"])

    def test_actor_binding_and_controller_sample_do_not_supply_a_clock(self) -> None:
        trace = _trace()
        trace["filter"] = {"scope": "actor", "actor": "first", "clip": "all"}
        trace["identity"].update(
            actor="0x00004000",
            actor_vtable="0x82040170",
            signal="0x00005000",
            info="0x00006000",
            signal_groups=1,
            info_rows=1,
        )
        trace["counts"].update(
            setup_calls=1, setup_accepted=1, resource_bindings=0, controller_calls=1
        )
        trace["controller"] = [
            {
                "caller": "0x82094b60",
                "before_clip": 0,
                "after_clip": 0,
                "before_time": 1.25,
                "after_time": 1.75,
                "step": 0.5,
            }
        ]
        route = _route()
        route["trace_scope"] = "actor"
        summary = analysis.analyze_run(
            _encoded(trace), _encoded(route), sibling_paths_checked=True
        )
        self.assertTrue(summary["route_observation_eligible"])
        self.assertEqual(summary["streams"]["controller_before"]["subframe_inputs"], 1)
        self.assertEqual(summary["recorded_wall_or_simulation_timestamps"], 0)
        self.assertEqual(summary["recorded_cross_stream_sequence_ids"], 0)

        trace["filter"]["actor"] = "0x00007000"
        with self.assertRaises(analysis.AnalysisError):
            analysis.parse_trace(_encoded(trace))

    def test_unreliable_routes_and_capture_stops_are_excluded(self) -> None:
        for mutation, reason in (
            (
                lambda route: route.update(forced_stop=True),
                "ungraceful_or_unsuccessful_exit",
            ),
            (
                lambda route: route.update(exit_code=-1),
                "ungraceful_or_unsuccessful_exit",
            ),
            (
                lambda route: route.update(window_observed=False),
                "window_or_input_idle_not_observed",
            ),
            (
                lambda route: route.update(foreground_observed=False),
                "input_without_foreground_evidence",
            ),
            (lambda route: route.update(trace_scope="actor"), "scope_mismatch"),
        ):
            route = _route()
            mutation(route)
            with self.subTest(reason=reason):
                summary = analysis.analyze_run(
                    _encoded(_trace()), _encoded(route), sibling_paths_checked=True
                )
                self.assertFalse(summary["route_observation_eligible"])
                self.assertIn(reason, summary["exclusion_reasons"])
        trace = _trace()
        trace["stop_reason"] = "invalid_mapping"
        trace["counts"]["lock_dropped"] = 1
        summary = analysis.analyze_run(
            _encoded(trace), _encoded(_route()), sibling_paths_checked=True
        )
        self.assertIn("probe_stopped_before_shutdown", summary["exclusion_reasons"])
        self.assertIn(
            "invalid_concurrent_dropped_or_inflight", summary["exclusion_reasons"]
        )

    def test_unselected_trace_is_diagnostic_not_a_resource_identity(self) -> None:
        trace = _trace()
        trace["selected"] = False
        for name in (
            "actor",
            "actor_vtable",
            "manager",
            "instance",
            "ba",
            "signal",
            "info",
        ):
            trace["identity"][name] = "0x00000000"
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
        ):
            trace["identity"][name] = 0
        trace["identity"]["name_fnv1a64"] = "0x0000000000000000"
        trace["counts"] = dict.fromkeys(analysis.COUNTERS, 0)
        trace["queue"] = []
        trace["evaluation"] = []
        summary = analysis.analyze_run(
            _encoded(trace), _encoded(_route()), sibling_paths_checked=True
        )
        self.assertFalse(summary["route_observation_eligible"])
        self.assertIn("no_validated_selection", summary["exclusion_reasons"])
        self.assertIn("no_samples", summary["exclusion_reasons"])
        self.assertEqual(summary["streams"]["queue"]["count"], 0)

    def test_invalid_or_untrusted_trace_fields_are_rejected(self) -> None:
        mutations = (
            lambda t: t.update(version=True),
            lambda t: t.update(host_path=PRIVATE),
            lambda t: t.update(stop_reason=[]),
            lambda t: t["identity"].update(actor="0x00000001"),
            lambda t: t["identity"].update(name_fnv1a64=PRIVATE),
            lambda t: t["counts"].update(queue_calls=3),
            lambda t: t["counts"].update(queue_full=True),
            lambda t: t["filter"].update(clip=1),
            lambda t: t["queue"][0].update(frame=float("nan")),
            lambda t: t["evaluation"][0].update(queue_count=6),
            lambda t: t["evaluation"][0].update(caller=PRIVATE),
            lambda t: t.update(queue=t["queue"] * 17),
        )
        for mutate in mutations:
            trace = copy.deepcopy(_trace())
            mutate(trace)
            raw = json.dumps(trace, allow_nan=True).encode()
            with (
                self.subTest(mutation=mutate),
                self.assertRaises(analysis.AnalysisError),
            ):
                analysis.parse_trace(raw)
        with self.assertRaises(analysis.AnalysisError):
            analysis.parse_trace(b'{"schema":"one","schema":"two"}')
        with self.assertRaises(analysis.AnalysisError):
            analysis.parse_trace(b" " * (analysis.MAX_TRACE + 1))

    def test_candidate_archive_reports_only_hashes_and_structural_coverage(
        self,
    ) -> None:
        ba = make_ba(
            frame_counts=(8,),
            rotation_frames=(0, 1, 1, 7),
            scale_frames=(0, 1, 1, 7),
        )
        archive = parse_pak(
            make_pak(((PRIVATE + ".ba", ba), ("other.bin", b"synthetic")))
        )
        report = analysis.analyze_archive_candidates(
            analysis.parse_trace(_encoded(_trace())), archive
        )

        self.assertEqual(report["matching_members"], 1)
        self.assertEqual(
            report["binding"], "candidate_fingerprint_and_counts_not_resolver_proof"
        )
        candidate = report["candidates"][0]
        self.assertEqual(candidate["member_sha256"], hashlib.sha256(ba).hexdigest())
        clip = candidate["sampled_clips"][0]
        self.assertEqual(clip["source_frame_count"], 8)
        self.assertEqual(clip["channels"]["rotation"]["adjacent_repeated_keys"], 1)
        self.assertEqual(clip["channels"]["scale"]["adjacent_repeated_keys"], 1)
        self.assertEqual(
            clip["input_coverage"]["queue"]["at_any_repeated_key_frame"], 1
        )
        self.assertEqual(clip["input_coverage"]["evaluation"]["at_count_minus_one"], 1)
        self.assertEqual(clip["input_coverage"]["evaluation"]["at_count"], 1)
        self.assertNotIn(PRIVATE, json.dumps(report))

    def test_candidate_metadata_mismatch_cannot_claim_binding(self) -> None:
        archive = parse_pak(make_pak(((PRIVATE + ".ba", make_ba()),)))
        trace = analysis.parse_trace(_encoded(_trace()))
        trace["identity"]["bones"] = 2
        report = analysis.analyze_archive_candidates(trace, archive)
        self.assertEqual(report["matching_members"], 1)
        self.assertEqual(report["rejected_distinct_payloads"], 1)
        self.assertEqual(report["candidates"], [])

    def test_command_emits_no_names_or_paths_and_requires_sibling_files(self) -> None:
        base = Path(PRIVATE)
        trace = base / "user" / "animation-trace-v2.json"
        route = base / "route.json"
        output, errors = io.StringIO(), io.StringIO()
        with (
            patch.object(
                analysis,
                "_read_bounded",
                side_effect=[_encoded(_trace()), _encoded(_route())],
            ),
            redirect_stdout(output),
            redirect_stderr(errors),
        ):
            self.assertEqual(analysis.main(["--run", str(trace), str(route)]), 0)
        report = json.loads(output.getvalue())
        self.assertEqual(
            report["runtime_evaluator_rules"], "unknown_without_linked_direct_outputs"
        )
        self.assertEqual(
            report["runs"][0]["route_pairing"], "sibling_files_only_not_cryptographic"
        )
        self.assertNotIn(PRIVATE, output.getvalue() + errors.getvalue())
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(
                analysis.main(
                    ["--run", str(trace), str(base / "other" / "route.json")]
                ),
                2,
            )


class HypothesisComparisonTests(unittest.TestCase):
    def test_translation_and_scale_models_can_be_discriminated_only_by_input_cases(
        self,
    ) -> None:
        scale = _vector_case(channel="scale")
        report = analysis.analyze_cases(_cases([_vector_case(), scale]))
        for channel in ("translation", "scale"):
            group = report["groups"][f"vector_{channel}"]
            self.assertEqual(group["unique_among_defined_candidates"], "linear")
            self.assertEqual(
                group["candidates"]["linear"]["maximum_max_component_residual"], 0
            )
            self.assertEqual(group["candidates"]["hold_left"]["mismatched"], 1)
        self.assertEqual(report["evidence"], "candidate_comparison_not_runtime_proof")
        self.assertEqual(report["provenance"], "synthetic")

    def test_equal_or_endpoint_predictions_remain_ambiguous(self) -> None:
        report = analysis.analyze_cases(
            _cases([_vector_case(sample_time=0, observed=[0, 2, 4])])
        )
        group = report["groups"]["vector_translation"]
        self.assertEqual(
            group["compatible_with_all_cases"], ["hold_left", "hold_right", "linear"]
        )
        self.assertIsNone(group["unique_among_defined_candidates"])

    def test_quaternion_shortest_normalization_and_sign_are_separate(self) -> None:
        report = analysis.analyze_cases(_cases([_quaternion_case()]))
        group = report["groups"]["quaternion_signed"]
        candidates = group["candidates"]
        self.assertEqual(candidates["linear_raw_shortest_sign_preserved"]["matched"], 1)
        self.assertEqual(
            candidates["linear_raw_preserve_sign_preserved"]["mismatched"], 1
        )
        self.assertEqual(
            candidates["linear_normalized_shortest_sign_preserved"]["mismatched"], 1
        )
        self.assertIsNone(group["unique_among_defined_candidates"])

    def test_slerp_and_nlerp_differ_at_noncentral_subframe(self) -> None:
        right = [0, 0, math.sin(math.pi / 3), math.cos(math.pi / 3)]
        observed = [0, 0, math.sin(math.pi / 12), math.cos(math.pi / 12)]
        case = _quaternion_case(right=right, observed=observed)
        group = analysis.analyze_cases(_cases([case]))["groups"]["quaternion_signed"]
        self.assertEqual(
            group["candidates"]["slerp_unit_inputs_preserve_sign_preserved"]["matched"],
            1,
        )
        self.assertEqual(
            group["candidates"]["linear_normalized_preserve_sign_preserved"][
                "mismatched"
            ],
            1,
        )
        self.assertIsNone(group["unique_among_defined_candidates"])

    def test_matrix_orientations_cannot_prove_quaternion_sign(self) -> None:
        case = _quaternion_case(comparison="orientation", observed=[0, 0, -0.2, -0.9])
        group = analysis.analyze_cases(_cases([case]))["groups"][
            "quaternion_orientation"
        ]
        candidates = group["candidates"]
        self.assertEqual(candidates["linear_raw_shortest_sign_preserved"]["matched"], 1)
        self.assertEqual(candidates["linear_raw_shortest_w_nonnegative"]["matched"], 1)
        self.assertIsNone(group["unique_among_defined_candidates"])

    def test_antipodal_or_zero_length_is_unavailable_not_an_automatic_fallback(
        self,
    ) -> None:
        case = _quaternion_case(
            right=[0, 0, 0, -1], sample_time=2, observed=[0, 0, 0, 1]
        )
        group = analysis.analyze_cases(_cases([case]))["groups"]["quaternion_signed"]
        candidates = group["candidates"]
        self.assertEqual(
            candidates["slerp_unit_inputs_preserve_sign_preserved"]["unavailable"], 1
        )
        self.assertEqual(
            candidates["linear_normalized_preserve_sign_preserved"]["unavailable"], 1
        )
        self.assertEqual(
            candidates["linear_normalized_shortest_sign_preserved"]["matched"], 1
        )
        self.assertIsNone(group["unique_among_defined_candidates"])
        zero = _quaternion_case(comparison="orientation", observed=[0, 0, 0, 0])
        group = analysis.analyze_cases(_cases([zero]))["groups"][
            "quaternion_orientation"
        ]
        self.assertTrue(
            all(v["unavailable"] == 1 for v in group["candidates"].values())
        )

    def test_repeated_key_order_and_indistinguishable_values(self) -> None:
        report = analysis.analyze_cases(_cases([_repeated_case()]))
        group = report["groups"]["repeated_translation_component"]
        self.assertEqual(group["unique_among_defined_candidates"], "last_in_file")
        identical = _repeated_case(keys=[[1, 2, 3], [1, 2, 3]], observed=[1, 2, 3])
        group = analysis.analyze_cases(_cases([identical]))["groups"][
            "repeated_translation_component"
        ]
        self.assertIsNone(group["unique_among_defined_candidates"])
        self.assertEqual(
            group["compatible_with_all_cases"], ["first_in_file", "last_in_file"]
        )

    def test_source_rate_uses_measured_simulation_interval_not_presentation_target(
        self,
    ) -> None:
        report = analysis.analyze_cases(
            _cases([_fps_case()], provenance="unverified_observation")
        )
        group = report["groups"]["source_fps"]
        self.assertEqual(group["unique_among_defined_candidates"], "30")
        self.assertEqual(report["provenance_verification"], "not_performed")
        self.assertEqual(report["evidence"], "candidate_comparison_not_runtime_proof")
        for change in (
            {"unwrapped": False},
            {"same_clip": False},
            {"simulation_seconds": 0},
        ):
            with self.subTest(change=change), self.assertRaises(analysis.AnalysisError):
                analysis.analyze_cases(_cases([_fps_case(**change)]))

    def test_frame_count_models_remain_tied_and_predictions_are_explicit(self) -> None:
        report = analysis.analyze_cases(_cases([_boundary_case()]))
        group = report["groups"]["frame_count"]
        self.assertEqual(
            group["compatible_with_all_cases"], ["exclusive_end", "sample_count"]
        )
        self.assertIsNone(group["unique_among_defined_candidates"])
        self.assertEqual(
            report["event_predictions"],
            "externally_supplied_not_derived_from_frame_count",
        )
        unknown = _boundary_case(observed_event="unknown")
        group = analysis.analyze_cases(_cases([unknown]))["groups"]["frame_count"]
        self.assertEqual(group["compatible_with_all_cases"], [])
        self.assertTrue(
            all(value["unavailable"] == 1 for value in group["candidates"].values())
        )

    def test_rejects_malformed_cases_and_never_promotes_declared_runtime(self) -> None:
        cases = (
            _vector_case(right_time=0),
            _vector_case(observed=[float("inf"), 0, 0]),
            _repeated_case(sample_time=2),
            _repeated_case(keys=[[1, 2, 3]]),
            _quaternion_case(comparison="host_path"),
            _boundary_case(predictions={"sample_count": "completed"}),
        )
        for case in cases:
            with (
                self.subTest(case=case),
                self.assertRaises((analysis.AnalysisError, ValueError)),
            ):
                analysis.analyze_cases(_cases([case]))
        with self.assertRaises(analysis.AnalysisError):
            analysis.analyze_cases(
                _cases([_vector_case()], provenance="runtime_verified")
            )
        with self.assertRaises(analysis.AnalysisError):
            analysis.analyze_cases(b'{"schema":NaN}')


if __name__ == "__main__":
    unittest.main()
