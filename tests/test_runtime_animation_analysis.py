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
