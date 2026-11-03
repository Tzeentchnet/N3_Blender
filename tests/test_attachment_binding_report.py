from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock

from n3_blender.errors import N3FormatError
from n3_blender.package import PackageFile, parse_pak
from tests.fixtures import (
    make_36t_raw,
    make_ba,
    make_bm,
    make_pak,
    make_record,
    make_skin,
)
from tools import attachment_binding_report as report

ROOT = Path(__file__).resolve().parent.parent
SECRET = "PRIVATE_ATTACHMENT_NAME_DO_NOT_EMIT"
Matrix = tuple[tuple[float, ...], ...]
IDENTITY_MATRIX: Matrix = (
    (1.0, 0.0, 0.0, 0.0),
    (0.0, 1.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
)


def _mm(*matrices: Matrix) -> Matrix:
    result = IDENTITY_MATRIX
    for matrix in matrices:
        result = tuple(
            tuple(sum(result[i][k] * matrix[k][j] for k in range(4)) for j in range(4))
            for i in range(4)
        )
    return result


def _translation(x: float, y: float, z: float) -> Matrix:
    return (
        (1.0, 0.0, 0.0, x),
        (0.0, 1.0, 0.0, y),
        (0.0, 0.0, 1.0, z),
        (0.0, 0.0, 0.0, 1.0),
    )


def _scale(x: float, y: float, z: float) -> Matrix:
    return (
        (x, 0.0, 0.0, 0.0),
        (0.0, y, 0.0, 0.0),
        (0.0, 0.0, z, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    )


def _rotation(axis: str, degrees: float) -> Matrix:
    radians = math.radians(degrees)
    c, s = math.cos(radians), math.sin(radians)
    if axis == "x":
        return ((1, 0, 0, 0), (0, c, -s, 0), (0, s, c, 0), (0, 0, 0, 1))
    if axis == "y":
        return ((c, 0, s, 0), (0, 1, 0, 0), (-s, 0, c, 0), (0, 0, 0, 1))
    return ((c, -s, 0, 0), (s, c, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))


def _transpose(matrix: Matrix) -> Matrix:
    return tuple(tuple(matrix[j][i] for j in range(4)) for i in range(4))


def _locator(seed: str, index: int = 0) -> dict[str, object]:
    return {
        "archive_sha256": hashlib.sha256((seed + "archive").encode()).hexdigest(),
        "archive_path_sha256": hashlib.sha256((seed + "path").encode()).hexdigest(),
        "archive_occurrence": 0,
        "member_index": index,
        "member_sha256": hashlib.sha256((seed + "member").encode()).hexdigest(),
    }


def _capture(
    *,
    capture_id: str = "first",
    character: dict[str, object] | None = None,
    loadout: str = "loadout-one",
    local: Matrix | None = None,
    offsets: tuple[Matrix, ...] | None = None,
    motions: tuple[Matrix, ...] | None = None,
    actor_states: tuple[Matrix, ...] | None = None,
) -> dict:
    character = character or _locator("a")
    animation, descriptor, model = _locator("b"), _locator("c"), _locator("d")
    character_table, item_table = _locator("table-character"), _locator("table-item")
    local = local or _mm(
        _translation(1.0, 2.0, 3.0), _rotation("z", 35), _scale(1.2, 0.8, 1.5)
    )
    offsets = offsets or (IDENTITY_MATRIX, IDENTITY_MATRIX, IDENTITY_MATRIX)
    motions = motions or (IDENTITY_MATRIX, _rotation("x", 90), _rotation("y", 90))
    pivot = _mm(_translation(0.4, -0.8, 0.2), _rotation("x", 25))
    rest = _mm(_translation(4.0, -2.0, 1.0), _rotation("z", 30))
    actor_states = actor_states or (
        _translation(1234.56789, 8, 2),
        _mm(_translation(13, -9, 3), _rotation("z", 45), _scale(1.3, 1.3, 1.3)),
        _mm(_translation(-5, 11, 4), _rotation("y", -20), _scale(0.8, 0.8, 0.8)),
    )
    identity = {
        "character_table_members": [character_table],
        "item_table_members": [item_table],
        "character_members": [character],
        "animation_members": [animation],
        "weapon_descriptor_members": [descriptor],
        "weapon_model_members": [model],
        "character_row": 0,
        "item_row": 4,
        "loadout": loadout,
        "socket_ordinal": 12,
        "model_record_index": 1,
        "actor_instance": "private-actor",
        "actor_generation": 1,
        "attachment_instance": "private-weapon-instance",
        "attachment_generation": 4,
    }
    lifecycle = {
        "actor_create": 0,
        "actor_resolve": 1,
        "attachment_create": 2,
        "attachment_resolve": 3,
        "attachment_destroy": 50,
        "actor_destroy": 60,
        "resolved_character_table_member": character_table,
        "resolved_item_table_member": item_table,
        "resolved_character_member": character,
        "resolved_animation_member": animation,
        "resolved_weapon_descriptor_member": descriptor,
        "resolved_weapon_model_member": model,
    }
    samples = []
    for index, (actor, motion, offset) in enumerate(
        zip(actor_states, motions, offsets, strict=True)
    ):
        bone = _mm(actor, rest, motion)
        attachment = _mm(bone, offset, local, pivot)
        samples.append(
            {
                "sequence": 10 + index,
                "actor_instance": identity["actor_instance"],
                "actor_generation": identity["actor_generation"],
                "attachment_instance": identity["attachment_instance"],
                "attachment_generation": identity["attachment_generation"],
                "socket_ordinal": identity["socket_ordinal"],
                "clip_index": 2 if index < 2 else 4,
                "phase": index * 1.25,
                "pose": "rest-like" if index == 0 else "motion",
                "state_id": "PRIVATE_STATE_" + str(index),
                "actor_world": actor,
                "bone_world": bone,
                "attachment_world": attachment,
                "model_pivot": pivot,
                "attachment_space": "model-record",
                "state_offset": offset,
                "state_offset_space": "bone-local",
            }
        )
    return {
        "schema": report.CONTROLLED_SCHEMA,
        "version": 1,
        "origin": "synthetic",
        "capture_id": capture_id,
        "identity": identity,
        "lifecycle": lifecycle,
        "convention": {
            "matrix_layout": "nested-rows-4x4",
            "vectors": "column-vector",
            "handedness": "right",
            "up_axis": "z",
            "forward_axis": "y",
            "units_per_meter": 1.0,
            "coordinate_space": "common-world",
        },
        "samples": samples,
    }


def _empty_control(candidate: dict) -> dict:
    character = candidate["identity"]["character_members"][0]
    return {
        "schema": report.CONTROL_SCHEMA,
        "version": 1,
        "origin": "synthetic",
        "capture_id": "control",
        "identity": {
            "character_table_members": candidate["identity"]["character_table_members"],
            "item_table_members": candidate["identity"]["item_table_members"],
            "character_members": [character],
            "animation_members": candidate["identity"]["animation_members"],
            "character_row": candidate["identity"]["character_row"],
            "actor_instance": "control-actor",
            "actor_generation": 9,
            "loadout": "unequipped",
            "item_row": None,
            "socket_ordinal": candidate["identity"]["socket_ordinal"],
        },
        "lifecycle": {
            "actor_create": 1,
            "actor_resolve": 2,
            "actor_destroy": 20,
            "resolved_character_table_member": candidate["identity"][
                "character_table_members"
            ][0],
            "resolved_item_table_member": candidate["identity"]["item_table_members"][
                0
            ],
            "resolved_character_member": character,
            "resolved_animation_member": candidate["identity"]["animation_members"][0],
        },
        "convention": copy.deepcopy(candidate["convention"]),
        "slot_observation": {
            "coverage": "complete",
            "samples": [
                {
                    "sequence": sequence,
                    "actor_instance": "control-actor",
                    "actor_generation": 9,
                    "socket_ordinal": candidate["identity"]["socket_ordinal"],
                    "clip_index": 0,
                    "phase": index,
                    "pose": "rest-like" if index == 0 else "motion",
                    "state_id": "control-state",
                    "actor_world": IDENTITY_MATRIX,
                    "bone_world": IDENTITY_MATRIX,
                    "state": "empty",
                    "attachment_instance": None,
                    "attachment_generation": None,
                    "absence_observed": True,
                }
                for index, sequence in enumerate((5, 10))
            ],
            "state": "empty",
            "absence_observed": True,
            "weapon_descriptor_members": [],
            "weapon_model_members": [],
        },
    }


class ResidualOracleTests(unittest.TestCase):
    def test_noncommuting_motion_separates_actor_pivot_and_state_offsets(self) -> None:
        offsets = (
            IDENTITY_MATRIX,
            _translation(0.3, 0, 0),
            _mm(_rotation("z", 25), _translation(0, 1, 0)),
        )
        capture = _capture(offsets=offsets)
        result = report.assess_capture(capture)
        self.assertEqual(result["status"], "stable-candidate")
        self.assertFalse(result["binding_is_proven"])
        self.assertTrue(result["motion_sufficient"])
        self.assertGreater(result["motion_max_degrees"], 89.9)
        self.assertGreater(result["motion_commutator_max"], 0.1)
        self.assertFalse(result["raw_local_stable"])
        self.assertGreater(result["state_offset_variation_frobenius"], 0.1)
        local = result["state_offset_normalized"]
        self.assertLess(local["translation_max_source_units"], 1e-9)
        self.assertLess(local["angular_max_degrees"], 1e-5)
        self.assertLess(local["scale_max_relative_delta"], 1e-9)
        self.assertLess(local["local_relative_frobenius_max"], 1e-9)
        self.assertLess(result["actor_factorization_relative_residual_max"], 1e-9)
        self.assertLess(result["world_reconstruction_relative_residual_max"], 1e-9)
        self.assertAlmostEqual(local["determinant_min"], 1.44, places=9)
        self.assertNotIn("1234.56789", json.dumps(result))
        self.assertNotIn("PRIVATE_STATE", json.dumps(result))

    def test_translation_angle_and_scale_drift_are_distinct(self) -> None:
        capture = _capture()
        sample = capture["samples"][2]
        sample["attachment_world"] = _mm(
            sample["bone_world"],
            _translation(3, 2, 3),
            _rotation("z", 60),
            _scale(2.4, 0.8, 1.5),
            sample["model_pivot"],
        )
        result = report.assess_capture(capture)
        self.assertEqual(result["status"], "unstable")
        metrics = result["state_offset_normalized"]
        self.assertAlmostEqual(metrics["translation_max_source_units"], 2.0, places=8)
        self.assertAlmostEqual(metrics["angular_max_degrees"], 25.0, places=7)
        self.assertAlmostEqual(metrics["scale_max_relative_delta"], 1.0, places=8)
        self.assertGreater(metrics["local_relative_frobenius_max"], 0.1)
        self.assertGreater(result["world_reconstruction_relative_residual_max"], 0)

    def test_mirror_parity_and_scale_are_explicit_not_silently_removed(self) -> None:
        mirrored = _capture(local=_mm(_rotation("y", 12), _scale(-2, 3, 4)))
        result = report.assess_capture(mirrored)
        self.assertEqual(result["status"], "stable-candidate")
        self.assertTrue(result["reflection_requires_review"])
        metrics = result["state_offset_normalized"]
        self.assertTrue(metrics["negative_determinant_observed"])
        self.assertFalse(metrics["determinant_sign_changed"])
        self.assertAlmostEqual(metrics["determinant_min"], -24.0, places=8)
        self.assertAlmostEqual(metrics["scale_min"], 2.0, places=8)
        self.assertAlmostEqual(metrics["scale_max"], 4.0, places=8)
        self.assertFalse(result["binding_is_proven"])
        sample = mirrored["samples"][2]
        sample["attachment_world"] = _mm(
            sample["bone_world"], _scale(2, 3, 4), sample["model_pivot"]
        )
        changed = report.assess_capture(mirrored)
        self.assertEqual(changed["status"], "unstable")
        self.assertTrue(changed["state_offset_normalized"]["determinant_sign_changed"])

    def test_row_vector_conversion_preserves_results_and_declared_handedness(
        self,
    ) -> None:
        capture = _capture()
        expected = report.assess_capture(capture)
        capture["convention"]["vectors"] = "row-vector"
        capture["convention"]["handedness"] = "left"
        for sample in capture["samples"]:
            for key in (
                "actor_world",
                "bone_world",
                "attachment_world",
                "model_pivot",
                "state_offset",
            ):
                sample[key] = _transpose(sample[key])
        actual = report.assess_capture(capture)
        self.assertEqual(actual["status"], "stable-candidate")
        self.assertEqual(
            actual["state_offset_normalized"], expected["state_offset_normalized"]
        )
        self.assertFalse(actual["reflection_requires_review"])

    def test_actor_nonuniform_scale_and_mirror_cancel_before_local_metrics(
        self,
    ) -> None:
        actors = (
            _mm(_translation(1, 2, 3), _scale(-2, 3, 4)),
            _mm(_translation(9, -3, 2), _rotation("y", 35), _scale(-4, 2, 3)),
            _mm(_translation(-5, 6, 1), _rotation("z", 80), _scale(-1, 5, 2)),
        )
        result = report.assess_capture(_capture(actor_states=actors))
        self.assertEqual(result["status"], "stable-candidate")
        self.assertEqual(
            result["component_determinants"]["actor_world"]["negative_count"], 3
        )
        self.assertEqual(
            result["component_determinants"]["bone_world"]["negative_count"], 3
        )
        self.assertFalse(result["reflection_requires_review"])
        self.assertAlmostEqual(
            result["state_offset_normalized"]["determinant_min"], 1.44, places=8
        )
        self.assertLess(result["actor_factorization_absolute_residual_max"], 1e-9)

    def test_instance_space_does_not_remove_pivot_and_pivot_changes_are_flagged(
        self,
    ) -> None:
        local = _mm(
            _translation(1.0, 2.0, 3.0),
            _rotation("z", 35),
            _scale(1.2, 0.8, 1.5),
        )
        instance = _capture(local=local)
        for sample in instance["samples"]:
            sample["attachment_space"] = "instance"
            sample["attachment_world"] = _mm(
                sample["bone_world"], sample["state_offset"], local
            )
        self.assertEqual(report.assess_capture(instance)["status"], "stable-candidate")

        changed = _capture(local=local)
        sample = changed["samples"][2]
        sample["model_pivot"] = _mm(sample["model_pivot"], _translation(1, 0, 0))
        sample["attachment_world"] = _mm(
            sample["bone_world"], local, sample["model_pivot"]
        )
        result = report.assess_capture(changed)
        self.assertEqual(result["status"], "unstable")
        self.assertGreater(result["model_pivot_variation_frobenius"], 0.9)
        self.assertLess(
            result["state_offset_normalized"]["local_relative_frobenius_max"], 1e-9
        )

    def test_translation_metrics_use_declared_units_without_changing_source_values(
        self,
    ) -> None:
        capture = _capture()
        capture["convention"]["units_per_meter"] = 100
        sample = capture["samples"][2]
        sample["attachment_world"] = _mm(
            sample["bone_world"],
            _translation(3, 2, 3),
            _rotation("z", 35),
            _scale(1.2, 0.8, 1.5),
            sample["model_pivot"],
        )
        metrics = report.assess_capture(capture)["state_offset_normalized"]
        self.assertAlmostEqual(metrics["translation_max_source_units"], 2.0, places=8)
        self.assertAlmostEqual(
            metrics["translation_max_meters_declared_units"], 0.02, places=8
        )

    def test_singular_world_pivot_and_offset_never_yield_a_binding(self) -> None:
        for field in (
            "actor_world",
            "bone_world",
            "attachment_world",
            "model_pivot",
            "state_offset",
        ):
            with self.subTest(field=field):
                capture = _capture()
                capture["samples"][1][field] = _scale(0, 1, 1)
                result = report.assess_capture(capture)
                self.assertEqual(result["status"], "invalid")
                self.assertIn(
                    "matrix.singular_or_ill_conditioned", result["invalid_fields"]
                )
                self.assertFalse(result["binding_is_proven"])
                self.assertNotIn("state_offset_normalized", result)

    def test_commuting_large_motion_is_not_sufficient(self) -> None:
        capture = _capture(motions=(IDENTITY_MATRIX, _rotation("x", 90), _rotation("x", 120)))
        result = report.assess_capture(capture)
        self.assertEqual(result["status"], "motion-insufficient")
        self.assertGreater(result["motion_max_degrees"], 100)
        self.assertLess(result["motion_commutator_max"], 1e-9)
        self.assertFalse(result["motion_sufficient"])

    def test_ambiguity_lifecycle_and_missing_matrix_fail_closed(self) -> None:
        capture = _capture()
        duplicate = copy.deepcopy(capture["identity"]["weapon_model_members"][0])
        duplicate["member_index"] = 7
        capture["identity"]["weapon_model_members"].append(duplicate)
        result = report.assess_capture(capture)
        self.assertEqual(result["status"], "identity-ambiguous")
        self.assertEqual(result["ambiguous_fields"], ["identity.weapon_model_members"])
        capture = _capture()
        capture["samples"][1]["attachment_generation"] += 1
        self.assertEqual(report.assess_capture(capture)["status"], "invalid")
        capture = _capture()
        del capture["samples"][1]["bone_world"]
        result = report.assess_capture(capture)
        self.assertEqual(result["status"], "incomplete")
        self.assertIn("samples[1].bone_world", result["missing_fields"])
        capture = _capture()
        capture["lifecycle"]["attachment_destroy"] = 11
        self.assertEqual(report.assess_capture(capture)["status"], "invalid")

    def test_shear_and_nonfinite_components_are_not_accepted(self) -> None:
        capture = _capture()
        sample = capture["samples"][0]
        shear: Matrix = ((1, 0.5, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))
        for sample in capture["samples"]:
            sample["attachment_world"] = _mm(
                sample["bone_world"], shear, sample["model_pivot"]
            )
        result = report.assess_capture(capture)
        self.assertEqual(result["status"], "unstable")
        self.assertGreater(result["state_offset_normalized"]["shear_max"], 0.1)
        capture["samples"][1]["bone_world"] = (
            (float("nan"), 0, 0, 0), *IDENTITY_MATRIX[1:]
        )
        self.assertEqual(report.assess_capture(capture)["status"], "invalid")


class ControlTests(unittest.TestCase):
    def test_unequipped_control_and_independent_second_character(self) -> None:
        candidate = _capture()
        second = _capture(capture_id="second", character=_locator("e"))
        result = report.assess_controls(candidate, _empty_control(candidate), second)
        self.assertEqual(result["control"], "declared-eligible")
        self.assertTrue(result["declared_controls_sufficient"])
        self.assertFalse(result["binding_is_proven"])

    def test_absence_requires_observed_slot_lifecycle_and_matching_character(
        self,
    ) -> None:
        candidate = _capture()
        second = _capture(capture_id="second", character=_locator("e"))
        mutations = (
            lambda c: c["slot_observation"].pop("absence_observed"),
            lambda c: c["slot_observation"].update(coverage="partial"),
            lambda c: c["slot_observation"].update(samples=[]),
            lambda c: c["identity"].update(loadout=candidate["identity"]["loadout"]),
            lambda c: c["identity"].update(character_members=[_locator("e")]),
            lambda c: c["slot_observation"]["samples"][0].update(socket_ordinal=99),
            lambda c: c["slot_observation"]["samples"][0].pop("clip_index"),
            lambda c: c["slot_observation"]["samples"][0].pop("bone_world"),
            lambda c: c["slot_observation"]["samples"][0].pop("absence_observed"),
            lambda c: c["identity"].pop("item_row"),
            lambda c: c["lifecycle"].update(actor_destroy=3),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                control = _empty_control(candidate)
                mutate(control)
                result = report.assess_controls(candidate, control, second)
                self.assertEqual(result["control"], "missing-or-invalid")
                self.assertFalse(result["declared_controls_sufficient"])

    def test_alternate_requires_distinct_asset_and_instance_lifecycle(self) -> None:
        candidate = _capture()
        control = _empty_control(candidate)
        descriptor, model = _locator("e", 4), _locator("f", 5)
        control["identity"].update(item_row=6, loadout="alternate")
        control["slot_observation"].update(
            state="occupied",
            weapon_descriptor_members=[descriptor],
            weapon_model_members=[model],
            candidate_instance_absence_observed=True,
            attachment_instance="different-instance",
            attachment_generation=2,
            attachment_create=2,
            attachment_resolve=3,
            attachment_destroy=11,
            resolved_weapon_descriptor_member=descriptor,
            resolved_weapon_model_member=model,
        )
        for sample in control["slot_observation"]["samples"]:
            sample.update(
                state="occupied",
                candidate_instance_absence_observed=True,
                attachment_instance="different-instance",
                attachment_generation=2,
                attachment_world=IDENTITY_MATRIX,
                model_pivot=IDENTITY_MATRIX,
                attachment_space="model-record",
                state_offset=IDENTITY_MATRIX,
                state_offset_space="bone-local",
            )
        second = _capture(capture_id="second", character=_locator("e"))
        self.assertTrue(
            report.assess_controls(candidate, control, second)[
                "declared_controls_sufficient"
            ]
        )
        control["slot_observation"]["attachment_destroy"] = 9
        self.assertFalse(
            report.assess_controls(candidate, control, second)[
                "declared_controls_sufficient"
            ]
        )

    def test_second_run_must_be_independent_and_different(self) -> None:
        candidate = _capture()
        control = _empty_control(candidate)
        second = _capture(capture_id="first", character=_locator("e"))
        self.assertFalse(
            report.assess_controls(candidate, control, second)[
                "declared_controls_sufficient"
            ]
        )
        second = _capture(capture_id="second")
        result = report.assess_controls(candidate, control, second)
        self.assertFalse(result["different_character_or_loadout"])
        self.assertFalse(result["declared_controls_sufficient"])
        second["identity"]["loadout"] = "different-loadout"
        self.assertTrue(
            report.assess_controls(candidate, control, second)[
                "declared_controls_sufficient"
            ]
        )


def _sox(
    columns: tuple[tuple[str, int], ...], rows: tuple[tuple[object, ...], ...]
) -> bytes:
    header = bytearray(0x220C)
    struct.pack_into(">3I", header, 0, 123, len(columns), len(rows))
    for index, (name, kind) in enumerate(columns):
        offset = 12 + index * 68
        name_bytes = name.encode("ascii")
        header[offset : offset + len(name_bytes)] = name_bytes
        struct.pack_into(">I", header, offset + 64, kind)
    data = bytearray(header)
    for index, row in enumerate(rows):
        data.extend(struct.pack(">I", index + 1))
        for (_name, kind), value in zip(columns, row, strict=True):
            if kind == 1:
                encoded = str(value).encode("ascii")
                data.extend(struct.pack(">H", len(encoded)) + encoded)
            else:
                data.extend(struct.pack(">i", int(value)))
    return bytes(data + b"THEND")


class TableGraphAndPrivacyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.parent = ROOT / ".attachment-binding-tests"
        self.parent.mkdir(exist_ok=True)
        self.directory = self.parent / ("case-" + uuid.uuid4().hex)
        self.root = self.directory / SECRET
        self.root.mkdir(parents=True)
        item = _sox(
            (("ItemSkin", 1), ("Hero", 3), ("ItemType", 3)),
            ((SECRET, 0, 7), ("unmatched", -1, 1), ("../unsafe", 1, 7)),
        )
        characters = _sox(
            (("name", 1), ("skin name", 1), ("skin variation num", 3), ("ani name", 1)),
            (
                (SECRET + "HERO", SECRET + "CHAR", 1, "folder\\" + SECRET + ".ba"),
                (SECRET + "OTHER", SECRET + "OTHER", 1, "folder\\other.ba"),
            ),
        )
        heroes = _sox((("UnitName", 1),), ((SECRET + "HERO",), (SECRET + "OTHER",)))
        (self.root / "res_init.pak").write_bytes(
            make_pak(
                (
                    ("ITEMTABLE.SOX", item),
                    ("CHARDATA.SOX", characters),
                    ("HEROTABLE.SOX", heroes),
                )
            )
        )
        model = make_bm(
            [
                make_record(
                    name=SECRET,
                    positions=[(0, 0, 0), (1, 0, 0), (0, 1, 0)],
                    indices=[0, 1, 2],
                )
            ]
        )
        descriptor = make_skin(model=SECRET + ".bm", textures=(SECRET + ".dds",))
        (self.root / "res_weapons.pak").write_bytes(
            make_pak(
                (
                    (SECRET + ".skin", descriptor),
                    (SECRET.lower() + ".SKIN", descriptor),
                    (SECRET + ".bm", model),
                )
            )
        )
        (self.root / "tex_weapons.pak").write_bytes(
            make_pak(((SECRET + ".36t", make_36t_raw()),))
        )
        (self.root / "fixture_char_res.pak").write_bytes(
            make_pak(((SECRET + "CHAR1.skin", descriptor), (SECRET + ".ba", make_ba())))
        )
        (self.root / "fixture_char_tex.pak").write_bytes(
            make_pak((("irrelevant.36t", make_36t_raw()),))
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.directory)
        try:
            self.parent.rmdir()
        except OSError:
            pass

    def _assert_private(self, value: str) -> None:
        for marker in (
            SECRET,
            str(self.root),
            str(self.root).replace("\\", "\\\\"),
            "fixture_char_res",
        ):
            self.assertNotIn(marker.casefold(), value.casefold())

    def _init_entries(self) -> list[tuple[str, bytes]]:
        package = parse_pak((self.root / "res_init.pak").read_bytes())
        return [(entry.name, package.member_bytes(entry)) for entry in package.entries]

    def test_sox_bounds_duplicate_columns_and_sequential_rows(self) -> None:
        good = _sox((("ItemSkin", 1), ("Hero", 3)), (("synthetic", 0),))
        parsed = report.parse_sox(good)
        self.assertEqual(parsed.rows[0].values, (b"synthetic", 0))
        self.assertEqual(parsed.column("ItemSkin", 1), 0)
        for bad in (
            good[:-2],
            good[:20],
            b"",
            good[:0x220C] + b"\0\0\0\2" + good[0x2210:],
        ):
            with self.subTest(size=len(bad)), self.assertRaises(report.ResearchError):
                report.parse_sox(bad)
        duplicate = report.parse_sox(_sox((("Hero", 3), ("HERO", 3)), ((0, 1),)))
        with self.assertRaises(report.ResearchError):
            duplicate.column("hero", 3)

    def test_graph_joins_preserve_ambiguity_and_unknown_hero_alternatives(self) -> None:
        corpus = report.build_corpus_report(self.root)
        self.assertTrue(corpus["complete"])
        self.assertEqual(corpus["item_candidate_scope_state"], "available")
        self.assertEqual(corpus["hero_candidate_scope_state"], "available")
        self.assertEqual(
            corpus["item_lookup_states"], {"ambiguous": 1, "missing": 1, "unsafe": 1}
        )
        self.assertEqual(
            corpus["matched_item_type_distribution"], [{"value": 7, "count": 1}]
        )
        self.assertEqual(
            corpus["hero_ordinal_hypothesis_distribution"],
            [{"hero_row": 0, "count": 1}],
        )
        first = corpus["items"][0]
        self.assertEqual(first["item_skin_lookup"]["label"], "inferred")
        self.assertEqual(len(first["item_skin_lookup"]["alternatives"]), 2)
        self.assertEqual(first["hero_join"]["all_hero_row_alternatives"], [0, 1])
        self.assertEqual(first["hero_join"]["zero_based_ordinal_hypothesis"], 0)
        alternatives = first["item_skin_lookup"]["alternatives"]
        self.assertEqual(
            len({entry["member"]["member_index"] for entry in alternatives}), 2
        )
        for entry in alternatives:
            model = [
                dep for dep in entry["dependencies"] if dep["target_kind"] == "model"
            ]
            self.assertEqual(model[0]["state"], "resolved")
            self.assertEqual(model[0]["label"], "observed")
        char = corpus["hero_candidates"][0]["characters"][0]
        self.assertEqual(len(char["package_alternatives"]), 1)
        self.assertEqual(
            char["package_alternatives"][0]["descriptors"][0]["method"],
            "numeric-suffix",
        )
        self.assertEqual(
            char["package_alternatives"][0]["descriptor_animation_link"], "unproven"
        )
        self.assertEqual(corpus["proven_bindings"], 0)
        self._assert_private(json.dumps(corpus, sort_keys=True))

    def test_occurrence_matching_never_collapses_equal_member_hashes(self) -> None:
        corpus = report.build_corpus_report(self.root)
        item = corpus["items"][0]
        descriptor = item["item_skin_lookup"]["alternatives"][0]
        model = next(
            dep for dep in descriptor["dependencies"] if dep["target_kind"] == "model"
        )["alternatives"][0]
        package = corpus["hero_candidates"][0]["characters"][0]["package_alternatives"][
            0
        ]
        character = package["descriptors"][0]["member"]
        animation = package["animations"][0]["member"]
        capture = _capture(character=character)
        capture["identity"].update(
            item_row=0,
            item_table_members=[corpus["tables"]["item"]["member"]],
            character_table_members=[corpus["tables"]["character"]["member"]],
            animation_members=[animation],
            weapon_descriptor_members=[descriptor["member"]],
            weapon_model_members=[model],
        )
        matching = report.match_capture_to_corpus(capture, corpus)
        self.assertEqual(matching["status"], "candidate-match")
        self.assertEqual(matching["item_descriptor_lookup_state"], "ambiguous")
        self.assertEqual(
            matching["item_character_relationship"], "hero-value-encoding-unverified"
        )
        altered = copy.deepcopy(capture)
        altered["identity"]["weapon_model_members"][0]["member_index"] += 100
        self.assertEqual(
            report.match_capture_to_corpus(altered, corpus)["status"],
            "no-candidate-match",
        )
        incomplete = copy.deepcopy(corpus)
        incomplete["complete"] = False
        self.assertEqual(
            report.match_capture_to_corpus(altered, incomplete)["status"],
            "unresolved-incomplete-selected-scope",
        )
        self.assertEqual(
            report.match_capture_to_corpus(capture, incomplete)["status"],
            "candidate-match",
        )
        capture["identity"]["weapon_model_members"].append(copy.deepcopy(model))
        self.assertEqual(
            report.match_capture_to_corpus(capture, corpus)["status"],
            "identity-ambiguous",
        )

    def test_duplicate_character_rows_retain_every_equal_name_candidate(self) -> None:
        columns = (
            ("name", 1),
            ("skin name", 1),
            ("ani name", 1),
        )
        repeated = (
            SECRET + "HERO",
            SECRET + "CHAR",
            "folder\\" + SECRET + ".ba",
        )
        character = report.parse_sox(_sox(columns, (repeated, repeated)))
        hero = report.parse_sox(_sox((("UnitName", 1),), ((SECRET + "HERO",),)))
        candidates, failures = report._character_candidates(
            self.root,
            [(self.root / "fixture_char_res.pak", self.root / "fixture_char_tex.pak")],
            character,
            hero,
        )
        self.assertEqual(failures, 0)
        self.assertEqual(candidates[0]["character_rows"], [0, 1])
        self.assertEqual(len(candidates[0]["characters"]), 2)
        self._assert_private(json.dumps(candidates, sort_keys=True))

    def test_character_candidates_reject_changed_archive_occurrence(self) -> None:
        original_inventory = report._build_attachment_inventory

        def changed_inventory(*args, **kwargs):
            inventory = original_inventory(*args, **kwargs)
            character_pair = next(
                pair for pair in inventory["pairs"] if pair["category"] == "character"
            )
            character_pair["resource_archive"]["archive_sha256"] = "0" * 64
            return inventory

        with mock.patch.object(
            report, "_build_attachment_inventory", side_effect=changed_inventory
        ):
            corpus = report.build_corpus_report(self.root)
        self.assertFalse(corpus["complete"])
        self.assertEqual(corpus["discovery"]["character_pair_failures"], 1)
        candidate = corpus["hero_candidates"][0]["characters"][0]
        self.assertEqual(candidate["package_alternatives"], [])
        self.assertEqual(
            candidate["package_search_state"], "unresolved-in-selected-pairs"
        )
        self._assert_private(json.dumps(corpus, sort_keys=True))

    def test_inventory_includes_bones_assets_effects_and_selected_tables(self) -> None:
        animation = make_ba(include_child=True)
        skinned = make_bm(
            [
                make_record(
                    name=SECRET,
                    positions=[(0, 0, 0)] * 3,
                    indices=[0, 1, 2],
                    bone_palette=("b_root", "B_CHILD", "NO_MATCH"),
                    bone_indices=[(0, 1), (0, 1), (2, 0)],
                    bone_weights=[(1, 0), (0.25, 0.75), (0, 1)],
                )
            ],
            marker=2,
        )
        (self.root / "fixture_char_res.pak").write_bytes(
            make_pak(
                (
                    (
                        SECRET + "CHAR1.skin",
                        make_skin(model="character.bm", textures=()),
                    ),
                    ("character.bm", skinned),
                    (SECRET + ".ba", animation),
                    ("copy.ba", animation),
                    ("case.ba", make_ba(name="b_root", include_child=True)),
                    ("bad.ba", b"malformed"),
                    ("opaque.bin", b"opaque"),
                )
            )
        )
        (self.root / "res_accessories.pak").write_bytes(
            make_pak(
                (
                    (
                        "accessory.skin",
                        make_skin(
                            model="accessory.bm", effect="absent.fx", textures=()
                        ),
                    ),
                    ("accessory.bm", skinned),
                    ("ACCESSORY.BM", b"malformed"),
                    ("effect.fx", b"opaque effect"),
                    ("metadata.bin", b"opaque"),
                    ("unknown.sox", b"unparsed table"),
                )
            )
        )
        (self.root / "tex_accessories.pak").write_bytes(
            make_pak((("texture.36t", b"unparsed"),))
        )
        (self.root / "res_init.pak").write_bytes(
            make_pak(
                (
                    *self._init_entries(),
                    ("EXTRA.SOX", b"unparsed table"),
                    ("INIT.FX", b"opaque effect"),
                )
            )
        )

        corpus = report.build_corpus_report(self.root)
        self.assertTrue(corpus["complete"])
        self.assertFalse(corpus["global_absence_established"])
        self.assertEqual(corpus["discovery"]["accessory_pairs"], 1)
        inventory = corpus["occurrence_inventory"]
        self.assertEqual(
            sorted(pair["category"] for pair in inventory["pairs"]),
            ["accessory", "character", "weapon"],
        )
        character = next(
            pair for pair in inventory["pairs"] if pair["category"] == "character"
        )
        roots = [bone for bone in character["bones"] if bone["ordinal"] == 0]
        self.assertEqual(len(roots), 3)
        self.assertEqual(len({bone["id"] for bone in roots}), 3)
        self.assertEqual(
            len(
                {
                    bone["member"]["member_sha256"]
                    for bone in roots
                    if bone["member"]["member_index"] in (2, 3)
                }
            ),
            1,
        )
        self.assertEqual(
            {
                bone["parent_ordinal"]
                for bone in character["bones"]
                if bone["ordinal"] == 1
            },
            {0},
        )
        usage = {
            entry["palette_ordinal"]: entry["usage"]
            for entry in character["palette_entries"]
        }
        self.assertEqual(usage[0]["positive_weight_references"], 3)
        self.assertEqual(usage[1]["positive_weight_vertices"], 1)
        self.assertEqual(usage[2]["positive_weight_references"], 0)
        unmatched = next(
            group
            for group in character["symbol_groups"]
            if group["symbol_casefold_sha256"]
            == hashlib.sha256(b"no_match").hexdigest()
        )
        self.assertEqual(
            unmatched["match_state"], "unmatched-in-selected-eligible-members"
        )
        self.assertTrue(
            any(
                member["kind"] == "animation" and member["parse_state"] == "unsupported"
                for member in character["members"]
            )
        )
        accessory = next(
            pair for pair in inventory["pairs"] if pair["category"] == "accessory"
        )
        self.assertTrue(
            {"descriptor", "model", "effect", "table", "opaque-companion"}
            <= {member["kind"] for member in accessory["members"]}
        )
        dependency = next(
            item for item in accessory["dependencies"] if item["target_kind"] == "model"
        )
        self.assertEqual(dependency["state"], "ambiguous")
        self.assertEqual(
            {alternative["parse_state"] for alternative in dependency["alternatives"]},
            {"parsed", "unsupported"},
        )
        self.assertTrue(
            any(
                item["target_kind"] == "effect" and item["state"] == "missing"
                for item in accessory["dependencies"]
            )
        )

        initialization = corpus["initialization_inventory"]
        self.assertEqual(initialization["archive_selection"]["state"], "resolved")
        self.assertFalse(initialization["scope"]["global_absence_established"])
        self.assertEqual(corpus["tables"]["item"]["state"], "resolved")
        self.assertEqual(
            corpus["tables"]["item"]["alternatives"][0]["row_ordinals"], [0, 1, 2]
        )
        init_members = initialization["archives"][0]["members"]
        self.assertEqual(
            sum(
                member["kind"] == "table" and member["parse_state"] == "not-parsed"
                for member in init_members
            ),
            1,
        )
        self.assertTrue(any(member["kind"] == "effect" for member in init_members))
        self.assertEqual(corpus["proven_bindings"], 0)
        self.assertEqual(corpus["imports"], "detached")
        self.assertEqual(corpus, report.build_corpus_report(self.root))
        text = json.dumps(corpus, sort_keys=True)
        self._assert_private(text)
        self.assertNotIn("B_ROOT", text)
        self.assertNotIn("NO_MATCH", text)

    def test_ambiguous_malformed_and_unsupported_table_members_remain_visible(
        self,
    ) -> None:
        original = self._init_entries()
        item = next(payload for name, payload in original if name == "ITEMTABLE.SOX")
        (self.root / "res_init.pak").write_bytes(
            make_pak((*original, ("itemtable.sox", item)))
        )
        ambiguous = report.build_corpus_report(self.root)
        table = ambiguous["tables"]["item"]
        self.assertFalse(ambiguous["complete"])
        self.assertEqual(ambiguous["item_candidate_scope_state"], "not-attempted")
        self.assertEqual(
            (table["lookup_state"], table["state"]), ("ambiguous", "ambiguous")
        )
        self.assertIsNone(table["member"])
        self.assertEqual(ambiguous["items"], [])
        self.assertEqual(len(table["alternatives"]), 2)
        self.assertEqual(
            len({entry["member"]["member_index"] for entry in table["alternatives"]}),
            2,
        )
        self.assertEqual(
            len({entry["member"]["member_sha256"] for entry in table["alternatives"]}),
            1,
        )
        self.assertTrue(
            all(entry["row_ordinals"] == [0, 1, 2] for entry in table["alternatives"])
        )

        for payload, parse_state in (
            (b"malformed", "unsupported"),
            (_sox((("name", 1), ("NAME", 1)), ((SECRET, SECRET),)), "parsed"),
        ):
            with self.subTest(parse_state=parse_state):
                entries = [
                    (name, payload if name == "CHARDATA.SOX" else value)
                    for name, value in original
                ]
                (self.root / "res_init.pak").write_bytes(make_pak(tuple(entries)))
                partial = report.build_corpus_report(self.root)
                table = partial["tables"]["character"]
                self.assertFalse(partial["complete"])
                self.assertEqual(table["lookup_state"], "resolved")
                self.assertEqual(table["state"], "unsupported")
                self.assertEqual(table["alternatives"][0]["parse_state"], parse_state)
                self.assertEqual(partial["hero_candidates"], [])
                self.assertEqual(len(partial["items"]), 3)
                self.assertEqual(partial["proven_bindings"], 0)
                self._assert_private(json.dumps(partial, sort_keys=True))

        (self.root / "res_init.pak").write_bytes(
            make_pak(tuple(entry for entry in original if entry[0] != "ITEMTABLE.SOX"))
        )
        missing = report.build_corpus_report(self.root)
        self.assertFalse(missing["complete"])
        self.assertEqual(missing["tables"]["item"]["state"], "missing")
        self.assertFalse(
            missing["initialization_inventory"]["scope"]["global_absence_established"]
        )

    def test_incomplete_discovery_and_ambiguous_weapon_archives_do_not_imply_absence(
        self,
    ) -> None:
        (self.root / "res_accessory.pak").write_bytes(
            make_pak((("unpaired.bin", b"not inventoried"),))
        )
        (self.root / "orphan_char_res.pak").write_bytes(
            make_pak((("unpaired.ba", make_ba()),))
        )
        (self.root / "fixture_char_tex.pak").write_bytes(b"malformed package")
        partial = report.build_corpus_report(self.root)
        self.assertFalse(partial["complete"])
        self.assertEqual(partial["hero_candidate_scope_state"], "partial")
        scope = partial["occurrence_inventory"]["scope"]
        self.assertEqual(scope["character"]["missing_texture"], 1)
        self.assertEqual(scope["attachments"]["missing_texture"], 1)
        self.assertFalse(scope["unpaired_archives_inventoried"])
        self.assertFalse(scope["failed_pairs_inventoried"])
        self.assertFalse(scope["global_absence_established"])
        self.assertEqual(
            [
                item["state"]
                for item in partial["occurrence_inventory"]["pair_failures"]
            ],
            ["texture-format"],
        )
        failure = partial["occurrence_inventory"]["pair_failures"][0]
        self.assertIsNotNone(failure["resource_archive"])
        self.assertIsNone(failure["texture_archive"])

        second = self.root / "another"
        second.mkdir()
        for name in ("res_weapons.pak", "tex_weapons.pak"):
            (second / name).write_bytes((self.root / name).read_bytes())
        ambiguous = report.build_corpus_report(self.root)
        self.assertEqual(ambiguous["weapon_selection"]["state"], "ambiguous")
        self.assertEqual(ambiguous["item_candidate_scope_state"], "not-attempted")
        alternatives = ambiguous["weapon_selection"]["alternatives"]
        self.assertEqual(len(alternatives), 2)
        self.assertEqual(
            len({item["resource_archive"]["archive_sha256"] for item in alternatives}),
            1,
        )
        self.assertEqual(
            len(
                {
                    item["resource_archive"]["archive_path_sha256"]
                    for item in alternatives
                }
            ),
            2,
        )
        self.assertEqual(ambiguous["item_lookup_states"], {"not-attempted": 3})
        self.assertFalse(ambiguous["global_absence_established"])
        self._assert_private(json.dumps(ambiguous, sort_keys=True))

        (self.root / "tex_weapons.pak").unlink()
        (second / "tex_weapons.pak").unlink()
        missing = report.build_corpus_report(self.root)
        self.assertEqual(
            missing["weapon_selection"]["state"], "missing-in-selected-paired-archives"
        )
        self.assertEqual(missing["item_lookup_states"], {"not-attempted": 3})
        self.assertFalse(missing["complete"])
        command = [
            sys.executable,
            "-B",
            str(ROOT / "tools" / "attachment_binding_report.py"),
            str(self.root),
        ]
        runs = [
            subprocess.run(command, cwd=ROOT, capture_output=True, check=False)
            for _ in range(2)
        ]
        self.assertEqual([run.returncode for run in runs], [2, 2])
        self.assertEqual(runs[0].stdout, runs[1].stdout)
        document = json.loads(runs[0].stdout)
        self.assertEqual(document["version"], 2)
        self.assertFalse(document["complete"])
        self.assertEqual(
            document["complete_scope"], "selected-discovery-and-classification-only"
        )
        self._assert_private(runs[0].stdout.decode("ascii"))
        self._assert_private(runs[0].stderr.decode("ascii"))

    def test_table_lookup_and_unclassified_failures_are_redacted_and_partial(
        self,
    ) -> None:
        original_lookup = PackageFile.lookup

        def lookup(package: PackageFile, name: str):
            if name.casefold() == "chardata.sox":
                raise N3FormatError(SECRET)
            return original_lookup(package, name)

        with mock.patch.object(PackageFile, "lookup", lookup):
            partial = report.build_corpus_report(self.root)
        self.assertFalse(partial["complete"])
        self.assertEqual(partial["tables"]["character"]["lookup_state"], "error")
        self.assertEqual(partial["tables"]["character"]["state"], "error")
        self.assertEqual(partial["tables"]["item"]["state"], "resolved")
        self._assert_private(json.dumps(partial, sort_keys=True))

        with mock.patch.object(report, "parse_sox", side_effect=RuntimeError(SECRET)):
            partial = report.build_corpus_report(self.root)
        self.assertFalse(partial["complete"])
        for table in partial["tables"].values():
            self.assertEqual(table["state"], "unclassified")
            self.assertEqual(table["alternatives"][0]["parse_state"], "unclassified")
        self._assert_private(json.dumps(partial, sort_keys=True))

    def test_item_lookup_error_is_incomplete_not_a_missing_asset(self) -> None:
        original_lookup = PackageFile.lookup

        def lookup(package: PackageFile, name: str):
            if name.casefold() == (SECRET + ".skin").casefold():
                raise N3FormatError(SECRET)
            return original_lookup(package, name)

        with mock.patch.object(PackageFile, "lookup", lookup):
            partial = report.build_corpus_report(self.root)
        self.assertFalse(partial["complete"])
        self.assertEqual(partial["item_candidate_scope_state"], "partial")
        self.assertEqual(partial["discovery"]["item_lookup_errors"], 1)
        self.assertEqual(partial["items"][0]["item_skin_lookup"]["state"], "error")
        self.assertEqual(partial["items"][0]["item_skin_lookup"]["alternatives"], [])
        self.assertEqual(partial["items"][1]["item_skin_lookup"]["state"], "missing")
        self.assertFalse(partial["global_absence_established"])
        self._assert_private(json.dumps(partial, sort_keys=True))

    def test_animation_trace_and_cli_are_deterministic_and_path_redacted(self) -> None:
        trace = {
            "schema": report.ANIMATION_SCHEMA,
            "version": 2,
            "selected": True,
            "filter": {"scope": "resource", "actor": SECRET},
            "stop_reason": "shutdown",
            "identity": {"private_member_name": SECRET},
            "counts": {"pose_outputs": 2},
            "controller": [],
            "queue": [{"clip": 3, "frame": 1234.56789}],
            "evaluation": [{"clip": 3, "time": 1234.56789}],
        }
        path = self.directory / (SECRET + ".json")
        path.write_text(json.dumps(trace), encoding="utf-8")
        cmd = [
            sys.executable,
            "-B",
            str(ROOT / "tools" / "attachment_binding_report.py"),
            str(self.root),
            "--trace",
            str(path),
        ]
        runs = [
            subprocess.run(
                cmd,
                cwd=ROOT,
                capture_output=True,
                check=False,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            )
            for _ in range(2)
        ]
        self.assertEqual([run.returncode for run in runs], [0, 0])
        self.assertEqual(runs[0].stdout, runs[1].stdout)
        decoded = runs[0].stdout.decode("ascii")
        self._assert_private(decoded)
        self._assert_private(runs[0].stderr.decode("ascii"))
        self.assertNotIn("1234.56789", decoded)
        result = json.loads(decoded)
        summary = result["traces"][0]
        self.assertFalse(summary["matrix_contents_recorded"])
        self.assertIsNone(summary["residual_metrics"])
        self.assertIn(
            "synchronized_bone_or_socket_world_matrix", summary["missing_fields"]
        )
        self.assertIn(
            "attachment_instance_generation_resolution_and_lifecycle",
            summary["missing_fields"],
        )
        self.assertEqual(result["imports"], "detached")

    def test_invalid_cli_errors_do_not_echo_secret_paths(self) -> None:
        process = subprocess.run(
            [
                sys.executable,
                "-B",
                str(ROOT / "tools" / "attachment_binding_report.py"),
                str(self.root / SECRET),
            ],
            cwd=ROOT,
            capture_output=True,
            check=False,
        )
        self.assertEqual(process.returncode, 2)
        self._assert_private(process.stdout.decode("ascii"))
        self._assert_private(process.stderr.decode("ascii"))

    def test_synthetic_control_cli_reduces_matrices_and_rejects_unspecified_origin(
        self,
    ) -> None:
        candidate = _capture()
        control = _empty_control(candidate)
        second = _capture(capture_id="second", character=_locator("e"))
        documents = (candidate, control, second)
        paths = []
        for index, value in enumerate(documents):
            path = self.directory / f"synthetic-{index}.json"
            path.write_text(json.dumps(value), encoding="utf-8")
            paths.append(path)
        cmd = [
            sys.executable,
            "-B",
            str(ROOT / "tools" / "attachment_binding_report.py"),
            str(self.root),
            "--candidate",
            str(paths[0]),
            "--control",
            str(paths[1]),
            "--second",
            str(paths[2]),
        ]
        runs = [
            subprocess.run(cmd, cwd=ROOT, capture_output=True, check=False)
            for _ in range(2)
        ]
        self.assertEqual([run.returncode for run in runs], [0, 0])
        self.assertEqual(runs[0].stdout, runs[1].stdout)
        decoded = runs[0].stdout.decode("ascii")
        self._assert_private(decoded)
        self.assertNotIn("1234.56789", decoded)
        self.assertNotIn("private-weapon-instance", decoded)
        result = json.loads(decoded)
        self.assertTrue(result["controls"]["declared_controls_sufficient"])
        self.assertFalse(result["controls"]["binding_is_proven"])
        del candidate["origin"]
        paths[0].write_text(json.dumps(candidate), encoding="utf-8")
        rejected = subprocess.run(cmd, cwd=ROOT, capture_output=True, check=False)
        self.assertEqual(rejected.returncode, 2)
        self._assert_private(rejected.stdout.decode("ascii"))
        self._assert_private(rejected.stderr.decode("ascii"))


if __name__ == "__main__":
    unittest.main()
