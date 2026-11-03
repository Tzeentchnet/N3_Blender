from __future__ import annotations

from dataclasses import replace
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import unittest
import uuid

from n3_blender.animation import AnimationClip, AnimationKey, BoneTrack, parse_character_ba
from tests.fixtures import make_ba, make_pak
from tools import root_motion_report as report


ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "tools" / "root_motion_report.py"
PRIVATE = "PRIVATE_DO_NOT_EMIT"
IDENTITY = (
    (1.0, 0.0, 0.0, 0.0),
    (0.0, 1.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
)
R90 = (
    (0.0, 1.0, 0.0, 0.0),
    (-1.0, 0.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
)
R180 = (
    (-1.0, 0.0, 0.0, 0.0),
    (0.0, -1.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
)
R270 = (
    (0.0, -1.0, 0.0, 0.0),
    (1.0, 0.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
)


def translation(x: float, y: float = 0.0, z: float = 0.0):
    return (IDENTITY[0], IDENTITY[1], IDENTITY[2], (x, y, z, 1.0))


def with_translation(rotation, x: float, y: float, z: float = 0.0):
    return (*rotation[:3], (x, y, z, 1.0))


def bone(index: int, parent: int | None):
    return SimpleNamespace(
        index=index,
        parent_index=parent,
        default_translation=(0.0, 0.0, 0.0),
        default_rotation_xyzw=(0.0, 0.0, 0.0, 1.0),
        default_scale=(1.0, 1.0, 1.0),
        name=PRIVATE,
    )


def hypothetical(
    source=IDENTITY, reference=IDENTITY, endpoint=IDENTITY, parent=IDENTITY,
    actor=IDENTITY, child=IDENTITY, loops=0,
):
    return report.predict_hypotheses(
        source_root=source,
        reference_root=reference,
        endpoint_root=endpoint,
        intervening_parent=parent,
        actor_base=actor,
        child_local=child,
        completed_loops=loops,
    )


class RootInventoryTests(unittest.TestCase):
    def test_multiple_parentless_tracks_repeat_and_endpoint_evidence(self) -> None:
        q = math.sqrt(0.5)
        first = BoneTrack(
            0,
            (
                AnimationKey(0, (0.0, 0.0, 0.0)),
                AnimationKey(1, (1.0, 0.0, 0.0)),
                AnimationKey(1, (3.0, 0.0, 0.0)),
                AnimationKey(2, (4.0, 0.0, 0.0)),
            ),
            (
                AnimationKey(0, (0.0, 0.0, 0.0, 1.0)),
                AnimationKey(0, (0.0, 0.0, 0.0, -1.0)),
                AnimationKey(2, (0.0, 0.0, q, q)),
            ),
            (),
        )
        child = BoneTrack(
            1, (AnimationKey(0, (999.0, 999.0, 999.0)),), (), ()
        )
        second = BoneTrack(
            2,
            (AnimationKey(1, (8.0, 0.0, 0.0)),),
            (AnimationKey(1, (0.0, 0.0, 0.0, 0.0)),),
            (),
        )
        animation = SimpleNamespace(
            bones=(bone(0, None), bone(1, 0), bone(2, None)),
            clips=(AnimationClip(0, 3, (first, child, second)),),
        )
        stats, digest = report.analyze_animation(animation)
        measured = stats.report()
        counts, ranges = measured["counts"], measured["distributions"]
        self.assertEqual((counts["root_bones"], counts["root_tracks"]), (2, 2))
        self.assertEqual(counts["root_frame_slots"], 6)
        self.assertEqual(counts["translation_keys"], 5)
        self.assertEqual(counts["translation_repeated_frame_adjacent_pairs"], 1)
        self.assertEqual(counts["translation_repeated_frame_groups"], 1)
        self.assertEqual(counts["translation_repeated_frame_motion_pairs"], 1)
        self.assertEqual(counts["translation_tracks_with_both_boundary_frames"], 1)
        self.assertEqual(ranges["translation_boundary_key_delta"]["maximum"], 4)
        self.assertEqual(ranges["translation_authored_path_length"]["maximum"], 4)
        self.assertEqual(ranges["translation_component_0"]["maximum"], 8)
        self.assertEqual(counts["rotation_unusable_quaternion_keys"], 1)
        self.assertEqual(counts["rotation_unmeasurable_first_last_keys"], 1)
        self.assertEqual(counts["rotation_repeated_frame_raw_unequal_pairs"], 1)
        self.assertEqual(counts["rotation_repeated_frame_motion_pairs"], 0)
        self.assertEqual(counts["rotation_boundary_repeated_pairs"], 1)
        self.assertAlmostEqual(
            ranges["rotation_boundary_key_delta"]["maximum"], math.pi / 2, places=10
        )
        self.assertNotIn(PRIVATE, json.dumps(measured))
        self.assertEqual(len(digest), 64)
        self.assertEqual(digest, report.analyze_animation(animation)[1])

        reordered = replace(
            first,
            translation_keys=(first.translation_keys[0], first.translation_keys[2],
                              first.translation_keys[1], first.translation_keys[3]),
        )
        altered = replace(animation.clips[0], tracks=(reordered, child, second))
        self.assertNotEqual(
            digest, report.analyze_animation(SimpleNamespace(bones=animation.bones, clips=(altered,)))[1]
        )

    def test_rejects_bad_frames_and_does_not_infer_missing_endpoints(self) -> None:
        ba = parse_character_ba(
            make_ba(frame_counts=(5,), translation_frames=(1, 3), rotation_frames=())
        )
        stats, _ = report.analyze_animation(ba)
        result = stats.report()
        self.assertEqual(result["counts"]["translation_tracks_with_both_boundary_frames"], 0)
        self.assertNotIn("translation_boundary_key_delta", result["distributions"])
        self.assertEqual(result["counts"]["rotation_tracks_without_keys"], 1)
        self.assertEqual(result["counts"]["rotation_repeated_frame_adjacent_pairs"], 0)
        self.assertEqual(result["counts"]["rotation_keys"], 0)
        invalid_track = replace(
            ba.clips[0].tracks[0],
            translation_keys=(AnimationKey(-1, (0.0, 0.0, 0.0)),),
        )
        clip = replace(ba.clips[0], tracks=(invalid_track,))
        with self.assertRaises(report.ResearchError):
            report.analyze_animation(replace(ba, clips=(clip,)))


class HypothesisTests(unittest.TestCase):
    def assertMatrixAlmostEqual(self, actual, expected) -> None:
        for actual_row, expected_row in zip(actual, expected, strict=True):
            for value, reference in zip(actual_row, expected_row, strict=True):
                self.assertAlmostEqual(value, reference, places=10)

    def test_translating_root_reconstructs_child_without_double_application(self) -> None:
        predictions = hypothetical(
            source=translation(4, 2),
            reference=translation(1, 2),
            endpoint=translation(4, 2),
            actor=translation(10, -5),
            child=translation(0, 3),
        )
        expected_actor = translation(13, -5)
        expected_root = translation(14, -3)
        expected_child = translation(14, 0)
        self.assertMatrixAlmostEqual(predictions["retain"]["root_global"], expected_root)
        self.assertMatrixAlmostEqual(predictions["consume"]["actor_world"], expected_actor)
        self.assertMatrixAlmostEqual(predictions["consume"]["root_global"], expected_root)
        self.assertMatrixAlmostEqual(predictions["consume"]["child_global"], expected_child)
        self.assertMatrixAlmostEqual(predictions["retain"]["child_global"], expected_child)
        self.assertMatrixAlmostEqual(predictions["double_apply"]["child_global"], translation(17, 0))
        observed = {
            "actor_world": expected_actor,
            "root_local": translation(1, 2),
            "root_global": expected_root,
            "child_global": expected_child,
        }
        residuals = report.compare_hypotheses((predictions,), (observed,))
        self.assertEqual(residuals["consume"]["child_global"]["maximum_translation_distance_source_units"], 0)
        self.assertEqual(residuals["retain"]["child_global"]["maximum_translation_distance_source_units"], 0)
        self.assertEqual(residuals["retain"]["actor_world"]["maximum_translation_distance_source_units"], 3)
        self.assertEqual(residuals["retain"]["root_local"]["maximum_translation_distance_source_units"], 3)
        self.assertEqual(residuals["double_apply"]["child_global"]["maximum_translation_distance_source_units"], 3)

    def test_rotating_root_with_nonidentity_intervening_parent_and_object(self) -> None:
        source = with_translation(R90, 5, 0)
        parent = with_translation(R90, 10, 0)
        actor = with_translation(R270, 100, 50)
        predictions = hypothetical(
            source=source,
            reference=translation(2, 0),
            endpoint=source,
            parent=parent,
            actor=actor,
            child=translation(0, 3),
        )
        expected_actor = translation(95, 38)
        expected_root = with_translation(R90, 105, 40)
        expected_child = with_translation(R90, 102, 40)
        self.assertMatrixAlmostEqual(predictions["consume"]["actor_world"], expected_actor)
        self.assertMatrixAlmostEqual(predictions["consume"]["root_global"], expected_root)
        self.assertMatrixAlmostEqual(predictions["consume"]["child_global"], expected_child)
        self.assertMatrixAlmostEqual(predictions["retain"]["child_global"], expected_child)
        self.assertMatrixAlmostEqual(
            predictions["double_apply"]["child_global"], with_translation(R180, 105, 40)
        )
        errors = report.residual_metrics(
            (predictions["double_apply"]["child_global"],), (expected_child,)
        )
        self.assertEqual(errors["maximum_translation_distance_source_units"], 3)
        self.assertAlmostEqual(errors["maximum_rotation_angle_radians"], math.pi / 2)

    def test_in_place_root_does_not_distinguish_models_even_with_child_motion(self) -> None:
        predicted = hypothetical(actor=translation(10, 0), child=translation(0, 4))
        expected = {
            "actor_world": translation(10, 0),
            "root_local": IDENTITY,
            "root_global": translation(10, 0),
            "child_global": translation(10, 4),
        }
        for model in predicted.values():
            for field, value in expected.items():
                self.assertMatrixAlmostEqual(model[field], value)
        residuals = report.compare_hypotheses((predicted,), (expected,))
        for model in residuals.values():
            for measurement in model.values():
                self.assertEqual(measurement["maximum_absolute_matrix_component_error"], 0)

    def test_clip_switch_needs_explicit_reference_and_actor_rebase(self) -> None:
        before = hypothetical(
            source=translation(2), endpoint=translation(2), child=translation(0, 1)
        )
        new_clip = hypothetical(
            source=translation(5), reference=translation(5), endpoint=translation(5),
            child=translation(0, 1),
        )
        rebased = hypothetical(
            source=translation(5), reference=translation(5), endpoint=translation(5),
            actor=translation(-3), child=translation(0, 1),
        )
        old_world = before["consume"]["child_global"]
        self.assertMatrixAlmostEqual(old_world, translation(2, 1))
        self.assertMatrixAlmostEqual(new_clip["consume"]["child_global"], translation(5, 1))
        self.assertMatrixAlmostEqual(rebased["consume"]["child_global"], old_world)
        self.assertEqual(
            report.residual_metrics((new_clip["consume"]["child_global"],), (old_world,))
            ["maximum_translation_distance_source_units"],
            3,
        )

    def test_two_translation_wraps_distinguish_accumulation_from_reset(self) -> None:
        frames = (0, 1, 2, 0, 1, 2, 0, 1)
        loops = (0, 0, 0, 1, 1, 1, 2, 2)
        observed_x = (0, 1, 2, 2, 3, 4, 4, 5)
        predictions = tuple(
            hypothetical(
                source=translation(frame),
                endpoint=translation(2),
                child=translation(0, 1),
                loops=loop,
            )
            for frame, loop in zip(frames, loops, strict=True)
        )
        observations = tuple(
            {
                "actor_world": translation(x),
                "root_local": IDENTITY,
                "root_global": translation(x),
                "child_global": translation(x, 1),
            }
            for x in observed_x
        )
        residuals = report.compare_hypotheses(predictions, observations)
        self.assertEqual(residuals["accumulate"]["actor_world"]["maximum_translation_distance_source_units"], 0)
        self.assertEqual(residuals["accumulate"]["child_global"]["rms_translation_distance_source_units"], 0)
        reset = residuals["reset"]["child_global"]
        self.assertEqual(reset["maximum_translation_distance_source_units"], 4)
        self.assertAlmostEqual(reset["rms_translation_distance_source_units"], math.sqrt(5.5))
        self.assertEqual(residuals["consume"], residuals["reset"])
        self.assertMatrixAlmostEqual(predictions[2]["accumulate"]["child_global"],
                                     predictions[3]["accumulate"]["child_global"])
        self.assertMatrixAlmostEqual(predictions[5]["accumulate"]["child_global"],
                                     predictions[6]["accumulate"]["child_global"])

    def test_rotation_accumulation_across_two_wraps(self) -> None:
        first_end = hypothetical(source=R90, endpoint=R90, child=translation(1), loops=0)
        second_start = hypothetical(source=IDENTITY, endpoint=R90, child=translation(1), loops=1)
        second_end = hypothetical(source=R90, endpoint=R90, child=translation(1), loops=1)
        third_start = hypothetical(source=IDENTITY, endpoint=R90, child=translation(1), loops=2)
        third_end = hypothetical(source=R90, endpoint=R90, child=translation(1), loops=2)
        self.assertMatrixAlmostEqual(first_end["accumulate"]["root_global"], R90)
        self.assertMatrixAlmostEqual(second_start["accumulate"]["root_global"], R90)
        self.assertMatrixAlmostEqual(second_end["accumulate"]["root_global"], R180)
        self.assertMatrixAlmostEqual(third_start["accumulate"]["root_global"], R180)
        self.assertMatrixAlmostEqual(third_end["accumulate"]["root_global"], R270)
        self.assertMatrixAlmostEqual(
            third_end["accumulate"]["child_global"], with_translation(R270, 0, -1)
        )
        self.assertMatrixAlmostEqual(
            third_end["reset"]["child_global"], with_translation(R90, 0, 1)
        )

    def test_accumulation_orders_differ_for_noncommuting_motion(self) -> None:
        predictions = hypothetical(source=translation(1), endpoint=R90, loops=1)
        self.assertMatrixAlmostEqual(
            predictions["accumulate"]["root_global"], with_translation(R90, 0, 1)
        )
        self.assertMatrixAlmostEqual(
            predictions["accumulate_parent_first"]["root_global"], with_translation(R90, 1, 0)
        )
        errors = report.residual_metrics(
            (predictions["accumulate"]["root_global"],),
            (predictions["accumulate_parent_first"]["root_global"],),
        )
        self.assertAlmostEqual(errors["maximum_translation_distance_source_units"], math.sqrt(2))
        self.assertEqual(errors["maximum_rotation_angle_radians"], 0)

    def test_missing_fields_and_invalid_or_nonrigid_comparisons(self) -> None:
        predicted = hypothetical(source=translation(1))
        partial = report.compare_hypotheses((predicted,), ({"root_global": translation(1)},))
        self.assertIsNone(partial["retain"]["actor_world"])
        self.assertIsNone(partial["retain"]["root_local"])
        self.assertEqual(partial["retain"]["root_global"]["maximum_translation_distance_source_units"], 0)
        scale = ((2.0, 0.0, 0.0, 0.0), IDENTITY[1], IDENTITY[2], IDENTITY[3])
        errors = report.residual_metrics((scale,), (IDENTITY,))
        self.assertIsNone(errors["maximum_rotation_angle_radians"])
        self.assertEqual(errors["maximum_absolute_matrix_component_error"], 1)
        projective = ((1.0, 0.0, 0.0, 1.0), IDENTITY[1], IDENTITY[2], IDENTITY[3])
        with self.assertRaises(report.ResearchError):
            report.residual_metrics((projective,), (IDENTITY,))
        for loops in (-1, True):
            with self.assertRaises(report.ResearchError):
                hypothetical(loops=loops)
        with self.assertRaises(report.ResearchError):
            report.compare_hypotheses((), ())


class CorpusCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.parent = ROOT / ".root-motion-tests"
        self.parent.mkdir(exist_ok=True)
        self.case = self.parent / f"case-{uuid.uuid4().hex}"
        self.case.mkdir()
        self.root = self.case / PRIVATE
        self.root.mkdir()
        active = make_ba(
            name=PRIVATE,
            frame_counts=(3,),
            include_child=True,
            translation_frames=(0, 1, 1, 2),
            rotation_frames=(0, 2),
        )
        still = make_ba(
            name=PRIVATE, frame_counts=(3,), translation_frames=(), rotation_frames=(0, 2)
        )
        first = (
            (f"{PRIVATE}-a.ba", active),
            (f"{PRIVATE}-b.ba", active),
            (f"{PRIVATE}-c.ba", still),
            (f"{PRIVATE}-d.ba", active + b"\0"),
        )
        second = ((f"{PRIVATE}-a.ba", active), (f"{PRIVATE}-d.ba", active + b"\0"))
        for family, entries in (("one", first), ("two", second)):
            (self.root / f"{family}_char_res.pak").write_bytes(make_pak(entries))
            (self.root / f"{family}_char_tex.pak").write_bytes(make_pak(()))

    def tearDown(self) -> None:
        shutil.rmtree(self.case)
        try:
            self.parent.rmdir()
        except OSError:
            pass

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(CLI), *map(str, args)],
            capture_output=True,
            check=False,
        )

    def test_all_members_unique_occurrence_weighting_clusters_and_snapshot(self) -> None:
        first = self.run_cli(self.root)
        second = self.run_cli(self.root)
        self.assertEqual((first.returncode, second.returncode), (0, 0), first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        self.assertNotIn(PRIVATE.encode(), first.stdout)
        self.assertNotIn(str(self.root).encode(), first.stdout)
        value = json.loads(first.stdout)
        classification = value["classification"]
        self.assertTrue(value["complete"])
        self.assertEqual(classification["unique_payloads"], 3)
        self.assertEqual(classification["member_occurrences"], 6)
        self.assertEqual(classification["unique_by_status"]["accepted"], 2)
        self.assertEqual(classification["occurrences_by_status"]["accepted"], 4)
        self.assertEqual(classification["unique_by_status"]["ba-trailing-data"], 1)
        self.assertEqual(classification["occurrences_by_status"]["ba-trailing-data"], 2)
        unique = value["unique_statistics"]["counts"]
        occurrences = value["occurrence_statistics"]["counts"]
        self.assertEqual((unique["root_tracks"], occurrences["root_tracks"]), (2, 4))
        self.assertEqual((unique["translation_keys"], occurrences["translation_keys"]), (4, 12))
        self.assertEqual((unique["translation_repeated_frame_adjacent_pairs"],
                          occurrences["translation_repeated_frame_adjacent_pairs"]), (1, 3))
        self.assertEqual(len(value["profiles"]), 2)
        self.assertEqual(sorted(profile["member_occurrences"] for profile in value["profiles"]), [1, 3])
        self.assertEqual({group["translation"] for group in value["clusters"]}, {"unkeyed", "varying"})

        snapshot = self.case / "synthetic-snapshot.json"
        snapshot.write_bytes(first.stdout)
        checked = self.run_cli(self.root, "--check", snapshot)
        self.assertEqual(checked.returncode, 0)
        self.assertEqual(json.loads(checked.stdout)["status"], "match")
        for suffix in ("res", "tex"):
            (self.root / f"one_char_{suffix}.pak").rename(self.root / f"renamed_char_{suffix}.pak")
        renamed = self.run_cli(self.root)
        self.assertEqual(renamed.returncode, 0)
        self.assertEqual(renamed.stdout, first.stdout)
        value["classification"]["member_occurrences"] += 1
        snapshot.write_bytes(report._serialize(value))
        drift = self.run_cli(self.root, "--check", snapshot)
        self.assertEqual(drift.returncode, 1)
        self.assertEqual(json.loads(drift.stdout)["status"], "drift")

    def test_unclassified_member_and_missing_pair_make_inventory_incomplete(self) -> None:
        extra = self.root / "bad_char_res.pak"
        extra.write_bytes(make_pak((("bad.ba", b"synthetic invalid data"),)))
        (self.root / "bad_char_tex.pak").write_bytes(make_pak(()))
        invalid = self.run_cli(self.root)
        self.assertEqual(invalid.returncode, 2)
        value = json.loads(invalid.stdout)
        self.assertFalse(value["complete"])
        self.assertEqual(value["classification"]["unique_by_status"]["unclassified"], 1)
        self.assertNotIn(PRIVATE.encode(), invalid.stdout + invalid.stderr)
        (self.root / "orphan_char_res.pak").write_bytes(make_pak(()))
        self.assertEqual(report.build_report(self.root)["discovery"]["missing_texture"], 1)

    def test_trace_command_sanitizes_and_rejects_mixed_modes(self) -> None:
        path = self.case / f"{PRIVATE}-trace.json"
        path.write_text(json.dumps(trace_fixture()), encoding="utf-8")
        summary = self.run_cli("--trace", path)
        self.assertEqual(summary.returncode, 0, summary.stderr)
        self.assertNotIn(PRIVATE.encode(), summary.stdout + summary.stderr)
        self.assertEqual(json.loads(summary.stdout)["captures"][0]["scope"], "resource")
        invalid = self.run_cli(self.root, "--trace", path)
        self.assertEqual(invalid.returncode, 2)
        self.assertNotIn(PRIVATE.encode(), invalid.stdout + invalid.stderr)


def trace_fixture():
    counts = {key: 0 for key in report.TRACE_COUNTERS}
    counts["queue_calls"] = 4
    counts["queue_full"] = 3
    return {
        "schema": "n3.runtime-animation-trace",
        "version": 2,
        "selected": True,
        "stop_reason": "shutdown",
        "filter": {"scope": "resource", "actor": PRIVATE, "clip": "all"},
        "identity": {"bones": 2, "clips": 3, "private_address": PRIVATE},
        "counts": counts,
        "controller": [],
        "queue": [
            {"clip": 0, "frame": 0},
            {"clip": 0, "frame": 1},
            {"clip": 0, "frame": 0},
            {"clip": 1, "frame": 0},
        ],
        "evaluation": [],
    }


class RuntimeSummaryTests(unittest.TestCase):
    def test_v3_correlation_is_validated_without_claiming_root_transforms(self) -> None:
        from tests.test_runtime_animation_analysis import _trace_v3

        trace = _trace_v3()
        summary = report.summarize_trace_bytes(json.dumps(trace).encode())
        self.assertIn("version 3 structural", summary["validation"])
        self.assertEqual(summary["root_motion_comparison"]["matched_transform_samples"], 0)
        self.assertTrue(all(value is None for value in
                            summary["root_motion_comparison"]["hypothesis_residuals"].values()))
        trace["evaluation"][0]["parent_event_id"] = 0
        trace["evaluation"][0]["event_id"] = trace["queue"][0]["event_id"]
        with self.assertRaises(report.ResearchError):
            report.summarize_trace_bytes(json.dumps(trace).encode())

    def test_sanitized_coverage_never_claims_wrap_or_hypothesis_residual(self) -> None:
        value = report.summarize_trace_bytes(json.dumps(trace_fixture()).encode())
        self.assertNotIn(PRIVATE, json.dumps(value))
        self.assertEqual(value["samples"]["queue"]["same_clip_adjacent_time_decreases"], 1)
        self.assertEqual(value["samples"]["queue"]["adjacent_clip_index_changes"], 1)
        self.assertEqual(value["counts"]["queue_full"], 3)
        comparison = value["root_motion_comparison"]
        self.assertEqual(comparison["matched_transform_samples"], 0)
        self.assertEqual(comparison["status"], "unavailable")
        self.assertTrue(all(result is None for result in comparison["hypothesis_residuals"].values()))
        self.assertTrue(any("two observed boundaries" in item for item in comparison["missing_fields"]))

    def test_rejects_invalid_and_unbounded_input_without_leaking_details(self) -> None:
        invalid = trace_fixture()
        invalid["counts"]["queue_calls"] = 0
        with self.assertRaises(report.ResearchError):
            report.summarize_trace_bytes(json.dumps(invalid).encode())
        invalid["counts"]["queue_calls"] = 4
        invalid["queue"][0]["frame"] = float("nan")
        with self.assertRaises(report.ResearchError):
            report.summarize_trace_bytes(json.dumps(invalid).encode())
        with self.assertRaises(report.ResearchError):
            report.summarize_trace_bytes(b'{"schema":"one","schema":"two"}')
        with self.assertRaises(report.ResearchError):
            report.summarize_trace_bytes(b"x" * (report.MAX_TRACE_BYTES + 1))


if __name__ == "__main__":
    unittest.main()
