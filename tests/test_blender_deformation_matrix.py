from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.fixtures import make_deformation_packages
from tools import blender_deformation_matrix as runner
from tools import deformation_matrix as oracle

ROOT = Path(__file__).resolve().parent.parent
PRIVATE = "PRIVATE_DO_NOT_EMIT"
POWERSHELL = shutil.which("pwsh") or shutil.which("powershell")
WINDOWS_POWERSHELL = shutil.which("powershell.exe") if os.name == "nt" else None


def _document() -> dict:
    selections = (
        (0, 3, (0, 1, 2)),
        (1, 2, (0, 1)),
    )
    return {
        "schema": oracle.SCHEMA,
        "version": oracle.VERSION,
        "complete": True,
        "profiles": [
            {
                "animation_sha256": "a" * 64,
                "model_sha256": "b" * 64,
                "bones": 2,
                "clips": 2,
                "parser_eligible_candidates": 1,
                "oracle_status": "measured",
                "evidence": {
                    "hierarchy": {"parent_indices_sha256": "c" * 64},
                    "mesh": {
                        "records": 1,
                        "vertices": 3,
                        "palette_indices_sha256": "d" * 64,
                        "record_layouts": [
                            {
                                "vertices": 3,
                                "palette_entries": 2,
                                "used_palette_entries": 1,
                            }
                        ],
                    },
                    "animation": {
                        "selected_clips": [
                            {
                                "clip_index": index,
                                "frame_count": count,
                                "sample_frames": list(frames),
                            }
                            for index, count, frames in selections
                        ]
                    },
                    "oracle": {
                        "sampled_pose_and_skin_hashes": [
                            {
                                "clip_index": index,
                                "frame": frame,
                                "source_global_pose_sha256": "e" * 64,
                                "source_skinned_vertices_sha256": "f" * 64,
                            }
                            for index, _count, frames in selections
                            for frame in frames
                        ]
                    },
                },
            }
        ],
    }


def _plan(document: dict | None = None) -> runner.Plan:
    return runner.validate_snapshot(
        _document() if document is None else document,
        "1" * 64,
        expected_profiles=1,
        expected_samples=5,
    )


def _candidate(
    *,
    resource_digit: str = "1",
    index: int = 0,
    path: str = PRIVATE,
    animation_sha256: str = "a" * 64,
    model_sha256: str = "b" * 64,
    dependencies_complete: bool = True,
    unique_name: bool = True,
) -> runner.Candidate:
    return runner.Candidate(
        animation_sha256,
        model_sha256,
        resource_digit * 64,
        "2" * 64,
        index,
        index + 10,
        index + 20,
        Path(path),
        dependencies_complete,
        unique_name,
    )


class SnapshotTests(unittest.TestCase):
    def assert_invalid(self, document: dict, *, expected_samples: int = 5) -> None:
        with self.assertRaises(runner.GateError) as caught:
            runner.validate_snapshot(
                document,
                "1" * 64,
                expected_profiles=1,
                expected_samples=expected_samples,
            )
        self.assertEqual(caught.exception.code, "invalid-snapshot")

    def test_pinned_snapshot_has_all_six_pairs_and_54_samples(self) -> None:
        plan = runner.load_snapshot()
        self.assertEqual(plan.snapshot_sha256, runner.SNAPSHOT_SHA256)
        self.assertEqual((len(plan.profiles), plan.sample_count), (6, 54))
        self.assertEqual(len({profile.key for profile in plan.profiles}), 6)
        self.assertEqual(sum(len(profile.samples) for profile in plan.profiles), 54)
        self.assertTrue(all(len(value) == 64 for p in plan.profiles for value in p.key))
        folder = ROOT / f".deformation-validation-{uuid.uuid4().hex}"
        folder.mkdir()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = folder / "snapshot.json"
        raw = runner.SNAPSHOT.read_bytes()
        normalized = raw.replace(b"\r\n", b"\n")
        self.assertNotIn(b"\r", normalized)
        path.write_bytes(normalized.replace(b"\n", b"\r\n"))
        plan = runner.load_snapshot(path)
        self.assertEqual(plan.snapshot_sha256, runner.SNAPSHOT_SHA256)
        self.assertEqual((len(plan.profiles), plan.sample_count), (6, 54))

    def test_requires_complete_exact_schema_and_full_hashes(self) -> None:
        mutations = (
            lambda value: value.update(schema="other"),
            lambda value: value.update(version=True),
            lambda value: value.update(complete=False),
            lambda value: value.update(profiles=[]),
            lambda value: value["profiles"][0].update(animation_sha256="a" * 63),
            lambda value: value["profiles"][0].update(model_sha256="B" * 64),
            lambda value: value["profiles"][0].update(bones=True),
            lambda value: value["profiles"][0].update(clips=0),
            lambda value: value["profiles"][0].update(parser_eligible_candidates=0),
            lambda value: value["profiles"][0].update(oracle_status="unexpected"),
            lambda value: value["profiles"][0]["evidence"]["mesh"].update(vertices=4),
            lambda value: value["profiles"][0]["evidence"]["mesh"].update(records=True),
            lambda value: value["profiles"][0]["evidence"]["hierarchy"].update(
                parent_indices_sha256="private"
            ),
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                document = _document()
                mutation(document)
                self.assert_invalid(document)

    def test_rejects_missing_duplicate_or_mismatched_samples(self) -> None:
        def lists(value):
            evidence = value["profiles"][0]["evidence"]
            return (
                evidence["animation"]["selected_clips"],
                evidence["oracle"]["sampled_pose_and_skin_hashes"],
            )

        mutations = (
            lambda value: lists(value)[0][0]["sample_frames"].pop(),
            lambda value: lists(value)[1].pop(),
            lambda value: lists(value)[0][0]["sample_frames"].append(1),
            lambda value: lists(value)[1].append(copy.deepcopy(lists(value)[1][0])),
            lambda value: lists(value)[0].append(copy.deepcopy(lists(value)[0][0])),
            lambda value: lists(value)[0][0].update(frame_count=2),
            lambda value: lists(value)[0][0].update(clip_index=3),
            lambda value: lists(value)[1][0].update(frame=True),
            lambda value: lists(value)[1][0].update(source_global_pose_sha256="short"),
            lambda value: lists(value)[1][0].update(
                source_skinned_vertices_sha256=None
            ),
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                document = _document()
                mutation(document)
                self.assert_invalid(document)
        document = _document()
        clips, samples = lists(document)
        clips[0]["sample_frames"].pop()
        samples.pop(2)
        self.assert_invalid(document)

    def test_duplicate_profile_pairs_and_invalid_record_layout_fail(self) -> None:
        document = _document()
        document["profiles"].append(copy.deepcopy(document["profiles"][0]))
        with self.assertRaises(runner.GateError):
            runner.validate_snapshot(
                document, "1" * 64, expected_profiles=2, expected_samples=10
            )
        document = _document()
        document["profiles"][0]["evidence"]["mesh"]["record_layouts"][0][
            "used_palette_entries"
        ] = 3
        self.assert_invalid(document)

    def test_json_duplicate_keys_nonfinite_and_snapshot_drift_are_rejected(
        self,
    ) -> None:
        folder = ROOT / f".deformation-validation-{uuid.uuid4().hex}"
        folder.mkdir()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = folder / "synthetic.json"
        for data in (
            b'{"a":1,"a":2}',
            b'{"a":NaN}',
            b'{"a":',
            b"\xff",
        ):
            with self.subTest(data=data):
                path.write_bytes(data)
                with (
                    mock.patch.object(
                        runner, "SNAPSHOT_SHA256", hashlib.sha256(data).hexdigest()
                    ),
                    self.assertRaises(runner.GateError) as caught,
                ):
                    runner.load_snapshot(path)
                self.assertEqual(caught.exception.code, "invalid-snapshot")
        path.write_text("{}", encoding="ascii")
        with self.assertRaises(runner.GateError) as caught:
            runner.load_snapshot(path)
        self.assertEqual(caught.exception.code, "snapshot-drift")
        path.write_bytes(b'{"value":\r1}')
        with (
            mock.patch.object(
                runner,
                "SNAPSHOT_SHA256",
                hashlib.sha256(b'{"value":\n1}').hexdigest(),
            ),
            self.assertRaises(runner.GateError) as caught,
        ):
            runner.load_snapshot(path)
        self.assertEqual(caught.exception.code, "invalid-snapshot")
        with mock.patch.object(runner, "_MAX_SNAPSHOT_BYTES", 1):
            with self.assertRaises(runner.GateError) as caught:
                runner.load_snapshot(path)
            self.assertEqual(caught.exception.code, "invalid-snapshot")


class SelectionTests(unittest.TestCase):
    def test_full_hash_match_and_content_ranking_are_order_independent(self) -> None:
        profile = _plan().profiles[0]
        candidates = [
            _candidate(resource_digit="3", index=3, path=PRIVATE + "-three"),
            _candidate(resource_digit="4", index=4, path=PRIVATE + "-four"),
            _candidate(resource_digit="5", index=5, path=PRIVATE + "-five"),
            _candidate(animation_sha256="a" * 63, path=PRIVATE + "-partial"),
            _candidate(model_sha256="c" * 64, path=PRIVATE + "-other"),
        ]
        expected = min(candidate.fingerprint for candidate in candidates[:3])
        first = runner.select_candidates((profile,), candidates)[profile.key]
        second = runner.select_candidates((profile,), reversed(candidates))[profile.key]
        self.assertEqual(first.fingerprint, expected)
        self.assertEqual(second.fingerprint, expected)
        self.assertEqual((first.occurrences, first.distinct_candidates), (3, 3))
        self.assertNotIn(PRIVATE, repr(first))

    def test_missing_and_duplicate_inventory_entries_fail_closed(self) -> None:
        profile = _plan().profiles[0]
        with self.assertRaises(runner.GateError) as caught:
            runner.select_candidates((profile,), [_candidate(model_sha256="c" * 64)])
        self.assertEqual(caught.exception.code, "missing-payload-pair")
        candidate = _candidate()
        with self.assertRaises(runner.GateError) as caught:
            runner.select_candidates((profile,), (candidate, candidate))
        self.assertEqual(caught.exception.code, "duplicate-candidate")

    def test_byte_identical_package_copies_are_counted_and_coalesced(self) -> None:
        profile = _plan().profiles[0]
        first = _candidate(path="one\\" + PRIVATE)
        second = _candidate(path="two\\" + PRIVATE)
        selection = runner.select_candidates((profile,), (second, first))[profile.key]
        self.assertEqual((selection.occurrences, selection.distinct_candidates), (2, 1))
        self.assertEqual(selection.fingerprint, first.fingerprint)
        ambiguous_copy = _candidate(path="two\\" + PRIVATE, unique_name=False)
        with self.assertRaises(runner.GateError) as caught:
            runner.select_candidates((profile,), (first, ambiguous_copy))
        self.assertEqual(caught.exception.code, "duplicate-candidate")

    def test_invalid_ranked_candidate_never_falls_back_to_another(self) -> None:
        profile = _plan().profiles[0]
        first = _candidate(resource_digit="3", index=1)
        second = _candidate(resource_digit="4", index=2)
        ranked, other = sorted(
            (first, second), key=lambda candidate: candidate.fingerprint
        )
        for field, failure in (
            ("dependencies_complete", "incomplete-candidate"),
            ("unique_name", "ambiguous-candidate"),
        ):
            from dataclasses import replace

            bad = replace(ranked, **{field: False})
            for choices in ((bad, other), (other, bad)):
                with self.subTest(field=field, choices=choices):
                    with self.assertRaises(runner.GateError) as caught:
                        runner.select_candidates((profile,), choices)
                    self.assertEqual(caught.exception.code, failure)

    def test_fingerprint_collision_between_distinct_pairs_is_not_accepted(self) -> None:
        from dataclasses import replace

        profile = _plan().profiles[0]
        other = replace(profile, model_sha256="c" * 64)
        first = _candidate()
        second = replace(first, model_sha256=other.model_sha256)
        with self.assertRaises(runner.GateError) as caught:
            runner.select_candidates((profile, other), (first, second))
        self.assertEqual(caught.exception.code, "duplicate-candidate")


class SyntheticCorpusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = ROOT / f".deformation-selection-{uuid.uuid4().hex}"
        self.directory.mkdir()
        self.addCleanup(shutil.rmtree, self.directory, ignore_errors=True)
        self.root = self.directory / PRIVATE
        self.root.mkdir()
        self.resource, self.texture = make_deformation_packages()
        for name in ("one", "two"):
            folder = self.root / name
            folder.mkdir()
            (folder / "synthetic_char_res.pak").write_bytes(self.resource)
            (folder / "synthetic_char_tex.pak").write_bytes(self.texture)
        document = json.loads(
            oracle._serialize(oracle.build_matrix(self.root, shapes=((4, 3),)))
        )
        count = sum(
            len(profile["evidence"]["oracle"]["sampled_pose_and_skin_hashes"])
            for profile in document["profiles"]
        )
        self.plan = runner.validate_snapshot(
            document, "1" * 64, expected_profiles=3, expected_samples=count
        )

    def test_discovery_matches_exact_pairs_and_coalesces_identical_copies(self) -> None:
        candidates = runner.discover_candidates(self.root, self.plan.profiles)
        selected = runner.select_candidates(self.plan.profiles, candidates)
        self.assertEqual(len(selected), 3)
        self.assertTrue(
            all(
                (row.occurrences, row.distinct_candidates) == (2, 1)
                for row in selected.values()
            )
        )
        for row in selected.values():
            asset, candidate = runner._load_selected(
                next(
                    profile
                    for profile in self.plan.profiles
                    if profile.key == row.candidate.key
                ),
                row,
            )
            self.assertEqual(
                (asset.animation.source_sha256, asset.model.source_sha256),
                row.candidate.key,
            )
            self.assertEqual(candidate.skin_entry.index, row.candidate.descriptor_index)
        self.assertEqual(
            (self.root / "one" / "synthetic_char_res.pak").read_bytes(), self.resource
        )
        self.assertEqual(
            (self.root / "one" / "synthetic_char_tex.pak").read_bytes(), self.texture
        )

    def test_missing_pair_and_source_replacement_are_rejected(self) -> None:
        candidates = runner.discover_candidates(self.root, self.plan.profiles)
        selected = runner.select_candidates(self.plan.profiles, candidates)
        profile = self.plan.profiles[0]
        reference = selected[profile.key]
        reference.candidate.resource_path.write_bytes(b"synthetic replacement")
        with self.assertRaises(runner.GateError) as caught:
            runner._load_selected(profile, reference)
        self.assertEqual(caught.exception.code, "candidate-import")
        (self.root / "two" / "synthetic_char_tex.pak").unlink()
        with self.assertRaises(runner.GateError) as caught:
            runner.discover_candidates(self.root, self.plan.profiles)
        self.assertEqual(caught.exception.code, "discovery")

    def test_errors_never_publish_private_paths_names_or_exception_text(self) -> None:
        with (
            mock.patch.object(
                runner,
                "load_character_package_pair",
                side_effect=ValueError(f"{PRIVATE}: CAST.Ba at {self.root}"),
            ),
            self.assertRaises(runner.GateError) as caught,
        ):
            runner.discover_candidates(self.root, self.plan.profiles)
        report = runner.serialize_report(runner.failure_report(caught.exception.code))
        for secret in (PRIVATE, str(self.root), "CAST.Ba"):
            self.assertNotIn(secret.casefold(), report.casefold())
        self.assertNotIn(
            PRIVATE, runner.serialize_report(runner.failure_report(PRIVATE))
        )


class ResidualTests(unittest.TestCase):
    def test_streaming_metrics_match_independent_batch_metrics(self) -> None:
        identity = oracle.IDENTITY
        changed = tuple(tuple(value + 0.001 for value in row) for row in identity)
        expected_bones = ((identity, identity), (identity, identity))
        actual_bones = ((identity, changed), (changed, identity))
        expected_vertices = (((0, 0, 0), (1, 1, 1)),) * 2
        actual_vertices = (((0, 3, 4), (1, 1, 1)), ((0, 0, 0), (2, 3, 3)))
        residuals = runner.Residuals(2, 2)
        for args in zip(
            expected_bones,
            actual_bones,
            expected_vertices,
            actual_vertices,
            strict=True,
        ):
            residuals.add(*args)
        bone, vertex = residuals.summary()
        batch_bone = oracle.matrix_error_metrics(
            expected_bones, actual_bones, per_bone=False
        )
        batch_vertex = oracle.vertex_error_metrics(
            expected_vertices, actual_vertices, per_vertex=False
        )
        for key in (
            "maximum_absolute_component_error",
            "rms_component_error",
            "maximum_per_bone_rms_component_error",
        ):
            self.assertAlmostEqual(bone[key], batch_bone[key], places=15)
        for key in (
            "maximum_distance",
            "rms_distance",
            "maximum_per_vertex_rms_distance",
        ):
            self.assertAlmostEqual(vertex[key], batch_vertex[key], places=15)
        self.assertEqual(
            (bone["component_count"], vertex["point_sample_count"]), (64, 4)
        )

    def test_thresholds_are_inclusive_and_use_worst_per_bone_rms(self) -> None:
        self.assertTrue(
            runner.bone_threshold_passes(
                {
                    "maximum_absolute_component_error": 1e-4,
                    "maximum_per_bone_rms_component_error": 1e-5,
                }
            )
        )
        for maximum, rms in (
            (1.00001e-4, 0.0),
            (0.0, 1.00001e-5),
            (float("nan"), 0.0),
            (0.0, float("inf")),
            (-1.0, 0.0),
        ):
            self.assertFalse(
                runner.bone_threshold_passes(
                    {
                        "maximum_absolute_component_error": maximum,
                        "maximum_per_bone_rms_component_error": rms,
                    }
                )
            )
        residuals = runner.Residuals(2, 1)
        identity = oracle.IDENTITY
        changed = tuple(tuple(value + 1.3e-5 for value in row) for row in identity)
        residuals.add(
            (identity, identity), (changed, identity), ((0, 0, 0),), ((0, 0, 0),)
        )
        bone, _vertex = residuals.summary()
        self.assertLess(bone["rms_component_error"], 1e-5)
        self.assertGreater(bone["maximum_per_bone_rms_component_error"], 1e-5)
        self.assertFalse(runner.bone_threshold_passes(bone))

    def test_rejects_nonfinite_and_wrong_size_measurements(self) -> None:
        residuals = runner.Residuals(1, 1)
        with self.assertRaises(runner.GateError):
            residuals.summary()
        with self.assertRaises(runner.GateError):
            residuals.add((), (), (), ())
        with self.assertRaises(runner.GateError):
            residuals.add(
                (oracle.IDENTITY,),
                (oracle.IDENTITY,),
                ((0, 0, 0),),
                ((math.nan, 0, 0),),
            )
        with self.assertRaises(runner.GateError):
            runner.Residuals(0, 1)


class ReportTests(unittest.TestCase):
    def test_output_allowlist_rejects_names_paths_and_unexpected_arrays(self) -> None:
        values = (
            {"private_path": PRIVATE},
            {"status": PRIVATE},
            {"snapshot_sha256": PRIVATE},
            {"counts": {"evaluated_samples": float("nan")}},
            {"profiles": [{"vertices": [(1, 2, 3)]}]},
            {"aggregate": {"bone": {"matrix": [[1.0]]}}},
            {"release_approved": True},
            {"metre_approved": True},
            {"vertex_thresholds_applied": True},
            {"status": "pass"},
        )
        for value in values:
            with self.subTest(value=value):
                report = runner.failure_report("discovery")
                report.update(value)
                with self.assertRaises(runner.GateError) as caught:
                    runner.serialize_report(report)
                self.assertEqual(str(caught.exception), "unexpected")
                self.assertNotIn(PRIVATE, str(caught.exception))

    def test_opt_in_and_failures_are_sanitized(self) -> None:
        with mock.patch.dict(os.environ, {runner.CORPUS_ENV: PRIVATE}):
            report, status = runner._private_main(["--private", PRIVATE])
        self.assertEqual(status, 2)
        self.assertEqual(report["failure"], "invalid-request")
        self.assertNotIn(PRIVATE, runner.serialize_report(report))
        with mock.patch.dict(os.environ, {}, clear=True):
            report, status = runner._private_main(["--private"])
        self.assertEqual((status, report["failure"]), (2, "invalid-request"))

    def test_report_determinism_full_coverage_and_threshold_failure(self) -> None:
        plan = _plan()
        profile = plan.profiles[0]
        candidates = [
            _candidate(resource_digit="3"),
            _candidate(resource_digit="4", index=1),
        ]

        def measurement(maximum=1e-6, sample_count=5, vertex_error=5.0):
            return {
                "sample_count": sample_count,
                "bone_count": 2,
                "record_count": 1,
                "vertex_count": 3,
                "action_count": 2,
                "bone": {
                    "component_count": 160,
                    "maximum_absolute_component_error": maximum,
                    "rms_component_error": 1e-7,
                    "maximum_per_bone_rms_component_error": 1e-7,
                },
                "vertex_preview_units": {
                    "point_sample_count": 15,
                    "maximum_distance": vertex_error,
                    "rms_distance": 2.0,
                    "maximum_per_vertex_rms_distance": 3.0,
                },
                "invariants": {},
            }

        bpy = SimpleNamespace(
            ops=SimpleNamespace(
                wm=SimpleNamespace(read_factory_settings=lambda **_kwargs: {"FINISHED"})
            )
        )
        with (
            mock.patch.dict(sys.modules, {"bpy": bpy}),
            mock.patch.object(runner, "discover_candidates", return_value=candidates),
            mock.patch.object(
                runner, "_import_selected", return_value=(object(), object())
            ),
            mock.patch.object(
                runner,
                "_evaluate_profile",
                side_effect=lambda *_args: measurement(vertex_error=1e12),
            ),
        ):
            first, status = runner.run_in_blender(plan, Path(PRIVATE))
            second, second_status = runner.run_in_blender(plan, Path(PRIVATE))
            self.assertEqual((status, second_status), (2, 2))
            self.assertEqual(first["status"], "preview-regression-only")
            self.assertEqual(
                first["aggregate"]["vertex_preview_units"]["maximum_distance"], 1e12
            )
            self.assertTrue(first["profiles"][0]["bone_threshold_pass"])
            self.assertFalse(first["vertex_thresholds_applied"])
            self.assertFalse(first["metre_approved"])
            self.assertFalse(first["release_approved"])
            self.assertEqual(
                runner.serialize_report(first), runner.serialize_report(second)
            )
            self.assertEqual(first["counts"]["evaluated_samples"], 5)
            self.assertNotIn(PRIVATE, runner.serialize_report(first))
            self.assertEqual(
                first["profiles"][0]["animation_sha256"], profile.animation_sha256
            )
        with (
            mock.patch.dict(sys.modules, {"bpy": bpy}),
            mock.patch.object(runner, "discover_candidates", return_value=candidates),
            mock.patch.object(
                runner, "_import_selected", return_value=(object(), object())
            ),
            mock.patch.object(
                runner,
                "_evaluate_profile",
                side_effect=lambda *_args: measurement(1.1e-4),
            ),
        ):
            report, status = runner.run_in_blender(plan, Path(PRIVATE))
            self.assertEqual((status, report["status"]), (1, "threshold-failure"))
            self.assertFalse(report["profiles"][0]["bone_threshold_pass"])
            self.assertEqual(report["vertex_units"], "preview-units-unverified")
        with (
            mock.patch.dict(sys.modules, {"bpy": bpy}),
            mock.patch.object(runner, "discover_candidates", return_value=candidates),
            mock.patch.object(
                runner, "_import_selected", return_value=(object(), object())
            ),
            mock.patch.object(
                runner,
                "_evaluate_profile",
                side_effect=lambda *_args: measurement(sample_count=4),
            ),
        ):
            report, status = runner.run_in_blender(plan, Path(PRIVATE))
            self.assertEqual((status, report["status"]), (2, "incomplete"))
            self.assertEqual(report["profiles"][0]["failure"], "sample-invariant")
            self.assertEqual(report["counts"]["evaluated_samples"], 0)
        bpy.ops.wm.read_factory_settings = lambda **_kwargs: {"CANCELLED"}
        with (
            mock.patch.dict(sys.modules, {"bpy": bpy}),
            mock.patch.object(runner, "discover_candidates", return_value=candidates),
            mock.patch.object(
                runner, "_import_selected", return_value=(object(), object())
            ),
            mock.patch.object(
                runner, "_evaluate_profile", side_effect=lambda *_args: measurement()
            ),
        ):
            report, status = runner.run_in_blender(plan, Path(PRIVATE))
            self.assertEqual(
                (status, report["status"], report["failure"]),
                (2, "incomplete", "scene-reset"),
            )


@unittest.skipUnless(
    os.name == "nt" and POWERSHELL, "The wrapper contract requires Windows"
)
class PrivateWrapperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = ROOT / "dist" / f"private-wrapper-{uuid.uuid4().hex}"
        self.folder.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        project = self.folder / "synthetic project"
        tools = project / "tools"
        tools.mkdir(parents=True)
        (project / "blender_manifest.toml").write_text(
            'version = "1.0.0"\n', encoding="utf-8"
        )
        self.wrapper = tools / "test_blender.ps1"
        self.wrapper.write_bytes((ROOT / "tools" / "test_blender.ps1").read_bytes())
        (tools / "check_manifest.py").write_text(
            "import sys\n"
            "print('Synthetic manifest OK')\n"
            "print('PRIVATE-STDERR: manifest diagnostic', file=sys.stderr)\n",
            encoding="utf-8",
        )
        (tools / "blender_deformation_matrix.py").write_text("", encoding="utf-8")
        self.fake = self.folder / "fake_blender.ps1"
        self.fake.write_text(
            """\
if ($args.Count -eq 1 -and $args[0] -eq '--version') {
    Write-Output 'Blender 5.2.2 LTS'
    exit 0
}
[System.IO.File]::WriteAllText(
    $env:N3_WRAPPER_ARGUMENTS,
    (ConvertTo-Json -Compress -InputObject @($args))
)
if ($env:N3_BLENDER_DEFORMATION_CORPUS -ne $env:N3_WRAPPER_EXPECTED_ROOT) { exit 7 }
Write-Output ("PRIVATE-STDOUT:" + $env:N3_WRAPPER_EXPECTED_ROOT)
[Console]::Error.WriteLine("PRIVATE-STDERR:" + $env:N3_WRAPPER_EXPECTED_ROOT)
if ($env:N3_WRAPPER_MODE -eq 'missing') { exit 3 }
if ($env:N3_WRAPPER_MODE -eq 'failure') {
    Write-Output 'N3_DEFORMATION_JSON:{"schema":"n3.blender-deformation-matrix","version":1,"status":"threshold-failure","vertex_thresholds_applied":false,"metre_approved":false,"release_approved":false}'
    exit 1
}
Write-Output 'N3_DEFORMATION_JSON:{"schema":"n3.blender-deformation-matrix","version":1,"status":"preview-regression-only","vertex_thresholds_applied":false,"metre_approved":false,"release_approved":false}'
exit 2
""",
            encoding="utf-8",
        )
        self.project = project
        self.secret = self.folder / f"{PRIVATE} corpus"
        self.arguments = self.folder / "arguments.json"
        (self.folder / "sitecustomize.py").write_text(
            "import sys\nprint('PRIVATE-STDERR: Python startup', file=sys.stderr)\n",
            encoding="utf-8",
        )
        self.environment = {
            **os.environ,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(self.folder),
            "N3_WRAPPER_ARGUMENTS": str(self.arguments),
            "N3_WRAPPER_EXPECTED_ROOT": str(self.secret),
            "TEMP": str(self.folder),
            "TMP": str(self.folder),
            "TMPDIR": str(self.folder),
        }

    def _invoke(
        self,
        *args: str,
        mode: str = "preview",
        shell: str | None = None,
        blender: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                shell or POWERSHELL,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(self.wrapper),
                "-BlenderPath",
                str(blender or self.fake),
                *args,
            ],
            cwd=self.project,
            env={**self.environment, "N3_WRAPPER_MODE": mode},
            text=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )

    def assert_redacted(self, result: subprocess.CompletedProcess[str]) -> None:
        output = result.stdout + result.stderr
        self.assertNotIn(PRIVATE.casefold(), output.casefold())
        self.assertNotIn(str(self.secret).casefold(), output.casefold())
        self.assertNotIn("PRIVATE-STDERR", output)
        self.assertNotIn("PRIVATE-STDOUT", output)

    def test_private_mode_reports_preview_and_filters_all_diagnostics(self) -> None:
        result = self._invoke("-PrivateDeformation", "-CorpusRoot", str(self.secret))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assert_redacted(result)
        self.assertIn('"status":"preview-regression-only"', result.stdout)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        arguments = json.loads(self.arguments.read_text(encoding="utf-8"))
        index = arguments.index("--python")
        self.assertTrue(arguments[index + 1].endswith("blender_deformation_matrix.py"))
        # PowerShell consumes the separator when the fake executable is a script.
        self.assertEqual(arguments[index + 2 :], ["--private"])
        self.assertNotIn(str(self.secret), arguments)

    @unittest.skipUnless(WINDOWS_POWERSHELL, "Windows PowerShell 5 is required")
    def test_native_stderr_preserves_report_and_exit_code_in_windows_powershell(
        self,
    ) -> None:
        source = self.folder / "native_blender.cs"
        executable = self.folder / "native_blender.exe"
        compiler = self.folder / "compile_native.ps1"
        source.write_text(
            r"""
using System;
class NativeBlender {
    static int Main(string[] args) {
        if (args.Length == 1 && args[0] == "--version") {
            Console.Error.WriteLine("PRIVATE-STDERR: version diagnostic");
            Console.WriteLine("Blender 5.2.2 LTS");
            return 0;
        }
        string secret = Environment.GetEnvironmentVariable("N3_WRAPPER_EXPECTED_ROOT");
        if (Environment.GetEnvironmentVariable("N3_BLENDER_DEFORMATION_CORPUS") != secret)
            return 8;
        Console.WriteLine("PRIVATE-STDOUT:" + secret);
        Console.Error.WriteLine("PRIVATE-STDERR:" + secret);
        string mode = Environment.GetEnvironmentVariable("N3_WRAPPER_MODE");
        if (mode == "missing") return 3;
        string status = mode == "failure" ? "threshold-failure"
            : mode == "invalid-pass" ? "pass" : "preview-regression-only";
        string approved = mode == "approved" ? "true"
            : mode == "string-approval" ? "\"false\"" : "false";
        Console.WriteLine("N3_DEFORMATION_JSON:{\"schema\":\"n3.blender-deformation-matrix\","
            + "\"version\":1,\"status\":\"" + status + "\","
            + "\"vertex_thresholds_applied\":false,\"metre_approved\":false,"
            + "\"release_approved\":" + approved + "}");
        if (mode == "failure") return 1;
        if (mode == "inconsistent-zero") return 0;
        if (mode == "nonzero") return 7;
        return 2;
    }
}
""",
            encoding="utf-8",
        )
        compiler.write_text(
            "param([string]$Source, [string]$Output)\n"
            "Add-Type -Path $Source -OutputAssembly $Output -OutputType ConsoleApplication\n",
            encoding="utf-8",
        )
        built = subprocess.run(
            [
                WINDOWS_POWERSHELL,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(compiler),
                str(source),
                str(executable),
            ],
            cwd=self.project,
            env=self.environment,
            text=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
        self.assertTrue(executable.is_file())
        shells = {WINDOWS_POWERSHELL, POWERSHELL}
        for shell in shells:
            for mode, expected_code, status in (
                ("preview", 2, "preview-regression-only"),
                ("failure", 1, "threshold-failure"),
                ("nonzero", 7, "preview-regression-only"),
                ("inconsistent-zero", 2, "preview-regression-only"),
                ("missing", 2, "incomplete"),
                ("invalid-pass", 2, "incomplete"),
                ("approved", 2, "incomplete"),
                ("string-approval", 2, "incomplete"),
            ):
                with self.subTest(shell=shell, mode=mode):
                    result = self._invoke(
                        "-PrivateDeformation",
                        "-CorpusRoot",
                        str(self.secret),
                        mode=mode,
                        shell=shell,
                        blender=executable,
                    )
                    self.assertEqual(
                        result.returncode, expected_code, result.stdout + result.stderr
                    )
                    self.assert_redacted(result)
                    report = json.loads(result.stdout)
                    self.assertEqual(report["status"], status)
                    self.assertFalse(report["metre_approved"])
                    self.assertFalse(report["release_approved"])
                    if mode not in {
                        "missing",
                        "invalid-pass",
                        "approved",
                        "string-approval",
                    }:
                        self.assertNotIn("failure", report)
                    else:
                        self.assertEqual(report["failure"], "runner-output")

    def test_private_failure_and_missing_report_fail_closed_without_leaks(self) -> None:
        for mode, status in (("failure", 1), ("missing", 2)):
            with self.subTest(mode=mode):
                result = self._invoke(
                    "-PrivateDeformation", "-CorpusRoot", str(self.secret), mode=mode
                )
                self.assertEqual(
                    result.returncode, status, result.stdout + result.stderr
                )
                self.assert_redacted(result)
                self.assertIn('"status":"', result.stdout)

    def test_requires_explicit_private_switch_and_cannot_combine_archive_modes(
        self,
    ) -> None:
        for arguments in (
            ("-PrivateDeformation",),
            ("-CorpusRoot", str(self.secret)),
            ("-PrivateDeformation", "-CorpusRoot", str(self.secret), "-BuildArchive"),
            (
                "-PrivateDeformation",
                "-CorpusRoot",
                str(self.secret),
                "-ArchivePath",
                "unused.zip",
            ),
        ):
            with self.subTest(arguments=arguments):
                result = self._invoke(*arguments)
                self.assertNotEqual(result.returncode, 0)
                self.assert_redacted(result)


if __name__ == "__main__":
    unittest.main()
