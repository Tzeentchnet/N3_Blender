from __future__ import annotations

import copy
import io
import json
import unittest
import uuid
from contextlib import redirect_stderr
from pathlib import Path, PureWindowsPath
from unittest.mock import patch

from n3_blender.package import parse_pak
from n3_blender.signal_capture import CAPACITIES
from n3_blender.signals import parse_as, parse_info
from tests.fixtures import make_ba, make_pak
from tests.test_runtime_animation_analysis import _encoded, _route_v4, _trace_v3
from tests.test_signals import _make_as, _make_info, _record, _row
from tools import runtime_animation_analysis as runtime
from tools import signal_runtime_analysis as analysis


def _event(kind, event_id, parent, begin, end, **fields):
    return {
        "type": kind,
        "event_id": event_id,
        "parent_event_id": parent,
        "begin_tick": begin,
        "end_tick": end,
        "caller": "0x82110000",
        **fields,
    }


def _archive_fixture():
    signal = _make_as(((_record(24, 2, 0, (0xDEADBEEF,)),),))
    info = _make_info((_row(7, 3, 5), _row(7, 0, 9), _row(7, 4, 5)))
    alternate_signal = _make_as(((_record(24, 2, 0, (0xAABBCCDD,)),),))
    alternate_info = _make_info(
        (_row(7, 3, 5), _row(7, 0, 9), _row(7, 4, 5)), suffix=b"PRIVATE_SUFFIX"
    )
    first = parse_pak(
        make_pak(
            (("PRIVATE.ba", make_ba()), ("PRIVATE.as", signal), ("PRIVATE.info", info))
        )
    )
    second = parse_pak(
        make_pak(
            (
                ("duplicate.as", signal),
                ("alternate.as", alternate_signal),
                ("alternate.info", alternate_info),
            )
        )
    )
    return first, second


def _source(archive, index):
    entry = archive.entries[index]
    return {
        "status": "resolved",
        "archive_generation": 1,
        "archive_slot": 0,
        "archive_content_sha256": archive.decompressed_sha256,
        "member_sha256": archive.member_sha256(entry),
        "member_index": index,
        "archive_size": archive.decompressed_size,
        "member_size": entry.size,
    }


def _capture(archive):
    trace = _trace_v3()
    trace["selected"] = False
    trace["filter"] = {"scope": "actor", "actor": "first", "clip": "all"}
    identity = trace["identity"]
    for key in ("actor", "actor_vtable", "manager", "instance", "ba", "signal", "info"):
        identity[key] = "0x00000000"
    for key in (
        "instance_handle",
        "ba_handle",
        "setup_signal_index",
        "setup_info_index",
        "clips",
        "bones",
        "signal_groups",
        "info_rows",
        "name_length",
        "actor_generation",
        "instance_generation",
        "ba_generation",
    ):
        identity[key] = 0
    identity["name_fnv1a64"] = "0x0000000000000000"
    trace["counts"] = dict.fromkeys(runtime.COUNTERS_V3, 0)
    trace["controller"], trace["queue"], trace["evaluation"] = [], [], []
    a, i, b, s, n = (
        "0x00001000",
        "0x00002000",
        "0x00003000",
        "0x00004000",
        "0x00005000",
    )
    signal = parse_as(archive.member_bytes(archive.entries[1]))
    group, record = signal.groups[0], signal.groups[0].records[0]
    row_fields = {
        "selected_row": 0,
        "row_type": 7,
        "row_index": 3,
        "row_attribute": 5,
        "row_read": True,
    }
    samples = [
        _event(
            "ba_load",
            1,
            0,
            100,
            101,
            object=b,
            generation=2,
            loaded=True,
            source=_source(archive, 0),
            caller="0x82110000",
            ba_handle=1,
        ),
        _event(
            "as_load",
            2,
            0,
            110,
            111,
            object=s,
            generation=5,
            loaded=True,
            source=_source(archive, 1),
        ),
        _event(
            "info_load",
            3,
            0,
            120,
            121,
            object=n,
            generation=6,
            loaded=True,
            source=_source(archive, 2),
        ),
        _event(
            "setup",
            4,
            0,
            130,
            131,
            actor=a,
            actor_generation=4,
            instance=i,
            instance_generation=3,
            ba=b,
            ba_generation=2,
            signal=s,
            signal_generation=5,
            info=n,
            info_generation=6,
            actor_vtable="0x82040170",
            instance_handle=1,
            ba_handle=1,
            signal_index=1,
            info_index=2,
            setup_key4=11,
            setup_key88=12,
            identity_bound=True,
        ),
        _event(
            "request",
            5,
            0,
            140,
            300,
            actor=a,
            actor_generation=4,
            info=n,
            info_generation=6,
            requested_type=7,
            requested_index=3,
            requested_attribute=5,
        ),
        _event(
            "selection",
            6,
            5,
            150,
            160,
            info=n,
            info_generation=6,
            requested_type=7,
            requested_index=3,
            requested_attribute=5,
            **row_fields,
        ),
        _event(
            "install",
            7,
            5,
            170,
            290,
            actor=a,
            actor_generation=4,
            info=n,
            info_generation=6,
            installed_row=0,
            **row_fields,
        ),
        _event(
            "group",
            8,
            7,
            180,
            280,
            actor=a,
            actor_generation=4,
            instance=i,
            instance_generation=3,
            ba=b,
            ba_generation=2,
            signal=s,
            signal_generation=5,
            info=n,
            info_generation=6,
            group_index=0,
            group_read=True,
            identity_bound=True,
            time_read=True,
            actor_time=0.0,
            actor_step_field=1.0,
        ),
        _event(
            "dispatch",
            9,
            8,
            190,
            270,
            actor=a,
            actor_generation=4,
            signal_generation=5,
            group_index=0,
            retained_index=0,
            group_read=True,
            dispatch_path=1,
            record_read=True,
            record_kind=record.kind,
            record_time=record.time_like_word,
            record_bounded=record.bounded_word,
            record_word_count=record.word_count,
            source_offset=True,
            group_offset=group.offset,
            table_offset=record.table_offset,
            record_offset=record.offset,
        ),
        _event(
            "effect",
            10,
            9,
            200,
            210,
            actor=a,
            actor_generation=4,
            observer="actor_byte_1056_comparison",
            changed_slots=1,
        ),
        _event(
            "install",
            11,
            0,
            320,
            330,
            actor=a,
            actor_generation=4,
            info=n,
            info_generation=6,
            installed_row=0,
            **row_fields,
        ),
    ]
    counts = {
        kind: {
            "seen": 0,
            "recorded": 0,
            "full": 0,
            "unreadable": 0,
            "skipped": 0,
            "capacity": capacity,
        }
        for kind, capacity in CAPACITIES.items()
    }
    for sample in samples:
        counts[sample["type"]]["seen"] += 1
        counts[sample["type"]]["recorded"] += 1
    trace["counts"]["events_started"] = len(samples)
    trace["signal_probe"] = {
        "version": 1,
        "event_ids": "shared_trace_v3",
        "capacity": sum(CAPACITIES.values()),
        "counts": counts,
        "losses": dict.fromkeys(
            (
                "unresolved_sources",
                "record_map_full",
                "record_map_invalid",
                "actor_registry_full",
                "asset_registry_full",
            ),
            0,
        ),
        "samples": samples,
    }
    return trace


def _route():
    route = _route_v4()
    route.update(trace_scope="actor", signal_probe=True)
    return route


def _with_selected_clip(trace, archive):
    trace = copy.deepcopy(trace)
    trace["selected"] = True
    fingerprint, length = runtime.fingerprint("synthetic.ba")
    trace["identity"].update(
        actor="0x00001000",
        actor_vtable="0x82040170",
        manager="0x00006000",
        instance_handle=1,
        instance="0x00002000",
        ba="0x00003000",
        ba_handle=1,
        signal="0x00004000",
        info="0x00005000",
        setup_signal_index=1,
        setup_info_index=2,
        clips=1,
        bones=1,
        signal_groups=1,
        info_rows=3,
        name_length=length,
        name_fnv1a64=fingerprint,
        actor_generation=4,
        instance_generation=3,
        ba_generation=2,
        source=_source(archive, 0),
    )
    for sample in trace["signal_probe"]["samples"]:
        if sample["event_id"] >= 7:
            sample["event_id"] += 1
        if sample["parent_event_id"] >= 7:
            sample["parent_event_id"] += 1
    trace["queue"] = [
        {
            "caller": "0x8217ad4c",
            "clip": 0,
            "frame": 0.0,
            "event_id": 7,
            "parent_event_id": 5,
            "begin_tick": 161,
            "end_tick": 169,
        }
    ]
    trace["counts"].update(
        setup_calls=1, setup_accepted=1, queue_calls=1, events_started=12
    )
    return trace


class SignalSelectionTests(unittest.TestCase):
    def setUp(self):
        self.info = parse_info(
            _make_info((_row(7, 3, 5), _row(7, 0, 9), _row(7, 4, 5)))
        )

    def test_exact_fallback_random_and_no_match(self):
        cases = (
            (7, 3, 5, 0, "exact", True),
            (7, 8, 9, 1, "type_index_or_zero_fallback", True),
            (7, -1, 5, 2, "randomized_type_attribute", True),
            (7, -1, 5, 1, "randomized_type_attribute", False),
            (7, -1, 88, 1, "type_index_or_zero_fallback", True),
            (8, -1, 88, -1, "no_match", True),
        )
        for requested_type, index, attribute, selected, branch, expected in cases:
            with self.subTest(branch=branch, index=index, selected=selected):
                result = analysis.selection_result(
                    self.info, requested_type, index, attribute, selected
                )
                self.assertEqual(
                    (result["branch"], result["consistent"]), (branch, expected)
                )

    def test_random_candidate_capacity_is_never_claimed(self):
        info = parse_info(_make_info(tuple(_row(1, index, 2) for index in range(101))))
        result = analysis.selection_result(info, 1, -1, 2, 0)
        self.assertEqual(result["branch"], "random_candidate_capacity_exceeded")
        self.assertFalse(result["consistent"])


class SignalAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.first, self.second = _archive_fixture()
        self.trace = _capture(self.first)
        self.route = _route()

    def test_game_output_tree_is_never_a_report_destination(self):
        self.assertTrue(
            analysis._game_output(PureWindowsPath(r"D:\repo\OUT\GAME\report.json"))
        )
        self.assertFalse(
            analysis._game_output(PureWindowsPath(r"D:\repo\out\build\report.json"))
        )

    def test_winning_archive_and_record_are_matched_but_clip_and_causality_are_not(
        self,
    ):
        inventory = analysis.ArchiveInventory(self.trace)
        inventory.consume(self.first)
        inventory.consume(self.second)
        first = analysis.analyze(
            _encoded(self.trace),
            _encoded(self.route),
            inventory,
            sibling_paths_checked=True,
        )
        second = analysis.analyze(
            _encoded(self.trace),
            _encoded(self.route),
            inventory,
            sibling_paths_checked=True,
        )
        report = json.dumps(first, sort_keys=True)
        self.assertEqual(
            first["route"]["pairing_evidence"],
            "sibling_directory_only_not_capture_attestation",
        )
        self.assertEqual(report, json.dumps(second, sort_keys=True))
        self.assertGreaterEqual(
            first["inventory"]["duplicate_payloads_across_distinct_archives"], 1
        )
        self.assertEqual(first["request_observations"][0]["requested_index"], 3)
        self.assertNotIn("setup_key4", first["setup_observations"][0])
        self.assertEqual(len(first["setup_observations"][0]["setup_key4_token"]), 64)
        self.assertEqual(
            first["selection_observations"][0]["selection_branch"], "exact"
        )
        self.assertEqual(first["selection_observations"][0]["row_attribute"], 5)
        self.assertTrue(first["selection_observations"][0]["row_structurally_matched"])
        self.assertEqual(first["group_observations"][0]["parent_event_id"], 7)
        self.assertTrue(first["dispatch_observations"][0]["parsed_record_matched"])
        self.assertGreater(first["dispatch_observations"][0]["candidate_payloads"], 1)
        self.assertTrue(first["dispatch_observations"][0]["typed_selection_linked"])
        self.assertTrue(first["dispatch_observations"][0]["independent_change_nested"])
        self.assertFalse(first["dispatch_observations"][0]["selected_clip_nested"])
        self.assertEqual(first["summary"]["direct_or_unattributed_installations"], 1)
        self.assertEqual(first["summary"]["structural_chains"], 0)
        self.assertFalse(first["summary"]["semantic_gate_passed"])
        for secret in (
            "PRIVATE",
            "deadbeef",
            "3735928559",
            "0x00001000",
            "PRIVATE_SUFFIX",
        ):
            self.assertNotIn(secret, report)

    def test_duplicate_payload_or_structural_candidates_cannot_replace_winning_archive(
        self,
    ):
        inventory = analysis.ArchiveInventory(self.trace)
        inventory.consume(self.second)
        report = analysis.analyze(
            _encoded(self.trace),
            _encoded(self.route),
            inventory,
            sibling_paths_checked=True,
        )
        dispatch = report["dispatch_observations"][0]
        self.assertEqual(dispatch["source"], "archive_not_matched")
        self.assertGreaterEqual(dispatch["candidate_payloads"], 2)
        self.assertFalse(dispatch["parsed_record_matched"])
        self.assertFalse(dispatch["structural_chain_observed"])

    def test_identical_archive_copies_are_reported_without_inventing_a_unique_path(
        self,
    ):
        inventory = analysis.ArchiveInventory(self.trace)
        inventory.consume(self.first)
        inventory.consume(self.first)
        report = analysis.analyze(
            _encoded(self.trace),
            _encoded(self.route),
            inventory,
            sibling_paths_checked=True,
        )
        self.assertEqual(report["inventory"]["identical_archive_content_identities"], 1)
        self.assertTrue(report["dispatch_observations"][0]["parsed_record_matched"])

    def test_winning_members_are_reserved_when_candidate_budget_is_exhausted(self):
        inventory = analysis.ArchiveInventory(self.trace)
        with patch.object(analysis, "MAX_MEMBER_PARSE_ATTEMPTS", 0):
            inventory.consume(self.second)
            inventory.consume(self.first)
        report = analysis.analyze(
            _encoded(self.trace),
            _encoded(self.route),
            inventory,
            sibling_paths_checked=True,
        )
        self.assertGreater(report["inventory"]["member_capacity_drops"], 0)
        self.assertTrue(any("member limits" in gap for gap in report["proof_gaps"]))
        self.assertTrue(report["dispatch_observations"][0]["parsed_record_matched"])

    def test_aggregate_signal_decode_budgets_fail_before_allocating_next_asset(self):
        first_as = parse_pak(
            make_pak((("first.as", _make_as(((_record(1, 0, 0, (1, 2)),),))),))
        )
        second_as = parse_pak(
            make_pak((("second.as", _make_as(((_record(2, 0, 0, (3, 4)),),))),))
        )
        first_info = parse_pak(
            make_pak((("first.info", _make_info((_row(1, 0, 0), _row(2, 0, 0)))),))
        )
        second_info = parse_pak(
            make_pak((("second.info", _make_info((_row(3, 0, 0),))),))
        )
        cases = (
            ("MAX_DECODED_AS_GROUPS", 1, first_as, second_as, "ASGroup", "group count"),
            (
                "MAX_DECODED_AS_RECORDS",
                1,
                first_as,
                second_as,
                "ASRecord",
                "record count",
            ),
            (
                "MAX_DECODED_AS_PARAMETER_WORDS",
                3,
                first_as,
                second_as,
                "ASRecord",
                "word count",
            ),
            (
                "MAX_DECODED_INFO_ROWS",
                2,
                first_info,
                second_info,
                "InfoRow",
                "row count",
            ),
        )
        for limit, value, first, second, constructor, message in cases:
            with self.subTest(limit=limit), patch.object(analysis, limit, value):
                inventory = analysis.ArchiveInventory({"signal_probe": {"samples": []}})
                inventory.consume(first)
                self.assertEqual(len(inventory.assets), 1)
                with (
                    patch(f"n3_blender.signals.{constructor}") as allocated,
                    self.assertRaisesRegex(
                        analysis.InventoryLimitError,
                        f"decoded signal inventory budget:.*{message}",
                    ),
                ):
                    inventory.consume(second)
                allocated.assert_not_called()
                self.assertEqual(len(inventory.assets), 1)

    def test_ba_inventory_bounds_transient_tracks_and_keys_before_parsing(self):
        for limit, message in (
            ("MAX_DECODED_BA_TRACKS", "track count"),
            ("MAX_DECODED_BA_KEYS", "key count"),
        ):
            with (
                self.subTest(limit=limit),
                patch.object(analysis, limit, 0),
                patch.object(analysis, "parse_character_ba") as parser,
                self.assertRaisesRegex(analysis.InventoryLimitError, message),
            ):
                analysis.ArchiveInventory(self.trace).consume(self.first)
            parser.assert_not_called()

    def test_inventory_budget_cli_error_is_explicit_deterministic_and_redacted(self):
        archive_root = Path.cwd() / "tests"
        candidate = archive_root / "private-candidate.pak"
        payload = make_pak((("PRIVATE.as", _make_as(((_record(1, 0, 0),),))),))
        inputs = {
            "capture.json": _encoded(self.trace),
            "route.json": _encoded(self.route),
            candidate.name: payload,
        }
        destination = Path("dist") / f"signal-limit-test-{uuid.uuid4().hex}.json"
        self.addCleanup(destination.unlink, missing_ok=True)
        args = [
            "--capture",
            "capture.json",
            "--route",
            "route.json",
            "--archive-root",
            str(archive_root),
            "--output",
            str(destination),
        ]
        errors = []
        with (
            patch.object(
                analysis, "_read", side_effect=lambda path, _: inputs[path.name]
            ),
            patch.object(Path, "rglob", return_value=[candidate]),
            patch.object(Path, "is_file", return_value=True),
            patch.object(Path, "is_symlink", return_value=False),
            patch.object(analysis, "MAX_DECODED_AS_RECORDS", 0),
        ):
            for _ in range(2):
                stderr = io.StringIO()
                with redirect_stderr(stderr):
                    self.assertEqual(analysis.main(args), 2)
                errors.append(stderr.getvalue())
        self.assertEqual(errors[0], errors[1])
        self.assertIn("decoded signal inventory budget", errors[0])
        self.assertIn("total record count", errors[0])
        self.assertNotIn("PRIVATE", errors[0])
        self.assertNotIn(candidate.name, errors[0])

    def test_rejected_archives_prevent_an_exhaustive_uniqueness_claim(self):
        inventory = analysis.ArchiveInventory(self.trace)
        inventory.consume(self.first)
        inventory.reject_archive()
        report = analysis.analyze(
            _encoded(self.trace),
            _encoded(self.route),
            inventory,
            sibling_paths_checked=True,
        )
        self.assertTrue(
            any(
                "1 candidate archive was not parsed" in gap
                for gap in report["proof_gaps"]
            )
        )

    def test_bad_record_offset_is_not_proof(self):
        self.trace["signal_probe"]["samples"][8]["record_offset"] += 4
        inventory = analysis.ArchiveInventory(self.trace)
        inventory.consume(self.first)
        report = analysis.analyze(
            _encoded(self.trace),
            _encoded(self.route),
            inventory,
            sibling_paths_checked=True,
        )
        self.assertFalse(report["dispatch_observations"][0]["parsed_record_matched"])

    def test_no_match_does_not_claim_a_selected_parsed_row(self):
        trace = copy.deepcopy(self.trace)
        request, selection = trace["signal_probe"]["samples"][4:6]
        request["requested_type"] = selection["requested_type"] = 99
        selection.update(
            selected_row=-1,
            row_read=False,
            row_type=None,
            row_index=None,
            row_attribute=None,
        )
        inventory = analysis.ArchiveInventory(trace)
        inventory.consume(self.first)
        report = analysis.analyze(
            _encoded(trace), _encoded(self.route), inventory, sibling_paths_checked=True
        )
        selection_report = report["selection_observations"][0]
        self.assertEqual(selection_report["selection_branch"], "no_match")
        self.assertTrue(selection_report["selection_consistent"])
        self.assertFalse(selection_report["row_structurally_matched"])
        self.assertFalse(report["dispatch_observations"][0]["typed_selection_linked"])

    def test_fallback_and_randomized_row_selection_replay_against_winning_info(self):
        cases = (
            (8, 9, 1, 0, "type_index_or_zero_fallback"),
            (-1, 5, 2, 4, "randomized_type_attribute"),
        )
        for requested_index, attribute, selected, row_index, branch in cases:
            trace = copy.deepcopy(self.trace)
            request, selection, install = trace["signal_probe"]["samples"][4:7]
            request.update(
                requested_index=requested_index, requested_attribute=attribute
            )
            selection.update(
                requested_index=requested_index,
                requested_attribute=attribute,
                selected_row=selected,
                row_index=row_index,
                row_attribute=attribute,
            )
            install.update(
                selected_row=selected,
                installed_row=selected,
                row_index=row_index,
                row_attribute=attribute,
            )
            inventory = analysis.ArchiveInventory(trace)
            inventory.consume(self.first)
            report = analysis.analyze(
                _encoded(trace),
                _encoded(self.route),
                inventory,
                sibling_paths_checked=True,
            )
            row = report["selection_observations"][0]
            with self.subTest(branch=branch):
                self.assertEqual(row["selection_branch"], branch)
                self.assertTrue(row["selection_consistent"])
                self.assertTrue(row["row_structurally_matched"])
                self.assertTrue(
                    report["installation_observations"][0]["selected_row_event_linked"]
                )

    def test_selected_parsed_clip_plus_nested_effect_forms_only_a_structural_chain(
        self,
    ):
        trace = _with_selected_clip(self.trace, self.first)
        inventory = analysis.ArchiveInventory(trace)
        inventory.consume(self.first)
        report = analysis.analyze(
            _encoded(trace), _encoded(self.route), inventory, sibling_paths_checked=True
        )
        dispatch = report["dispatch_observations"][0]
        self.assertTrue(dispatch["selected_clip_nested"])
        self.assertTrue(dispatch["independent_change_nested"])
        self.assertTrue(dispatch["structural_chain_observed"])
        self.assertEqual(report["summary"]["structural_chains"], 1)
        self.assertEqual(
            report["summary"]["distinct_ba_payloads_in_structural_chains"], 1
        )
        self.assertFalse(report["summary"]["effect_causality_proven"])
        self.assertFalse(report["summary"]["separate_time_base_proven"])
        self.assertFalse(report["summary"]["semantic_gate_passed"])

    def test_clip_nesting_parsed_ba_structure_and_changed_effect_are_each_required(
        self,
    ):
        mutations = (
            lambda t: t["queue"][0].update(parent_event_id=0),
            lambda t: t["queue"][0].update(begin_tick=155, end_tick=158),
            lambda t: t["signal_probe"]["samples"][5].update(end_tick=175),
            lambda t: t["identity"].update(clips=2),
            lambda t: t["identity"]["source"].update(archive_slot=1),
            lambda t: t["signal_probe"]["samples"][9].update(changed_slots=0),
            lambda t: t["counts"].update(concurrent=1),
            lambda t: t["signal_probe"]["losses"].update(record_map_invalid=1),
        )
        for mutate in mutations:
            trace = _with_selected_clip(self.trace, self.first)
            mutate(trace)
            inventory = analysis.ArchiveInventory(trace)
            inventory.consume(self.first)
            report = analysis.analyze(
                _encoded(trace),
                _encoded(self.route),
                inventory,
                sibling_paths_checked=True,
            )
            with self.subTest(mutate=mutate):
                self.assertEqual(report["summary"]["structural_chains"], 0)

    def test_all_shared_correlation_losses_prevent_structural_chains(self):
        losses = (
            *runtime.TRACE_INTEGRITY_LOSS_COUNTERS,
            *runtime.TRACE_EVENT_IDENTITY_LOSS_COUNTERS,
        )
        for key in losses:
            trace = _with_selected_clip(self.trace, self.first)
            trace["counts"][key] = 1
            if key == "invalid_outputs":
                trace["counts"]["invalid"] = 1
            if key in {
                "controller_full",
                "queue_full",
                "evaluation_full",
                "events_abandoned",
            }:
                trace["counts"]["events_abandoned"] = 1
                trace["counts"]["events_started"] += 1
            elif key == "events_inflight_at_flush":
                trace["counts"]["inflight_at_flush"] = 1
                trace["counts"]["events_started"] += 1
            inventory = analysis.ArchiveInventory(trace)
            inventory.consume(self.first)
            report = analysis.analyze(
                _encoded(trace),
                _encoded(self.route),
                inventory,
                sibling_paths_checked=True,
            )
            with self.subTest(counter=key):
                self.assertFalse(report["capture"]["clean_for_structural_chain"])
                self.assertEqual(report["capture"]["correlation_loss_counters"][key], 1)
                self.assertFalse(
                    report["dispatch_observations"][0]["structural_chain_observed"]
                )
                self.assertEqual(report["summary"]["structural_chains"], 0)

    def test_quaternion_loss_actor_mismatch_and_opt_in_gate_structural_chains(self):
        trace = _with_selected_clip(self.trace, self.first)
        trace["quaternion_probe"] = {
            "version": 1,
            "helper": "0x8229ca98",
            "component_order": "guest_vmx_lanes_0_to_3",
            "capacity": 128,
            "per_evaluation_capacity": 8,
            "counts": dict.fromkeys(
                (
                    "seen",
                    "invalid_context",
                    "invalid_input",
                    "invalid_output",
                    "per_evaluation_full",
                    "total_full",
                    "parent_dropped",
                ),
                0,
            ),
            "samples": [],
        }
        route = copy.deepcopy(self.route)
        route["quaternion_probe"] = True
        route["binary_provenance"] = {
            "runtime_dll": "rexruntime.dll",
            "gpu_dll": "rexgpu-xenos.dll",
            "host_executable": "a" * 64,
            "host_runtime_library": "b" * 64,
            "host_gpu_plugin": "c" * 64,
        }
        inventory = analysis.ArchiveInventory(trace)
        inventory.consume(self.first)
        clean = analysis.analyze(
            _encoded(trace), _encoded(route), inventory, sibling_paths_checked=True
        )
        self.assertEqual(clean["summary"]["structural_chains"], 1)
        self.assertEqual(
            clean["binary_identity"]["route_binary_provenance"],
            route["binary_provenance"],
        )
        self.assertEqual(
            clean["binary_identity"]["route_provenance_status"],
            "recorded_not_independently_verified",
        )

        lost = copy.deepcopy(trace)
        lost["quaternion_probe"]["counts"].update(seen=1, invalid_context=1)
        mismatched = copy.deepcopy(trace)
        mismatched["identity"]["actor_generation"] = 100
        for label, changed in (
            ("quaternion loss", lost),
            ("actor generation", mismatched),
        ):
            report = analysis.analyze(
                _encoded(changed),
                _encoded(route),
                inventory,
                sibling_paths_checked=True,
            )
            with self.subTest(case=label):
                self.assertFalse(report["capture"]["clean_for_structural_chain"])
                self.assertEqual(report["summary"]["structural_chains"], 0)

        route.pop("quaternion_probe")
        report = analysis.analyze(
            _encoded(trace), _encoded(route), inventory, sibling_paths_checked=True
        )
        self.assertFalse(report["route"]["graceful_and_paired"])
        self.assertEqual(report["summary"]["structural_chains"], 0)

    def test_unpaired_route_cannot_prove_a_chain(self):
        inventory = analysis.ArchiveInventory(self.trace)
        inventory.consume(self.first)
        report = analysis.analyze(_encoded(self.trace), _encoded(self.route), inventory)
        self.assertFalse(report["route"]["graceful_and_paired"])
        self.assertEqual(report["summary"]["structural_chains"], 0)

    def test_malformed_captures_raise_analysis_error(self):
        changes = (
            lambda t: t["signal_probe"]["samples"][0].update(type=[]),
            lambda t: t["signal_probe"]["samples"][9].update(observer=[]),
            lambda t: t["signal_probe"]["samples"][3].update(actor_vtable="0x00000000"),
            lambda t: t["signal_probe"]["samples"][7].update(actor_time=10**400),
            lambda t: t["signal_probe"]["samples"][8].update(parameter_words=[123]),
            lambda t: t["signal_probe"]["samples"][8].update(parent_event_id=99),
            lambda t: t["signal_probe"]["counts"]["effect"].update(seen=2),
            lambda t: t["signal_probe"]["samples"][0]["source"].update(
                member_index=4096
            ),
        )
        for change in changes:
            malformed = copy.deepcopy(self.trace)
            change(malformed)
            with self.subTest(change=change), self.assertRaises(runtime.AnalysisError):
                runtime.parse_trace(_encoded(malformed))
        with self.assertRaises(runtime.AnalysisError):
            runtime.parse_trace(b'{"excessive_integer":' + b"9" * 5000 + b"}")


if __name__ == "__main__":
    unittest.main()
