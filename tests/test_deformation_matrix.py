from __future__ import annotations

from dataclasses import replace
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from types import SimpleNamespace
import unittest
import uuid

from n3_blender.animation import AnimationClip, AnimationKey, BoneTrack, parse_character_ba
from n3_blender.package import parse_pak
from tests.fixtures import make_ba, make_bm, make_pak, make_record, make_skin
from tools import deformation_matrix as matrix


ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "tools" / "deformation_matrix.py"
PRIVATE = "PRIVATE_DO_NOT_EMIT"


def _translation(x: float, y: float, z: float = 0.0) -> matrix.Matrix:
    return (
        (1.0, 0.0, 0.0, 0.0),
        (0.0, 1.0, 0.0, 0.0),
        (0.0, 0.0, 1.0, 0.0),
        (x, y, z, 1.0),
    )


def _bone(index: int, name: str, inverse_bind: matrix.Matrix = matrix.IDENTITY):
    return SimpleNamespace(index=index, name=name, inverse_bind_matrix=inverse_bind)


def _influence(indices: tuple[int, ...], weights: tuple[float, ...]):
    return SimpleNamespace(bone_indices=indices, weights=weights)


def _record(palette, positions, influences):
    return SimpleNamespace(
        bone_palette=palette, positions=positions, skin_influences=influences
    )


class OracleMathTests(unittest.TestCase):
    def assertMatrixAlmostEqual(self, actual, expected, places: int = 12) -> None:
        for actual_row, expected_row in zip(actual, expected, strict=True):
            for value, reference in zip(actual_row, expected_row, strict=True):
                self.assertAlmostEqual(value, reference, places=places)

    def assertPointAlmostEqual(self, actual, expected, places: int = 12) -> None:
        for value, reference in zip(actual, expected, strict=True):
            self.assertAlmostEqual(value, reference, places=places)

    def test_noncommuting_scale_rotation_and_parent_child_order(self) -> None:
        quarter_turn = (0.0, 0.0, math.sqrt(0.5), math.sqrt(0.5))
        local = matrix.local_matrix((4, 5, 0), quarter_turn, (2, 3, 4))
        self.assertPointAlmostEqual(matrix.transform_point_row((1, 0, 0), local), (4, 7, 0))
        self.assertPointAlmostEqual(matrix.transform_point_row((0, 1, 0), local), (1, 5, 0))

        parent = matrix.local_matrix((10, 0, 0), quarter_turn, (1, 1, 1))
        child = _translation(2, 0)
        globals_ = matrix.hierarchical_globals((parent, child), (None, 0))
        self.assertPointAlmostEqual(matrix.transform_point_row((0, 0, 0), globals_[1]), (10, 2, 0))
        wrong_order = matrix.multiply(parent, child)
        self.assertPointAlmostEqual(matrix.transform_point_row((0, 0, 0), wrong_order), (12, 0, 0))

    def test_noncommuting_rebase_and_explicit_basis_conversion(self) -> None:
        source_rest = _translation(2, 0)
        source_pose = (
            (0.0, 1.0, 0.0, 0.0),
            (-1.0, 0.0, 0.0, 0.0),
            (0.0, 0.0, 1.0, 0.0),
            (3.0, 4.0, 0.0, 1.0),
        )
        target_rest = (
            (0.0, -1.0, 0.0, 0.0),
            (1.0, 0.0, 0.0, 5.0),
            (0.0, 0.0, 1.0, 0.0),
            (0.0, 0.0, 0.0, 1.0),
        )
        expected = (
            (-1.0, 0.0, 0.0, -2.0),
            (0.0, -1.0, 0.0, 2.0),
            (0.0, 0.0, 1.0, 0.0),
            (0.0, 0.0, 0.0, 1.0),
        )
        actual = matrix.rebase_target_pose(source_pose, source_rest, target_rest, matrix.IDENTITY)
        self.assertMatrixAlmostEqual(actual, expected)

        basis = (
            (2.0, 0.0, 0.0, 0.0),
            (0.0, 2.0, 0.0, 0.0),
            (0.0, 0.0, 2.0, 0.0),
            (0.0, 0.0, 0.0, 1.0),
        )
        converted = matrix.rebase_target_pose(
            _translation(1, 2, 3), matrix.IDENTITY, matrix.IDENTITY, basis
        )
        self.assertMatrixAlmostEqual(
            converted,
            (
                (1, 0, 0, 2),
                (0, 1, 0, 4),
                (0, 0, 1, 6),
                (0, 0, 0, 1),
            ),
        )
        rotation_basis = (
            (0.0, -1.0, 0.0, 0.0),
            (1.0, 0.0, 0.0, 0.0),
            (0.0, 0.0, 1.0, 0.0),
            (0.0, 0.0, 0.0, 1.0),
        )
        converted = matrix.rebase_target_pose(
            _translation(1, 0), matrix.IDENTITY, matrix.IDENTITY, rotation_basis
        )
        self.assertMatrixAlmostEqual(
            converted,
            (
                (1, 0, 0, 0),
                (0, 1, 0, 1),
                (0, 0, 1, 0),
                (0, 0, 0, 1),
            ),
        )

    def test_general_inverse_and_singular_bind_or_basis(self) -> None:
        affine = (
            (2.0, 1.0, 0.0, 0.0),
            (0.0, 3.0, 1.0, 0.0),
            (0.0, 0.0, 4.0, 0.0),
            (5.0, -2.0, 3.0, 1.0),
        )
        self.assertMatrixAlmostEqual(matrix.multiply(affine, matrix.inverse(affine)), matrix.IDENTITY)
        singular = (
            (1, 0, 0, 0),
            (1, 0, 0, 0),
            (0, 0, 1, 0),
            (0, 0, 0, 1),
        )
        with self.assertRaises(matrix.OracleError):
            matrix.inverse(singular)
        with self.assertRaises(matrix.OracleError):
            matrix.rebase_target_pose(matrix.IDENTITY, singular, matrix.IDENTITY, matrix.IDENTITY)
        with self.assertRaises(matrix.OracleError):
            matrix.rebase_target_pose(matrix.IDENTITY, matrix.IDENTITY, matrix.IDENTITY, singular)
        with self.assertRaises(matrix.OracleError):
            matrix.inverse(((float("nan"), 0, 0, 0), *matrix.IDENTITY[1:]))

    def test_hierarchy_rejects_forward_cyclic_and_missing_parents(self) -> None:
        for parents in ((1, None), (None, 1), (None, -1), (None, True)):
            with self.subTest(parents=parents), self.assertRaises(matrix.OracleError):
                matrix.hierarchical_globals((matrix.IDENTITY, matrix.IDENTITY), parents)
        with self.assertRaises(matrix.OracleError):
            matrix.hierarchical_globals((matrix.IDENTITY,), ())
        self.assertEqual(
            matrix.hierarchical_globals((matrix.IDENTITY, matrix.IDENTITY), (None, None)),
            (matrix.IDENTITY, matrix.IDENTITY),
        )

    def test_duplicate_keys_last_value_and_interpolated_slerp(self) -> None:
        keys = (
            AnimationKey(0, (0.0, 0.0, 0.0)),
            AnimationKey(1, (1.0, 0.0, 0.0)),
            AnimationKey(1, (3.0, 0.0, 0.0)),
            AnimationKey(3, (7.0, 0.0, 0.0)),
        )
        self.assertEqual(matrix.sample_keys(keys, 1, (9, 0, 0)), (3, 0, 0))
        self.assertEqual(matrix.sample_keys(keys, 2, (9, 0, 0)), (5, 0, 0))
        self.assertEqual(matrix.sample_keys(keys, -1, (9, 0, 0)), (9, 0, 0))
        scale = (AnimationKey(0, (1, 1, 1)), AnimationKey(2, (3, 1, 1)))
        self.assertEqual(matrix.sample_keys(scale, 1, (1, 1, 1)), (2, 1, 1))
        rotation = (
            AnimationKey(0, (0.0, 0.0, 0.0, 1.0)),
            AnimationKey(2, (0.0, 0.0, 1.0, 0.0)),
        )
        halfway = matrix.sample_keys(rotation, 1, (0, 0, 0, 1), quaternion=True)
        self.assertPointAlmostEqual(
            matrix.transform_point_row((1, 0, 0), matrix.local_matrix((0, 0, 0), halfway, (1, 1, 1))),
            (0, 1, 0),
        )
        antipodal = (rotation[0], AnimationKey(2, (0.0, 0.0, 0.0, -1.0)))
        self.assertEqual(
            matrix.sample_keys(antipodal, 1, (0, 0, 0, 1), quaternion=True),
            (0, 0, 0, 1),
        )
        self.assertEqual(matrix._quaternion_distance((0.6, 0, 0, 0.8), (0.6, 0, 0, 0.8)), 0)
        with self.assertRaises(matrix.OracleError):
            matrix.sample_keys(tuple(reversed(keys)), 1, (0, 0, 0))
        with self.assertRaises(matrix.OracleError):
            matrix.sample_keys((AnimationKey(-1, (0, 0, 0)),), 0, (0, 0, 0))
        with self.assertRaises(matrix.OracleError):
            matrix.sample_keys((AnimationKey(0, (0, 0, 0, 0)),), 0, (0, 0, 0, 1), quaternion=True)

    def test_pose_rejects_unsupported_track_and_invalid_frame(self) -> None:
        animation = parse_character_ba(make_ba())
        clip = animation.clips[0]
        bad_track = replace(clip.tracks[0], interpolation_mode=1)
        bad_animation = replace(animation, clips=(replace(clip, tracks=(bad_track,)),))
        with self.assertRaises(matrix.OracleError):
            matrix.source_pose(bad_animation, 0, 0)
        with self.assertRaises(matrix.OracleError):
            matrix.source_pose(animation, 0, clip.frame_count)
        with self.assertRaises(matrix.OracleError):
            matrix.source_pose(animation, 3, 0)

    def test_synthetic_reader_pose_composes_parent_and_child_tracks(self) -> None:
        animation = parse_character_ba(
            make_ba(
                frame_counts=(3,),
                include_child=True,
                translation_frames=(0, 2),
                rotation_frames=(0, 2),
            )
        )
        first = matrix.source_pose(animation, 0, 0)
        last = matrix.source_pose(animation, 0, 2)
        self.assertPointAlmostEqual(matrix.transform_point_row((1, 0, 0), first[1]), (1, 1, 0), places=6)
        self.assertPointAlmostEqual(matrix.transform_point_row((1, 0, 0), last[1]), (2, 1, 0), places=6)

    def test_root_rotation_coverage_when_translation_is_static(self) -> None:
        track = BoneTrack(
            bone_index=0,
            translation_keys=(
                AnimationKey(0, (0, 0, 0)),
                AnimationKey(2, (0, 0, 0)),
            ),
            rotation_keys=(
                AnimationKey(0, (0, 0, 0, 1)),
                AnimationKey(2, (0, 0, math.sqrt(0.5), math.sqrt(0.5))),
            ),
            scale_keys=(),
        )
        animation = SimpleNamespace(
            bones=(SimpleNamespace(index=0, parent_index=None),),
            clips=(AnimationClip(index=0, frame_count=3, tracks=(track,)),),
        )
        selection = matrix.clip_coverage(animation)[0]
        self.assertEqual(selection["root_translation_path_source_units"], 0)
        self.assertGreater(selection["root_rotation_travel_radians"], 1)
        self.assertIn("root-translation-coverage", selection["roles"])
        self.assertIn("root-rotation-travel", selection["roles"])

    def test_palette_order_weights_and_unused_out_of_range_index(self) -> None:
        animation = SimpleNamespace(bones=(_bone(0, "root"), _bone(1, "child")))
        model = SimpleNamespace(
            records=(
                _record(
                    ("CHILD", "ROOT"),
                    ((1, 0, 0), (0, 0, 0)),
                    (_influence((0, 1), (0.25, 0.75)), _influence((1, 65535), (1, 0))),
                ),
                _record(("ROOT", "CHILD"), ((1, 0, 0),), (_influence((0,), (1,)),)),
            )
        )
        vertices = matrix.prepare_vertices(model, animation)
        self.assertEqual(vertices[0][1], ((1, 0.25), (0, 0.75)))
        positions = matrix.skin_vertices(vertices, (_translation(0, 2), _translation(10, 0)))
        self.assertPointAlmostEqual(positions[0], (3.5, 1.5, 0))
        self.assertPointAlmostEqual(positions[1], (0, 2, 0))
        self.assertPointAlmostEqual(positions[2], (1, 2, 0))

    def test_palette_and_weight_rejections(self) -> None:
        animation = SimpleNamespace(bones=(_bone(0, "root"), _bone(1, "child")))
        cases = (
            _record(("missing",), ((0, 0, 0),), (_influence((0,), (1,)),)),
            _record(("root", "missing"), ((0, 0, 0),), (_influence((0,), (1,)),)),
            _record(("root",), ((0, 0, 0),), (_influence((1,), (1,)),)),
            _record(("root",), ((0, 0, 0),), (_influence((0, 0), (1.1, -0.1)),)),
            _record(("root",), ((0, 0, 0),), (_influence((0,), (0.5,)),)),
            _record(("root",), ((0, 0, 0),), (_influence((0,), (float("nan"),)),)),
            _record(("root",), ((0, 0, 0),), (_influence((0, 0), (1,)),)),
            _record(("root",), ((0, 0, 0),), ()),
        )
        for record in cases:
            with self.subTest(record=record), self.assertRaises(matrix.OracleError):
                matrix.prepare_vertices(SimpleNamespace(records=(record,)), animation)
        duplicate = SimpleNamespace(bones=(_bone(0, "root"), _bone(1, "ROOT")))
        with self.assertRaises(matrix.OracleError):
            matrix.prepare_vertices(SimpleNamespace(records=()), duplicate)

    def test_nonidentity_bind_closure_and_animated_weighted_skin(self) -> None:
        parent_rest = (
            (0.0, 1.0, 0.0, 0.0),
            (-1.0, 0.0, 0.0, 0.0),
            (0.0, 0.0, 1.0, 0.0),
            (10.0, 0.0, 0.0, 1.0),
        )
        parent_inverse = (
            (0.0, -1.0, 0.0, 0.0),
            (1.0, 0.0, 0.0, 0.0),
            (0.0, 0.0, 1.0, 0.0),
            (0.0, 10.0, 0.0, 1.0),
        )
        child_inverse = (
            (0.0, -1.0, 0.0, 0.0),
            (1.0, 0.0, 0.0, 0.0),
            (0.0, 0.0, 1.0, 0.0),
            (-2.0, 10.0, 0.0, 1.0),
        )
        animation = SimpleNamespace(
            bones=(_bone(0, "root", parent_inverse), _bone(1, "child", child_inverse))
        )
        model = SimpleNamespace(
            records=(
                _record(
                    ("child", "root"),
                    ((10, 2, 0),),
                    (_influence((0, 1), (0.25, 0.75)),),
                ),
            )
        )
        prepared = matrix.prepare_vertices(model, animation)
        rest = matrix.hierarchical_globals((parent_rest, _translation(2, 0)), (None, 0))
        bind = matrix.deformation_matrices(animation, rest)
        for value in bind:
            self.assertMatrixAlmostEqual(value, matrix.IDENTITY)
        self.assertPointAlmostEqual(matrix.skin_vertices(prepared, bind)[0], (10, 2, 0))
        pose = matrix.hierarchical_globals((parent_rest, _translation(4, 0)), (None, 0))
        self.assertPointAlmostEqual(
            matrix.skin_vertices(prepared, matrix.deformation_matrices(animation, pose))[0],
            (10, 2.5, 0),
        )

    def test_per_bone_matrix_max_and_rms_across_frames(self) -> None:
        one = list(list(row) for row in matrix.IDENTITY)
        one[0][3] = 4
        two = list(list(row) for row in matrix.IDENTITY)
        two[1][2] = -2
        expected = ((matrix.IDENTITY, matrix.IDENTITY), (matrix.IDENTITY, matrix.IDENTITY))
        observed = ((one, matrix.IDENTITY), (matrix.IDENTITY, two))
        result = matrix.matrix_error_metrics(expected, observed)
        self.assertEqual(result["maximum_absolute_component_error"], 4)
        self.assertAlmostEqual(result["rms_component_error"], math.sqrt(20 / 64))
        self.assertEqual(result["per_bone"][0]["maximum_absolute_component_error"], 4)
        self.assertAlmostEqual(result["per_bone"][0]["rms_component_error"], math.sqrt(16 / 32))
        self.assertEqual(result["per_bone"][1]["maximum_absolute_component_error"], 2)
        self.assertAlmostEqual(result["per_bone"][1]["rms_component_error"], math.sqrt(4 / 32))
        self.assertAlmostEqual(result["maximum_per_bone_rms_component_error"], math.sqrt(16 / 32))
        with self.assertRaises(matrix.OracleError):
            matrix.matrix_error_metrics((), ())
        with self.assertRaises(matrix.OracleError):
            matrix.matrix_error_metrics(expected, (observed[0],))

    def test_per_vertex_max_and_rms_are_euclidean_across_frames(self) -> None:
        zero = (0.0, 0.0, 0.0)
        expected = ((zero, zero), (zero, zero))
        observed = (((3, 4, 0), zero), (zero, (0, 0, 2)))
        result = matrix.vertex_error_metrics(expected, observed)
        self.assertEqual(result["maximum_distance"], 5)
        self.assertAlmostEqual(result["rms_distance"], math.sqrt(29 / 4))
        self.assertAlmostEqual(result["per_vertex"][0]["rms_distance"], math.sqrt(25 / 2))
        self.assertEqual(result["per_vertex"][1]["maximum_distance"], 2)
        self.assertAlmostEqual(result["per_vertex"][1]["rms_distance"], math.sqrt(4 / 2))
        self.assertAlmostEqual(result["maximum_per_vertex_rms_distance"], math.sqrt(25 / 2))
        with self.assertRaises(matrix.OracleError):
            matrix.vertex_error_metrics(expected, ((zero,), (zero,)))
        with self.assertRaises(matrix.OracleError):
            matrix.vertex_error_metrics(((zero,),), (((float("nan"), 0, 0),),))


class MatrixCorpusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.parent = ROOT / ".deformation-matrix-tests"
        self.parent.mkdir(exist_ok=True)
        self.directory = self.parent / f"case-{uuid.uuid4().hex}"
        self.directory.mkdir()
        self.root = self.directory / PRIVATE
        self.root.mkdir()
        animation = make_ba(
            frame_counts=(3, 4),
            include_child=True,
            rotation_frames=(0, 1, 1, 2),
            translation_frames=(0, 2),
            include_scale_keys=True,
            name_field_tail=b"PRIVATE_PADDING",
        )
        record = make_record(
            name=PRIVATE,
            positions=[(0, 0, 0), (1, 0, 0), (0, 1, 0)],
            indices=[0, 1, 2],
            bone_palette=("B_CHILD", "B_ROOT"),
            bone_indices=[(0, 1), (1, 0), (0, 1)],
            bone_weights=[(0.25, 0.75), (1, 0), (0.5, 0.5)],
        )
        valid = make_bm([record], marker=2)
        rejected = make_bm([record], marker=1)
        entries = (
            ("Exact.skin", make_skin(model="Exact.bm", textures=())),
            ("Shared1.skin", make_skin(model="Shared1.bm", textures=())),
            ("Shared2.skin", make_skin(model="Shared2.bm", textures=())),
            ("Exact.bm", valid),
            ("Shared1.bm", valid),
            ("Shared2.bm", rejected),
            ("Exact.ba", animation),
            ("Shared.ba", animation),
        )
        self.resource = self.root / f"{PRIVATE}_char_res.pak"
        self.texture = self.root / f"{PRIVATE}_char_tex.pak"
        self.resource.write_bytes(make_pak(entries))
        self.texture.write_bytes(make_pak((("unused.36t", b"synthetic"),)))

    def tearDown(self) -> None:
        shutil.rmtree(self.directory)
        try:
            self.parent.rmdir()
        except OSError:
            pass

    def _cli(self, *args: object) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", str(CLI), *(str(arg) for arg in args)],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )

    def _assert_sanitized(self, *values: str) -> None:
        for value in values:
            for secret in (
                PRIVATE,
                str(self.directory),
                str(self.directory).replace("\\", "\\\\"),
                "B_ROOT",
                "B_CHILD",
                "Exact.skin",
                "Shared.ba",
                "PRIVATE_PADDING",
            ):
                with self.subTest(secret=secret):
                    self.assertNotIn(secret.casefold(), value.casefold())

    def test_matrix_classifies_exact_fallback_and_rejected_shared_member(self) -> None:
        report = matrix.build_matrix(self.root, shapes=((2, 2),))
        self.assertTrue(report["complete"])
        self.assertEqual(report["counts"]["candidates"], 3)
        self.assertEqual(report["counts"]["linked_candidates"], 3)
        self.assertEqual(report["counts"]["shared_members"], 1)
        self.assertEqual(
            report["target_candidate_gates"],
            {"accepted": 2, "character-non-marker-2": 1},
        )
        self.assertEqual(len(report["profiles"]), 1)
        profile = report["profiles"][0]
        self.assertEqual(profile["parser_eligible_candidates"], 2)
        self.assertEqual(profile["linked_member_occurrences"], 2)
        self.assertEqual(
            profile["linkage"],
            {"exact-model-stem": 1, "stripped-numeric-model-stem": 1},
        )
        self.assertEqual(profile["oracle_status"], "measured")
        evidence = profile["evidence"]
        self.assertEqual(evidence["mesh"]["vertices"], 3)
        self.assertEqual(evidence["animation"]["keys"]["scale"], 4)
        self.assertGreater(evidence["animation"]["repeated_keys"]["rotation"], 0)
        self.assertTrue(evidence["animation"]["coverage_available"]["repeated_source_key"])
        self.assertTrue(evidence["animation"]["coverage_available"]["source_scale_keys"])
        roles = {role for item in evidence["animation"]["selected_clips"] for role in item["roles"]}
        self.assertEqual(roles, {"high-rotation-travel", "root-translation-coverage", "repeated-source-key"})
        for item in evidence["animation"]["selected_clips"]:
            self.assertIn(0, item["sample_frames"])
            self.assertIn(item["frame_count"] - 1, item["sample_frames"])
            if "repeated-source-key" in item["roles"]:
                self.assertIn(1, item["sample_frames"])
                self.assertEqual(item["sampled_repeated_frame"], 1)
        closure = evidence["oracle"]["bind_self_consistency_source_space"]
        self.assertLess(closure["bind_deformation_vs_identity"]["maximum_absolute_component_error"], 1e-12)
        self.assertLess(closure["skinned_bind_vs_source_vertices"]["maximum_distance"], 1e-12)
        self.assertNotIn("per_bone", closure["bind_deformation_vs_identity"])
        self.assertNotIn("per_vertex", closure["skinned_bind_vs_source_vertices"])
        self.assertIsNone(evidence["oracle"]["blender_matrix_comparison"])
        self.assertIsNone(evidence["oracle"]["blender_vertex_comparison"])
        self.assertFalse(report["comparison_contract"]["evaluated_against_runtime"])
        self.assertFalse(report["comparison_contract"]["evaluated_against_blender"])
        self.assertEqual(report["target_rejections"][0]["candidate_gate"], "character-non-marker-2")
        shared = report["shared_animation_members"][0]
        self.assertEqual(shared["animation_parser"]["status"], "accepted")
        self.assertEqual(shared["candidate_gates"], {"accepted": 1, "character-non-marker-2": 1})
        self.assertEqual(shared["member_outcome_mixes"][0]["member_occurrences"], 1)
        self._assert_sanitized(json.dumps(report, sort_keys=True))

    def test_cli_is_deterministic_sanitized_and_byte_checks_snapshot(self) -> None:
        first = self._cli(self.root, "--shape", "2:2")
        second = self._cli(self.root, "--shape", "2:2")
        self.assertEqual((first.returncode, second.returncode), (0, 0), first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(
            first.stdout,
            json.dumps(
                json.loads(first.stdout), sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False
            ) + "\n",
        )
        self._assert_sanitized(first.stdout, first.stderr, second.stdout, second.stderr)
        snapshot = self.directory / "synthetic-snapshot.json"
        snapshot.write_text(first.stdout, encoding="ascii", newline="")
        match = self._cli(self.root, "--shape", "2:2", "--check", snapshot)
        self.assertEqual(match.returncode, 0)
        self.assertEqual(json.loads(match.stdout)["status"], "match")
        snapshot.write_text(first.stdout + " ", encoding="ascii", newline="")
        drift = self._cli(self.root, "--shape", "2:2", "--check", snapshot)
        self.assertEqual(drift.returncode, 1)
        self.assertEqual(json.loads(drift.stdout)["status"], "drift")
        self._assert_sanitized(match.stdout, match.stderr, drift.stdout, drift.stderr)

    def test_incomplete_discovery_and_invalid_cli_do_not_publish_paths(self) -> None:
        self.texture.unlink()
        incomplete = self._cli(self.root, "--shape", "2:2")
        self.assertEqual(incomplete.returncode, 2)
        self.assertFalse(json.loads(incomplete.stdout)["complete"])
        self.assertEqual(json.loads(incomplete.stdout)["discovery"]["missing_texture"], 1)
        invalid = self._cli(self.root / PRIVATE, "--shape", PRIVATE)
        self.assertEqual(invalid.returncode, 2)
        self.assertEqual(json.loads(invalid.stdout)["status"], "invalid")
        self._assert_sanitized(incomplete.stdout, incomplete.stderr, invalid.stdout, invalid.stderr)

    def test_missing_requested_shape_does_not_claim_completeness(self) -> None:
        report = matrix.build_matrix(self.root, shapes=((2, 2), (3, 4)))
        self.assertFalse(report["complete"])
        self.assertEqual(report["scope"]["covered_shapes"], [{"bones": 2, "clips": 2}])

    def test_shared_parser_failure_is_visible_even_when_model_fails_first(self) -> None:
        package = parse_pak(self.resource.read_bytes())
        entries = [(entry.name, package.member_bytes(entry)) for entry in package.entries]
        valid_model = package.member_bytes(package.lookup("Exact.bm").candidates[0])
        invalid_model = bytearray(valid_model)
        struct.pack_into(">I", invalid_model, 4, 0)
        invalid_animation = bytearray(make_ba())
        struct.pack_into(">f", invalid_animation, 24 + 4 + 255 * 2 + 3 * 4, 1.0)
        entries.extend(
            (
                ("Rejected1.skin", make_skin(model="Rejected1.bm", textures=())),
                ("Rejected2.skin", make_skin(model="Rejected2.bm", textures=())),
                ("Rejected1.bm", bytes(invalid_model)),
                ("Rejected2.bm", bytes(invalid_model)),
                ("Rejected.ba", bytes(invalid_animation)),
            )
        )
        self.resource.write_bytes(make_pak(tuple(entries)))
        report = matrix.build_matrix(self.root, shapes=((2, 2),))
        self.assertTrue(report["complete"])
        self.assertEqual(report["counts"]["shared_members"], 2)
        rejected = next(
            row for row in report["shared_animation_members"]
            if row["animation_parser"]["status"] == "ba-inverse-bind-profile"
        )
        self.assertEqual(rejected["candidate_gates"], {"bm-unsupported-header": 2})
        self.assertEqual(rejected["linkage"], {"stripped-numeric-model-stem": 2})
        self._assert_sanitized(json.dumps(report, sort_keys=True))

    def test_uncoded_format_rejections_make_classification_incomplete(self) -> None:
        package = parse_pak(self.resource.read_bytes())
        entries = [(entry.name, package.member_bytes(entry)) for entry in package.entries]
        animation = package.member_bytes(package.lookup("Exact.ba").candidates[0])
        record = make_record(
            name=PRIVATE,
            positions=[(0, 0, 0), (1, 0, 0), (0, 1, 0)],
            indices=[0, 1, 2],
            bone_palette=("MISSING_BONE",),
            bone_indices=[(0,), (0,), (0,)],
        )
        entries.extend(
            (
                ("Missing.skin", make_skin(model="Missing.bm", textures=())),
                ("Missing.bm", make_bm([record], marker=2)),
                ("Missing.ba", animation),
            )
        )
        self.resource.write_bytes(make_pak(tuple(entries)))
        report = matrix.build_matrix(self.root, shapes=((2, 2),))
        self.assertFalse(report["complete"])
        self.assertEqual(report["counts"]["unclassified_candidate_rejections"], 1)
        self.assertEqual(report["target_candidate_gates"]["other-format-rejection"], 1)
        self._assert_sanitized(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    unittest.main()
