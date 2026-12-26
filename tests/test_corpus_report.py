from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import n3_blender.corpus_report as corpus
from n3_blender import character
from n3_blender.errors import N3FormatError
from n3_blender.model import parse_bm
from n3_blender.package import PackageFile, PackageLookup
from n3_blender.resource_package import ResourcePackageIssue
from tests.fixtures import (
    make_36t_raw,
    make_ba,
    make_bm,
    make_pak,
    make_record,
    make_skin,
)
from tools import character_corpus_report as corpus_cli

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CLI = PROJECT_ROOT / "tools" / "character_corpus_report.py"
SECRET = "PRIVATE_DO_NOT_EMIT"


def _model(*, palette: tuple[str, ...] = ("B_ROOT",), weighted: bool = False) -> bytes:
    record = make_record(
        name=SECRET,
        positions=[(0.0, 0.0, 0.0)] * 3,
        indices=[0, 1, 2],
        bone_palette=palette,
        bone_indices=[(0, 1)] * 3 if weighted else [(0,)] * 3,
        bone_weights=[(0.75, 0.25), (1.0, 0.0), (0.5, 0.5)] if weighted else None,
    )
    return make_bm([record], marker=2)


def _inverse_bind_rejection() -> bytes:
    data = bytearray(make_ba())
    struct.pack_into(">f", data, 24 + 4 + 255 * 2 + 3 * 4, 1.0)
    return bytes(data)


def _without_fingerprints(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: _without_fingerprints(child)
            for key, child in value.items()
            if not key.endswith("fingerprint")
        }
    if isinstance(value, list):
        return [_without_fingerprints(child) for child in value]
    return value


class CorpusReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.parent = PROJECT_ROOT / ".corpus-report-tests"
        self.parent.mkdir(exist_ok=True)
        self.directory = self.parent / f"case-{uuid.uuid4().hex}"
        self.directory.mkdir()
        self.root = self.directory / SECRET
        self.root.mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.directory)
        try:
            self.parent.rmdir()
        except OSError:
            pass

    def _pair(
        self,
        resources: tuple[tuple[str, bytes], ...],
        textures: tuple[tuple[str, bytes], ...] = (("unused.36t", b"fixture"),),
        *,
        directory: Path | None = None,
        stem: str = "fixture",
    ) -> tuple[Path, Path]:
        target = directory or self.root
        target.mkdir(parents=True, exist_ok=True)
        resource = target / f"{stem}_char_res.pak"
        texture = target / f"{stem}_char_tex.pak"
        resource.write_bytes(make_pak(resources))
        texture.write_bytes(make_pak(textures))
        return resource, texture

    def _cli(self, *args: object) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CLI), *(str(arg) for arg in args)],
            cwd=PROJECT_ROOT,
            text=True,
            capture_output=True,
            check=False,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )

    def _assert_private(self, value: object) -> None:
        text = json.dumps(value, sort_keys=True)
        self.assertNotIn(SECRET, text)
        self.assertNotIn(str(self.directory), text)
        self.assertNotIn("B_ROOT", text)
        self.assertNotIn("B_CHILD", text)
        self.assertNotIn("opaque fixture text", text)
        for name in ("hero.bm", "hero.ba", "hero.skin", "hero.dds"):
            self.assertNotIn(name, text.lower())

    def _assert_private_streams(self, stdout: str, stderr: str) -> None:
        markers = (
            SECRET,
            str(self.directory),
            str(self.directory).replace("\\", "\\\\"),
            "B_ROOT",
            "B_CHILD",
            "hero.bm",
            "hero.ba",
            "hero.skin",
            "hero.dds",
            "opaque fixture text",
        )
        for name, stream in (("stdout", stdout), ("stderr", stderr)):
            for marker in markers:
                with self.subTest(stream=name, marker=marker):
                    self.assertNotIn(marker.casefold(), stream.casefold())

    def _minimal(self) -> tuple[Path, Path]:
        return self._pair(
            (
                ("hero.skin", make_skin(model="hero.bm", textures=())),
                ("hero.bm", _model()),
                ("hero.ba", make_ba()),
            )
        )

    def test_occurrences_linkage_rejections_and_aggregate_statistics(self) -> None:
        animation = make_ba(
            include_child=True,
            frame_counts=(3,),
            rotation_frames=(0, 1, 1, 2),
            include_scale_keys=True,
            name_field_tail=b"\x04\x00\x02",
            parent_name_field_tail=b"\x01",
        )
        model = _model()
        duplicate_descriptor = make_skin(
            model="Hero.BM", textures=("hero.dds", "Cubemap.dds")
        )
        entries = (
            (f"{SECRET}.skin", duplicate_descriptor),
            (f"{SECRET}.skin", duplicate_descriptor),
            ("numeric1.skin", make_skin(model="Hero1.BM", textures=("hero.dds",))),
            ("numeric2.skin", make_skin(model="Hero2.BM", textures=("hero.dds",))),
            ("missing.skin", make_skin(model="Orphan.BM", textures=())),
            ("ambiguous.skin", make_skin(model="Clasher.BM", textures=())),
            ("fallback.skin", make_skin(model="Fallback3.BM", textures=())),
            ("required.skin", make_skin(model="Hero.BM", textures=("lost.dds",))),
            (
                "optional-ambiguous.skin",
                make_skin(model="Hero.BM", textures=("CubemapCollision.dds",)),
            ),
            ("invalid.skin", make_skin(version=0xDEAD, textures=())),
            ("not-found.skin", make_skin(model="Absent.BM", textures=())),
            ("duplicate-model.skin", make_skin(model="Shared.BM", textures=())),
            ("Hero.BM", model),
            ("Hero1.BM", model),
            ("Hero2.BM", model),
            ("Orphan.BM", model),
            ("Clasher.BM", model),
            ("Fallback3.BM", model),
            ("Shared.BM", model),
            ("SHARED.bm", model),
            ("Hero.BA", animation),
            ("Other.BA", animation),
            ("Clasher.BA", animation),
            ("CLASHER.ba", animation),
            ("Fallback.BA", animation),
            ("FALLBACK.ba", animation),
            ("Trailing.BA", animation + b"\x01"),
            ("Inverse.BA", _inverse_bind_rejection()),
            (f"{SECRET}.bin", b"\x00opaque fixture text\x00"),
        )
        self._pair(
            entries,
            (
                ("hero.36t", make_36t_raw()),
                ("CubemapCollision.36t", make_36t_raw()),
                ("CUBEMAPCOLLISION.36T", make_36t_raw()),
            ),
        )
        report = corpus.build_report(self.root)
        self.assertTrue(report["complete"])
        character = report["character"]
        statuses = character["descriptors"]["statuses"]
        self.assertEqual(statuses["candidate"], 9)
        self.assertEqual(statuses["skin-parse"], 1)
        self.assertEqual(statuses["model-unresolved"], 2)
        self.assertEqual(character["descriptors"]["model_lookup"]["missing"], 1)
        self.assertEqual(character["descriptors"]["model_lookup"]["ambiguous"], 1)
        self.assertEqual(
            sum(row["count"] for row in character["descriptors"]["rows"]), 12
        )
        self.assertEqual(
            character["candidates"]["linkage"],
            {
                "exact-model-stem": 4,
                "stripped-numeric-model-stem": 2,
                "ambiguous-exact-model-stem": 1,
                "ambiguous-stripped-numeric-model-stem": 1,
                "missing": 1,
            },
        )
        dependencies = character["candidates"]["dependencies"]
        self.assertEqual((dependencies["complete"], dependencies["incomplete"]), (4, 5))
        self.assertEqual(
            dependencies["required_references"],
            {"resolved": 4, "missing": 1, "ambiguous": 0},
        )
        self.assertEqual(
            dependencies["optional_references"],
            {"resolved": 0, "missing": 2, "ambiguous": 1},
        )
        self.assertEqual(dependencies["candidates_with_optional_missing"], 2)
        self.assertEqual(dependencies["candidates_with_ambiguous_texture"], 1)
        self.assertEqual(character["candidates"]["gate"]["accepted"], 4)
        self.assertEqual(character["candidates"]["gate"]["not-attempted"], 5)

        animations = character["animations"]
        self.assertEqual(
            (animations["member_occurrences"], animations["unique_payloads"]), (8, 3)
        )
        self.assertEqual(animations["occurrence_profile"]["accepted"], 6)
        self.assertEqual(animations["unique_profile"]["accepted"], 1)
        for code in ("ba-trailing-data", "ba-inverse-bind-profile"):
            self.assertEqual(animations["occurrence_profile"]["rejections"][code], 1)
            self.assertEqual(animations["unique_profile"]["rejections"][code], 1)
        self.assertEqual(animations["linked_candidates"], 6)
        self.assertEqual(
            (animations["referenced_members"], animations["shared_members"]), (1, 1)
        )
        self.assertEqual(animations["unreferenced_members"], 7)
        self.assertEqual(
            animations["member_link_buckets"],
            {"0": 7, "1": 0, "2": 0, "3-4": 0, "5+": 1},
        )
        self.assertEqual(
            animations["member_link_multiplicity"],
            [{"links": 0, "members": 7}, {"links": 6, "members": 1}],
        )
        self.assertEqual(animations["referenced_unique_payloads"], 1)
        self.assertEqual(animations["unreferenced_unique_payloads"], 3)
        self.assertEqual(animations["exclusively_unreferenced_unique_payloads"], 2)
        stats = animations["accepted_unique_stats"]
        self.assertEqual(
            animations["bone_clip_profiles"],
            [{"bones": 2, "clips": 1, "unique_payloads": 1, "member_occurrences": 6}],
        )
        self.assertEqual(
            (stats["bones"], stats["clips"], stats["frame_slots"], stats["tracks"]),
            (2, 1, 3, 2),
        )
        self.assertEqual(
            (stats["translation_keys"], stats["rotation_keys"], stats["scale_keys"]),
            (4, 8, 2),
        )
        self.assertEqual(
            (stats["repeated_rotation_keys"], stats["tracks_with_repeated_rotation"]),
            (2, 2),
        )
        self.assertEqual(
            (
                stats["root_bones"],
                stats["hierarchy_edges"],
                stats["maximum_hierarchy_depth"],
            ),
            (1, 1, 1),
        )
        self.assertEqual(stats["root_rotation_keys"], 4)
        self.assertEqual(stats["name_padding"]["nonzero_fields"], 1)
        self.assertEqual(stats["name_padding"]["nonzero_bytes"], 2)
        self.assertEqual(stats["parent_padding"]["nonzero_bytes"], 1)
        self.assertEqual(animations["accepted_occurrence_stats"]["bones"], 12)
        self.assertEqual(
            animations["accepted_occurrence_stats"]["repeated_rotation_keys"], 12
        )

        models = character["models"]
        self.assertEqual(
            (
                models["member_occurrences"],
                models["unique_payloads"],
                models["accepted_unique_payloads"],
            ),
            (8, 1, 1),
        )
        self.assertEqual(models["candidate_occurrence_stats"]["vertices"], 12)
        self.assertEqual(
            models["candidate_occurrence_stats"]["influence_arity"]["1"], 12
        )
        self.assertEqual(models["unique_payload_stats"]["vertices"], 3)
        deformation = character["candidates"]["deformation"]
        self.assertEqual(
            (deformation["weighted_bones"], deformation["unweighted_bones"]), (4, 4)
        )
        self.assertEqual(
            (deformation["weighted_root_bones"], deformation["unweighted_root_bones"]),
            (4, 0),
        )
        self.assertEqual(character["companions"]["member_occurrences"], 1)
        self.assertGreater(character["companions"]["printable_runs"], 0)
        self._assert_private(report)

    def test_weight_and_palette_counts_use_positive_weights(self) -> None:
        self._pair(
            (
                ("hero.skin", make_skin(model="hero.bm", textures=())),
                ("hero.bm", _model(palette=("B_ROOT", "B_CHILD"), weighted=True)),
                ("hero.ba", make_ba(include_child=True)),
            )
        )
        report = corpus.build_report(self.root)
        stats = report["character"]["models"]["candidate_occurrence_stats"]
        self.assertEqual(
            (stats["vertices"], stats["weights"], stats["zero_weights"]), (3, 6, 1)
        )
        self.assertEqual(stats["influence_arity"], {"1": 0, "2": 3, "4": 0})
        self.assertEqual(
            stats["nonzero_weight_arity"], {"1": 1, "2": 2, "3": 0, "4": 0}
        )
        self.assertEqual(
            (stats["used_palette_entries"], stats["unused_palette_entries"]), (2, 0)
        )
        self.assertEqual(
            report["character"]["candidates"]["deformation"]["weighted_bones"], 2
        )

    def test_unweighted_root_and_unused_palette_entries_are_counted(self) -> None:
        self._pair(
            (
                ("hero.skin", make_skin(model="hero.bm", textures=())),
                ("hero.bm", _model(palette=("B_CHILD", "B_ROOT"))),
                ("hero.ba", make_ba(include_child=True)),
            )
        )
        report = corpus.build_report(self.root)
        self.assertTrue(report["complete"])
        deformation = report["character"]["candidates"]["deformation"]
        self.assertEqual(
            deformation,
            {
                "animation_bones": 2,
                "weighted_bones": 1,
                "unweighted_bones": 1,
                "candidates_with_unweighted_bones": 1,
                "weighted_root_bones": 0,
                "unweighted_root_bones": 1,
            },
        )
        model = report["character"]["models"]["candidate_occurrence_stats"]
        self.assertEqual(model["used_palette_entries"], 1)
        self.assertEqual(model["unused_palette_entries"], 1)
        self.assertEqual(model["records_with_unused_palette"], 1)
        self._assert_private(report)

    def test_dependency_reference_occurrences_and_all_key_channels(self) -> None:
        animation = bytearray(
            make_ba(frame_counts=(1,), rotation_frames=(0, 0), include_scale_keys=True)
        )
        scale_key = animation[-16:]
        animation[-20:] = struct.pack(">I", 2) + scale_key * 2
        self._pair(
            (
                (
                    "hero.skin",
                    make_skin(
                        model="hero.bm",
                        textures=(
                            "detail.dds",
                            "detail.dds",
                            "CubemapFound.dds",
                            "CubemapMissing.dds",
                            "CubemapConflict.dds",
                        ),
                    ),
                ),
                ("hero.bm", _model()),
                ("hero.ba", bytes(animation)),
            ),
            (
                ("detail.36t", make_36t_raw()),
                ("DETAIL.36T", make_36t_raw()),
                ("CubemapFound.36t", make_36t_raw()),
                ("CubemapConflict.36t", make_36t_raw()),
                ("CUBEMAPCONFLICT.36T", make_36t_raw()),
            ),
        )
        report = corpus.build_report(self.root)
        self.assertTrue(report["complete"])
        dependencies = report["character"]["candidates"]["dependencies"]
        self.assertEqual(
            dependencies["required_references"],
            {"resolved": 0, "missing": 0, "ambiguous": 2},
        )
        self.assertEqual(
            dependencies["optional_references"],
            {"resolved": 1, "missing": 1, "ambiguous": 1},
        )
        self.assertEqual(dependencies["resolved_texture_members"], 1)
        self.assertEqual(dependencies["incomplete"], 1)
        stats = report["character"]["animations"]["accepted_unique_stats"]
        for channel in ("translation", "rotation", "scale"):
            self.assertEqual(stats[f"repeated_{channel}_keys"], 1)
            self.assertEqual(stats[f"tracks_with_repeated_{channel}"], 1)

    def test_equal_payloads_in_different_pairs_are_distinct_members(self) -> None:
        entries = (
            ("hero.skin", make_skin(model="hero.bm", textures=())),
            ("hero.bm", _model()),
            ("hero.ba", make_ba()),
        )
        self._pair(entries, directory=self.root / "one")
        self._pair(entries, directory=self.root / "two")
        report = corpus.build_report(self.root)
        self.assertTrue(report["complete"])
        animations = report["character"]["animations"]
        self.assertEqual(report["character"]["descriptors"]["statuses"]["candidate"], 2)
        self.assertEqual(
            (animations["member_occurrences"], animations["unique_payloads"]), (2, 1)
        )
        self.assertEqual(
            (
                animations["linked_candidates"],
                animations["referenced_members"],
                animations["shared_members"],
            ),
            (2, 2, 0),
        )
        self.assertEqual(animations["member_link_buckets"]["1"], 2)
        self.assertEqual(
            animations["member_link_multiplicity"], [{"links": 1, "members": 2}]
        )
        self.assertEqual(
            animations["bone_clip_profiles"],
            [{"bones": 1, "clips": 1, "unique_payloads": 1, "member_occurrences": 2}],
        )
        self.assertEqual(report["character"]["models"]["accepted_unique_payloads"], 1)
        self.assertEqual(
            report["character"]["models"]["candidate_occurrence_stats"]["models"], 2
        )

    def test_exact_bone_clip_profiles_cover_all_accepted_members(self) -> None:
        self._pair(
            (
                ("first.ba", make_ba()),
                ("second.ba", make_ba(include_child=True, frame_counts=(2, 3))),
                ("duplicate.ba", make_ba()),
            )
        )
        report = corpus.build_report(self.root)
        self.assertTrue(report["complete"])
        animations = report["character"]["animations"]
        self.assertEqual(
            animations["bone_clip_profiles"],
            [
                {"bones": 1, "clips": 1, "unique_payloads": 1, "member_occurrences": 2},
                {"bones": 2, "clips": 2, "unique_payloads": 1, "member_occurrences": 1},
            ],
        )
        self.assertEqual(animations["accepted_unique_stats"]["tracks"], 5)
        self.assertEqual(animations["accepted_occurrence_stats"]["tracks"], 6)
        self.assertEqual(
            animations["member_link_multiplicity"], [{"links": 0, "members": 3}]
        )

    def test_candidate_gate_preserves_each_stable_rejection_and_zero_bucket(
        self,
    ) -> None:
        broken_header = bytearray(_model())
        struct.pack_into(">I", broken_header, 4, 0xDEAD)
        broken_record = bytearray(_model())
        struct.pack_into(">I", broken_record, 0x18 + 8, 2)
        weight_record = bytearray(
            make_record(
                name="fixture",
                positions=[(0.0, 0.0, 0.0)] * 3,
                indices=[0, 1, 2],
                bone_palette=("B_ROOT", "B_CHILD"),
                bone_indices=[(0, 1)] * 3,
                bone_weights=[(0.5, 0.5)] * 3,
            )
        )
        index_header = weight_record.find(struct.pack(">3I", 6, 2, 20))
        self.assertGreaterEqual(index_header, 0)
        struct.pack_into(">I", weight_record, index_header + 4, 99)
        cases = (
            ("Header", bytes(broken_header), make_ba(), "bm-unsupported-header"),
            ("Record", bytes(broken_record), make_ba(), "bm-invalid-mesh-record"),
            (
                "Weights",
                make_bm([bytes(weight_record)], marker=2),
                make_ba(),
                "bm-weights-without-bone-indices",
            ),
            ("Marker", make_bm([]), make_ba(), "character-non-marker-2"),
            ("Trailing", _model(), make_ba() + b"\x01", "ba-trailing-data"),
            ("Inverse", _model(), _inverse_bind_rejection(), "ba-inverse-bind-profile"),
        )
        entries: list[tuple[str, bytes]] = []
        for name, model, animation, _code in cases:
            entries.extend(
                (
                    (f"{name}.skin", make_skin(model=f"{name}.bm", textures=())),
                    (f"{name}.bm", model),
                    (f"{name}.ba", animation),
                )
            )
        self._pair(tuple(entries))
        report = corpus.build_report(self.root)
        self.assertTrue(report["complete"])
        rejections = report["character"]["candidates"]["gate"]["rejections"]
        for _name, _model_bytes, _animation, code in cases:
            self.assertEqual(rejections[code], 1)
        self.assertEqual(rejections["unclassified"], 0)
        self.assertEqual(report["character"]["candidates"]["gate"]["accepted"], 0)
        rows = report["character"]["descriptors"]["rows"]
        self.assertEqual({row["gate"] for row in rows}, {case[3] for case in cases})
        for row in rows:
            self.assertEqual(
                (
                    row["status"],
                    row["lookup"],
                    row["diagnostic"],
                    row["linkage"],
                    row["count"],
                ),
                ("candidate", "resolved", "none", "exact-model-stem", 1),
            )
        self.assertEqual(
            report["character"]["animations"]["unique_profile"]["rejections"][
                "ba-trailing-data"
            ],
            1,
        )

    def test_attachment_inventories_and_opaque_companions_are_bounded(self) -> None:
        self._minimal()
        (self.root / "res_weapons.pak").write_bytes(
            make_pak(
                (
                    (
                        f"{SECRET}.skin",
                        make_skin(
                            model="weapon.bm", textures=("weapon.dds", "Cubemap.dds")
                        ),
                    ),
                    ("missing.skin", make_skin(model="missing.bm", textures=())),
                    ("weapon.bm", _model()),
                    ("unpaired.bm", _model()),
                    (f"{SECRET}.bin", b"opaque weapon metadata"),
                )
            )
        )
        (self.root / "tex_weapons.pak").write_bytes(
            make_pak((("weapon.36t", make_36t_raw()),))
        )
        extra_resource = self.root / "selected-resource.pak"
        extra_texture = self.root / "selected-texture.pak"
        extra_resource.write_bytes(
            make_pak(
                (
                    ("item.skin", make_skin(model="item.bm", textures=())),
                    ("item.bm", _model()),
                )
            )
        )
        extra_texture.write_bytes(make_pak((("unused.36t", b"fixture"),)))
        (self.root / "res_accessories.pak").write_bytes(
            make_pak((("opaque.bin", b"fixture"),))
        )
        (self.root / "tex_accessories.pak").write_bytes(
            make_pak((("unused.36t", b"fixture"),))
        )
        report = corpus.build_report(
            self.root,
            attachment_pairs=[(extra_resource.name, extra_texture.name)],
        )
        self.assertTrue(report["complete"])
        self.assertEqual(
            report["discovery"]["attachment_selection"],
            {"weapon": 1, "accessory": 1, "explicit": 1},
        )
        attachment = report["attachments"]
        self.assertEqual(attachment["pairs_loaded"], 3)
        self.assertEqual(attachment["descriptors"]["statuses"]["candidate"], 2)
        self.assertEqual(attachment["descriptors"]["statuses"]["model-unresolved"], 1)
        self.assertEqual(attachment["static_inventory"]["candidates"], 2)
        self.assertEqual(attachment["static_inventory"]["issues"]["model-lookup"], 1)
        self.assertEqual(attachment["static_inventory"]["unpaired_models"], 1)
        self.assertEqual(attachment["static_inventory"]["opaque_members"], 2)
        self.assertEqual(attachment["dependencies"]["complete"], 2)
        self.assertEqual(
            attachment["dependencies"]["optional_references"]["missing"], 1
        )
        self._assert_private(report)

    def test_occurrence_inventory_covers_selected_pairs_without_snapshot_changes(
        self,
    ) -> None:
        animation = make_ba(include_child=True)
        character_entries = (
            ("hero.skin", make_skin(model="hero.bm", textures=())),
            ("hero.bm", _model(palette=("B_ROOT", "MISSING"), weighted=True)),
            ("hero.ba", animation),
            ("copy.ba", animation),
            ("case.ba", make_ba(name="b_root", include_child=True)),
            ("bad.ba", b"malformed animation"),
            (f"{SECRET}.bin", b"opaque fixture text"),
        )
        self._pair(character_entries, directory=self.root / "one")
        self._pair(character_entries, directory=self.root / "two")
        (self.root / "res_weapons.pak").write_bytes(
            make_pak(
                (
                    (
                        f"{SECRET}.skin",
                        make_skin(model="weapon.bm", effect="missing.fx", textures=()),
                    ),
                    ("weapon.bm", _model()),
                    ("WEAPON.BM", _model()),
                    ("visible.fx", b"opaque effect"),
                    ("unknown.sox", b"opaque table"),
                    ("unknown.bin", b"opaque companion"),
                )
            )
        )
        (self.root / "tex_weapons.pak").write_bytes(
            make_pak((("unused.36t", b"texture"),))
        )
        (self.root / "res_accessory.pak").write_bytes(
            make_pak(
                (
                    ("accessory.skin", make_skin(model="accessory.bm", textures=())),
                    ("accessory.bm", _model()),
                    ("accessory.fx", b"effect"),
                )
            )
        )
        (self.root / "tex_accessory.pak").write_bytes(
            make_pak((("unused.36t", b"texture"),))
        )
        extra_resource = self.root / "selected-resource.pak"
        extra_texture = self.root / "selected-texture.pak"
        extra_resource.write_bytes(make_pak((("other.bin", b"opaque"),)))
        extra_texture.write_bytes(make_pak((("other.36t", b"texture"),)))
        selections = [(extra_resource.name, extra_texture.name)]

        inventory = corpus.build_attachment_inventory(
            self.root, attachment_pairs=selections
        )
        self.assertTrue(inventory["complete"])
        self.assertEqual(inventory["schema"], "n3.attachment-occurrence-inventory")
        self.assertEqual(inventory["version"], 1)
        self.assertEqual(
            inventory["scope"]["attachment_selection"],
            {"weapon": 1, "accessory": 1, "explicit": 1},
        )
        self.assertFalse(inventory["scope"]["global_absence_established"])
        self.assertFalse(inventory["scope"]["unpaired_archives_inventoried"])
        characters = [
            pair for pair in inventory["pairs"] if pair["category"] == "character"
        ]
        self.assertEqual(len(characters), 2)
        self.assertEqual(
            characters[0]["resource_archive"]["archive_sha256"],
            characters[1]["resource_archive"]["archive_sha256"],
        )
        self.assertNotEqual(
            characters[0]["resource_archive"]["archive_path_sha256"],
            characters[1]["resource_archive"]["archive_path_sha256"],
        )
        roots = [
            bone
            for pair in characters
            for bone in pair["bones"]
            if bone["ordinal"] == 0
        ]
        self.assertEqual(len(roots), 6)
        self.assertEqual(len({bone["id"] for bone in roots}), 6)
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
        self.assertTrue(
            all(
                any(
                    group["match_state"] == "unmatched-in-selected-eligible-members"
                    and group["symbol_casefold_sha256"]
                    == hashlib.sha256(b"missing").hexdigest()
                    for group in pair["symbol_groups"]
                )
                for pair in characters
            )
        )
        self.assertTrue(
            all(
                any(
                    member["kind"] == "animation"
                    and member["parse_state"] == "unsupported"
                    for member in pair["members"]
                )
                for pair in characters
            )
        )
        weapon = next(
            pair for pair in inventory["pairs"] if pair["category"] == "weapon"
        )
        self.assertTrue(
            {"descriptor", "model", "effect", "table", "opaque-companion"}
            <= {member["kind"] for member in weapon["members"]}
        )
        dependency = next(
            item for item in weapon["dependencies"] if item["target_kind"] == "model"
        )
        self.assertEqual(dependency["state"], "ambiguous")
        self.assertEqual(len(dependency["alternatives"]), 2)
        self.assertTrue(
            any(
                item["target_kind"] == "effect" and item["state"] == "missing"
                for item in weapon["dependencies"]
            )
        )
        self.assertEqual(
            inventory,
            corpus.build_attachment_inventory(self.root, attachment_pairs=selections),
        )
        aggregate = corpus.build_report(self.root, attachment_pairs=selections)
        self.assertNotIn("occurrence_inventory", aggregate)
        corpus.validate_report(aggregate)
        self._assert_private(inventory)

    def test_occurrence_inventory_reports_incomplete_and_unsupported_scope(
        self,
    ) -> None:
        resource, _texture = self._minimal()
        resource.write_bytes(
            make_pak(
                (
                    ("hero.skin", make_skin(model="hero.bm", textures=())),
                    ("hero.bm", _model()),
                    ("hero.ba", make_ba()),
                    ("bad.ba", b"malformed"),
                    ("bad.bm", b"malformed"),
                    ("bad.skin", b"malformed"),
                )
            )
        )
        (self.root / "orphan_char_res.pak").write_bytes(
            make_pak((("orphan.ba", make_ba()),))
        )
        (self.root / "res_accessories.pak").write_bytes(
            make_pak((("orphan.bin", b"not selected"),))
        )
        (self.root / "damaged_char_res.pak").write_bytes(b"not a package")
        (self.root / "damaged_char_tex.pak").write_bytes(
            make_pak((("unused.36t", b"texture"),))
        )
        stray_name = "unselected-res.pak"
        (self.root / stray_name).write_bytes(make_pak((("other.bin", b"stray"),)))

        selections = [(r"..\outside.pak", "not-present.pak")]
        inventory = corpus.build_attachment_inventory(
            self.root, attachment_pairs=selections
        )
        self.assertFalse(inventory["complete"])
        self.assertEqual(inventory["scope"]["character"]["missing_texture"], 1)
        self.assertEqual(inventory["scope"]["attachments"]["missing_texture"], 1)
        self.assertEqual(inventory["scope"]["invalid_selections"], 1)
        self.assertFalse(inventory["scope"]["other_archives_inventoried"])
        self.assertFalse(inventory["scope"]["global_absence_established"])
        self.assertEqual(
            [failure["state"] for failure in inventory["pair_failures"]],
            ["resource-format"],
        )
        pair = next(
            pair for pair in inventory["pairs"] if pair["category"] == "character"
        )
        rejected = {
            member["member"]["member_index"]: member
            for member in pair["members"]
            if member["archive_role"] == "resource"
            and member["parse_state"] == "unsupported"
        }
        self.assertEqual(set(rejected), {3, 4, 5})
        self.assertEqual(
            {entry["issue"] for entry in rejected.values()},
            {
                "animation-parse-rejected",
                "model-parse-rejected",
                "descriptor-parse-rejected",
            },
        )
        self.assertNotIn(
            hashlib.sha256(stray_name.encode()).hexdigest(),
            json.dumps(inventory),
        )
        self.assertEqual(
            inventory,
            corpus.build_attachment_inventory(self.root, attachment_pairs=selections),
        )
        self._assert_private(inventory)

    def test_occurrence_inventory_keeps_other_members_after_dependency_lookup_error(
        self,
    ) -> None:
        self._minimal()
        original_lookup = PackageFile.lookup

        def lookup(package: PackageFile, name: str):
            if name.casefold() == "hero.bm":
                raise N3FormatError(SECRET)
            return original_lookup(package, name)

        with mock.patch.object(PackageFile, "lookup", lookup):
            inventory = corpus.build_attachment_inventory(self.root)
        self.assertFalse(inventory["complete"])
        self.assertEqual(inventory["scope"]["dependency_lookup_errors"], 1)
        self.assertEqual(inventory["pair_failures"], [])
        pair = inventory["pairs"][0]
        self.assertEqual(len(pair["bones"]), 1)
        model = next(
            item for item in pair["dependencies"] if item["target_kind"] == "model"
        )
        self.assertEqual(model["state"], "error")
        self.assertEqual(model["alternatives"], [])
        self._assert_private(inventory)

    def test_unclassified_animation_gate_and_lookup_errors_do_not_leak(self) -> None:
        self._pair(
            (
                ("good.skin", make_skin(model="good.bm", textures=())),
                ("good.bm", _model()),
                ("good.ba", make_ba()),
                ("bad.skin", make_skin(model="bad.bm", textures=())),
                ("bad.bm", b"\x01"),
                ("bad.ba", b"\x01"),
            )
        )
        report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        self.assertEqual(report["errors"]["animation-members"], 1)
        self.assertEqual(report["errors"]["candidate-gates"], 1)
        self.assertEqual(report["character"]["candidates"]["gate"]["accepted"], 1)
        self._assert_private(report)
        command = self._cli(self.root)
        self.assertEqual(command.returncode, 2)
        self.assertFalse(json.loads(command.stdout)["complete"])
        self.assertNotIn(SECRET, command.stdout + command.stderr)

        original_lookup = PackageFile.lookup

        def lookup(package: PackageFile, name: str):
            if name.casefold() == "bad.bm":
                raise N3FormatError(SECRET, code=SECRET)
            return original_lookup(package, name)

        with mock.patch.object(PackageFile, "lookup", new=lookup):
            lookup_report = corpus.build_report(self.root)
        self.assertEqual(
            lookup_report["character"]["descriptors"]["statuses"]["model-lookup-error"],
            1,
        )
        self.assertEqual(lookup_report["errors"]["character-descriptors"], 1)
        self.assertEqual(
            lookup_report["character"]["candidates"]["gate"]["accepted"], 1
        )
        self._assert_private(lookup_report)

    def test_unexpected_errors_are_unclassified_without_exception_text(self) -> None:
        self._minimal()
        with mock.patch.object(
            corpus, "load_character_candidate", side_effect=ValueError(SECRET)
        ):
            report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        self.assertEqual(report["errors"]["candidate-gates"], 1)
        self._assert_private(report)
        with mock.patch.object(
            corpus,
            "inventory_character_package_detailed",
            side_effect=RuntimeError(SECRET),
        ):
            report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        self.assertEqual(report["errors"]["character-pairs"], 1)
        self.assertEqual(
            report["character"]["pair_failures"]["inventory-unclassified"], 1
        )
        self._assert_private(report)

    def test_dependency_lookup_error_preserves_other_descriptor_outcomes(self) -> None:
        self._pair(
            (
                ("good.skin", make_skin(model="good.bm", textures=())),
                ("good.bm", _model()),
                ("good.ba", make_ba()),
                ("bad.skin", make_skin(model="bad.bm", textures=("bad.dds",))),
                ("bad.bm", _model()),
                ("bad.ba", make_ba()),
            ),
            (("bad.36t", make_36t_raw()),),
        )
        original_lookup = PackageFile.lookup

        def lookup(package: PackageFile, name: str):
            if name.casefold() == "bad.36t":
                raise N3FormatError(SECRET)
            return original_lookup(package, name)

        with mock.patch.object(PackageFile, "lookup", new=lookup):
            report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        self.assertEqual(
            report["character"]["descriptors"]["statuses"]["dependency-lookup-error"],
            1,
        )
        self.assertEqual(report["character"]["descriptors"]["statuses"]["candidate"], 1)
        self.assertEqual(report["errors"]["character-descriptors"], 1)
        self.assertEqual(report["character"]["animations"]["unreferenced_members"], 1)
        self.assertEqual(report["character"]["candidates"]["gate"]["accepted"], 1)
        with self.assertRaises(corpus.CorpusReportError):
            corpus.make_snapshot(report)
        self._assert_private(report)

    def test_resolved_non_model_descriptor_outcome_is_not_discarded(self) -> None:
        self._pair(
            (
                ("bad.skin", make_skin(model="bad.bm", textures=())),
                (f"{SECRET}.bin", b"non-model fixture"),
            )
        )
        original_lookup = PackageFile.lookup

        def lookup(package: PackageFile, name: str):
            if name.casefold() == "bad.bm":
                return PackageLookup("resolved", (package.entries[1],))
            return original_lookup(package, name)

        with mock.patch.object(PackageFile, "lookup", new=lookup):
            report = corpus.build_report(self.root)
        self.assertTrue(report["complete"])
        descriptors = report["character"]["descriptors"]
        self.assertEqual(descriptors["statuses"]["model-not-bm"], 1)
        self.assertEqual(descriptors["model_lookup"]["resolved"], 1)
        self.assertEqual(descriptors["rows"][0]["gate"], "not-a-candidate")
        self._assert_private(report)

    def test_incomplete_pairs_and_bad_archives_are_reported(self) -> None:
        (self.root / f"{SECRET}_char_res.pak").write_bytes(make_pak())
        nested = self.root / "nested"
        nested.mkdir()
        (nested / "other_char_tex.pak").write_bytes(make_pak())
        report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        self.assertEqual(report["discovery"]["character"]["missing_texture"], 1)
        self.assertEqual(report["discovery"]["character"]["missing_resource"], 1)
        self.assertEqual(report["character"]["pairs_loaded"], 0)
        self._assert_private(report)
        self.assertEqual(self._cli(self.root).returncode, 2)

        (self.root / f"{SECRET}_char_tex.pak").write_bytes(b"bad")
        report = corpus.build_report(self.root)
        self.assertEqual(report["character"]["pair_failures"]["texture-format"], 1)
        self.assertFalse(report["complete"])
        self._assert_private(report)

    def test_case_insensitive_siblings_and_ambiguous_archives(self) -> None:
        resource, texture = self._pair((("a.bin", b"fixture"),))
        upper = texture.with_name("FIXTURE_CHAR_TEX.PAK")
        texture.rename(upper)
        report = corpus.build_report(self.root)
        self.assertTrue(report["complete"])
        self.assertEqual(report["discovery"]["character"]["paired"], 1)

        class FakeEntry:
            def __init__(self, path: Path, name: str) -> None:
                self.path = str(path)
                self.name = name

            def stat(self, *, follow_symlinks: bool):
                return Path(self.path).stat(follow_symlinks=follow_symlinks)

        class FakeScan:
            def __enter__(self):
                return iter(
                    (
                        FakeEntry(resource, resource.name),
                        FakeEntry(upper, upper.name),
                        FakeEntry(upper, upper.name.lower()),
                    )
                )

            def __exit__(self, *_args):
                return False

        with mock.patch.object(corpus.os, "scandir", return_value=FakeScan()):
            report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        self.assertEqual(report["discovery"]["character"]["ambiguous"], 1)
        self.assertEqual(
            report["discovery"]["character"]["unpaired_texture_archives"], 2
        )
        self._assert_private(report)

    def test_links_and_outside_explicit_selections_are_not_followed(self) -> None:
        self._minimal()
        outside = self.directory / "outside.pak"
        outside.write_bytes(make_pak())
        report = corpus.build_report(self.root, attachment_pairs=[(outside, outside)])
        self.assertFalse(report["complete"])
        self.assertEqual(report["discovery"]["invalid_selections"], 1)
        self._assert_private(report)

        link = self.root / "link"
        target = self.directory / "link-target"
        target.mkdir()
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError:
            link.mkdir()
            original_scandir = corpus.os.scandir

            class Entry:
                def __init__(self, entry) -> None:
                    self._entry = entry
                    self.name = entry.name
                    self.path = entry.path

                def stat(self, *, follow_symlinks: bool):
                    info = self._entry.stat(follow_symlinks=follow_symlinks)
                    if self.name == "link":
                        return SimpleNamespace(
                            st_mode=info.st_mode,
                            st_file_attributes=corpus._REPARSE_POINT,
                        )
                    return info

            class Scan:
                def __init__(self, path) -> None:
                    self._scan = original_scandir(path)

                def __enter__(self):
                    return (Entry(entry) for entry in self._scan)

                def __exit__(self, *_args):
                    self._scan.close()
                    return False

            with mock.patch.object(corpus.os, "scandir", side_effect=Scan):
                report = corpus.build_report(self.root)
        else:
            report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        self.assertEqual(report["discovery"]["skipped_links"], 1)

    def test_determinism_is_independent_of_directory_creation_order(self) -> None:
        one = self.directory / "first"
        two = self.directory / "second"
        data_a = (("a.bin", b"first fixture"), ("a.ba", make_ba()))
        data_b = (("b.bin", b"second fixture"), ("b.ba", make_ba()))
        self._pair(data_a, directory=one / "a", stem="a")
        self._pair(data_b, directory=one / "b", stem="b")
        self._pair(data_b, directory=two / "b", stem="b")
        self._pair(data_a, directory=two / "a", stem="a")
        report_one = corpus.build_report(one)
        report_two = corpus.build_report(two)
        self.assertTrue(report_one["complete"])
        self.assertEqual(report_one, report_two)
        self.assertEqual(
            corpus.multiset_fingerprint([1, 2, 1]),
            corpus.multiset_fingerprint([2, 1, 1]),
        )
        self.assertNotEqual(
            corpus.multiset_fingerprint([1, 2]), corpus.multiset_fingerprint([1, 2, 1])
        )

    def test_conflicting_explicit_pairs_are_order_independent(self) -> None:
        self._minimal()
        for name in ("resource.pak", "texture-one.pak", "texture-two.pak"):
            (self.root / name).write_bytes(make_pak())
        selections = [
            ("resource.pak", "texture-one.pak"),
            ("resource.pak", "texture-two.pak"),
        ]
        first = corpus.build_report(self.root, attachment_pairs=selections)
        second = corpus.build_report(self.root, attachment_pairs=reversed(selections))
        self.assertEqual(first, second)
        self.assertFalse(first["complete"])
        self.assertEqual(first["discovery"]["invalid_selections"], 2)
        self.assertEqual(first["discovery"]["attachments"]["paired"], 0)

    def test_schema_validation_rejects_malformed_and_inconsistent_data(self) -> None:
        self._minimal()
        report = corpus.build_report(self.root)
        snapshot = corpus.make_snapshot(report)
        corpus.validate_snapshot(snapshot)
        mutations = (
            lambda value: value.update({"unknown": SECRET}),
            lambda value: value.update({"version": 2}),
            lambda value: value["character"]["members"].update({"skin": True}),
            lambda value: value["character"]["members"].update({"skin": -1}),
            lambda value: value["character"]["animations"].update(
                {"unique_payloads": 999}
            ),
            lambda value: value["character"]["animations"]["bone_clip_profiles"][
                0
            ].update({"unique_payloads": 2}),
            lambda value: value["character"]["animations"]["member_link_multiplicity"][
                0
            ].update({"links": 2}),
            lambda value: value["character"]["candidates"]["linkage"].update(
                {"missing": 99}
            ),
            lambda value: value["character"]["animations"]["accepted_unique_stats"][
                "name_padding"
            ].update({"nonzero_bytes": 999999}),
            lambda value: value["character"]["models"][
                "candidate_occurrence_stats"
            ].update({"weights": 999}),
            lambda value: value["character"]["descriptors"]["rows"][0].update(
                {"status": SECRET}
            ),
            lambda value: value["character"]["descriptors"].update(
                {"fingerprint": SECRET}
            ),
            lambda value: value.update({"complete": False}),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                invalid = copy.deepcopy(report)
                mutate(invalid)
                with self.assertRaises(corpus.CorpusReportError):
                    corpus.validate_report(invalid)
                with self.assertRaises(corpus.CorpusReportError):
                    corpus.compare_report(invalid, snapshot)
        invalid_snapshot = copy.deepcopy(snapshot)
        invalid_snapshot["schema"] = SECRET
        with self.assertRaises(corpus.CorpusReportError):
            corpus.validate_snapshot(invalid_snapshot)

    def test_snapshots_are_independent_and_profile_changes_are_drift(self) -> None:
        self._minimal()
        report = corpus.build_report(self.root)
        snapshot = corpus.make_snapshot(report)
        report["profiles"]["model"] = "n3.bm.read-v3"
        self.assertEqual(snapshot["report"]["profiles"]["model"], "n3.bm.read-v2")
        comparison = corpus.compare_report(report, snapshot)
        self.assertEqual(comparison["status"], "drift")
        self.assertEqual(comparison["changes"][0]["field"], "profiles.model")
        report["profiles"]["model"] = SECRET
        with self.assertRaises(corpus.CorpusReportError):
            corpus.validate_report(report)

    def test_published_0140_snapshot_is_canonical_and_matches_measured_totals(
        self,
    ) -> None:
        path = PROJECT_ROOT / "docs" / "snapshots" / "character-animation-0.14.0.json"
        snapshot = corpus.read_snapshot(path)
        canonical = (
            json.dumps(snapshot, sort_keys=True, indent=2, ensure_ascii=True) + "\n"
        ).encode("ascii")
        self.assertEqual(path.read_bytes().replace(b"\r\n", b"\n"), canonical)

        report = snapshot["report"]
        character = report["character"]
        animations = character["animations"]
        self.assertEqual(character["pairs_loaded"], 36)
        self.assertEqual(character["descriptors"]["statuses"]["candidate"], 3121)
        self.assertEqual(animations["member_occurrences"], 685)
        self.assertEqual(animations["unique_payloads"], 67)
        self.assertEqual(
            animations["unique_profile"],
            {
                "accepted": 49,
                "rejections": {
                    "ba-trailing-data": 11,
                    "ba-inverse-bind-profile": 7,
                    "unclassified": 0,
                },
            },
        )
        self.assertEqual(
            animations["occurrence_profile"],
            {
                "accepted": 565,
                "rejections": {
                    "ba-trailing-data": 57,
                    "ba-inverse-bind-profile": 63,
                    "unclassified": 0,
                },
            },
        )
        expected_padding = {
            "accepted_unique_stats": {
                "name_padding": (3109, 749373, 1747, 194837),
                "parent_padding": (3109, 754486, 1779, 187800),
            },
            "accepted_occurrence_stats": {
                "name_padding": (31817, 7668786, 17986, 1987450),
                "parent_padding": (31817, 7718690, 18198, 1913366),
            },
        }
        for population, fields in expected_padding.items():
            for name, (count, tail, nonzero_fields, nonzero_bytes) in fields.items():
                with self.subTest(population=population, field=name):
                    self.assertEqual(
                        animations[population][name],
                        {
                            "fields": count,
                            "tail_bytes": tail,
                            "nonzero_fields": nonzero_fields,
                            "nonzero_bytes": nonzero_bytes,
                        },
                    )

    def test_published_0142_snapshot_is_canonical_and_reads_every_descriptor(
        self,
    ) -> None:
        path = PROJECT_ROOT / "docs" / "snapshots" / "character-animation-0.14.2.json"
        snapshot = corpus.read_snapshot(path)
        canonical = (
            json.dumps(snapshot, sort_keys=True, indent=2, ensure_ascii=True) + "\n"
        ).encode("ascii")
        self.assertEqual(path.read_bytes().replace(b"\r\n", b"\n"), canonical)

        for population, count in (("character", 3122), ("attachments", 114)):
            with self.subTest(population=population):
                statuses = snapshot["report"][population]["descriptors"]["statuses"]
                self.assertEqual(statuses["candidate"], count)
                self.assertEqual(statuses["skin-parse"], 0)

    def test_cli_snapshot_match_drift_and_sanitized_invalid_snapshot(self) -> None:
        resource, _texture = self._minimal()
        first = self._cli(self.root, "--snapshot")
        self.assertEqual(first.returncode, 0, first.stderr)
        snapshot = json.loads(first.stdout)
        corpus.validate_snapshot(snapshot)
        snapshot_file = self.directory / "synthetic-snapshot.json"
        snapshot_file.write_text(first.stdout, encoding="utf-8")
        match = self._cli(self.root, "--compare", snapshot_file)
        self.assertEqual(match.returncode, 0, match.stderr)
        self.assertEqual(json.loads(match.stdout)["status"], "match")
        for _ in range(2):
            checked = self._cli(self.root, "--check", snapshot_file)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertEqual(checked.stdout, match.stdout)
        resource.write_bytes(
            make_pak(
                (
                    ("hero.skin", make_skin(model="hero.bm", textures=())),
                    ("hero.bm", _model()),
                    ("hero.ba", make_ba()),
                    (f"{SECRET}.bin", b"changed synthetic companion"),
                )
            )
        )
        drift = self._cli(self.root, "--compare", snapshot_file)
        self.assertEqual(drift.returncode, 1, drift.stderr)
        checked_drift = self._cli(self.root, "--check", snapshot_file)
        self.assertEqual(checked_drift.returncode, 1, checked_drift.stderr)
        self.assertEqual(checked_drift.stdout, drift.stdout)
        comparison = json.loads(drift.stdout)
        self.assertEqual(comparison["status"], "drift")
        self.assertTrue(
            any(
                change["field"].endswith("members.bin")
                for change in comparison["changes"]
            )
        )
        self._assert_private(comparison)
        self.assertNotIn(SECRET, drift.stderr)

        snapshot_file.write_text(
            '{"schema":"n3.character-corpus-snapshot","schema":"' + SECRET + '"}',
            encoding="utf-8",
        )
        invalid = self._cli(self.root, "--compare", snapshot_file)
        self.assertEqual(invalid.returncode, 2)
        self.assertEqual(json.loads(invalid.stdout)["status"], "invalid")
        self.assertNotIn(SECRET, invalid.stdout + invalid.stderr)
        checked_invalid = self._cli(self.root, "--check", snapshot_file)
        self.assertEqual(checked_invalid.returncode, 2)
        self.assertEqual(checked_invalid.stdout, invalid.stdout)
        self._assert_private_streams(checked_invalid.stdout, checked_invalid.stderr)
        malicious = copy.deepcopy(snapshot)
        malicious["report"][SECRET] = str(self.directory)
        snapshot_file.write_text(json.dumps(malicious), encoding="utf-8")
        invalid = self._cli(self.root, "--compare", snapshot_file)
        self.assertEqual(invalid.returncode, 2)
        self.assertEqual(json.loads(invalid.stdout)["status"], "invalid")
        self.assertNotIn(SECRET, invalid.stdout + invalid.stderr)
        self.assertNotIn(str(self.directory), invalid.stdout + invalid.stderr)
        invalid_arguments = self._cli("--unknown-" + SECRET)
        self.assertEqual(invalid_arguments.returncode, 2)
        self.assertEqual(json.loads(invalid_arguments.stdout)["status"], "invalid")
        self.assertNotIn(SECRET, invalid_arguments.stdout + invalid_arguments.stderr)

    def test_cli_snapshot_and_check_emit_deterministic_lf_bytes(self) -> None:
        self._minimal()
        command = [sys.executable, "-B", str(CLI), str(self.root)]

        def run(*arguments: object) -> subprocess.CompletedProcess[bytes]:
            return subprocess.run(
                [*command, *(str(argument) for argument in arguments)],
                cwd=PROJECT_ROOT,
                capture_output=True,
                check=False,
            )

        first = run("--snapshot")
        second = run("--snapshot")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(first.stdout, second.stdout)
        canonical = (
            json.dumps(
                json.loads(first.stdout),
                sort_keys=True,
                indent=2,
                ensure_ascii=True,
                allow_nan=False,
            )
            + "\n"
        ).encode("ascii")
        self.assertEqual(first.stdout, canonical)
        self.assertNotIn(b"\r", first.stdout)

        snapshot_file = self.directory / "synthetic-snapshot.json"
        snapshot_file.write_bytes(canonical)
        checked = run("--check", snapshot_file)
        checked_again = run("--check", snapshot_file)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertEqual(checked_again.returncode, 0, checked_again.stderr)
        self.assertEqual(checked.stdout, checked_again.stdout)
        self.assertNotIn(b"\r", checked.stdout)
        self.assertEqual(json.loads(checked.stdout)["status"], "match")

    def test_v1_fixed_rejection_and_descriptor_vocabulary(self) -> None:
        self.assertEqual(
            corpus.DESCRIPTOR_STATUSES,
            (
                "candidate",
                "skin-parse",
                "model-unresolved",
                "model-not-bm",
                "model-lookup-error",
                "dependency-lookup-error",
            ),
        )
        self.assertEqual(
            corpus.GATE_REJECTIONS,
            (
                "ba-trailing-data",
                "ba-inverse-bind-profile",
                "bm-unsupported-header",
                "bm-invalid-mesh-record",
                "bm-weights-without-bone-indices",
                "character-non-marker-2",
                "unclassified",
            ),
        )
        self.assertEqual(
            corpus.BA_REJECTIONS,
            ("ba-trailing-data", "ba-inverse-bind-profile", "unclassified"),
        )
        self.assertEqual(
            corpus.DIAGNOSTICS, ("none", "skin-parse", *corpus.GATE_REJECTIONS)
        )
        self.assertEqual(
            corpus.PAIR_FAILURES,
            (
                "resource-io",
                "resource-format",
                "resource-unclassified",
                "texture-io",
                "texture-format",
                "texture-unclassified",
                "inventory-unclassified",
            ),
        )
        self.assertEqual(
            corpus.LOOKUP_STATUSES,
            ("not-attempted", "resolved", "missing", "ambiguous", "error"),
        )
        self.assertEqual(
            corpus.LINKAGES,
            (
                "exact-model-stem",
                "stripped-numeric-model-stem",
                "ambiguous-exact-model-stem",
                "ambiguous-stripped-numeric-model-stem",
                "missing",
            ),
        )
        self.assertEqual(
            corpus.MEMBER_KINDS, ("skin", "bm", "ba", "bin", "other", "texture")
        )
        self.assertEqual(
            corpus.ERROR_KINDS,
            (
                "character-pairs",
                "character-descriptors",
                "animation-members",
                "candidate-gates",
                "companion-members",
                "attachment-pairs",
                "attachment-descriptors",
                "attachment-inventory",
            ),
        )
        self._minimal()
        report = corpus.build_report(self.root)
        self.assertEqual(
            report["character"]["candidates"]["gate"]["rejections"],
            dict.fromkeys(corpus.GATE_REJECTIONS, 0),
        )
        for profile in ("unique_profile", "occurrence_profile"):
            self.assertEqual(
                report["character"]["animations"][profile]["rejections"],
                dict.fromkeys(corpus.BA_REJECTIONS, 0),
            )
        self.assertEqual(report["errors"], dict.fromkeys(corpus.ERROR_KINDS, 0))

    def test_descriptor_failure_rows_preserve_status_lookup_and_diagnostic(
        self,
    ) -> None:
        self._pair(
            (
                ("broken-a.skin", make_skin(version=0xDEAD)),
                ("broken-b.skin", make_skin(version=0xDEAD)),
                ("missing.skin", make_skin(model="absent.bm", textures=())),
                ("ambiguous.skin", make_skin(model="shared.bm", textures=())),
                ("non-model.skin", make_skin(model="alias.bm", textures=())),
                ("lookup-error.skin", make_skin(model="badmodel.bm", textures=())),
                (
                    "dependency-error.skin",
                    make_skin(model="badtex.bm", textures=("badtex.dds",)),
                ),
                ("good.skin", make_skin(model="good.bm", textures=())),
                ("shared.bm", _model()),
                ("SHARED.BM", _model()),
                ("not-a-model.bin", b"fixture"),
                ("badtex.bm", _model()),
                ("badtex.ba", make_ba()),
                ("good.bm", _model()),
                ("good.ba", make_ba()),
            ),
            (("badtex.36t", make_36t_raw()),),
        )
        original_lookup = PackageFile.lookup

        def lookup(package: PackageFile, name: str) -> PackageLookup:
            if name.casefold() == "alias.bm":
                entry = next(
                    item for item in package.entries if item.name == "not-a-model.bin"
                )
                return PackageLookup("resolved", (entry,))
            if name.casefold() == "badmodel.bm":
                raise N3FormatError(SECRET, code="bm-invalid-mesh-record")
            if name.casefold() == "badtex.36t":
                raise N3FormatError(SECRET, code=SECRET)
            return original_lookup(package, name)

        with mock.patch.object(PackageFile, "lookup", new=lookup):
            report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        descriptors = report["character"]["descriptors"]
        rows = {
            (row["status"], row["lookup"], row["diagnostic"]): row
            for row in descriptors["rows"]
        }
        expected = {
            ("skin-parse", "not-attempted", "skin-parse"): 2,
            ("model-unresolved", "missing", "none"): 1,
            ("model-unresolved", "ambiguous", "none"): 1,
            ("model-not-bm", "resolved", "none"): 1,
            ("model-lookup-error", "error", "bm-invalid-mesh-record"): 1,
            ("dependency-lookup-error", "resolved", "unclassified"): 1,
            ("candidate", "resolved", "none"): 1,
        }
        self.assertEqual({key: row["count"] for key, row in rows.items()}, expected)
        for key, row in rows.items():
            if key[0] != "candidate":
                self.assertEqual(row["linkage"], "not-applicable")
                self.assertEqual(row["gate"], "not-a-candidate")
                self.assertFalse(
                    row["required_missing"]
                    or row["optional_missing"]
                    or row["texture_ambiguous"]
                )
        self.assertEqual(rows[("candidate", "resolved", "none")]["gate"], "accepted")
        self.assertEqual(report["errors"]["character-descriptors"], 1)
        self.assertEqual(report["unclassified_errors"], 1)
        self.assertEqual(report["character"]["animations"]["unreferenced_members"], 1)
        self._assert_private(report)

    def test_descriptor_source_diagnostics_are_sanitized_before_fingerprinting(
        self,
    ) -> None:
        self._pair((("broken.skin", make_skin()),))

        def report_for(code: str | None, message: str) -> dict:
            with mock.patch.object(
                character, "parse_skin", side_effect=N3FormatError(message, code=code)
            ):
                return corpus.build_report(self.root)

        first = report_for(SECRET, SECRET)
        second = report_for("another-unknown-code", "another private message")
        uncoded = report_for(None, SECRET)
        known = report_for("bm-invalid-mesh-record", SECRET)
        self.assertEqual(first, second)
        self.assertTrue(first["complete"])
        self.assertEqual(first["character"]["descriptors"]["statuses"]["skin-parse"], 1)
        self.assertNotEqual(
            first["character"]["descriptors"]["fingerprint"],
            uncoded["character"]["descriptors"]["fingerprint"],
        )
        self.assertNotEqual(
            first["character"]["descriptors"]["fingerprint"],
            known["character"]["descriptors"]["fingerprint"],
        )
        self.assertNotEqual(
            uncoded["character"]["descriptors"]["fingerprint"],
            known["character"]["descriptors"]["fingerprint"],
        )
        for report in (first, second, uncoded, known):
            self._assert_private(report)

    def test_rejected_animation_payloads_count_occurrences_and_unique_hashes(
        self,
    ) -> None:
        accepted = make_ba()
        trailing_zero = accepted + b"\x00"
        trailing_other = accepted + b"\x01"
        inverse = _inverse_bind_rejection()
        self._pair(
            (
                ("good-a.ba", accepted),
                ("good-b.ba", accepted),
                ("trailing-a.ba", trailing_zero),
                ("trailing-b.ba", trailing_zero),
                ("trailing-c.ba", trailing_other),
                ("inverse-a.ba", inverse),
                ("inverse-b.ba", inverse),
            )
        )
        with mock.patch.object(
            corpus, "parse_character_ba", wraps=corpus.parse_character_ba
        ) as parse:
            report = corpus.build_report(self.root)
        animations = report["character"]["animations"]
        self.assertTrue(report["complete"])
        self.assertEqual(parse.call_count, 4)
        self.assertEqual(
            (animations["member_occurrences"], animations["unique_payloads"]), (7, 4)
        )
        self.assertEqual(
            animations["occurrence_profile"],
            {
                "accepted": 2,
                "rejections": {
                    "ba-trailing-data": 3,
                    "ba-inverse-bind-profile": 2,
                    "unclassified": 0,
                },
            },
        )
        self.assertEqual(
            animations["unique_profile"],
            {
                "accepted": 1,
                "rejections": {
                    "ba-trailing-data": 2,
                    "ba-inverse-bind-profile": 1,
                    "unclassified": 0,
                },
            },
        )
        self.assertEqual(animations["accepted_unique_stats"]["bones"], 1)
        self.assertEqual(animations["accepted_occurrence_stats"]["bones"], 2)
        self.assertEqual(animations["unreferenced_members"], 7)
        self.assertEqual(animations["exclusively_unreferenced_unique_payloads"], 4)
        self.assertEqual(report["unclassified_errors"], 0)
        self._assert_private(report)

    def test_inverse_bind_variants_are_classified_in_both_ba_profiles(self) -> None:
        changes = (
            ((3, 1.0),),
            ((0, 2.0),),
            ((4, 0.6), (5, 0.8)),
        )
        entries = []
        for index, variant in enumerate(changes):
            payload = bytearray(make_ba())
            for component, value in variant:
                struct.pack_into(">f", payload, 24 + 4 + 255 * 2 + component * 4, value)
            with self.subTest(variant=index):
                with self.assertRaises(N3FormatError) as caught:
                    corpus.parse_character_ba(bytes(payload))
                self.assertEqual(caught.exception.code, "ba-inverse-bind-profile")
            entries.append((f"rejected-{index}.ba", bytes(payload)))
        entries.append(("duplicate.ba", entries[1][1]))
        self._pair(tuple(entries))
        report = corpus.build_report(self.root)
        self.assertTrue(report["complete"])
        animations = report["character"]["animations"]
        self.assertEqual(
            animations["unique_profile"]["rejections"]["ba-inverse-bind-profile"], 3
        )
        self.assertEqual(
            animations["occurrence_profile"]["rejections"]["ba-inverse-bind-profile"], 4
        )
        self.assertEqual(animations["unique_profile"]["accepted"], 0)
        self.assertEqual(animations["occurrence_profile"]["accepted"], 0)
        self.assertEqual(report["unclassified_errors"], 0)

    def test_model_header_and_record_rejection_boundaries_in_gate(self) -> None:
        original = _model()
        cases = []
        for index, (offset, value) in enumerate(
            ((0, 0x1C), (4, 0xDEAD), (8, 16), (16, 3), (20, 2))
        ):
            payload = bytearray(original)
            struct.pack_into(">I", payload, offset, value)
            cases.append((f"header-{index}", bytes(payload), "bm-unsupported-header"))

        root_offset = 0x18 + 0xB0
        root_size = struct.unpack_from(">I", original, root_offset)[0]
        mesh_offset = root_offset + 4 + root_size
        mesh_size = struct.unpack_from(">I", original, mesh_offset)[0]
        material_offset = mesh_offset + 4 + mesh_size
        for name, offset, value in (
            ("root-name-size", root_offset, 0xFFFF),
            ("material-extent", material_offset, 64),
            ("material-count", material_offset, 65),
        ):
            payload = bytearray(original)
            struct.pack_into(">I", payload, offset, value)
            cases.append((name, bytes(payload), "bm-invalid-mesh-record"))
        missing_name_terminator = bytearray(original)
        missing_name_terminator[mesh_offset + 4 + mesh_size - 1] = ord("X")
        cases.append(
            ("mesh-name", bytes(missing_name_terminator), "bm-invalid-mesh-record")
        )

        entries = []
        for name, payload, code in cases:
            with self.subTest(case=name):
                with self.assertRaises(N3FormatError) as caught:
                    parse_bm(payload)
                self.assertEqual(caught.exception.code, code)
            entries.extend(
                (
                    (f"{name}.skin", make_skin(model=f"{name}.bm", textures=())),
                    (f"{name}.bm", payload),
                    (f"{name}.ba", make_ba()),
                )
            )
        self._pair(tuple(entries))
        report = corpus.build_report(self.root)
        self.assertTrue(report["complete"])
        rejections = report["character"]["candidates"]["gate"]["rejections"]
        expected = dict.fromkeys(corpus.GATE_REJECTIONS, 0)
        expected.update({"bm-unsupported-header": 5, "bm-invalid-mesh-record": 4})
        self.assertEqual(rejections, expected)
        self.assertEqual(
            {
                row["gate"]: row["count"]
                for row in report["character"]["descriptors"]["rows"]
            },
            {"bm-unsupported-header": 5, "bm-invalid-mesh-record": 4},
        )
        self.assertEqual(report["unclassified_errors"], 0)
        self._assert_private(report)

    def test_truncated_and_unsupported_descriptors_are_known_skin_parse_outcomes(
        self,
    ) -> None:
        self._pair(
            (
                ("short.skin", b"\x00"),
                ("truncated.skin", make_skin()[:10]),
                ("version.skin", make_skin(version=0xDEAD)),
            )
        )
        report = corpus.build_report(self.root)
        self.assertTrue(report["complete"])
        descriptors = report["character"]["descriptors"]
        self.assertEqual(descriptors["statuses"]["skin-parse"], 3)
        self.assertEqual(descriptors["model_lookup"]["not-attempted"], 3)
        self.assertEqual(len(descriptors["rows"]), 1)
        self.assertEqual(descriptors["rows"][0]["diagnostic"], "skin-parse")
        self.assertEqual(descriptors["rows"][0]["count"], 3)
        self.assertEqual(report["unclassified_errors"], 0)

    def test_exact_lookup_precedes_numeric_and_ambiguity_stops_fallback(self) -> None:
        entries: list[tuple[str, bytes]] = []
        for model in ("Hero1", "Run2", "Block3", "Maybe4", "None5"):
            entries.extend(
                (
                    (f"{model}.skin", make_skin(model=f"{model}.bm", textures=())),
                    (f"{model}.bm", _model()),
                )
            )
        entries.extend(
            (
                ("Hero1.ba", make_ba(frame_counts=(5,))),
                ("Hero.ba", make_ba()),
                ("Run.ba", make_ba(frame_counts=(6,))),
                ("Block3.ba", make_ba()),
                ("BLOCK3.BA", make_ba()),
                ("Block.ba", make_ba()),
                ("Maybe.ba", make_ba()),
                ("MAYBE.BA", make_ba()),
            )
        )
        self._pair(tuple(entries))
        report = corpus.build_report(self.root)
        self.assertTrue(report["complete"])
        candidates = report["character"]["candidates"]
        self.assertEqual(
            candidates["linkage"],
            {
                "exact-model-stem": 1,
                "stripped-numeric-model-stem": 1,
                "ambiguous-exact-model-stem": 1,
                "ambiguous-stripped-numeric-model-stem": 1,
                "missing": 1,
            },
        )
        self.assertEqual(candidates["gate"]["accepted"], 2)
        self.assertEqual(candidates["gate"]["not-attempted"], 3)
        animations = report["character"]["animations"]
        self.assertEqual(animations["member_occurrences"], 8)
        self.assertEqual(animations["linked_candidates"], 2)
        self.assertEqual(animations["referenced_members"], 2)
        self.assertEqual(animations["unreferenced_members"], 6)
        self.assertEqual(animations["referenced_unique_payloads"], 2)
        self.assertEqual(animations["exclusively_unreferenced_unique_payloads"], 1)

    def test_link_multiplicity_includes_shared_and_inventory_unreferenced_members(
        self,
    ) -> None:
        animation = make_ba()
        entries: list[tuple[str, bytes]] = []
        for links in (1, 2, 3, 4, 5, 7):
            name = f"group{links}"
            entries.extend(
                (f"{name}-{index}.skin", make_skin(model=f"{name}.bm", textures=()))
                for index in range(links)
            )
            entries.extend(((f"{name}.bm", _model()), (f"{name}.ba", animation)))
        entries.extend(
            (
                ("unreferenced.ba", animation),
                ("broken.skin", make_skin(model="ghost.bm", version=0xDEAD)),
                ("ghost.ba", animation),
                ("lost.skin", make_skin(model="lost.bm", textures=())),
                ("lost.ba", animation),
            )
        )
        self._pair(tuple(entries))
        report = corpus.build_report(self.root)
        self.assertTrue(report["complete"])
        animations = report["character"]["animations"]
        self.assertEqual(animations["member_occurrences"], 9)
        self.assertEqual(animations["unique_payloads"], 1)
        self.assertEqual(animations["linked_candidates"], 22)
        self.assertEqual(
            (animations["referenced_members"], animations["unreferenced_members"]),
            (6, 3),
        )
        self.assertEqual(animations["shared_members"], 5)
        self.assertEqual(
            animations["member_link_buckets"],
            {"0": 3, "1": 1, "2": 1, "3-4": 2, "5+": 2},
        )
        self.assertEqual(
            animations["member_link_multiplicity"],
            [
                {"links": 0, "members": 3},
                *({"links": links, "members": 1} for links in (1, 2, 3, 4, 5, 7)),
            ],
        )
        self.assertEqual(animations["referenced_unique_payloads"], 1)
        self.assertEqual(animations["unreferenced_unique_payloads"], 1)
        self.assertEqual(animations["exclusively_unreferenced_unique_payloads"], 0)
        self.assertEqual(
            report["character"]["descriptors"]["statuses"]["candidate"], 22
        )
        self.assertEqual(
            report["character"]["descriptors"]["statuses"]["skin-parse"], 1
        )
        self.assertEqual(
            report["character"]["descriptors"]["statuses"]["model-unresolved"], 1
        )
        self.assertEqual(
            report["character"]["models"]["candidate_occurrence_stats"]["models"], 22
        )
        self.assertEqual(report["character"]["models"]["accepted_unique_payloads"], 1)

    def test_repeated_frame_runs_and_padding_are_weighted_by_member_occurrence(
        self,
    ) -> None:
        animation = make_ba(
            include_child=True,
            frame_counts=(2, 2),
            translation_frames=(0, 0, 0, 1, 1),
            rotation_frames=(0, 1, 1, 1),
            scale_frames=(0, 0, 1, 1, 1),
            name_field_tail=SECRET.encode("ascii"),
            parent_name_field_tail=b"\x00" + SECRET.encode("ascii"),
        )
        self._pair((("one.ba", animation), ("two.ba", animation)))
        report = corpus.build_report(self.root)
        animations = report["character"]["animations"]
        unique = animations["accepted_unique_stats"]
        occurrences = animations["accepted_occurrence_stats"]
        self.assertEqual(
            (unique["bones"], unique["clips"], unique["tracks"]), (2, 2, 4)
        )
        self.assertEqual(unique["frame_slots"], 4)
        for channel, keys, repeated, root_keys in (
            ("translation", 20, 12, 10),
            ("rotation", 16, 8, 8),
            ("scale", 20, 12, 10),
        ):
            with self.subTest(channel=channel):
                self.assertEqual(unique[f"{channel}_keys"], keys)
                self.assertEqual(unique[f"repeated_{channel}_keys"], repeated)
                self.assertEqual(unique[f"tracks_with_repeated_{channel}"], 4)
                self.assertEqual(unique[f"root_{channel}_keys"], root_keys)
                self.assertEqual(occurrences[f"{channel}_keys"], keys * 2)
                self.assertEqual(occurrences[f"repeated_{channel}_keys"], repeated * 2)
                self.assertEqual(occurrences[f"tracks_with_repeated_{channel}"], 8)
        self.assertEqual(
            unique["name_padding"],
            {
                "fields": 2,
                "tail_bytes": 495,
                "nonzero_fields": 1,
                "nonzero_bytes": len(SECRET),
            },
        )
        self.assertEqual(
            unique["parent_padding"],
            {
                "fields": 2,
                "tail_bytes": 502,
                "nonzero_fields": 1,
                "nonzero_bytes": len(SECRET),
            },
        )
        self.assertEqual(occurrences["name_padding"]["nonzero_bytes"], 2 * len(SECRET))
        self.assertEqual(occurrences["parent_padding"]["fields"], 4)
        self.assertEqual(unique["maximum_hierarchy_depth"], 1)
        self.assertEqual(occurrences["maximum_hierarchy_depth"], 1)
        self._assert_private(report)

    def test_unclassified_animation_failures_are_cached_but_counted_per_member(
        self,
    ) -> None:
        self._pair((("one.ba", make_ba()), ("two.ba", make_ba())))
        for error in (
            N3FormatError(SECRET),
            N3FormatError(SECRET, code=SECRET),
            N3FormatError(SECRET, code="bm-invalid-mesh-record"),
            RuntimeError(SECRET),
        ):
            with self.subTest(
                error=type(error).__name__, code=getattr(error, "code", None)
            ):
                with mock.patch.object(
                    corpus, "parse_character_ba", side_effect=error
                ) as parse:
                    report = corpus.build_report(self.root)
                self.assertEqual(parse.call_count, 1)
                self.assertFalse(report["complete"])
                animations = report["character"]["animations"]
                self.assertEqual(
                    animations["unique_profile"]["rejections"]["unclassified"], 1
                )
                self.assertEqual(
                    animations["occurrence_profile"]["rejections"]["unclassified"], 2
                )
                self.assertEqual(report["errors"]["animation-members"], 2)
                self.assertEqual(report["unclassified_errors"], 2)
                self._assert_private(report)

    def test_candidate_gate_cache_preserves_classification_per_descriptor(self) -> None:
        descriptor = make_skin(model="hero.bm", textures=())
        self._pair(
            (
                ("one.skin", descriptor),
                ("two.skin", descriptor),
                ("hero.bm", _model()),
                ("hero.ba", make_ba()),
            )
        )
        cases = (
            (
                N3FormatError(SECRET, code="bm-invalid-mesh-record"),
                "bm-invalid-mesh-record",
                0,
            ),
            (N3FormatError(SECRET), "unclassified", 2),
            (N3FormatError(SECRET, code=SECRET), "unclassified", 2),
            (N3FormatError(SECRET, code="skin-parse"), "unclassified", 2),
            (RuntimeError(SECRET), "unclassified", 2),
        )
        for error, code, error_count in cases:
            with self.subTest(
                error=type(error).__name__, code=getattr(error, "code", None)
            ):
                with mock.patch.object(
                    corpus, "load_character_candidate", side_effect=error
                ) as load:
                    report = corpus.build_report(self.root)
                self.assertEqual(load.call_count, 1)
                self.assertEqual(report["complete"], error_count == 0)
                self.assertEqual(
                    report["character"]["candidates"]["gate"]["rejections"][code], 2
                )
                self.assertEqual(report["errors"]["candidate-gates"], error_count)
                rows = report["character"]["descriptors"]["rows"]
                self.assertEqual(len(rows), 1)
                self.assertEqual((rows[0]["gate"], rows[0]["count"]), (code, 2))
                self.assertEqual(rows[0]["diagnostic"], "none")
                self._assert_private(report)

    def test_pair_failure_matrix_covers_both_roles_and_sections(self) -> None:
        character_resource, character_texture = self._minimal()
        attachment_resource = self.root / "res_weapons.pak"
        attachment_texture = self.root / "tex_weapons.pak"
        attachment_resource.write_bytes(make_pak((("item.bin", b"fixture"),)))
        attachment_texture.write_bytes(make_pak((("item.36t", b"fixture"),)))
        targets = {
            "character": (character_resource, character_texture),
            "attachments": (attachment_resource, attachment_texture),
        }
        original_read = corpus._read_package

        for section, paths in targets.items():
            error_bucket = (
                "character-pairs" if section == "character" else "attachment-pairs"
            )
            for role, target in zip(("resource", "texture"), paths, strict=True):
                original_bytes = target.read_bytes()
                try:
                    target.write_bytes(
                        b"invalid synthetic PAK " + SECRET.encode("ascii")
                    )
                    report = corpus.build_report(self.root)
                finally:
                    target.write_bytes(original_bytes)
                with self.subTest(section=section, role=role, failure="format"):
                    self.assertFalse(report["complete"])
                    self.assertEqual(
                        report[section]["pair_failures"][f"{role}-format"], 1
                    )
                    self.assertEqual(report[section]["pairs_loaded"], 0)
                    self.assertEqual(report["errors"][error_bucket], 0)
                    self._assert_private(report)

                for failure, exception in (
                    ("io", OSError(SECRET)),
                    ("unclassified", RuntimeError(SECRET)),
                ):

                    def read(
                        root: Path,
                        path: Path,
                        *,
                        target: Path = target,
                        exception: Exception = exception,
                    ) -> PackageFile:
                        if path == target:
                            raise exception
                        return original_read(root, path)

                    with self.subTest(section=section, role=role, failure=failure):
                        with mock.patch.object(
                            corpus, "_read_package", side_effect=read
                        ):
                            report = corpus.build_report(self.root)
                        self.assertFalse(report["complete"])
                        self.assertEqual(
                            report[section]["pair_failures"][f"{role}-{failure}"], 1
                        )
                        self.assertEqual(report[section]["pairs_loaded"], 0)
                        expected_errors = int(failure == "unclassified")
                        self.assertEqual(
                            report["errors"][error_bucket], expected_errors
                        )
                        self.assertEqual(report["unclassified_errors"], expected_errors)
                        self._assert_private(report)

        original_inventory = corpus.inventory_character_package_detailed
        for section, member in (
            ("character", "hero.skin"),
            ("attachments", "item.bin"),
        ):

            def inventory(
                resource: PackageFile, texture: PackageFile, *, member: str = member
            ):
                if any(entry.name == member for entry in resource.entries):
                    raise RuntimeError(SECRET)
                return original_inventory(resource, texture)

            with self.subTest(section=section, failure="inventory-unclassified"):
                with mock.patch.object(
                    corpus,
                    "inventory_character_package_detailed",
                    side_effect=inventory,
                ):
                    report = corpus.build_report(self.root)
                self.assertFalse(report["complete"])
                self.assertEqual(
                    report[section]["pair_failures"]["inventory-unclassified"], 1
                )
                bucket = (
                    "character-pairs" if section == "character" else "attachment-pairs"
                )
                self.assertEqual(report["errors"][bucket], 1)
                self._assert_private(report)

        with mock.patch.object(
            corpus, "inventory_static_resources", side_effect=RuntimeError(SECRET)
        ):
            report = corpus.build_report(self.root)
        self.assertEqual(
            report["attachments"]["pair_failures"]["inventory-unclassified"], 1
        )
        self.assertEqual(report["errors"]["attachment-pairs"], 1)
        self._assert_private(report)

    def test_unclassified_companion_attachment_descriptor_and_inventory_errors(
        self,
    ) -> None:
        self._pair(
            (
                ("hero.skin", make_skin(model="hero.bm", textures=())),
                ("hero.bm", _model()),
                ("hero.ba", make_ba()),
                (f"{SECRET}.bin", b"opaque fixture text"),
            )
        )
        (self.root / "res_weapons.pak").write_bytes(
            make_pak(
                (
                    ("item.skin", make_skin(model="item.bm", textures=("item.dds",))),
                    ("item.bm", _model()),
                )
            )
        )
        (self.root / "tex_weapons.pak").write_bytes(
            make_pak((("item.36t", make_36t_raw()),))
        )
        with mock.patch.object(
            corpus, "inspect_binary", side_effect=RuntimeError(SECRET)
        ):
            report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        self.assertEqual(report["errors"]["companion-members"], 1)
        self.assertEqual(report["character"]["companions"]["member_occurrences"], 1)
        self._assert_private(report)

        original_lookup = PackageFile.lookup

        def lookup(package: PackageFile, name: str) -> PackageLookup:
            if name.casefold() == "item.36t":
                raise N3FormatError(SECRET, code=SECRET)
            return original_lookup(package, name)

        with mock.patch.object(PackageFile, "lookup", new=lookup):
            report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        attachment = report["attachments"]
        self.assertEqual(
            attachment["descriptors"]["statuses"]["dependency-lookup-error"], 1
        )
        self.assertEqual(attachment["static_inventory"]["candidates"], 1)
        self.assertEqual(attachment["static_inventory"]["issues"]["texture-lookup"], 1)
        self.assertEqual(report["errors"]["attachment-descriptors"], 1)
        self._assert_private(report)

        original_static = corpus.inventory_static_resources

        def static_inventory(resource: PackageFile, texture: PackageFile):
            inventory = original_static(resource, texture)
            issue = ResourcePackageIssue(SECRET, SECRET, SECRET)
            return replace(inventory, issues=(*inventory.issues, issue))

        with mock.patch.object(
            corpus, "inventory_static_resources", new=static_inventory
        ):
            report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        self.assertEqual(
            report["attachments"]["static_inventory"]["issues"]["unclassified"], 1
        )
        self.assertEqual(report["errors"]["attachment-inventory"], 1)
        self._assert_private(report)

    def test_orphan_attachment_families_do_not_pair_across_directories(self) -> None:
        self._minimal()
        for directory, name in (
            ("one", "res_weapons.pak"),
            ("two", "tex_weapons.pak"),
            ("three", "res_accessories.pak"),
            ("four", "tex_accessories.pak"),
            ("five", "res_accessory.pak"),
            ("five", "tex_accessory.pak"),
        ):
            target = self.root / directory
            target.mkdir(exist_ok=True)
            (target / name).write_bytes(make_pak())
        report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        self.assertEqual(
            report["discovery"]["attachments"],
            {
                "families": 5,
                "paired": 1,
                "missing_resource": 2,
                "missing_texture": 2,
                "ambiguous": 0,
                "resource_archives": 3,
                "texture_archives": 3,
                "unpaired_resource_archives": 2,
                "unpaired_texture_archives": 2,
            },
        )
        self.assertEqual(
            report["discovery"]["attachment_selection"],
            {"weapon": 2, "accessory": 3, "explicit": 0},
        )
        self.assertEqual(report["character"]["pairs_loaded"], 1)
        self.assertEqual(report["attachments"]["pairs_loaded"], 1)
        self._assert_private(report)

    def test_casefold_ambiguity_counts_both_archive_roles_in_each_section(self) -> None:
        character_resource, character_texture = self._minimal()
        attachment_resource = self.root / "res_weapons.pak"
        attachment_texture = self.root / "tex_weapons.pak"
        attachment_resource.write_bytes(make_pak())
        attachment_texture.write_bytes(make_pak())
        with corpus.os.scandir(self.root) as scan:
            entries = tuple(scan)

        class Alias:
            def __init__(self, path: Path) -> None:
                self.path = str(path)
                self.name = path.name.upper()

            def stat(self, *, follow_symlinks: bool):
                return Path(self.path).stat(follow_symlinks=follow_symlinks)

        class Scan:
            def __init__(self, alias: Alias) -> None:
                self.alias = alias

            def __enter__(self):
                return iter((*entries, self.alias))

            def __exit__(self, *_args):
                return False

        for section, role, target in (
            ("character", "resource", character_resource),
            ("character", "texture", character_texture),
            ("attachments", "resource", attachment_resource),
            ("attachments", "texture", attachment_texture),
        ):
            with self.subTest(section=section, role=role):
                with mock.patch.object(
                    corpus.os, "scandir", return_value=Scan(Alias(target))
                ):
                    report = corpus.build_report(self.root)
                counts = report["discovery"][section]
                self.assertFalse(report["complete"])
                self.assertEqual(counts["ambiguous"], 1)
                self.assertEqual(counts["paired"], 0)
                self.assertEqual(counts[f"{role}_archives"], 2)
                self.assertEqual(counts[f"unpaired_{role}_archives"], 2)
                self._assert_private(report)

    def test_explicit_pair_deduplication_and_invalid_reuse(self) -> None:
        character_resource, _ = self._minimal()
        for name in (
            "res_weapons.pak",
            "tex_weapons.pak",
            "manual-resource.pak",
            "manual-texture.pak",
            "other-texture.pak",
        ):
            (self.root / name).write_bytes(make_pak())
        (self.directory / "outside.pak").write_bytes(make_pak())
        automatic = ("res_weapons.pak", "tex_weapons.pak")
        manual = ("manual-resource.pak", "manual-texture.pak")
        report = corpus.build_report(
            self.root, attachment_pairs=(automatic, manual, automatic, manual)
        )
        self.assertTrue(report["complete"])
        self.assertEqual(report["attachments"]["pairs_loaded"], 2)
        self.assertEqual(
            report["discovery"]["attachment_selection"],
            {"weapon": 1, "accessory": 0, "explicit": 1},
        )
        cases = (
            (((manual[0], manual[0]),), 1),
            ((("..\\outside.pak", manual[1]),), 1),
            (((character_resource, manual[1]),), 1),
            ((("res_weapons.pak", manual[1]),), 1),
            (((manual[0], manual[1]), (manual[0], "other-texture.pak")), 2),
            (((manual[0], manual[1]), (manual[1], manual[0])), 2),
        )
        for selections, invalid_count in cases:
            with self.subTest(selections=selections):
                report = corpus.build_report(self.root, attachment_pairs=selections)
                self.assertFalse(report["complete"])
                self.assertEqual(
                    report["discovery"]["invalid_selections"], invalid_count
                )
                self.assertEqual(report["discovery"]["attachments"]["paired"], 1)
                self._assert_private(report)

    def test_inaccessible_scan_is_counted_without_exception_text(self) -> None:
        self._minimal()
        with mock.patch.object(
            corpus.os, "scandir", side_effect=PermissionError(SECRET)
        ):
            report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        self.assertEqual(report["discovery"]["scan_errors"], 1)
        self.assertEqual(report["discovery"]["character"]["paired"], 0)
        self._assert_private(report)

    def test_animation_lookup_error_leaves_the_existing_member_unreferenced(
        self,
    ) -> None:
        self._pair(
            (
                ("good.skin", make_skin(model="good.bm", textures=())),
                ("good.bm", _model()),
                ("good.ba", make_ba()),
                ("bad.skin", make_skin(model="bad.bm", textures=())),
                ("bad.bm", _model()),
                ("bad.ba", make_ba()),
            )
        )
        original_lookup = PackageFile.lookup

        def lookup(package: PackageFile, name: str) -> PackageLookup:
            if name.casefold() == "bad.ba":
                raise N3FormatError(SECRET)
            return original_lookup(package, name)

        with mock.patch.object(PackageFile, "lookup", new=lookup):
            report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        self.assertEqual(
            report["character"]["descriptors"]["statuses"]["dependency-lookup-error"], 1
        )
        self.assertEqual(report["errors"]["character-descriptors"], 1)
        self.assertEqual(report["character"]["candidates"]["gate"]["accepted"], 1)
        animations = report["character"]["animations"]
        self.assertEqual(animations["referenced_members"], 1)
        self.assertEqual(animations["unreferenced_members"], 1)
        self.assertEqual(animations["referenced_unique_payloads"], 1)
        self.assertEqual(animations["unreferenced_unique_payloads"], 1)
        self.assertEqual(animations["exclusively_unreferenced_unique_payloads"], 0)
        self._assert_private(report)

    def test_character_orphans_with_same_stem_in_different_directories_do_not_pair(
        self,
    ) -> None:
        self._minimal()
        for directory, role in (("one", "res"), ("two", "tex")):
            target = self.root / directory
            target.mkdir()
            (target / f"split_char_{role}.pak").write_bytes(make_pak())
        report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        counts = report["discovery"]["character"]
        self.assertEqual(
            (
                counts["families"],
                counts["paired"],
                counts["missing_resource"],
                counts["missing_texture"],
            ),
            (3, 1, 1, 1),
        )
        self.assertEqual(counts["unpaired_resource_archives"], 1)
        self.assertEqual(counts["unpaired_texture_archives"], 1)
        self.assertEqual(report["character"]["pairs_loaded"], 1)
        self._assert_private(report)

    def test_member_order_changes_fingerprints_not_sorted_aggregate_rows(self) -> None:
        entries = (
            ("one.skin", make_skin(model="hero.bm", textures=())),
            ("two.skin", make_skin(model="hero.bm", textures=())),
            ("missing.skin", make_skin(model="missing.bm", textures=())),
            ("hero.bm", _model()),
            ("hero.ba", make_ba()),
            ("other.ba", make_ba(include_child=True, frame_counts=(2, 2))),
            ("opaque.bin", b"fixture text"),
        )
        first = self.directory / "first-order"
        second = self.directory / "reverse-order"
        self._pair(entries, directory=first)
        self._pair(tuple(reversed(entries)), directory=second)
        first_report = corpus.build_report(first)
        second_report = corpus.build_report(second)
        self.assertTrue(first_report["complete"])
        self.assertEqual(
            _without_fingerprints(first_report), _without_fingerprints(second_report)
        )
        self.assertNotEqual(
            first_report["character"]["pair_fingerprint"],
            second_report["character"]["pair_fingerprint"],
        )
        rows = first_report["character"]["descriptors"]["rows"]
        keys = [tuple(row[field] for field in corpus.ROW_FIELDS) for row in rows]
        self.assertEqual(keys, sorted(set(keys)))
        self.assertEqual(sorted(row["count"] for row in rows), [1, 2])
        animations = first_report["character"]["animations"]
        self.assertEqual(
            animations["member_link_multiplicity"],
            [{"links": 0, "members": 1}, {"links": 2, "members": 1}],
        )
        self.assertEqual(
            [(row["bones"], row["clips"]) for row in animations["bone_clip_profiles"]],
            [(1, 1), (2, 2)],
        )
        command_one = self._cli(first, "--snapshot")
        command_two = self._cli(first, "--snapshot")
        self.assertEqual(command_one.returncode, 0)
        self.assertEqual(command_one.stdout, command_two.stdout)
        self.assertEqual(command_one.stderr, command_two.stderr)
        self._assert_private_streams(command_one.stdout, command_one.stderr)

    def test_multiset_fingerprint_uses_canonical_length_delimited_records(self) -> None:
        records = [{"z": "é", "a": 1}, "x", 5, "x"]
        serialized = (b'"x"', b'"x"', b"5", b'{"a":1,"z":"\\u00e9"}')
        expected = hashlib.sha256(b"n3.character-corpus.multiset-v1\0")
        for item in serialized:
            expected.update(struct.pack(">Q", len(item)))
            expected.update(item)
        self.assertEqual(corpus.multiset_fingerprint(records), expected.hexdigest())
        self.assertEqual(
            corpus.multiset_fingerprint(reversed(records)), expected.hexdigest()
        )
        self.assertNotEqual(
            corpus.multiset_fingerprint(["a", "bc"]),
            corpus.multiset_fingerprint(["ab", "c"]),
        )
        self.assertNotEqual(
            corpus.multiset_fingerprint(["x"]), corpus.multiset_fingerprint(["x", "x"])
        )

    def test_schema_invariant_matrix_rejects_inconsistent_synthetic_reports(
        self,
    ) -> None:
        self._pair(
            (
                (
                    "good.skin",
                    make_skin(model="good.bm", textures=("visible.dds", "Cubemap.dds")),
                ),
                ("good.bm", _model()),
                ("good.ba", make_ba()),
                ("blocked.skin", make_skin(model="blocked.bm", textures=("lost.dds",))),
                ("blocked.bm", _model()),
                ("blocked.ba", make_ba()),
                ("lonely.skin", make_skin(model="lonely.bm", textures=())),
                ("lonely.bm", _model()),
                ("broken.skin", make_skin(version=0xDEAD)),
                ("orphan.ba", make_ba(include_child=True, frame_counts=(2, 2))),
                ("opaque.bin", b"fixture companion"),
            ),
            (("visible.36t", make_36t_raw()),),
        )
        (self.root / "res_weapons.pak").write_bytes(
            make_pak(
                (
                    ("item.skin", make_skin(model="item.bm", textures=("item.dds",))),
                    ("item.bm", _model()),
                    ("item.bin", b"fixture"),
                )
            )
        )
        (self.root / "tex_weapons.pak").write_bytes(
            make_pak((("item.36t", make_36t_raw()),))
        )
        report = corpus.build_report(self.root)
        snapshot = corpus.make_snapshot(report)
        self.assertTrue(report["complete"])
        self.assertGreater(len(report["character"]["descriptors"]["rows"]), 1)
        self.assertEqual(
            len(report["character"]["animations"]["bone_clip_profiles"]), 2
        )
        self.assertEqual(
            len(report["character"]["animations"]["member_link_multiplicity"]), 2
        )

        updates = (
            ("schema", ("schema",), SECRET),
            ("version", ("version",), 2),
            ("boolean-version", ("version",), True),
            ("complete-type", ("complete",), 1),
            ("count-type", ("character", "members", "bm"), 1.0),
            ("count-bool", ("character", "members", "bm"), True),
            ("negative-count", ("character", "members", "bm"), -1),
            ("oversized-count", ("character", "members", "bm"), corpus._MAX_COUNT + 1),
            ("unsafe-profile", ("profiles", "model"), SECRET),
            ("invalid-hash", ("character", "pair_fingerprint"), SECRET),
            (
                "empty-nonempty-hash",
                ("character", "pair_fingerprint"),
                corpus._EMPTY_FINGERPRINT,
            ),
            ("pair-families", ("discovery", "character", "families"), 2),
            ("pair-resources", ("discovery", "character", "resource_archives"), 0),
            ("pair-loaded", ("character", "pairs_loaded"), 0),
            (
                "attachment-selection",
                ("discovery", "attachment_selection", "weapon"),
                2,
            ),
            (
                "descriptor-status-total",
                ("character", "descriptors", "statuses", "candidate"),
                9,
            ),
            (
                "descriptor-lookup-total",
                ("character", "descriptors", "model_lookup", "resolved"),
                9,
            ),
            ("candidate-linkage", ("character", "candidates", "linkage", "missing"), 9),
            (
                "required-dependency",
                (
                    "character",
                    "candidates",
                    "dependencies",
                    "required_references",
                    "missing",
                ),
                0,
            ),
            (
                "optional-dependency",
                (
                    "character",
                    "candidates",
                    "dependencies",
                    "optional_references",
                    "missing",
                ),
                0,
            ),
            (
                "texture-member-total",
                ("character", "candidates", "dependencies", "resolved_texture_members"),
                9,
            ),
            ("gate-total", ("character", "candidates", "gate", "accepted"), 9),
            ("model-member-total", ("character", "models", "member_occurrences"), 9),
            ("model-unique-total", ("character", "models", "unique_payloads"), 9),
            (
                "model-influences",
                ("character", "models", "candidate_occurrence_stats", "influences"),
                0,
            ),
            (
                "model-weight-arity",
                ("character", "models", "candidate_occurrence_stats", "weights"),
                99,
            ),
            (
                "model-palette",
                (
                    "character",
                    "models",
                    "candidate_occurrence_stats",
                    "unused_palette_entries",
                ),
                99,
            ),
            (
                "deformation-bones",
                ("character", "candidates", "deformation", "weighted_bones"),
                99,
            ),
            (
                "animation-member-total",
                ("character", "animations", "member_occurrences"),
                9,
            ),
            (
                "animation-unique-total",
                ("character", "animations", "unique_payloads"),
                9,
            ),
            (
                "animation-profile-total",
                ("character", "animations", "occurrence_profile", "accepted"),
                9,
            ),
            (
                "animation-link-total",
                ("character", "animations", "linked_candidates"),
                9,
            ),
            ("animation-shared", ("character", "animations", "shared_members"), 9),
            (
                "animation-unique-reference",
                ("character", "animations", "exclusively_unreferenced_unique_payloads"),
                9,
            ),
            (
                "animation-frame-slots",
                ("character", "animations", "accepted_unique_stats", "frame_slots"),
                0,
            ),
            (
                "animation-roots",
                ("character", "animations", "accepted_unique_stats", "root_bones"),
                0,
            ),
            (
                "animation-hierarchy",
                (
                    "character",
                    "animations",
                    "accepted_unique_stats",
                    "hierarchy_depth",
                    "0",
                ),
                0,
            ),
            (
                "animation-repetitions",
                (
                    "character",
                    "animations",
                    "accepted_unique_stats",
                    "repeated_rotation_keys",
                ),
                99,
            ),
            (
                "animation-padding-fields",
                (
                    "character",
                    "animations",
                    "accepted_unique_stats",
                    "parent_padding",
                    "fields",
                ),
                0,
            ),
            (
                "animation-padding-bytes",
                (
                    "character",
                    "animations",
                    "accepted_unique_stats",
                    "name_padding",
                    "nonzero_bytes",
                ),
                99999,
            ),
            (
                "occurrence-stat-weighting",
                ("character", "animations", "accepted_occurrence_stats", "bones"),
                0,
            ),
            (
                "companion-member-total",
                ("character", "companions", "member_occurrences"),
                0,
            ),
            (
                "companion-alignment",
                ("character", "companions", "alignment", "4096"),
                9,
            ),
            ("attachment-dependencies", ("attachments", "dependencies", "complete"), 0),
            (
                "attachment-static-total",
                ("attachments", "static_inventory", "candidates"),
                0,
            ),
            (
                "attachment-opaque-total",
                ("attachments", "static_inventory", "opaque_members"),
                0,
            ),
            ("error-total", ("errors", "candidate-gates"), 1),
            ("unclassified-total", ("unclassified_errors",), 1),
            ("completeness", ("complete",), False),
        )

        def verify_invalid(label: str, invalid: dict) -> None:
            with self.subTest(invariant=label):
                with self.assertRaises(corpus.CorpusReportError):
                    corpus.validate_report(invalid)
                with self.assertRaises(corpus.CorpusReportError):
                    corpus.make_snapshot(invalid)
                with self.assertRaises(corpus.CorpusReportError):
                    corpus.compare_report(invalid, snapshot)
                envelope = {
                    "schema": corpus.SNAPSHOT_SCHEMA,
                    "version": 1,
                    "report": invalid,
                }
                with self.assertRaises(corpus.CorpusReportError):
                    corpus.validate_snapshot(envelope)

        for label, path, value in updates:
            invalid = copy.deepcopy(report)
            parent = invalid
            for name in path[:-1]:
                parent = parent[name]
            parent[path[-1]] = value
            verify_invalid(label, invalid)

        def invalid_with(operation):
            invalid = copy.deepcopy(report)
            operation(invalid)
            return invalid

        def first_row(value: dict) -> dict:
            return value["character"]["descriptors"]["rows"][0]

        def skin_row(value: dict) -> dict:
            return next(
                row
                for row in value["character"]["descriptors"]["rows"]
                if row["status"] == "skin-parse"
            )

        mutations = (
            ("unknown-field", lambda v: v.update({SECRET: 1})),
            ("missing-section", lambda v: v.pop("attachments")),
            (
                "unknown-bucket",
                lambda v: v["character"]["candidates"]["linkage"].update({SECRET: 1}),
            ),
            (
                "missing-bucket",
                lambda v: v["character"]["candidates"]["linkage"].pop("missing"),
            ),
            (
                "rows-not-list",
                lambda v: v["character"]["descriptors"].update({"rows": {}}),
            ),
            (
                "rows-too-many",
                lambda v: v["character"]["descriptors"].update(
                    {"rows": [None] * 10001}
                ),
            ),
            ("row-unknown-field", lambda v: first_row(v).update({SECRET: 1})),
            ("row-missing-field", lambda v: first_row(v).pop("gate")),
            ("row-zero-count", lambda v: first_row(v).update({"count": 0})),
            ("row-bool-count", lambda v: first_row(v).update({"count": True})),
            ("row-status", lambda v: first_row(v).update({"status": SECRET})),
            ("row-flag-type", lambda v: first_row(v).update({"required_missing": 1})),
            ("row-gate", lambda v: first_row(v).update({"gate": "not-a-candidate"})),
            ("skin-diagnostic", lambda v: skin_row(v).update({"diagnostic": "none"})),
            ("row-order", lambda v: v["character"]["descriptors"]["rows"].reverse()),
            (
                "row-duplicate",
                lambda v: v["character"]["descriptors"]["rows"].append(
                    copy.deepcopy(first_row(v))
                ),
            ),
            (
                "profile-order",
                lambda v: v["character"]["animations"]["bone_clip_profiles"].reverse(),
            ),
            (
                "profile-bounds",
                lambda v: v["character"]["animations"]["bone_clip_profiles"][0].update(
                    {"bones": 1025}
                ),
            ),
            (
                "profile-duplicate",
                lambda v: v["character"]["animations"]["bone_clip_profiles"].append(
                    copy.deepcopy(v["character"]["animations"]["bone_clip_profiles"][0])
                ),
            ),
            (
                "multiplicity-order",
                lambda v: v["character"]["animations"][
                    "member_link_multiplicity"
                ].reverse(),
            ),
            (
                "multiplicity-zero-count",
                lambda v: v["character"]["animations"]["member_link_multiplicity"][
                    0
                ].update({"members": 0}),
            ),
            (
                "multiplicity-unknown-field",
                lambda v: v["character"]["animations"]["member_link_multiplicity"][
                    0
                ].update({SECRET: 1}),
            ),
        )
        for label, operation in mutations:
            verify_invalid(label, invalid_with(operation))
        self._assert_private(report)

    def test_real_nonfinite_ba_and_invalid_model_remain_unclassified(self) -> None:
        nonfinite = bytearray(make_ba())
        struct.pack_into(">f", nonfinite, 24 + 4 + 255 * 2, float("nan"))
        invalid_record = make_record(
            name=SECRET,
            positions=[(0.0, 0.0, 0.0)] * 3,
            indices=[0, 1, 3],
            bone_palette=("B_ROOT",),
            bone_indices=[(0,)] * 3,
        )
        self._pair(
            (
                ("bad.skin", make_skin(model="bad.bm", textures=())),
                ("bad.bm", make_bm([invalid_record], marker=2)),
                ("bad.ba", make_ba()),
                ("nonfinite.ba", bytes(nonfinite)),
            )
        )
        report = corpus.build_report(self.root)
        self.assertFalse(report["complete"])
        animations = report["character"]["animations"]
        self.assertEqual(animations["unique_profile"]["rejections"]["unclassified"], 1)
        self.assertEqual(
            animations["unique_profile"]["rejections"]["ba-inverse-bind-profile"], 0
        )
        gate = report["character"]["candidates"]["gate"]
        self.assertEqual(gate["rejections"]["unclassified"], 1)
        self.assertEqual(gate["rejections"]["bm-invalid-mesh-record"], 0)
        self.assertEqual(report["errors"]["animation-members"], 1)
        self.assertEqual(report["errors"]["candidate-gates"], 1)
        self.assertEqual(report["unclassified_errors"], 2)
        self._assert_private(report)

    def test_snapshot_drift_detects_changed_payload_with_identical_aggregates(
        self,
    ) -> None:
        resource, _texture = self._minimal()
        before = corpus.build_report(self.root)
        snapshot = corpus.make_snapshot(before)
        original_model = _model()
        changed_model = original_model.replace(
            SECRET.encode("ascii"), b"X" * len(SECRET), 1
        )
        self.assertNotEqual(original_model, changed_model)
        self.assertEqual(len(original_model), len(changed_model))
        resource.write_bytes(
            make_pak(
                (
                    ("hero.skin", make_skin(model="hero.bm", textures=())),
                    ("hero.bm", changed_model),
                    ("hero.ba", make_ba()),
                )
            )
        )
        after = corpus.build_report(self.root)
        self.assertEqual(_without_fingerprints(before), _without_fingerprints(after))
        comparison = corpus.compare_report(after, snapshot)
        self.assertEqual(comparison["status"], "drift")
        changes = comparison["changes"]
        self.assertTrue(changes)
        fields = [change["field"] for change in changes]
        self.assertEqual(fields, sorted(fields))
        self.assertTrue(all(field.endswith("fingerprint") for field in fields))
        self.assertIn("character.models.member_fingerprint", fields)
        self.assertIn("character.candidates.fingerprint", fields)
        self.assertTrue(
            all(
                change["expected_present"]
                and change["actual_present"]
                and change["expected"] != change["actual"]
                for change in changes
            )
        )
        reverse = corpus.compare_report(before, corpus.make_snapshot(after))
        self.assertEqual([change["field"] for change in reverse["changes"]], fields)
        for forward, backward in zip(changes, reverse["changes"], strict=True):
            self.assertEqual(forward["expected"], backward["actual"])
            self.assertEqual(forward["actual"], backward["expected"])
        self._assert_private(comparison)
        self._assert_private(reverse)

    def test_snapshot_drift_records_added_and_removed_list_fields(self) -> None:
        resource, _texture = self._minimal()
        before = corpus.build_report(self.root)
        snapshot = corpus.make_snapshot(before)
        resource.write_bytes(
            make_pak(
                (
                    ("hero.skin", make_skin(model="hero.bm", textures=())),
                    ("hero.bm", _model()),
                    ("hero.ba", make_ba()),
                    ("other.ba", make_ba(include_child=True, frame_counts=(2, 2))),
                )
            )
        )
        after = corpus.build_report(self.root)
        comparison = corpus.compare_report(after, snapshot)
        self.assertEqual(comparison["status"], "drift")
        changes = {change["field"]: change for change in comparison["changes"]}
        self.assertEqual(list(changes), sorted(changes))
        length = changes["character.animations.bone_clip_profiles.length"]
        self.assertEqual((length["expected"], length["actual"]), (1, 2))
        added = changes["character.animations.bone_clip_profiles[1].bones"]
        self.assertFalse(added["expected_present"])
        self.assertIsNone(added["expected"])
        self.assertTrue(added["actual_present"])
        self.assertEqual(added["actual"], 2)

        reverse = corpus.compare_report(before, corpus.make_snapshot(after))
        reverse_changes = {change["field"]: change for change in reverse["changes"]}
        removed = reverse_changes["character.animations.bone_clip_profiles[1].bones"]
        self.assertTrue(removed["expected_present"])
        self.assertEqual(removed["expected"], 2)
        self.assertFalse(removed["actual_present"])
        self.assertIsNone(removed["actual"])
        self._assert_private(comparison)
        self._assert_private(reverse)

    def test_snapshot_drift_distinguishes_ba_occurrences_from_unique_payloads(
        self,
    ) -> None:
        resource, _texture = self._minimal()
        snapshot = corpus.make_snapshot(corpus.build_report(self.root))
        resource.write_bytes(
            make_pak(
                (
                    ("hero.skin", make_skin(model="hero.bm", textures=())),
                    ("hero.bm", _model()),
                    ("hero.ba", make_ba()),
                    ("unreferenced.ba", make_ba()),
                )
            )
        )
        report = corpus.build_report(self.root)
        animations = report["character"]["animations"]
        self.assertEqual(
            (animations["member_occurrences"], animations["unique_payloads"]), (2, 1)
        )
        self.assertEqual(animations["referenced_unique_payloads"], 1)
        self.assertEqual(animations["unreferenced_unique_payloads"], 1)
        self.assertEqual(animations["exclusively_unreferenced_unique_payloads"], 0)
        comparison = corpus.compare_report(report, snapshot)
        self.assertEqual(comparison["status"], "drift")
        changes = {change["field"]: change for change in comparison["changes"]}
        occurrence = changes["character.animations.occurrence_profile.accepted"]
        self.assertEqual((occurrence["expected"], occurrence["actual"]), (1, 2))
        self.assertNotIn("character.animations.unique_profile.accepted", changes)
        self.assertNotIn("character.animations.accepted_unique_stats.bones", changes)
        occurrence_bones = changes[
            "character.animations.accepted_occurrence_stats.bones"
        ]
        self.assertEqual(
            (occurrence_bones["expected"], occurrence_bones["actual"]), (1, 2)
        )
        self._assert_private(comparison)

    def test_snapshot_reader_rejects_malformed_duplicate_and_oversized_json(
        self,
    ) -> None:
        self._minimal()
        snapshot = corpus.make_snapshot(corpus.build_report(self.root))
        encoded = json.dumps(snapshot, separators=(",", ":"), ensure_ascii=True).encode(
            "ascii"
        )
        path = self.directory / "synthetic-snapshot.json"
        path.write_bytes(encoded)
        self.assertEqual(corpus.read_snapshot(path), snapshot)

        bad_values = (
            ("truncated", encoded[:-1]),
            (
                "duplicate-root-key",
                encoded.replace(b'"version":1', b'"version":1,"version":1', 1),
            ),
            (
                "duplicate-nested-key",
                encoded.replace(
                    b'"complete":true', b'"complete":true,"complete":true', 1
                ),
            ),
            ("nonfinite-nan", encoded.replace(b'"version":1', b'"version":NaN', 1)),
            (
                "nonfinite-infinity",
                encoded.replace(b'"version":1', b'"version":Infinity', 1),
            ),
            ("boolean-version", encoded.replace(b'"version":1', b'"version":true', 1)),
            ("non-utf8", b"\xff" + SECRET.encode("ascii")),
            ("wrong-root-type", b"[]"),
        )
        for label, payload in bad_values:
            with self.subTest(case=label):
                self.assertNotEqual(payload, encoded)
                path.write_bytes(payload)
                with self.assertRaises(corpus.CorpusReportError) as caught:
                    corpus.read_snapshot(path)
                self.assertEqual(
                    str(caught.exception), "Invalid corpus report or snapshot"
                )
                self.assertNotIn(SECRET, str(caught.exception))
        path.write_bytes(b" " * 33)
        with (
            mock.patch.object(corpus, "_MAX_SNAPSHOT_BYTES", 32),
            self.assertRaises(corpus.CorpusReportError),
        ):
            corpus.read_snapshot(path)

        for name, mutate in (
            ("schema", lambda value: value.update({"schema": SECRET})),
            ("extra", lambda value: value.update({SECRET: str(self.directory)})),
            ("version", lambda value: value.update({"version": True})),
            ("report-field", lambda value: value["report"].update({SECRET: 1})),
        ):
            with self.subTest(envelope=name):
                invalid = copy.deepcopy(snapshot)
                mutate(invalid)
                with self.assertRaises(corpus.CorpusReportError):
                    corpus.validate_snapshot(invalid)
                with self.assertRaises(corpus.CorpusReportError):
                    corpus.compare_report(snapshot["report"], invalid)

    def test_incomplete_report_cannot_be_snapshotted_or_compared(self) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        incomplete = corpus.build_report(empty)
        self.assertFalse(incomplete["complete"])
        corpus.validate_report(incomplete)
        envelope = {
            "schema": corpus.SNAPSHOT_SCHEMA,
            "version": 1,
            "report": incomplete,
        }
        with self.assertRaises(corpus.CorpusReportError):
            corpus.make_snapshot(incomplete)
        with self.assertRaises(corpus.CorpusReportError):
            corpus.validate_snapshot(envelope)
        path = self.directory / "synthetic-incomplete.json"
        path.write_text(json.dumps(envelope), encoding="utf-8")
        with self.assertRaises(corpus.CorpusReportError):
            corpus.read_snapshot(path)

        self._minimal()
        valid = corpus.build_report(self.root)
        snapshot = corpus.make_snapshot(valid)
        with self.assertRaises(corpus.CorpusReportError):
            corpus.compare_report(incomplete, snapshot)
        with self.assertRaises(corpus.CorpusReportError):
            corpus.compare_report(valid, envelope)
        for arguments in (("--snapshot",), ("--compare", path)):
            with self.subTest(arguments=arguments):
                result = self._cli(empty, *arguments)
                self.assertEqual(result.returncode, 2)
                emitted = json.loads(result.stdout)
                self.assertEqual(emitted["schema"], corpus.REPORT_SCHEMA)
                self.assertFalse(emitted["complete"])
                self.assertTrue(result.stderr)
                self._assert_private_streams(result.stdout, result.stderr)

    def test_cli_redacts_both_streams_for_every_exit_kind_and_exception(self) -> None:
        resources = (
            (
                f"{SECRET}.skin",
                make_skin(model=f"{SECRET}.bm", textures=(f"{SECRET}.dds",)),
            ),
            (f"{SECRET}.bm", _model(palette=(SECRET,))),
            (
                f"{SECRET}.ba",
                make_ba(
                    name=SECRET,
                    name_field_tail=SECRET.encode("ascii"),
                    parent_name_field_tail=SECRET.encode("ascii"),
                ),
            ),
            (f"{SECRET}.bin", SECRET.encode("ascii")),
        )
        resource, _texture = self._pair(
            resources,
            ((f"{SECRET}.36t", make_36t_raw()),),
            stem=SECRET,
        )
        original = resource.read_bytes()

        def verify(result: subprocess.CompletedProcess[str], code: int) -> dict:
            self.assertEqual(result.returncode, code, result.stderr)
            self._assert_private_streams(result.stdout, result.stderr)
            return json.loads(result.stdout)

        normal = self._cli(self.root)
        self.assertEqual(verify(normal, 0)["schema"], corpus.REPORT_SCHEMA)
        initial = self._cli(self.root, "--snapshot")
        self.assertEqual(verify(initial, 0)["schema"], corpus.SNAPSHOT_SCHEMA)
        snapshot_path = self.directory / f"{SECRET}-synthetic.json"
        snapshot_path.write_text(initial.stdout, encoding="utf-8")
        matched = self._cli(self.root, "--compare", snapshot_path)
        self.assertEqual(verify(matched, 0)["status"], "match")
        resource.write_bytes(
            make_pak((*resources, ("changed.bin", b"changed fixture")))
        )
        drift = self._cli(self.root, "--compare", snapshot_path)
        self.assertEqual(verify(drift, 1)["status"], "drift")
        self.assertTrue(drift.stderr)

        help_result = self._cli("--help")
        self.assertEqual(verify(help_result, 0)["status"], "help")
        self.assertTrue(help_result.stderr)
        invalid_argument = self._cli("--unknown-" + SECRET)
        self.assertEqual(verify(invalid_argument, 2)["status"], "invalid")
        self.assertTrue(invalid_argument.stderr)
        conflict = self._cli(self.root, "--snapshot", "--compare", snapshot_path)
        self.assertEqual(verify(conflict, 2)["status"], "invalid")
        conflict = self._cli(self.root, "--snapshot", "--check", snapshot_path)
        self.assertEqual(verify(conflict, 2)["status"], "invalid")

        resource.write_bytes(b"invalid archive " + SECRET.encode("ascii"))
        incomplete = self._cli(self.root, "--snapshot")
        emitted = verify(incomplete, 2)
        self.assertEqual(emitted["schema"], corpus.REPORT_SCHEMA)
        self.assertFalse(emitted["complete"])
        self.assertTrue(incomplete.stderr)
        incomplete_compare = self._cli(self.root, "--compare", snapshot_path)
        self.assertEqual(verify(incomplete_compare, 2)["schema"], corpus.REPORT_SCHEMA)
        missing_root = self._cli(self.directory / f"{SECRET}-missing")
        self.assertFalse(verify(missing_root, 2)["complete"])
        self.assertTrue(missing_root.stderr)

        resource.write_bytes(original)
        malicious = json.loads(initial.stdout)
        malicious["report"][SECRET] = str(self.root)
        snapshot_path.write_text(json.dumps(malicious), encoding="utf-8")
        invalid_snapshot = self._cli(self.root, "--compare", snapshot_path)
        self.assertEqual(verify(invalid_snapshot, 2)["status"], "invalid")
        self.assertTrue(invalid_snapshot.stderr)

        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(
                corpus_cli,
                "build_report",
                side_effect=RuntimeError(f"{SECRET} {self.root}"),
            ),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            code = corpus_cli.main([str(self.root)])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "invalid")
        self.assertTrue(stderr.getvalue())
        self._assert_private_streams(stdout.getvalue(), stderr.getvalue())

        failures = (
            (corpus, "_read_package", OSError(SECRET), None),
            (PackageFile, "lookup", N3FormatError(SECRET), "character-descriptors"),
            (corpus, "parse_character_ba", RuntimeError(SECRET), "animation-members"),
            (
                corpus,
                "load_character_candidate",
                RuntimeError(SECRET),
                "candidate-gates",
            ),
            (corpus, "inspect_binary", RuntimeError(SECRET), "companion-members"),
        )
        for target, attribute, error, bucket in failures:
            with self.subTest(failure=attribute):
                stdout, stderr = io.StringIO(), io.StringIO()
                with (
                    mock.patch.object(target, attribute, side_effect=error),
                    redirect_stdout(stdout),
                    redirect_stderr(stderr),
                ):
                    code = corpus_cli.main([str(self.root)])
                self.assertEqual(code, 2)
                emitted = json.loads(stdout.getvalue())
                self.assertEqual(emitted["schema"], corpus.REPORT_SCHEMA)
                self.assertFalse(emitted["complete"])
                if bucket:
                    self.assertEqual(emitted["errors"][bucket], 1)
                else:
                    self.assertEqual(
                        emitted["character"]["pair_failures"]["resource-io"], 1
                    )
                self.assertTrue(stderr.getvalue())
                self._assert_private_streams(stdout.getvalue(), stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
