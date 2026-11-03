"""Compare bounded signal captures to parsed local packages without exporting assets."""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from n3_blender.animation import parse_character_ba  # noqa: E402, RUF100
from n3_blender.errors import N3FormatError  # noqa: E402, RUF100
from n3_blender.package import parse_pak  # noqa: E402, RUF100
from n3_blender.signals import SignalBudgetError, parse_as, parse_info  # noqa: E402, RUF100
from tools import runtime_animation_analysis as runtime  # noqa: E402, RUF100

MAX_ARCHIVES = 1024
MAX_PARSED_MEMBERS = 512
MAX_PARSED_BYTES = 64 * 1024 * 1024
MAX_HASHED_MEMBERS = 16384
MAX_MEMBER_PARSE_ATTEMPTS = 2048
MAX_DECODED_AS_GROUPS = 32_768
MAX_DECODED_AS_RECORDS = 65_536
MAX_DECODED_AS_PARAMETER_WORDS = 1_048_576
MAX_DECODED_INFO_ROWS = 32_768
MAX_DECODED_BA_TRACKS = 65_536
MAX_DECODED_BA_KEYS = 262_144
LOAD_TYPES = {"ba_load": "ba", "as_load": "as", "info_load": "info"}


class InventoryLimitError(runtime.AnalysisError):
    """A candidate would exceed a decoded-inventory allocation limit."""


@dataclass(frozen=True)
class AnimationShape:
    bone_count: int
    clip_count: int
    clips_ordered: bool


def _preflight_ba_budget(data: bytes) -> None:
    """Bound transient BA tracks and keys before the full character parser runs."""
    if not 24 <= len(data) <= 16 * 1024 * 1024:
        return
    header, signature, fields, clips, bones, mode = struct.unpack_from(">6I", data)
    if (header, signature, fields, mode) != (0x18, 0x244D, 0x0C, 2):
        return
    if not (1 <= clips <= 2048 and 1 <= bones <= 1024):
        return
    if clips * bones > MAX_DECODED_BA_TRACKS:
        raise InventoryLimitError(
            f"candidate: BA decoded track count exceeds {MAX_DECODED_BA_TRACKS}"
        )
    offset = 24 + clips * 4
    if offset > len(data):
        return
    keys = 0
    for _bone in range(bones):
        offset += 255 * 2 + 64 + 120
        if offset > len(data):
            return
        for _clip in range(clips):
            offset += 4
            for components in (3, 4, 3):
                if offset + 4 > len(data):
                    return
                count = struct.unpack_from(">I", data, offset)[0]
                offset += 4
                end = offset + count * (4 + components * 4)
                if end > len(data):
                    return
                if count > MAX_DECODED_BA_KEYS - keys:
                    raise InventoryLimitError(
                        f"candidate: BA decoded key count exceeds {MAX_DECODED_BA_KEYS}"
                    )
                keys += count
                offset = end


def selection_result(
    info, requested_type: int, index: int, attribute: int, observed: int
) -> dict:
    """Reproduce the observed selector branches, without guessing its PRNG state."""
    rows = info.rows
    randomized = []
    if index == -1:
        randomized = [
            row.ordinal
            for row in rows
            if row.type_id == requested_type and row.attribute == attribute
        ]
        if len(randomized) > 100:
            return {
                "branch": "random_candidate_capacity_exceeded",
                "consistent": False,
                "candidate_count": len(randomized),
            }
        if randomized:
            return {
                "branch": "randomized_type_attribute",
                "consistent": observed in randomized,
                "candidate_count": len(randomized),
            }
        index = 0
    exact = next(
        (
            row.ordinal
            for row in rows
            if row.type_id == requested_type
            and row.attribute == attribute
            and row.index_value == index
        ),
        None,
    )
    if exact is not None:
        return {
            "branch": "exact",
            "consistent": observed == exact,
            "candidate_count": 1,
        }
    fallback = next(
        (
            row.ordinal
            for row in rows
            if row.type_id == requested_type and row.index_value in (index, 0)
        ),
        None,
    )
    if fallback is not None:
        return {
            "branch": "type_index_or_zero_fallback",
            "consistent": observed == fallback,
            "candidate_count": 1,
        }
    return {"branch": "no_match", "consistent": observed == -1, "candidate_count": 0}


def _row_matches(info, sample: dict) -> bool:
    index = sample["selected_row"]
    if not sample["row_read"] or not 0 <= index < len(info.rows):
        return False
    row = info.rows[index]
    return (row.type_id, row.index_value, row.attribute) == (
        sample["row_type"],
        sample["row_index"],
        sample["row_attribute"],
    )


def _record_matches(asset, sample: dict) -> bool:
    if not sample["record_read"] or not sample["group_read"]:
        return False
    index = sample["group_index"]
    if index >= len(asset.groups):
        return False
    group = asset.groups[index]
    retained = [record for record in group.records if not record.filtered]
    if sample["retained_index"] >= len(retained):
        return False
    record = retained[sample["retained_index"]]
    if (record.kind, record.time_like_word, record.bounded_word, record.word_count) != (
        sample["record_kind"],
        sample["record_time"],
        sample["record_bounded"],
        sample["record_word_count"],
    ):
        return False
    return not sample["source_offset"] or (
        group.offset,
        record.table_offset,
        record.offset,
    ) == (sample["group_offset"], sample["table_offset"], sample["record_offset"])


class ArchiveInventory:
    """Bounded candidate inventory; names and payloads never enter its report."""

    def __init__(self, trace: dict):
        self.loads = [
            sample
            for sample in trace["signal_probe"]["samples"]
            if sample["type"] in LOAD_TYPES and sample["loaded"]
        ]
        self.target_sizes = {
            sample["source"]["member_size"]
            for sample in self.loads
            if sample["source"]["status"] == "resolved"
        }
        self.remaining_targets = {
            (LOAD_TYPES[sample["type"]], sample["source"]["member_sha256"]): sample[
                "source"
            ]["member_size"]
            for sample in self.loads
            if sample["source"]["status"] == "resolved"
        }
        self.matches: dict[tuple[str, str, int], set[tuple]] = defaultdict(set)
        self.assets: dict[tuple[str, str], object] = {}
        self.seen_payloads: set[tuple[str, str]] = set()
        self.archives_by_payload: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.archive_occurrences = Counter()
        self.parsed_bytes = 0
        self.archives_seen = self.archives_valid = self.archives_rejected = 0
        self.member_rejected = self.member_truncated = self.member_scan_drops = 0
        self.member_hashes = self.general_hashes = self.general_parse_attempts = 0
        self.parsed_counts = Counter()
        self.decoded_counts = Counter()

    def consume(self, archive) -> None:
        if self.archives_seen >= MAX_ARCHIVES:
            raise runtime.AnalysisError("candidate archive count exceeds bound")
        self.archives_seen += 1
        self.archives_valid += 1
        archive_hash = archive.decompressed_sha256
        self.archive_occurrences[archive_hash] += 1
        by_index = defaultdict(list)
        for sample in self.loads:
            source = sample["source"]
            if (
                source["status"] == "resolved"
                and source["archive_content_sha256"] == archive_hash
                and source["archive_size"] == archive.decompressed_size
            ):
                by_index[source["member_index"]].append(sample)
        for entry in archive.entries:
            suffix = PureWindowsPath(entry.name).suffix.lower()
            kinds = {suffix[1:]} & {"as", "info"}
            targets = by_index.get(entry.index, ())
            if not kinds and not targets and entry.size not in self.target_sizes:
                continue
            if not targets and self.general_hashes >= MAX_HASHED_MEMBERS:
                self.member_scan_drops += 1
                continue
            self.member_hashes += 1
            self.general_hashes += not bool(targets)
            payload = archive.member_bytes(entry)
            digest = hashlib.sha256(payload).hexdigest()
            for sample in targets:
                source = sample["source"]
                if (
                    entry.size == source["member_size"]
                    and digest == source["member_sha256"]
                ):
                    kind = LOAD_TYPES[sample["type"]]
                    kinds.add(kind)
                    key = (sample["type"], sample["object"], sample["generation"])
                    self.matches[key].add(
                        (archive_hash, entry.index, digest, entry.size)
                    )
            for sample in self.loads:
                source = sample["source"]
                if (
                    source["status"] == "resolved"
                    and entry.size == source["member_size"]
                    and digest == source["member_sha256"]
                ):
                    self.archives_by_payload[(LOAD_TYPES[sample["type"]], digest)].add(
                        archive_hash
                    )
            for kind in sorted(kinds):
                key = (kind, digest)
                self.archives_by_payload[key].add(archive_hash)
                if key in self.seen_payloads:
                    continue
                self.seen_payloads.add(key)
                is_target = key in self.remaining_targets
                reserved_count = 0 if is_target else len(self.remaining_targets)
                reserved_bytes = (
                    0 if is_target else sum(self.remaining_targets.values())
                )
                if (
                    len(self.assets) + reserved_count >= MAX_PARSED_MEMBERS
                    or self.parsed_bytes + len(payload) + reserved_bytes
                    > MAX_PARSED_BYTES
                    or (
                        self.general_parse_attempts >= MAX_MEMBER_PARSE_ATTEMPTS
                        and not is_target
                    )
                ):
                    self.member_truncated += 1
                    continue
                self.general_parse_attempts += not is_target
                try:
                    if kind == "as":
                        asset = parse_as(
                            payload,
                            label="candidate",
                            max_groups=MAX_DECODED_AS_GROUPS
                            - self.decoded_counts["as_groups"],
                            max_records=MAX_DECODED_AS_RECORDS
                            - self.decoded_counts["as_records"],
                            max_parameter_words=(
                                MAX_DECODED_AS_PARAMETER_WORDS
                                - self.decoded_counts["as_words"]
                            ),
                        )
                        self.decoded_counts["as_groups"] += len(asset.groups)
                        self.decoded_counts["as_records"] += asset.record_count
                        self.decoded_counts["as_words"] += sum(
                            record.word_count
                            for group in asset.groups
                            for record in group.records
                        )
                    elif kind == "info":
                        asset = parse_info(
                            payload,
                            label="candidate",
                            max_rows=MAX_DECODED_INFO_ROWS
                            - self.decoded_counts["info_rows"],
                        )
                        self.decoded_counts["info_rows"] += asset.row_count
                    else:
                        _preflight_ba_budget(payload)
                        animation = parse_character_ba(payload, label="candidate")
                        asset = AnimationShape(
                            bone_count=len(animation.bones),
                            clip_count=len(animation.clips),
                            clips_ordered=all(
                                clip.index == index
                                for index, clip in enumerate(animation.clips)
                            ),
                        )
                        del animation
                    self.assets[key] = asset
                except InventoryLimitError:
                    self.seen_payloads.remove(key)
                    raise
                except SignalBudgetError as error:
                    self.seen_payloads.remove(key)
                    raise InventoryLimitError(
                        f"decoded signal inventory budget: {error}"
                    ) from error
                except (N3FormatError, ValueError, OverflowError):
                    self.member_rejected += 1
                    self.remaining_targets.pop(key, None)
                    continue
                self.remaining_targets.pop(key, None)
                self.parsed_bytes += len(payload)
                self.parsed_counts[kind] += 1

    def reject_archive(self) -> None:
        if self.archives_seen >= MAX_ARCHIVES:
            raise runtime.AnalysisError("candidate archive count exceeds bound")
        self.archives_seen += 1
        self.archives_rejected += 1

    def source(self, kind: str, address: str, generation: int):
        key = (f"{kind}_load", address, generation)
        loads = [
            item
            for item in self.loads
            if (item["type"], item["object"], item["generation"]) == key
        ]
        distinct_sources = {
            json.dumps(item["source"], sort_keys=True) for item in loads
        }
        if not loads or len(distinct_sources) != 1:
            return "load_missing_or_ambiguous", None
        source = loads[0]["source"]
        if source["status"] != "resolved":
            return "resolver_unavailable", None
        matches = self.matches.get(key, set())
        if not matches:
            return "archive_not_matched", None
        if len(matches) != 1:
            return "archive_ambiguous", None
        asset = self.assets.get((kind, source["member_sha256"]))
        return (
            ("resolver_and_codec_matched", asset)
            if asset is not None
            else ("codec_unavailable", None)
        )

    def summary(self) -> dict:
        return {
            "archives_seen": self.archives_seen,
            "archives_parsed": self.archives_valid,
            "archives_rejected": self.archives_rejected,
            "members_parsed": {
                kind: self.parsed_counts[kind] for kind in ("ba", "as", "info")
            },
            "decoded_signal_counts": {
                key: self.decoded_counts[key]
                for key in ("as_groups", "as_records", "as_words", "info_rows")
            },
            "member_parse_rejections": self.member_rejected,
            "member_capacity_drops": self.member_truncated,
            "member_scan_drops": self.member_scan_drops,
            "identical_archive_content_identities": sum(
                count > 1 for count in self.archive_occurrences.values()
            ),
            "duplicate_payloads_across_distinct_archives": sum(
                len(archives) > 1 for archives in self.archives_by_payload.values()
            ),
            "limits": {
                "archives": MAX_ARCHIVES,
                "parsed_members": MAX_PARSED_MEMBERS,
                "parsed_member_bytes": MAX_PARSED_BYTES,
                "decoded_as_groups": MAX_DECODED_AS_GROUPS,
                "decoded_as_records": MAX_DECODED_AS_RECORDS,
                "decoded_as_parameter_words": MAX_DECODED_AS_PARAMETER_WORDS,
                "decoded_info_rows": MAX_DECODED_INFO_ROWS,
                "transient_ba_tracks_per_member": MAX_DECODED_BA_TRACKS,
                "transient_ba_keys_per_member": MAX_DECODED_BA_KEYS,
                "general_hashed_members": MAX_HASHED_MEMBERS,
                "general_parse_attempts": MAX_MEMBER_PARSE_ATTEMPTS,
            },
        }


def _candidate_count(inventory: ArchiveInventory, kind: str, predicate) -> int:
    return sum(
        1
        for (candidate_kind, _), value in inventory.assets.items()
        if candidate_kind == kind and predicate(value)
    )


def _ancestor(events: dict[int, dict], child: dict, parent_id: int) -> bool:
    current = child["parent_event_id"]
    while current and current in events:
        if current == parent_id:
            return True
        current = events[current]["parent_event_id"]
    return False


def analyze(
    trace_raw: bytes,
    route_raw: bytes,
    inventory: ArchiveInventory,
    *,
    sibling_paths_checked: bool = False,
    executable_sha256: str | None = None,
    runtime_library_sha256: str | None = None,
) -> dict:
    trace = runtime.parse_trace(trace_raw)
    route = runtime.parse_route(route_raw)
    if "signal_probe" not in trace:
        raise runtime.AnalysisError("capture has no signal probe")
    samples = trace["signal_probe"]["samples"]
    events = {sample["event_id"]: sample for sample in samples}
    for kind in ("controller", "queue", "evaluation"):
        events.update({item["event_id"]: item for item in trace[kind]})
    route_ok = (
        sibling_paths_checked
        and route.get("signal_probe") is True
        and route.get("quaternion_probe", False) == ("quaternion_probe" in trace)
        and route["enabled"]
        and route["capture_exists"]
        and route["trace_scope"] == trace["filter"]["scope"]
        and route["window_observed"]
        and route["input_idle_observed"]
        and (not route["input_pairs_posted"] or route["foreground_observed"])
        and route["close_requested"]
        and not route["forced_stop"]
        and route["exit_code"] == 0
    )
    capture_clean = trace[
        "stop_reason"
    ] == "shutdown" and not runtime.trace_has_correlation_loss(trace)
    selections = {}
    selection_rows = []
    for item in samples:
        if item["type"] != "selection":
            continue
        status, info = inventory.source("info", item["info"], item["info_generation"])
        candidates = _candidate_count(
            inventory,
            "info",
            lambda value, item=item: (
                (
                    _row_matches(value, item)
                    or item["selected_row"] == -1
                    and not item["row_read"]
                )
                and selection_result(
                    value,
                    item["requested_type"],
                    item["requested_index"],
                    item["requested_attribute"],
                    item["selected_row"],
                )["consistent"]
            ),
        )
        row_match = bool(info is not None and _row_matches(info, item))
        outcome = (
            selection_result(
                info,
                item["requested_type"],
                item["requested_index"],
                item["requested_attribute"],
                item["selected_row"],
            )
            if info is not None
            else {
                "branch": "unknown",
                "consistent": False,
                "candidate_count": candidates,
            }
        )
        parent = events.get(item["parent_event_id"])
        request = (
            parent
            if parent
            and parent.get("type") == "request"
            and all(
                parent[key] == item[key]
                for key in (
                    "info",
                    "info_generation",
                    "requested_type",
                    "requested_index",
                    "requested_attribute",
                )
            )
            else None
        )
        proven = bool(
            request
            and row_match
            and outcome["consistent"]
            and status == "resolver_and_codec_matched"
        )
        selections[item["event_id"]] = (item, request, proven)
        selection_rows.append(
            {
                "event_id": item["event_id"],
                "parent_event_id": item["parent_event_id"],
                "requested_type": item["requested_type"],
                "requested_index": item["requested_index"],
                "requested_attribute": item["requested_attribute"],
                "selected_row": item["selected_row"],
                "row_type": item["row_type"],
                "row_index": item["row_index"],
                "row_attribute": item["row_attribute"],
                "row_read": item["row_read"],
                "row_structurally_matched": row_match,
                "selection_branch": outcome["branch"],
                "selection_consistent": outcome["consistent"],
                "candidate_payloads": candidates,
                "source": status,
                "typed_request_linked": request is not None,
            }
        )
    installs = [item for item in samples if item["type"] == "install"]

    def install_selection(item):
        for selected, request, proven in selections.values():
            if (
                request
                and item["parent_event_id"] == request["event_id"]
                and selected["end_tick"] <= item["begin_tick"]
                and (
                    item["actor"],
                    item["actor_generation"],
                    item["info"],
                    item["info_generation"],
                    item["selected_row"],
                )
                == (
                    request["actor"],
                    request["actor_generation"],
                    selected["info"],
                    selected["info_generation"],
                    selected["selected_row"],
                )
            ):
                return selected, request, proven
        return None

    dispatch_rows, effect_rows = [], []
    matched_chains = clip_observations = observed_effects = 0
    character_hashes = set()
    for item in samples:
        if item["type"] == "effect":
            parent = events.get(item["parent_event_id"])
            nested = bool(
                parent
                and parent.get("type") == "dispatch"
                and parent["actor"] == item["actor"]
                and parent["actor_generation"] == item["actor_generation"]
            )
            observed_effects += bool(nested and item["changed_slots"])
            effect_rows.append(
                {
                    "event_id": item["event_id"],
                    "parent_event_id": item["parent_event_id"],
                    "actor_generation": item["actor_generation"],
                    "observer": item["observer"],
                    "changed_slots": item["changed_slots"],
                    "dispatch_nested": nested,
                }
            )
        if item["type"] != "dispatch":
            continue
        group = events.get(item["parent_event_id"])
        group = (
            group
            if group
            and group.get("type") == "group"
            and (
                group["actor"],
                group["actor_generation"],
                group["signal_generation"],
                group["group_index"],
            )
            == (
                item["actor"],
                item["actor_generation"],
                item["signal_generation"],
                item["group_index"],
            )
            else None
        )
        status, asset = (
            inventory.source("as", group["signal"], group["signal_generation"])
            if group
            else ("group_unbound", None)
        )
        candidates = _candidate_count(
            inventory, "as", lambda value, item=item: _record_matches(value, item)
        )
        record_match = bool(
            asset is not None and item["source_offset"] and _record_matches(asset, item)
        )
        install = events.get(group["parent_event_id"]) if group else None
        install = (
            install
            if install
            and install.get("type") == "install"
            and group
            and (
                install["actor"],
                install["actor_generation"],
                install["selected_row"],
                install["installed_row"],
            )
            == (
                group["actor"],
                group["actor_generation"],
                group["group_index"],
                group["group_index"],
            )
            else None
        )
        installed_selection = install_selection(install) if install else None
        linked_selection = (
            installed_selection
            if installed_selection and installed_selection[2]
            else None
        )
        effect = any(
            candidate["type"] == "effect"
            and candidate["parent_event_id"] == item["event_id"]
            and candidate["actor"] == item["actor"]
            and candidate["actor_generation"] == item["actor_generation"]
            and candidate["changed_slots"] > 0
            for candidate in samples
        )
        clip = False
        ba_status = "group_unbound"
        ba_asset = None
        if group:
            ba_status, ba_asset = inventory.source(
                "ba", group["ba"], group["ba_generation"]
            )
        if group and linked_selection and trace["selected"]:
            ident = trace["identity"]
            same_legacy_identity = (
                ident["actor"],
                ident["instance"],
                ident["ba"],
                ident["instance_generation"],
                ident["ba_generation"],
            ) == (
                group["actor"],
                group["instance"],
                group["ba"],
                group["instance_generation"],
                group["ba_generation"],
            )
            same_legacy_identity = same_legacy_identity and any(
                (load["type"], load["object"], load["generation"], load["source"])
                == ("ba_load", group["ba"], group["ba_generation"], ident["source"])
                for load in inventory.loads
            )
            clip_index = group["group_index"]
            parsed_clip = (
                ba_asset is not None
                and ba_asset.clips_ordered
                and (ident["clips"], ident["bones"])
                == (ba_asset.clip_count, ba_asset.bone_count)
                and clip_index < ba_asset.clip_count
            )
            clip = bool(
                same_legacy_identity
                and parsed_clip
                and any(
                    queue["clip"] == group["group_index"]
                    and queue["begin_tick"] >= linked_selection[0]["end_tick"]
                    and _ancestor(events, queue, linked_selection[1]["event_id"])
                    for queue in trace["queue"]
                )
            )
        clip_observations += clip
        complete = bool(
            route_ok
            and capture_clean
            and group
            and group["identity_bound"]
            and linked_selection
            and record_match
            and ba_status == "resolver_and_codec_matched"
            and clip
            and effect
        )
        matched_chains += complete
        if complete:
            for load in inventory.loads:
                if (load["type"], load["object"], load["generation"]) == (
                    "ba_load",
                    group["ba"],
                    group["ba_generation"],
                ):
                    character_hashes.add(load["source"]["member_sha256"])
        dispatch_rows.append(
            {
                "event_id": item["event_id"],
                "parent_event_id": item["parent_event_id"],
                "actor_generation": item["actor_generation"],
                "signal_generation": item["signal_generation"],
                "dispatch_path": item["dispatch_path"],
                "group_index": item["group_index"],
                "retained_index": item["retained_index"],
                "record_kind": item["record_kind"],
                "record_time": item["record_time"],
                "record_bounded": item["record_bounded"],
                "record_word_count": item["record_word_count"],
                "group_offset": item["group_offset"],
                "table_offset": item["table_offset"],
                "record_offset": item["record_offset"],
                "source": status,
                "candidate_payloads": candidates,
                "parsed_record_matched": record_match,
                "typed_selection_linked": linked_selection is not None,
                "selected_clip_nested": clip,
                "independent_change_nested": effect,
                "structural_chain_observed": complete,
            }
        )
    load_rows, setup_rows, request_rows, install_rows, group_rows = [], [], [], [], []
    for item in samples:
        if item["type"] in LOAD_TYPES:
            source = item["source"]
            status, _ = inventory.source(
                LOAD_TYPES[item["type"]], item["object"], item["generation"]
            )
            load_rows.append(
                {
                    "kind": LOAD_TYPES[item["type"]],
                    "event_id": item["event_id"],
                    "generation": item["generation"],
                    "loaded": item["loaded"],
                    "source": source,
                    "candidate_status": status,
                }
            )
        elif item["type"] == "setup":
            setup_rows.append(
                {
                    key: item[key]
                    for key in (
                        "event_id",
                        "actor_generation",
                        "instance_generation",
                        "ba_generation",
                        "signal_generation",
                        "info_generation",
                        "signal_index",
                        "info_index",
                        "identity_bound",
                    )
                }
                | {
                    key + "_token": hashlib.sha256(
                        key.encode("ascii") + b"\0" + item[key].to_bytes(4, "big")
                    ).hexdigest()
                    for key in ("setup_key4", "setup_key88")
                }
            )
        elif item["type"] == "request":
            request_rows.append(
                {
                    key: item[key]
                    for key in (
                        "event_id",
                        "parent_event_id",
                        "actor_generation",
                        "info_generation",
                        "requested_type",
                        "requested_index",
                        "requested_attribute",
                    )
                }
            )
        elif item["type"] == "install":
            parent = events.get(item["parent_event_id"])
            install_rows.append(
                {
                    key: item[key]
                    for key in (
                        "event_id",
                        "parent_event_id",
                        "actor_generation",
                        "info_generation",
                        "selected_row",
                        "installed_row",
                        "row_read",
                        "row_type",
                        "row_index",
                        "row_attribute",
                    )
                }
                | {
                    "typed_request_parent": bool(
                        parent and parent.get("type") == "request"
                    ),
                    "selected_row_event_linked": install_selection(item) is not None,
                }
            )
        elif item["type"] == "group":
            group_rows.append(
                {
                    key: item[key]
                    for key in (
                        "event_id",
                        "parent_event_id",
                        "actor_generation",
                        "instance_generation",
                        "ba_generation",
                        "signal_generation",
                        "info_generation",
                        "identity_bound",
                        "group_read",
                        "group_index",
                        "time_read",
                        "actor_time",
                        "actor_step_field",
                    )
                }
            )
    gaps = []
    if not capture_clean:
        gaps.append(
            "trace stop, concurrency, or sample loss prevents a complete structural chain"
        )
    if inventory.archives_rejected:
        noun = "archive was" if inventory.archives_rejected == 1 else "archives were"
        gaps.append(
            f"{inventory.archives_rejected} candidate {noun} not parsed; "
            "the inventory cannot establish exhaustive uniqueness"
        )
    if inventory.member_scan_drops or inventory.member_truncated:
        gaps.append(
            "candidate member limits were reached; structural candidate counts are incomplete"
        )
    if route["input_pairs_posted"] == 0:
        gaps.append(
            "no owned-foreground input pairs were posted; the opening character route was not driven"
        )
    if not any(
        row["kind"] == "ba" and row["candidate_status"] == "resolver_and_codec_matched"
        for row in load_rows
    ):
        gaps.append("no resolver-matched, parsed BA load was observed")
    if not any(
        row["kind"] == "as" and row["candidate_status"] == "resolver_and_codec_matched"
        for row in load_rows
    ):
        gaps.append("no resolver-matched, parsed AS load was observed")
    if not any(
        row["kind"] == "info"
        and row["candidate_status"] == "resolver_and_codec_matched"
        for row in load_rows
    ):
        gaps.append("no resolver-matched, parsed INFO load was observed")
    if not any(row["identity_bound"] for row in setup_rows):
        gaps.append(
            "no complete signal actor, instance, and asset setup identity was observed"
        )
    if not any(
        row["typed_request_linked"]
        and row["row_structurally_matched"]
        and row["selection_consistent"]
        for row in selection_rows
    ):
        gaps.append(
            "no parsed selected INFO row was linked to a consistent typed request"
        )
    if not any(row["parsed_record_matched"] for row in dispatch_rows):
        gaps.append(
            "no dispatched retained AS record was matched to parsed source offsets"
        )
    if not clip_observations:
        gaps.append(
            "no independently observed selected clip was nested in a typed request"
        )
    if not observed_effects:
        gaps.append(
            "no independent state or occupancy change was observed inside a dispatch"
        )
    if len(character_hashes) < 2:
        gaps.append(
            "complete structural chains for two distinct character BA payloads were not observed"
        )
    gaps.extend(
        (
            "actor destruction and lifetime reuse remain unproven",
            "effect changes may have concurrent writers and are not causally established",
            "a source or simulation time base remains unproven",
        )
    )
    return {
        "schema": "n3.signal-runtime-experiment",
        "version": 1,
        "capture_sha256": hashlib.sha256(trace_raw).hexdigest(),
        "route_sha256": hashlib.sha256(route_raw).hexdigest(),
        "binary_identity": {
            "executable_sha256": executable_sha256,
            "runtime_library_sha256": runtime_library_sha256,
            "attestation": "caller_supplied_file_hashes_not_runtime_attestation",
            "route_provenance_status": runtime.route_binary_provenance_status(route),
            "route_binary_provenance": route.get("binary_provenance"),
        },
        "route": {
            "process_id": route["process_id"],
            "frame_rate_target": route["frame_rate_target"],
            "clock_mode": route.get("clock_mode"),
            "audio_backend": route["audio_backend"],
            "input_pairs_posted": route["input_pairs_posted"],
            "foreground_observed": route["foreground_observed"],
            "foreground_requests": route["foreground_requests"],
            "window_observed": route["window_observed"],
            "input_idle_observed": route["input_idle_observed"],
            "close_requested": route["close_requested"],
            "forced_stop": route["forced_stop"],
            "exit_code": route["exit_code"],
            "elapsed_seconds": route["elapsed_seconds"],
            "graceful_and_paired": route_ok,
            "pairing_evidence": "sibling_directory_only_not_capture_attestation",
        },
        "capture": {
            "selected": trace["selected"],
            "stop_reason": trace["stop_reason"],
            "events_abandoned": trace["counts"]["events_abandoned"],
            "events_inflight_at_flush": trace["counts"]["events_inflight_at_flush"],
            "concurrent": trace["counts"]["concurrent"],
            "lock_dropped": trace["counts"]["lock_dropped"],
            "inflight_at_flush": trace["counts"]["inflight_at_flush"],
            "correlation_loss_counters": {
                key: trace["counts"][key]
                for key in (
                    *runtime.TRACE_INTEGRITY_LOSS_COUNTERS,
                    *runtime.TRACE_EVENT_IDENTITY_LOSS_COUNTERS,
                )
            },
            "clean_for_structural_chain": capture_clean,
        },
        "counts": trace["signal_probe"]["counts"],
        "losses": trace["signal_probe"]["losses"],
        "inventory": inventory.summary(),
        "source_observations": sorted(load_rows, key=lambda row: row["event_id"]),
        "setup_observations": sorted(setup_rows, key=lambda row: row["event_id"]),
        "request_observations": sorted(request_rows, key=lambda row: row["event_id"]),
        "selection_observations": sorted(
            selection_rows, key=lambda row: row["event_id"]
        ),
        "installation_observations": sorted(
            install_rows, key=lambda row: row["event_id"]
        ),
        "group_observations": sorted(group_rows, key=lambda row: row["event_id"]),
        "dispatch_observations": sorted(dispatch_rows, key=lambda row: row["event_id"]),
        "effect_observations": sorted(effect_rows, key=lambda row: row["event_id"]),
        "summary": {
            "direct_or_unattributed_installations": sum(
                install_selection(item) is None for item in installs
            ),
            "changed_effect_observations_nested_in_dispatch": observed_effects,
            "selected_clips_nested_in_typed_requests": clip_observations,
            "structural_chains": matched_chains,
            "distinct_ba_payloads_in_structural_chains": len(character_hashes),
            "ba_payload_sha256_in_structural_chains": sorted(character_hashes),
            "separate_time_base_proven": False,
            "actor_lifetime_proven": False,
            "effect_causality_proven": False,
            "semantic_gate_passed": False,
        },
        "proof_gaps": gaps,
        "next_discriminating_experiment": (
            "With an owned interactive foreground, drive one bounded character route and a controlled "
            "signal-triggering action; repeat for a separately identified second character. Correlate "
            "resolver-matched AS/INFO records, typed selection, independently observed selected clip, "
            "dispatch and a controlled independent effect, then separately calibrate simulation time "
            "and actor lifetime against a no-action baseline."
        ),
        "limitations": [
            "event IDs establish nesting, not causality or actor destruction tracking",
            "state-byte and slot changes can have concurrent writers",
            "setup key tokens are neutral identifiers, not proven state or loadout semantics",
            "route and capture pairing uses sibling paths, not a capture hash in the route",
            "candidate counts, names, pointers, and dispatch alone do not prove package linkage",
            "performance-counter ticks and presentation targets are not a proven source time base",
            "no payload words, retail bytes, private paths, or character names are emitted",
        ],
    }


def _read(path: Path, limit: int) -> bytes:
    if not path.is_file() or path.stat().st_size > limit:
        raise runtime.AnalysisError("input file missing or exceeds bound")
    return path.read_bytes()


def _game_output(path: Path) -> bool:
    parts = tuple(part.casefold() for part in path.parts)
    return any(
        parts[index : index + 2] == ("out", "game") for index in range(len(parts) - 1)
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--route", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--executable", type=Path)
    parser.add_argument("--runtime-library", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        trace_raw = _read(args.capture, runtime.MAX_TRACE)
        route_raw = _read(args.route, runtime.MAX_ROUTE)
        executable_sha256 = (
            hashlib.sha256(_read(args.executable, 128 * 1024 * 1024)).hexdigest()
            if args.executable
            else None
        )
        library_sha256 = (
            hashlib.sha256(_read(args.runtime_library, 128 * 1024 * 1024)).hexdigest()
            if args.runtime_library
            else None
        )
        trace = runtime.parse_trace(trace_raw)
        if "signal_probe" not in trace:
            raise runtime.AnalysisError("capture has no signal probe")
        archive_root = args.archive_root.resolve(strict=True)
        if not archive_root.is_dir() or args.output.is_absolute():
            raise runtime.AnalysisError("archive root or relative report path invalid")
        destination = args.output.resolve()
        if (
            not destination.is_relative_to(Path.cwd().resolve())
            or destination.is_relative_to(archive_root)
            or _game_output(destination)
            or destination
            in {
                path.resolve()
                for path in (
                    args.capture,
                    args.route,
                    args.executable,
                    args.runtime_library,
                )
                if path is not None
            }
        ):
            raise runtime.AnalysisError("report destination overlaps protected inputs")
        paths = sorted(
            (
                path
                for path in archive_root.rglob("*")
                if path.is_file() and path.suffix.casefold() == ".pak"
            ),
            key=lambda path: str(path).casefold(),
        )
        if len(paths) > MAX_ARCHIVES:
            raise runtime.AnalysisError("candidate archive count exceeds bound")
        inventory = ArchiveInventory(trace)
        for path in paths:
            if path.is_symlink() or not path.resolve().is_relative_to(archive_root):
                raise runtime.AnalysisError("candidate archive escapes extraction root")
            try:
                inventory.consume(
                    parse_pak(_read(path, runtime.MAX_ARCHIVE), label="candidate")
                )
            except N3FormatError:
                inventory.reject_archive()
        sibling = args.capture.resolve().parent.name == "user" and (
            args.capture.resolve().parent.parent == args.route.resolve().parent
        )
        options = {
            "sibling_paths_checked": sibling,
            "executable_sha256": executable_sha256,
            "runtime_library_sha256": library_sha256,
        }
        report = analyze(trace_raw, route_raw, inventory, **options)

        def encode(value):
            return (
                json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n"
            ).encode()

        data = encode(report)
        if data != encode(analyze(trace_raw, route_raw, inventory, **options)):
            raise runtime.AnalysisError("report serialization is not deterministic")
        with args.output.open("xb") as output:
            output.write(data)
        print(
            json.dumps(
                {
                    "report_sha256": hashlib.sha256(data).hexdigest(),
                    "archives_seen": inventory.archives_seen,
                    "deterministic_comparison": "byte_identical",
                    "structural_chains": report["summary"]["structural_chains"],
                },
                sort_keys=True,
            )
        )
    except InventoryLimitError as error:
        print(f"signal analysis failed: {error}", file=sys.stderr)
        return 2
    except (OSError, runtime.AnalysisError) as error:
        print(f"signal analysis failed: {type(error).__name__}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
