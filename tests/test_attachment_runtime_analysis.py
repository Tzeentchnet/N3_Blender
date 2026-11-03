from __future__ import annotations

import copy
import hashlib
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest import mock

from n3_blender.attachment_graph import ArchiveIdentity, MemberIdentity, member_locator
from n3_blender.package import parse_pak
from tests.fixtures import make_pak
from tests.test_runtime_animation_analysis import _encoded, _route_v4, _trace, _trace_v3
from tools import attachment_runtime_analysis as analysis
from tools import runtime_animation_analysis as runtime

PRIVATE = "PRIVATE_ATTACHMENT_DO_NOT_EMIT"


def _archive():
    return parse_pak(make_pak(((PRIVATE + ".skin", b"SYNTHETIC"),)))


def _probe(archive):
    entry = archive.entries[0]
    reads = {
        kind: {"seen": 0, **dict.fromkeys(analysis.OUTCOMES, 0), "unfinished": 0}
        for kind in analysis.KINDS
    }
    reads["descriptor"].update(seen=2, verified=1, full=1)
    return {
        "schema": "n3.runtime-attachment-probe",
        "version": 1,
        "scope": "bounded-file-read-and-mounted-archive-resolver",
        "read_hook": "0x82273000",
        "resolver_hook": "0x82272c40",
        "stop_reason": "shutdown",
        "classification": "request-basename-or-extension-only",
        "limits": {"per_kind": 8, "observations": 48},
        "sequence_count": 2,
        "resolver": {"calls": 1, "returned_handles": 1, "verified_sources": 1},
        "losses": {
            "request_unreadable": 0,
            "reentrant": 0,
            "concurrent": 0,
            "read_inflight_at_flush": 0,
        },
        "reads": reads,
        "observations": [
            {
                "kind": "descriptor",
                "read_caller": "0x82101234",
                "archive_generation": 1,
                "archive_slot": 0,
                "archive_size": archive.decompressed_size,
                "archive_sha256": archive.decompressed_sha256,
                "member_index": entry.index,
                "member_size": entry.size,
                "member_sha256": archive.member_sha256(entry),
                "first_sequence": 1,
                "last_sequence": 1,
                "count": 1,
            }
        ],
        "actor_item_socket_lifecycle": {"instrumented": False, "verified_cases": 0},
        "synchronized_transforms": {
            "instrumented": False,
            "samples": 0,
            "residual": None,
        },
        "binding_is_proven": False,
    }


def _route():
    route = _route_v4()
    route.update(
        attachment_probe=True,
        attachment_attempt="candidate",
        directional_keys_posted=0,
        attachment_capture_exists=True,
    )
    return route


class AttachmentRuntimeAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.archive = _archive()
        self.probe = _probe(self.archive)
        entry = self.archive.entries[0]
        member = MemberIdentity(
            ArchiveIdentity("candidate.pak", self.archive.source_sha256),
            entry.index,
            entry.name,
            entry.size,
            self.archive.member_sha256(entry),
        )
        self.selected = {
            "complete": True,
            "occurrence_inventory": {"pairs": []},
            "candidate": member_locator(member),
        }

    def test_rejects_matrices_extra_fields_and_invalid_accounting(self):
        modifications = (
            lambda value: value.update(matrix=[[1, 0, 0, 0]]),
            lambda value: value["synchronized_transforms"].update(samples=1),
            lambda value: value["actor_item_socket_lifecycle"].update(
                instrumented=True
            ),
            lambda value: value["reads"]["descriptor"].update(verified=2),
            lambda value: value["reads"]["descriptor"].update(seen=True),
            lambda value: value.update(sequence_count=3),
            lambda value: value["resolver"].update(verified_sources=2),
            lambda value: value["observations"][0].update(member_sha256="X" * 64),
            lambda value: value["observations"][0].update(archive_slot=64),
            lambda value: value["observations"][0].update(last_sequence=0),
            lambda value: value["observations"].append(
                copy.deepcopy(value["observations"][0])
            ),
            lambda value: value.update(binding_is_proven=True),
        )
        for change in modifications:
            with self.subTest(change=change):
                bad = copy.deepcopy(self.probe)
                change(bad)
                with self.assertRaises(runtime.AnalysisError):
                    analysis.parse_probe(_encoded(bad))
        with self.assertRaises(runtime.AnalysisError):
            analysis.parse_probe(
                b'{"schema":"n3.runtime-attachment-probe","schema":"duplicate"}'
            )

    def test_occurrences_preserve_duplicates_and_cannot_prove_binding(self):
        inventory = analysis.ArchiveInventory(self.probe, self.selected)
        inventory.consume("candidate.pak", self.archive)
        inventory.consume("copy.pak", self.archive)
        trace_raw = _encoded(_trace_v3())
        route_raw = _encoded(_route())
        raw = _encoded(self.probe)
        result = analysis.analyze(
            raw, route_raw, trace_raw, inventory, sibling_paths_checked=True
        )
        self.assertTrue(result["route"]["paired_and_graceful"])
        match = result["source_occurrences"][0]["occurrence_match"]
        self.assertEqual(match["candidate_count"], 2)
        self.assertEqual(
            sum(
                candidate["in_selected_occurrence_inventory"]
                for candidate in match["local_file_occurrence_candidates"]
            ),
            1,
        )
        self.assertEqual(match["file_path_winner"], "unproven-no-runtime-mount-path")
        self.assertFalse(result["binding_is_proven"])
        self.assertIsNone(result["transforms"]["residuals"])
        self.assertEqual(
            result["transforms"]["provisional_gate_status"], "unmeasured-not-applied"
        )
        self.assertEqual(
            result["transforms"]["provisional_gates"]["minimum_excursion_degrees"], 45
        )
        self.assertEqual(
            result["transforms"]["provisional_gates"]["maximum_translation_drift_m"],
            1e-5,
        )
        self.assertFalse(result["control"]["independent_second_character_or_loadout"])
        encoded = json.dumps(result, sort_keys=True)
        self.assertNotIn(PRIVATE, encoded)
        self.assertNotIn("candidate.pak", encoded)
        self.assertNotIn("SYNTHETIC", encoded)
        self.assertEqual(
            encoded,
            json.dumps(
                analysis.analyze(
                    raw, route_raw, trace_raw, inventory, sibling_paths_checked=True
                ),
                sort_keys=True,
            ),
        )
        self.assertEqual(result["capture_sha256"], hashlib.sha256(raw).hexdigest())

    def test_budgeted_profile_accepts_bounded_work_and_rejects_bad_accounting(self):
        probe = copy.deepcopy(self.probe)
        entry = probe["observations"][0]
        required = entry["archive_size"] + 2 * entry["member_size"]
        probe["limits"] = {"per_kind": 128, "observations": 768, "hash_bytes": 1 << 30}
        probe["resolver"]["hash_bytes"] = required
        probe["losses"]["hash_budget_full"] = 0
        self.assertEqual(analysis.parse_probe(_encoded(probe)), probe)
        changes = (
            lambda value: value["resolver"].update(hash_bytes=required - 1),
            lambda value: value["resolver"].update(hash_bytes=(1 << 30) + 1),
            lambda value: value["limits"].update(per_kind=True),
            lambda value: value["resolver"].pop("hash_bytes"),
            lambda value: value["losses"].pop("hash_budget_full"),
            lambda value: value["resolver"].update(verified_sources=0),
        )
        for change in changes:
            with self.subTest(change=change):
                bad = copy.deepcopy(probe)
                change(bad)
                with self.assertRaises(runtime.AnalysisError):
                    analysis.parse_probe(_encoded(bad))

    def test_route_attempts_never_establish_a_control(self):
        inventory = analysis.ArchiveInventory(self.probe, self.selected)
        route = _route()
        route.update(
            attachment_attempt="alternate-weapon-control",
            directional_keys_posted=1,
            foreground_observed=True,
        )
        result = analysis.analyze(
            _encoded(self.probe),
            _encoded(route),
            _encoded(_trace_v3()),
            inventory,
            sibling_paths_checked=False,
        )
        self.assertFalse(result["route"]["paired_and_graceful"])
        self.assertFalse(result["control"]["verified_empty_or_different_weapon"])
        self.assertEqual(result["control"]["attempt"], "alternate-weapon-control")
        route["foreground_observed"] = False
        with self.assertRaises(runtime.AnalysisError):
            analysis.analyze(
                _encoded(self.probe), _encoded(route), _encoded(_trace_v3()), inventory
            )

    def test_mounted_content_mismatch_is_not_a_file_occurrence(self):
        inventory = analysis.ArchiveInventory(self.probe, self.selected)
        altered = parse_pak(make_pak(((PRIVATE + ".skin", b"OTHER"),)))
        inventory.consume("other.pak", altered)
        self.assertEqual(
            inventory.source(self.probe["observations"][0])["candidate_count"], 0
        )
        self.assertEqual(inventory.summary()["archives_parsed"], 1)

    def test_sibling_paths_use_native_components_on_posix_and_windows(self):
        for path_type in (PurePosixPath, PureWindowsPath):
            with self.subTest(path_type=path_type):
                run = path_type("run")
                probe = run / "user" / "attachment-probe-v1.json"
                trace = run / "user" / "animation-trace-v3.json"
                route = run / "route.json"
                self.assertTrue(analysis._sibling_capture_paths(probe, trace, route))
                self.assertFalse(
                    analysis._sibling_capture_paths(
                        probe, trace, path_type("other") / "route.json"
                    )
                )
                self.assertFalse(
                    analysis._sibling_capture_paths(
                        probe, run / "animation-trace-v3.json", route
                    )
                )

    def test_legacy_trace_is_rejected_before_corpus_scanning(self):
        inventory = analysis.ArchiveInventory(self.probe, self.selected)
        with self.assertRaisesRegex(
            runtime.AnalysisError, "requires a v3 animation trace"
        ):
            analysis.analyze(
                _encoded(self.probe), _encoded(_route()), _encoded(_trace()), inventory
            )

        inputs = {
            "attachment-probe-v1.json": _encoded(self.probe),
            "animation-trace-v3.json": _encoded(_trace()),
            "route.json": _encoded(_route()),
        }
        cases = [
            "--probe",
            str(Path("run") / "user" / "attachment-probe-v1.json"),
            "--trace",
            str(Path("run") / "user" / "animation-trace-v3.json"),
            "--route",
            str(Path("run") / "route.json"),
            "--output",
            "report.json",
            "--archive-root",
            str(Path.cwd()),
        ]
        with (
            mock.patch.object(
                analysis, "_read", side_effect=lambda path, _: inputs[path.name]
            ),
            mock.patch.object(analysis.binding, "build_corpus_report") as corpus,
            mock.patch.object(analysis.ArchiveInventory, "scan") as scan,
            redirect_stderr(io.StringIO()) as stderr,
        ):
            self.assertEqual(analysis.main(cases), 2)
        corpus.assert_not_called()
        scan.assert_not_called()
        self.assertIn("AnalysisError", stderr.getvalue())

    def test_batch_scans_once_and_scopes_binary_identity(self):
        raw_probe = _encoded(self.probe)
        raw_trace = _encoded(_trace_v3())
        raw_route = _encoded(_route())
        inputs = {
            "attachment-probe-v1.json": raw_probe,
            "animation-trace-v3.json": raw_trace,
            "route.json": raw_route,
            "synthetic.exe": b"SYNTHETIC-BINARY",
        }
        cases = []
        for name in ("first", "second"):
            cases.extend(
                [
                    "--probe",
                    str(Path(name) / "user" / "attachment-probe-v1.json"),
                    "--trace",
                    str(Path(name) / "user" / "animation-trace-v3.json"),
                    "--route",
                    str(Path(name) / "route.json"),
                    "--output",
                    f"{name}.json",
                ]
            )
        cases.extend(
            [
                "--archive-root",
                str(Path.cwd()),
                "--executable",
                "synthetic.exe",
                "--binary-run-index",
                "1",
            ]
        )
        writer = mock.mock_open()
        with (
            mock.patch.object(
                analysis, "_read", side_effect=lambda path, _: inputs[path.name]
            ),
            mock.patch.object(
                analysis,
                "_safe_output",
                side_effect=lambda path, _root, _inputs: Path.cwd() / path,
            ),
            mock.patch.object(
                analysis.binding, "build_corpus_report", return_value=self.selected
            ),
            mock.patch.object(
                analysis.ArchiveInventory,
                "scan",
                autospec=True,
                side_effect=lambda inventory, _root: inventory.consume(
                    "candidate.pak", self.archive
                ),
            ) as scan,
            mock.patch.object(Path, "open", writer),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(analysis.main(cases), 0)
        self.assertEqual(scan.call_count, 1)
        self.assertEqual(len(output.getvalue().splitlines()), 2)
        first, second = [
            json.loads(call.args[0]) for call in writer().write.call_args_list
        ]
        self.assertIsNone(first["binary_identities"]["executable_sha256"])
        self.assertEqual(
            second["binary_identities"]["executable_sha256"],
            hashlib.sha256(b"SYNTHETIC-BINARY").hexdigest(),
        )
        self.assertEqual(first["source_occurrences"], second["source_occurrences"])
        self.assertTrue(first["route"]["paired_and_graceful"])
        self.assertTrue(second["route"]["paired_and_graceful"])

        with redirect_stderr(io.StringIO()):
            self.assertEqual(analysis.main(cases[:-2]), 2)


if __name__ == "__main__":
    unittest.main()
