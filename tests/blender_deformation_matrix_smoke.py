"""Exercise the private runner against synthetic packages, never retail data."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.fixtures import make_deformation_packages  # noqa: E402, RUF100
from tools import blender_deformation_matrix as runner  # noqa: E402, RUF100
from tools import deformation_matrix as oracle  # noqa: E402, RUF100
from tools.blender_extension_smoke import check_environment  # noqa: E402, RUF100


def _check_invariant_rejections(plan: runner.Plan, folder: Path) -> None:
    import bpy

    profile = plan.profiles[0]
    selection = runner.select_candidates(
        plan.profiles, runner.discover_candidates(folder, plan.profiles)
    )[profile.key]
    asset, result = runner._import_selected(profile, selection)

    def reject(expected: str, selected_result=result) -> None:
        with mock.patch.object(oracle, "source_pose") as source_pose:
            try:
                runner._evaluate_profile(profile, asset, selected_result)
            except runner.GateError as error:
                assert error.code == expected, error.code
            else:
                raise AssertionError("A malformed synthetic import was accepted")
            source_pose.assert_not_called()

    try:
        obj = result.meshes[0]
        original_world = obj.matrix_world.copy()
        obj.matrix_world[0][3] += 1
        reject("object-transform-invariant")
        obj.matrix_world = original_world

        group = obj.vertex_groups[0]
        original_name = group.name
        group.name = "Synthetic wrong palette"
        reject("palette-invariant")
        group.name = original_name

        modifier = obj.modifiers[0]
        modifier.show_viewport = False
        reject("modifier-invariant")
        modifier.show_viewport = True

        membership = obj.data.vertices[0].groups[0]
        group = obj.vertex_groups[membership.group]
        original_weight = membership.weight
        group.add((0,), original_weight * 0.5, "REPLACE")
        reject("weight-invariant")
        group.add((0,), original_weight, "REPLACE")

        reject("count-invariant", replace(result, meshes=result.meshes[:-1]))
        reject("action-invariant", replace(result, actions=result.actions[:-1]))

        bad_sample = replace(profile.samples[0], pose_sha256="0" * 64)
        bad_profile = replace(profile, samples=(bad_sample, *profile.samples[1:]))
        try:
            runner._evaluate_profile(bad_profile, asset, result)
        except runner.GateError as error:
            assert error.code == "oracle-hash-mismatch"
        else:
            raise AssertionError("A changed synthetic oracle sample was accepted")
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)


def main() -> None:
    profile_root = check_environment()
    folder = profile_root / "synthetic-runner"
    folder.mkdir()
    try:
        resource, texture = make_deformation_packages()
        (folder / "synthetic_char_res.pak").write_bytes(resource)
        (folder / "synthetic_char_tex.pak").write_bytes(texture)
        document = json.loads(
            oracle._serialize(oracle.build_matrix(folder, shapes=((4, 3),)))
        )
        sample_count = sum(
            len(profile["evidence"]["oracle"]["sampled_pose_and_skin_hashes"])
            for profile in document["profiles"]
        )
        assert len(document["profiles"]) == 3 and sample_count > 0
        snapshot_bytes = oracle._serialize(document)
        plan = runner.validate_snapshot(
            document,
            hashlib.sha256(snapshot_bytes).hexdigest(),
            expected_profiles=3,
            expected_samples=sample_count,
        )
        first, first_status = runner.run_in_blender(plan, folder)
        second, second_status = runner.run_in_blender(plan, folder)
        assert first_status == second_status == 2, (first, second)
        assert first["status"] == "preview-regression-only"
        assert not first["vertex_thresholds_applied"]
        assert not first["metre_approved"] and not first["release_approved"]
        assert first["counts"]["evaluated_profiles"] == 3
        assert first["counts"]["evaluated_samples"] == sample_count
        assert all(profile["bone_threshold_pass"] for profile in first["profiles"])
        encoded = runner.serialize_report(first)
        assert encoded == runner.serialize_report(second)
        for secret in (str(folder), "Cast1", "Cast2", "Cast3", "B_ROOT", "CAST.Ba"):
            assert secret.casefold() not in encoded.casefold()
        _check_invariant_rejections(plan, folder)
        print("Synthetic deformation runner, redaction, and determinism checks passed")
    finally:
        shutil.rmtree(folder)


if __name__ == "__main__":
    main()
