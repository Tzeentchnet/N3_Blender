"""Path-redacted, read-only attachment research; never creates a binding.

The table and runtime joins are candidates, not an importer contract.
Matrix-bearing JSON is restricted to synthetic fixtures.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import stat
import struct
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from n3_blender.attachment_graph import (  # noqa: E402
    ArchiveIdentity,
    AttachmentGraph,
    Dependency,
    EdgeKind,
    EntityIdentity,
    EntityKind,
    EvidenceLabel,
    GraphEdge,
    GraphNode,
    MemberIdentity,
    SourceLocation,
    _member_kind,
    archive_locator,
    build_attachment_graph,
    fingerprint_text,
    member_locator,
    resolve_member_dependency,
)
from n3_blender.corpus_report import (  # noqa: E402
    _build_attachment_inventory,
    _empty_report,
    _is_link,
    _read_package,
    _root_has_link,
    _scan,
)
from n3_blender.package import PackageEntry, PackageFile  # noqa: E402
from tools.deformation_matrix import IDENTITY, OracleError, inverse, multiply  # noqa: E402

SCHEMA = "n3.attachment-binding-research"
VERSION = 2
CONTROLLED_SCHEMA = "n3.attachment-observation"
CONTROL_SCHEMA = "n3.attachment-control-observation"
ANIMATION_SCHEMA = "n3.runtime-animation-trace"
_SOX_ROW_OFFSET = 0x220C
_SOX_DESCRIPTOR_SIZE = 68
_SOX_MAX_COLUMNS = 128
_SOX_MAX_ROWS = 10_000
_SOX_MAX_CELLS = 100_000
_SOX_MAX_BYTES = 8 * 1024 * 1024
_MAX_TRACE_BYTES = 2 * 1024 * 1024
_MAX_SAMPLES = 4096
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_EPSILON = 1e-10
_TRANSLATION_METERS = 1e-5
_ANGLE_DEGREES = 0.01
_RELATIVE_SCALE = 1e-4
_RELATIVE_MATRIX = 1e-5
_SHEAR = 1e-5
_LARGE_MOTION_DEGREES = 45.0
_NONCOMMUTING = 0.1
_MEMBER_FIELDS = (
    "archive_sha256",
    "archive_path_sha256",
    "archive_occurrence",
    "member_index",
    "member_sha256",
)
_TABLE_SPECS = {
    "item": (
        "ITEMTABLE.SOX",
        (("ItemSkin", 1), ("Hero", 3), ("ItemType", 3)),
    ),
    "character": (
        "CHARDATA.SOX",
        (("name", 1), ("skin name", 1), ("ani name", 1)),
    ),
    "hero": ("HEROTABLE.SOX", (("UnitName", 1),)),
}

# The v2 animation probe counts a matrix span; it does not read the matrix.
_ANIMATION_MISSING = (
    "character_archive_occurrence_and_internal_member",
    "weapon_descriptor_and_model_archive_occurrences_and_internal_members",
    "item_and_character_table_occurrences_and_rows",
    "equipped_item_row_and_loadout",
    "actor_instance_generation_and_lifecycle",
    "attachment_instance_generation_resolution_and_lifecycle",
    "bone_or_socket_ordinal_and_skeleton_member",
    "synchronized_actor_world_matrix",
    "synchronized_bone_or_socket_world_matrix",
    "synchronized_attachment_world_matrix",
    "model_record_pivot_and_attachment_space",
    "basis_vector_convention_handedness_and_units",
    "state_identifier_and_state_offset",
    "clip_and_phase_synchronized_with_both_world_matrices",
    "observed_control_slot_and_independent_second_capture",
)

Matrix = tuple[tuple[float, ...], ...]


class ResearchError(ValueError):
    """A selected source or observation does not meet the bounded profile."""


@dataclass(frozen=True)
class SoxColumn:
    name: str
    type_code: int


@dataclass(frozen=True)
class SoxRow:
    row_id: int
    values: tuple[bytes | int, ...]
    spans: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class SoxTable:
    columns: tuple[SoxColumn, ...]
    rows: tuple[SoxRow, ...]

    def column(self, name: str, kind: int) -> int:
        matches = [
            i
            for i, column in enumerate(self.columns)
            if column.name.casefold() == name.casefold()
        ]
        if len(matches) != 1 or self.columns[matches[0]].type_code != kind:
            raise ResearchError("required table column is missing or ambiguous")
        return matches[0]


def parse_sox(data: bytes) -> SoxTable:
    """Read the bounded SOX table profile documented by the recomp inspector."""
    if (
        not isinstance(data, bytes)
        or not _SOX_ROW_OFFSET + 5 <= len(data) <= _SOX_MAX_BYTES
    ):
        raise ResearchError("invalid table header")
    _, column_count, row_count = struct.unpack_from(">3I", data)
    if (
        column_count > _SOX_MAX_COLUMNS
        or row_count > _SOX_MAX_ROWS
        or column_count * row_count > _SOX_MAX_CELLS
    ):
        raise ResearchError("table bounds exceeded")
    columns = []
    minimum_row = 4
    for index in range(column_count):
        offset = 12 + index * _SOX_DESCRIPTOR_SIZE
        raw_name = data[offset : offset + 64]
        end = raw_name.find(b"\0")
        if end < 1 or any(byte not in (0, 0x20) for byte in raw_name[end + 1 :]):
            raise ResearchError("invalid table column")
        try:
            name = raw_name[:end].decode("ascii")
        except UnicodeDecodeError as error:
            raise ResearchError("invalid table column") from error
        kind = struct.unpack_from(">I", data, offset + 64)[0]
        if kind not in (1, 2, 3):
            raise ResearchError("unsupported table column")
        columns.append(SoxColumn(name, kind))
        minimum_row += 2 if kind == 1 else 4
    if row_count * minimum_row + 5 > len(data) - _SOX_ROW_OFFSET:
        raise ResearchError("truncated table rows")
    cursor = _SOX_ROW_OFFSET
    rows = []
    for index in range(row_count):
        if cursor + 4 > len(data):
            raise ResearchError("truncated table row")
        row_id = struct.unpack_from(">I", data, cursor)[0]
        cursor += 4
        if row_id != index + 1:
            raise ResearchError("nonsequential table row")
        values: list[bytes | int] = []
        spans = []
        for column in columns:
            start = cursor
            width = 2 if column.type_code == 1 else 4
            if cursor + width > len(data):
                raise ResearchError("truncated table field")
            if column.type_code == 1:
                size = struct.unpack_from(">H", data, cursor)[0]
                cursor += 2
                if cursor + size > len(data):
                    raise ResearchError("truncated table string")
                values.append(data[cursor : cursor + size])
                cursor += size
            else:
                values.append(struct.unpack_from(">i", data, cursor)[0])
                cursor += 4
            spans.append((start, cursor - start))
        rows.append(SoxRow(row_id, tuple(values), tuple(spans)))
    if data[cursor : cursor + 5] != b"THEND":
        raise ResearchError("missing table footer")
    return SoxTable(tuple(columns), tuple(rows))


def _text(value: bytes | int) -> str | None:
    if not isinstance(value, bytes):
        return None
    try:
        result = value.decode("ascii").rstrip("\0")
    except UnicodeDecodeError:
        return None
    return result if result and "\0" not in result else None


def _member(
    package: PackageFile, archive: ArchiveIdentity, entry: PackageEntry
) -> MemberIdentity:
    return MemberIdentity(
        archive, entry.index, entry.name, entry.size, package.member_sha256(entry)
    )


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sorted(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(values, key=_canonical)


def _dependency_data(
    dependency: Dependency,
    dependencies: dict[EntityIdentity, list[Dependency]],
    rejected: set[EntityIdentity],
) -> dict[str, Any]:
    alternatives = []
    for entity in dependency.alternatives:
        nested = [
            {
                "target_kind": child.target_kind.value,
                "state": child.state.value,
                "label": child.label.value,
                "reference_sha256": child.reference_sha256,
                "target_archive": archive_locator(child.target_archive),
                "scope": "selected-target-archive-only",
                "alternatives": _sorted(
                    [member_locator(target.source) for target in child.alternatives]
                ),
            }
            for child in dependencies.get(entity, ())
        ]
        alternatives.append(
            {
                "member": member_locator(entity.source),
                "descriptor_parse": "rejected" if entity in rejected else "accepted",
                "dependencies": _sorted(nested),
            }
        )
    return {
        "state": dependency.state.value,
        "label": dependency.label.value,
        "basis": "name-match",
        "scope": "selected-weapon-resource-archive-only",
        "reference_sha256": dependency.reference_sha256,
        "alternatives": _sorted(alternatives),
    }


def _reference_basename(value: str) -> str | None:
    normalized = value.replace("\\", "/")
    parts = normalized.split("/")
    if (
        len(normalized) > 4096
        or any(part in ("", ".", "..") for part in parts)
        or any(ord(char) < 32 or char in '<>:"|?*' for char in normalized)
    ):
        return None
    return parts[-1].casefold()


def _initialization_inventory(
    root: Path, paths: list[Path]
) -> tuple[dict[str, Any], dict[str, SoxTable], dict[str, MemberIdentity]]:
    archives = []
    loaded: list[dict[str, Any]] = []
    all_alternatives: dict[str, list[dict[str, Any]]] = {
        key: [] for key in _TABLE_SPECS
    }
    for path in paths:
        relative = path.relative_to(root).as_posix()
        record: dict[str, Any] = {
            "archive_path_sha256": fingerprint_text(relative),
            "archive": None,
            "state": "not-attempted",
            "members": [],
            "table_lookups": {key: "not-attempted" for key in _TABLE_SPECS},
        }
        try:
            package = _read_package(root, path)
            archive = ArchiveIdentity(relative, package.source_sha256)
        except OSError:
            record["state"] = "unavailable"
            archives.append(record)
            continue
        except ValueError:
            record["state"] = "unsupported"
            archives.append(record)
            continue
        except Exception:  # noqa: BLE001
            record["state"] = "unclassified"
            archives.append(record)
            continue
        record["archive"] = archive_locator(archive)
        record["state"] = "loaded"
        by_index: dict[int, tuple[MemberIdentity | None, dict[str, Any]]] = {}
        for entry in package.entries:
            locator = {
                **archive_locator(archive),
                "member_index": entry.index,
                "member_sha256": package.member_sha256(entry),
            }
            try:
                member = _member(package, archive, entry)
            except ValueError:
                member = None
            member_record = {
                "member": locator,
                "member_path_sha256": fingerprint_text(entry.name.replace("\\", "/")),
                "size": entry.size,
                "kind": _member_kind(entry.name).value,
                "identity_state": "safe" if member is not None else "unsafe",
                "parse_state": "not-parsed",
                "selected_roles": [],
            }
            by_index[entry.index] = (member, member_record)
            record["members"].append(member_record)

        roles: dict[
            str,
            tuple[
                str,
                list[tuple[MemberIdentity | None, SoxTable | None, str, str]],
            ],
        ] = {}
        for key, (name, columns) in _TABLE_SPECS.items():
            try:
                lookup = package.lookup(name)
            except ValueError:
                record["table_lookups"][key] = "error"
                roles[key] = ("error", [])
                continue
            except Exception:  # noqa: BLE001
                record["table_lookups"][key] = "unclassified"
                roles[key] = ("unclassified", [])
                continue
            record["table_lookups"][key] = lookup.status
            candidates = []
            for entry in lookup.candidates:
                member, member_record = by_index[entry.index]
                member_record["selected_roles"].append(key)
                parsed: SoxTable | None = None
                parse_state = "unsupported" if member is None else "parsed"
                profile_state = "unavailable"
                if member is not None:
                    try:
                        parsed = parse_sox(package.member_bytes(entry))
                    except ResearchError:
                        parse_state = "unsupported"
                    except Exception:  # noqa: BLE001
                        parse_state = "unclassified"
                if parsed is not None:
                    try:
                        for column_name, kind in columns:
                            parsed.column(column_name, kind)
                        profile_state = "supported"
                    except ResearchError:
                        profile_state = "unsupported"
                    except Exception:  # noqa: BLE001
                        profile_state = "unclassified"
                member_record["parse_state"] = parse_state
                alternative = {
                    "member": member_record["member"],
                    "parse_state": parse_state,
                    "role_profile_state": profile_state,
                    "rows": len(parsed.rows) if parsed is not None else None,
                    "row_ordinals": (
                        list(range(len(parsed.rows))) if parsed is not None else []
                    ),
                }
                all_alternatives[key].append(alternative)
                candidates.append((member, parsed, parse_state, profile_state))
            roles[key] = (lookup.status, candidates)
        record["members"] = _sorted(record["members"])
        archives.append(record)
        loaded.append({"record": record, "roles": roles})

    if not paths:
        archive_state = "missing"
    elif len(paths) > 1:
        archive_state = "ambiguous"
    elif not loaded:
        archive_state = archives[0]["state"]
    else:
        archive_state = "resolved"

    selected_tables: dict[str, dict[str, Any]] = {}
    tables: dict[str, SoxTable] = {}
    members: dict[str, MemberIdentity] = {}
    for key in _TABLE_SPECS:
        state = lookup_state = "not-attempted"
        if archive_state == "resolved":
            lookup_state, candidates = loaded[0]["roles"][key]
            state = lookup_state
            if lookup_state == "resolved":
                member, parsed, parse_state, profile_state = candidates[0]
                if (
                    member is not None
                    and parsed is not None
                    and profile_state == "supported"
                ):
                    tables[key], members[key] = parsed, member
                elif "unclassified" in (parse_state, profile_state):
                    state = "unclassified"
                else:
                    state = "unsupported"
        selected_tables[key] = {
            "state": state,
            "lookup_state": lookup_state,
            "member": member_locator(members[key]) if key in members else None,
            "rows": len(tables[key].rows) if key in tables else None,
            "alternatives": _sorted(all_alternatives[key]),
        }
    return (
        {
            "scope": {
                "archives": "root-initialization-name-candidates-only",
                "selected_tables": "item-character-hero-table-names-only",
                "other_members": "classified-not-parsed",
                "global_absence_established": False,
            },
            "archive_selection": {
                "state": archive_state,
                "alternatives": _sorted(
                    [
                        {
                            "archive_path_sha256": record["archive_path_sha256"],
                            "archive": record["archive"],
                            "state": record["state"],
                        }
                        for record in archives
                    ]
                ),
            },
            "archives": _sorted(archives),
            "selected_tables": selected_tables,
        },
        tables,
        members,
    )


def _character_candidates(
    root: Path,
    pairs: list[tuple[Path, Path]],
    character: SoxTable,
    hero: SoxTable,
    *,
    expected_resources: set[tuple[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    character_name = character.column("name", 1)
    skin_name = character.column("skin name", 1)
    animation_name = character.column("ani name", 1)
    hero_name = hero.column("UnitName", 1)
    rows: dict[int, dict[str, Any]] = {}
    hero_rows = []
    for hero_index, hero_row in enumerate(hero.rows):
        reference = _text(hero_row.values[hero_name])
        matches = [
            index
            for index, row in enumerate(character.rows)
            if reference is not None
            and (name := _text(row.values[character_name])) is not None
            and name.casefold() == reference.casefold()
        ]
        hero_rows.append(
            {
                "hero_row": hero_index,
                "character_rows": matches,
                "link_label": "inferred",
                "link_basis": "name-match",
                "character_search_scope": "selected-character-table-only",
                "character_search_state": (
                    "name-candidates" if matches else "unresolved-in-selected-table"
                ),
            }
        )
        for index in matches:
            row = character.rows[index]
            skin = _text(row.values[skin_name])
            animation = _text(row.values[animation_name])
            rows[index] = {
                "row": index,
                "skin": skin.casefold()
                if skin and _reference_basename(skin) == skin.casefold()
                else None,
                "animation": _reference_basename(animation) if animation else None,
                "packages": [],
            }

    failures = 0
    for resource, _texture in pairs:
        try:
            package = _read_package(root, resource)
            archive = ArchiveIdentity(
                resource.relative_to(root).as_posix(), package.source_sha256
            )
            archive_key = (
                fingerprint_text(archive.relative_path),
                archive.source_sha256,
            )
            if expected_resources is not None and archive_key not in expected_resources:
                failures += 1
                continue
            for record in rows.values():
                descriptors: list[dict[str, Any]] = []
                animations: list[dict[str, Any]] = []
                skin = record["skin"]
                animation = record["animation"]
                for entry in package.entries:
                    name = PurePosixPath(entry.name.replace("\\", "/"))
                    stem = name.stem.casefold()
                    suffix = name.suffix.casefold()
                    method = None
                    if suffix == ".skin" and skin:
                        if stem == skin:
                            method = "exact-stem"
                        elif re.fullmatch(re.escape(skin) + r"[0-9]+", stem):
                            method = "numeric-suffix"
                    if method is not None:
                        descriptors.append(
                            {
                                "member": member_locator(
                                    _member(package, archive, entry)
                                ),
                                "method": method,
                                "label": "inferred",
                                "basis": "name-match",
                            }
                        )
                    if (
                        suffix == ".ba"
                        and animation
                        and name.name.casefold() == animation
                    ):
                        animations.append(
                            {
                                "member": member_locator(
                                    _member(package, archive, entry)
                                ),
                                "method": "reference-basename",
                                "label": "inferred",
                                "basis": "name-match",
                            }
                        )
                if descriptors or animations:
                    record["packages"].append(
                        {
                            "archive_sha256": archive.source_sha256,
                            "archive_path_sha256": fingerprint_text(
                                archive.relative_path
                            ),
                            "archive_occurrence": archive.occurrence,
                            "descriptors": _sorted(descriptors),
                            "animations": _sorted(animations),
                            "descriptor_animation_link": "unproven",
                        }
                    )
        except (OSError, ValueError):
            failures += 1

    return [
        {
            **hero_row,
            "characters": [
                {
                    "character_row": index,
                    "package_alternatives": _sorted(rows[index]["packages"]),
                    "package_search_scope": "discovered-character-pairs-only",
                    "package_search_state": (
                        "name-candidates"
                        if rows[index]["packages"]
                        else "unresolved-in-selected-pairs"
                    ),
                }
                for index in hero_row["character_rows"]
            ],
        }
        for hero_row in hero_rows
    ], failures


def build_corpus_report(root: str | Path) -> dict[str, Any]:
    """Join selected table rows to occurrences without claiming equip semantics.

    Missing, ambiguous, unsupported, or failed selections yield a scoped partial
    report instead of turning an unattempted lookup into an absence claim.
    """
    root_path = Path(os.path.abspath(root))
    if _root_has_link(root_path) or not stat.S_ISDIR(root_path.lstat().st_mode):
        raise ResearchError("invalid corpus root")
    scan_report = _empty_report()
    discovery = scan_report["discovery"]
    character_pairs, attachment_pairs, _ = _scan(root_path, discovery)
    weapon_pairs = [
        pair
        for pair in attachment_pairs
        if pair[0].name.casefold() == "res_weapons.pak"
    ]
    init_matches = []
    try:
        for path in root_path.iterdir():
            if path.name.casefold() != "res_init.pak":
                continue
            try:
                info = path.lstat()
                if stat.S_ISREG(info.st_mode) and not _is_link(info):
                    init_matches.append(path)
            except OSError:
                discovery["scan_errors"] += 1
    except OSError:
        discovery["scan_errors"] += 1
    init_inventory, tables, members = _initialization_inventory(root_path, init_matches)

    graph: AttachmentGraph | None = None
    weapon_resource: PackageFile | None = None
    resource_archive: ArchiveIdentity | None = None
    loaded_pairs: dict[
        tuple[Path, Path], tuple[PackageFile, PackageFile, AttachmentGraph]
    ] = {}
    if not weapon_pairs:
        weapon_state = "missing-in-selected-paired-archives"
    elif len(weapon_pairs) > 1:
        weapon_state = "ambiguous"
    else:
        try:
            resource_path, texture_path = weapon_pairs[0]
            weapon_resource = _read_package(root_path, resource_path)
            weapon_texture = _read_package(root_path, texture_path)
            resource_relative = resource_path.relative_to(root_path).as_posix()
            texture_relative = texture_path.relative_to(root_path).as_posix()
            resource_archive = ArchiveIdentity(
                resource_relative, weapon_resource.source_sha256
            )
            graph = build_attachment_graph(
                weapon_resource,
                weapon_texture,
                resource_path=resource_relative,
                texture_path=texture_relative,
            )
            loaded_pairs[weapon_pairs[0]] = (weapon_resource, weapon_texture, graph)
            weapon_state = "resolved"
        except OSError:
            weapon_state = "unavailable"
        except ValueError:
            weapon_state = "unsupported"
        except Exception:  # noqa: BLE001
            weapon_state = "unclassified"
    inventory = _build_attachment_inventory(
        root_path,
        discovery,
        character_pairs,
        attachment_pairs,
        loaded_pairs=loaded_pairs,
    )
    weapon_alternatives = [
        {
            "resource_archive": pair["resource_archive"],
            "texture_archive": pair["texture_archive"],
            "state": "inventoried",
        }
        for pair in inventory["pairs"]
        if pair["category"] == "weapon"
    ]
    weapon_alternatives.extend(
        {
            "resource_path_sha256": failure["resource_path_sha256"],
            "texture_path_sha256": failure["texture_path_sha256"],
            "resource_archive": failure["resource_archive"],
            "texture_archive": failure["texture_archive"],
            "state": failure["state"],
        }
        for failure in inventory["pair_failures"]
        if failure["category"] == "weapon"
    )

    nodes = list(graph.nodes) if graph is not None else []
    edges = list(graph.edges) if graph is not None else []
    if graph is not None and members:
        init_archive = next(iter(members.values())).archive
        nodes.append(GraphNode(init_archive, EvidenceLabel.OBSERVED))
        for key, member in members.items():
            nodes.append(GraphNode(member, EvidenceLabel.OBSERVED))
            edges.append(
                GraphEdge(
                    EdgeKind.ARCHIVE_MEMBER,
                    init_archive,
                    member,
                    EvidenceLabel.OBSERVED,
                )
            )
            for index in range(len(tables[key].rows)):
                entity = EntityIdentity(EntityKind.TABLE_ROW, member, (index,))
                nodes.append(GraphNode(entity, EvidenceLabel.OBSERVED))
                edges.append(
                    GraphEdge(
                        EdgeKind.MEMBER_ENTITY,
                        member,
                        entity,
                        EvidenceLabel.OBSERVED,
                    )
                )

    item = tables.get("item")
    item_dependencies: list[Dependency] = []
    if item is not None:
        skin_index = item.column("ItemSkin", 1)
        hero_index = item.column("Hero", 3)
        type_index = item.column("ItemType", 3)
        if graph is not None and weapon_resource is not None and resource_archive:
            for index, row in enumerate(item.rows):
                reference = _text(row.values[skin_index])
                if reference is None:
                    continue
                offset, length = row.spans[skin_index]
                item_dependencies.append(
                    resolve_member_dependency(
                        EntityIdentity(EntityKind.TABLE_ROW, members["item"], (index,)),
                        reference,
                        EntityKind.DESCRIPTOR,
                        weapon_resource,
                        resource_archive,
                        SourceLocation(
                            members["item"],
                            indices=(index, skin_index),
                            offset=offset,
                            length=length,
                        ),
                        replacement_suffix=".skin",
                    )
                )
    if graph is not None:
        extended = AttachmentGraph(
            tuple(nodes),
            tuple(edges),
            graph.dependencies + tuple(item_dependencies),
            graph.issues,
            graph.bindings,
            graph.symbol_groups,
        )
    else:
        extended = None
    nested: dict[EntityIdentity, list[Dependency]] = defaultdict(list)
    if graph is not None:
        for dependency in graph.dependencies:
            nested[dependency.source].append(dependency)
    rejected = {issue.entity for issue in graph.issues} if graph is not None else set()
    by_row = {
        dependency.source.indices[0]: dependency for dependency in item_dependencies
    }
    candidates = []
    if item is not None:
        for index, row in enumerate(item.rows):
            dependency = by_row.get(index)
            reference = _text(row.values[skin_index])
            selection = (
                _dependency_data(dependency, nested, rejected)
                if dependency
                else {
                    "state": "unsupported" if reference is None else "not-attempted",
                    "label": "unknown",
                    "basis": "name-match",
                    "scope": "selected-weapon-resource-archive-only",
                    "reference_sha256": (
                        fingerprint_text(reference) if reference is not None else None
                    ),
                    "alternatives": [],
                }
            )
            candidate = {
                "item_row": index,
                "item_skin_lookup": selection,
            }
            if selection["alternatives"]:
                value = row.values[hero_index]
                hero = tables.get("hero")
                candidate["hero_join"] = {
                    "label": "inferred",
                    "semantics": "unknown",
                    "scope_state": "available" if hero is not None else "not-attempted",
                    "all_hero_row_alternatives": (
                        list(range(len(hero.rows))) if hero is not None else []
                    ),
                    "zero_based_ordinal_hypothesis": (
                        value
                        if hero is not None
                        and type(value) is int
                        and 0 <= value < len(hero.rows)
                        else None
                    ),
                }
            candidates.append(candidate)

    if "character" in tables and "hero" in tables:
        expected_resources = {
            (
                pair["resource_archive"]["archive_path_sha256"],
                pair["resource_archive"]["archive_sha256"],
            )
            for pair in inventory["pairs"]
            if pair["category"] == "character"
        }
        hero_rows, character_failures = _character_candidates(
            root_path,
            character_pairs,
            tables["character"],
            tables["hero"],
            expected_resources=expected_resources,
        )
    else:
        hero_rows, character_failures = [], 0
    states = Counter(candidate["item_skin_lookup"]["state"] for candidate in candidates)
    matched_indices = [
        candidate["item_row"]
        for candidate in candidates
        if candidate["item_skin_lookup"]["alternatives"]
    ]
    type_counts = (
        Counter(item.rows[index].values[type_index] for index in matched_indices)
        if item is not None
        else Counter()
    )
    hero_counts = Counter(
        candidates[index]["hero_join"]["zero_based_ordinal_hypothesis"]
        for index in matched_indices
    )
    item_lookup_errors = sum(
        dependency.state.value == "error" for dependency in item_dependencies
    )
    character_scope_incomplete = bool(
        character_failures
        or discovery["scan_errors"]
        or discovery["skipped_links"]
        or any(
            discovery["character"][field]
            for field in ("missing_resource", "missing_texture", "ambiguous")
        )
    )
    complete = (
        inventory["complete"]
        and weapon_state == "resolved"
        and init_inventory["archive_selection"]["state"] == "resolved"
        and all(
            value["state"] == "resolved"
            for value in init_inventory["selected_tables"].values()
        )
        and not character_failures
        and not item_lookup_errors
    )
    return {
        "complete": complete,
        "complete_scope": "selected-discovery-and-classification-only",
        "global_absence_established": False,
        "tables": init_inventory["selected_tables"],
        "initialization_inventory": init_inventory,
        "occurrence_inventory": inventory,
        "discovery": {
            "character_pairs": len(character_pairs),
            "character_pair_failures": character_failures,
            "scan_errors": discovery["scan_errors"],
            "skipped_links": discovery["skipped_links"],
            "weapon_pairs": len(weapon_pairs),
            "item_lookup_errors": item_lookup_errors,
            "accessory_pairs": sum(
                pair[0].name.casefold() in {"res_accessories.pak", "res_accessory.pak"}
                for pair in attachment_pairs
            ),
        },
        "weapon_selection": {
            "state": weapon_state,
            "scope": "discovered-paired-weapon-archives-only",
            "alternatives": _sorted(weapon_alternatives),
        },
        "weapon_graph": {
            "state": weapon_state,
            "nodes": len(graph.nodes) if graph is not None else 0,
            "edges": len(graph.edges) if graph is not None else 0,
            "dependencies": len(graph.dependencies) if graph is not None else 0,
            "issues": len(graph.issues) if graph is not None else 0,
            "bindings": len(extended.bindings) if extended is not None else 0,
            "dependency_states": [
                {"kind": kind, "state": state, "label": label, "count": count}
                for (kind, state, label), count in sorted(
                    Counter(
                        (dep.target_kind.value, dep.state.value, dep.label.value)
                        for dep in (graph.dependencies if graph is not None else ())
                    ).items()
                )
            ],
        },
        "item_lookup_states": dict(sorted(states.items())),
        "item_candidate_scope_state": (
            "not-attempted"
            if item is None or graph is None
            else "partial"
            if item_lookup_errors
            else "available"
        ),
        "candidate_item_rows": len(matched_indices),
        "matched_item_type_distribution": [
            {"value": value, "count": count}
            for value, count in sorted(type_counts.items())
        ],
        "hero_ordinal_hypothesis_distribution": [
            {"hero_row": value, "count": count}
            for value, count in sorted(
                hero_counts.items(), key=lambda pair: (pair[0] is None, pair[0] or 0)
            )
        ],
        "hero_candidate_scope_state": (
            "not-attempted"
            if "character" not in tables or "hero" not in tables or not character_pairs
            else "partial"
            if character_scope_incomplete
            else "available"
        ),
        "hero_candidates": hero_rows,
        "items": candidates,
        "proven_bindings": 0,
        "imports": "detached",
    }


def _index(value: object) -> bool:
    return type(value) is int and 0 <= value <= 2**53


def _opaque(value: object) -> bool:
    return _index(value) or (
        isinstance(value, str)
        and 0 < len(value) <= 256
        and all(ord(char) >= 32 for char in value)
    )


def _member_key(value: object) -> tuple[object, ...] | None:
    if not isinstance(value, dict) or not all(
        field in value for field in _MEMBER_FIELDS
    ):
        return None
    fields = tuple(value[field] for field in _MEMBER_FIELDS)
    if not all(
        isinstance(fields[index], str) and _DIGEST.fullmatch(fields[index])
        for index in (0, 1, 4)
    ) or not all(_index(fields[index]) for index in (2, 3)):
        return None
    return fields


def _finite(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _matrix(value: object, *, row_vectors: bool = False) -> Matrix:
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 4
        or any(not isinstance(row, (list, tuple)) or len(row) != 4 for row in value)
    ):
        raise ResearchError("invalid matrix dimensions")
    if not all(_finite(number) for row in value for number in row):
        raise ResearchError("invalid matrix component")
    result = tuple(tuple(float(number) for number in row) for row in value)
    if row_vectors:
        result = tuple(
            tuple(result[column][row] for column in range(4)) for row in range(4)
        )
    if any(abs(result[3][index] - IDENTITY[3][index]) > _EPSILON for index in range(4)):
        raise ResearchError("matrix is not affine")
    return result


def _distance(left: Matrix, right: Matrix) -> float:
    return math.sqrt(
        sum(
            (left[row][column] - right[row][column]) ** 2
            for row in range(4)
            for column in range(4)
        )
    )


def _norm(matrix: Matrix) -> float:
    return math.sqrt(sum(value * value for row in matrix for value in row))


def _dot(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def _cross(left: tuple[float, ...], right: tuple[float, ...]) -> tuple[float, ...]:
    return (
        left[1] * right[2] - left[2] * right[1],
        left[2] * right[0] - left[0] * right[2],
        left[0] * right[1] - left[1] * right[0],
    )


def _determinant(matrix: Matrix) -> float:
    columns = tuple(
        tuple(matrix[row][column] for row in range(3)) for column in range(3)
    )
    return _dot(columns[0], _cross(columns[1], columns[2]))


def _determinant_metrics(matrices: list[Matrix]) -> dict[str, Any]:
    values = [_determinant(matrix) for matrix in matrices]
    return {
        "minimum": _metric(min(values)),
        "maximum": _metric(max(values)),
        "negative_count": sum(value < 0 for value in values),
    }


def _rotation_scale(
    matrix: Matrix,
) -> tuple[tuple[tuple[float, ...], ...], tuple[float, ...], float, float]:
    columns = tuple(
        tuple(matrix[row][column] for row in range(3)) for column in range(3)
    )
    scale = tuple(math.sqrt(_dot(column, column)) for column in columns)
    if min(scale) <= _EPSILON:
        raise ResearchError("singular matrix")
    unit = tuple(
        tuple(value / magnitude for value in column)
        for column, magnitude in zip(columns, scale, strict=True)
    )
    determinant = _dot(columns[0], _cross(columns[1], columns[2]))
    if abs(determinant) / math.prod(scale) <= _EPSILON:
        raise ResearchError("singular matrix")
    shear = max(abs(_dot(unit[a], unit[b])) for a, b in ((0, 1), (0, 2), (1, 2)))
    # A negative determinant is kept as a separate parity result.  Flip the
    # first axis consistently before measuring the proper rotation.
    first = tuple(-value for value in unit[0]) if determinant < 0 else unit[0]
    projection = _dot(first, unit[1])
    second_raw = tuple(unit[1][i] - projection * first[i] for i in range(3))
    second_length = math.sqrt(_dot(second_raw, second_raw))
    if second_length <= _EPSILON:
        raise ResearchError("singular matrix")
    second = tuple(value / second_length for value in second_raw)
    third = _cross(first, second)
    rotation = tuple(
        tuple(column[row] for column in (first, second, third)) for row in range(3)
    )
    return rotation, scale, determinant, shear


def _angle(
    left: tuple[tuple[float, ...], ...], right: tuple[tuple[float, ...], ...]
) -> float:
    cosine = (
        sum(left[i][j] * right[i][j] for i in range(3) for j in range(3)) - 1.0
    ) / 2.0
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def _rotation_product(
    left: tuple[tuple[float, ...], ...], right: tuple[tuple[float, ...], ...]
) -> tuple[tuple[float, ...], ...]:
    return tuple(
        tuple(sum(left[i][k] * right[k][j] for k in range(3)) for j in range(3))
        for i in range(3)
    )


def _relative_rotation(
    reference: tuple[tuple[float, ...], ...], current: tuple[tuple[float, ...], ...]
) -> tuple[tuple[float, ...], ...]:
    transpose = tuple(tuple(reference[j][i] for j in range(3)) for i in range(3))
    return _rotation_product(transpose, current)


def _commutator(
    left: tuple[tuple[float, ...], ...], right: tuple[tuple[float, ...], ...]
) -> float:
    first, second = _rotation_product(left, right), _rotation_product(right, left)
    return math.sqrt(
        sum((first[i][j] - second[i][j]) ** 2 for i in range(3) for j in range(3))
    )


def _metric(value: float) -> float:
    if not math.isfinite(value):
        raise ResearchError("nonfinite metric")
    result = round(value, 12)
    return 0.0 if result == 0 else result


def _local_metrics(matrices: list[Matrix], units_per_meter: float) -> dict[str, Any]:
    reference = matrices[0]
    rotation, scale, determinant, shear = _rotation_scale(reference)
    translation = angle = scale_absolute = scale_relative = residual = 0.0
    determinants = [determinant]
    shears = [shear]
    signs = {determinant < 0}
    for matrix in matrices[1:]:
        current_rotation, current_scale, current_determinant, current_shear = (
            _rotation_scale(matrix)
        )
        translation = max(
            translation,
            math.sqrt(sum((matrix[i][3] - reference[i][3]) ** 2 for i in range(3))),
        )
        angle = max(angle, _angle(rotation, current_rotation))
        scale_absolute = max(
            scale_absolute,
            *(abs(a - b) for a, b in zip(scale, current_scale, strict=True)),
        )
        scale_relative = max(
            scale_relative,
            *(abs(a / b - 1.0) for a, b in zip(current_scale, scale, strict=True)),
        )
        residual = max(
            residual, _distance(matrix, reference) / max(1.0, _norm(reference))
        )
        determinants.append(current_determinant)
        shears.append(current_shear)
        signs.add(current_determinant < 0)
    return {
        "translation_max_source_units": _metric(translation),
        "translation_max_meters_declared_units": _metric(translation / units_per_meter),
        "angular_max_degrees": _metric(angle),
        "scale_max_absolute_delta": _metric(scale_absolute),
        "scale_max_relative_delta": _metric(scale_relative),
        "scale_min": _metric(
            min(min(_rotation_scale(matrix)[1]) for matrix in matrices)
        ),
        "scale_max": _metric(
            max(max(_rotation_scale(matrix)[1]) for matrix in matrices)
        ),
        "determinant_min": _metric(min(determinants)),
        "determinant_max": _metric(max(determinants)),
        "negative_determinant_observed": any(value < 0 for value in determinants),
        "determinant_sign_changed": len(signs) != 1,
        "shear_max": _metric(max(shears)),
        "local_relative_frobenius_max": _metric(residual),
    }


def _stable(metrics: dict[str, Any]) -> bool:
    return (
        metrics["translation_max_meters_declared_units"] <= _TRANSLATION_METERS
        and metrics["angular_max_degrees"] <= _ANGLE_DEGREES
        and metrics["scale_max_relative_delta"] <= _RELATIVE_SCALE
        and metrics["local_relative_frobenius_max"] <= _RELATIVE_MATRIX
        and metrics["shear_max"] <= _SHEAR
        and not metrics["determinant_sign_changed"]
    )


def _required(
    mapping: object, fields: tuple[str, ...], prefix: str, missing: list[str]
) -> None:
    if not isinstance(mapping, dict):
        missing.extend(f"{prefix}.{field}" for field in fields)
        return
    missing.extend(f"{prefix}.{field}" for field in fields if field not in mapping)


def _valid_convention(convention: object) -> bool:
    if not isinstance(convention, dict):
        return False
    axes = ("x", "-x", "y", "-y", "z", "-z")
    up, forward = convention.get("up_axis"), convention.get("forward_axis")
    units = convention.get("units_per_meter")
    return bool(
        convention.get("matrix_layout") == "nested-rows-4x4"
        and convention.get("vectors") in ("column-vector", "row-vector")
        and convention.get("handedness") in ("left", "right")
        and up in axes
        and forward in axes
        and up.lstrip("-") != forward.lstrip("-")
        and convention.get("coordinate_space") == "common-world"
        and _finite(units)
        and float(units) > 0
    )


def assess_capture(capture: object) -> dict[str, Any]:
    """Reduce an explicitly declared synchronized capture to candidate metrics."""
    base: dict[str, Any] = {
        "status": "incomplete",
        "binding_is_proven": False,
        "metadata_validation": "capture-declared-not-independent-proof",
    }
    if (
        not isinstance(capture, dict)
        or capture.get("schema") != CONTROLLED_SCHEMA
        or type(capture.get("version")) is not int
        or capture["version"] != 1
    ):
        return {
            **base,
            "status": "unsupported",
            "missing_fields": ["schema_or_version"],
        }
    identity = capture.get("identity")
    lifecycle = capture.get("lifecycle")
    convention = capture.get("convention")
    samples = capture.get("samples")
    missing: list[str] = []
    _required(
        identity,
        (
            "character_table_members",
            "item_table_members",
            "character_members",
            "animation_members",
            "weapon_descriptor_members",
            "weapon_model_members",
            "character_row",
            "item_row",
            "loadout",
            "socket_ordinal",
            "model_record_index",
            "actor_instance",
            "actor_generation",
            "attachment_instance",
            "attachment_generation",
        ),
        "identity",
        missing,
    )
    _required(
        lifecycle,
        (
            "actor_create",
            "actor_resolve",
            "actor_destroy",
            "attachment_create",
            "attachment_resolve",
            "attachment_destroy",
            "resolved_character_table_member",
            "resolved_item_table_member",
            "resolved_character_member",
            "resolved_animation_member",
            "resolved_weapon_descriptor_member",
            "resolved_weapon_model_member",
        ),
        "lifecycle",
        missing,
    )
    _required(
        convention,
        (
            "matrix_layout",
            "vectors",
            "handedness",
            "up_axis",
            "forward_axis",
            "units_per_meter",
            "coordinate_space",
        ),
        "convention",
        missing,
    )
    if "capture_id" not in capture:
        missing.append("capture_id")
    if not isinstance(samples, list) or not samples:
        missing.append("samples")
    elif len(samples) > _MAX_SAMPLES:
        return {**base, "status": "invalid", "invalid_fields": ["samples.limit"]}
    else:
        for index, sample in enumerate(samples):
            _required(
                sample,
                (
                    "sequence",
                    "actor_instance",
                    "actor_generation",
                    "attachment_instance",
                    "attachment_generation",
                    "socket_ordinal",
                    "clip_index",
                    "phase",
                    "pose",
                    "state_id",
                    "actor_world",
                    "bone_world",
                    "attachment_world",
                    "model_pivot",
                    "attachment_space",
                    "state_offset",
                    "state_offset_space",
                ),
                f"samples[{index}]",
                missing,
            )
    if missing:
        return {**base, "missing_fields": sorted(set(missing))}
    assert isinstance(identity, dict) and isinstance(lifecycle, dict)
    assert isinstance(convention, dict) and isinstance(samples, list)

    invalid: list[str] = []
    ambiguous: list[str] = []
    member_names = (
        "character_table_members",
        "item_table_members",
        "character_members",
        "animation_members",
        "weapon_descriptor_members",
        "weapon_model_members",
    )
    selected: dict[str, tuple[object, ...]] = {}
    for field in member_names:
        options = identity[field]
        if not isinstance(options, list) or not options:
            invalid.append(f"identity.{field}")
        elif len(options) != 1:
            ambiguous.append(f"identity.{field}")
        elif (key := _member_key(options[0])) is None:
            invalid.append(f"identity.{field}[0]")
        else:
            selected[field] = key
    if ambiguous:
        return {
            **base,
            "status": "identity-ambiguous",
            "ambiguous_fields": sorted(ambiguous),
        }
    for field in (
        "character_row",
        "item_row",
        "socket_ordinal",
        "model_record_index",
        "actor_generation",
        "attachment_generation",
    ):
        if not _index(identity[field]):
            invalid.append(f"identity.{field}")
    for field in ("loadout", "actor_instance", "attachment_instance"):
        if not _opaque(identity[field]):
            invalid.append(f"identity.{field}")
    if not _opaque(capture["capture_id"]):
        invalid.append("capture_id")
    for field in (
        "actor_create",
        "actor_resolve",
        "actor_destroy",
        "attachment_create",
        "attachment_resolve",
        "attachment_destroy",
    ):
        if not _index(lifecycle[field]):
            invalid.append(f"lifecycle.{field}")
    for source, target in (
        ("character_table_members", "resolved_character_table_member"),
        ("item_table_members", "resolved_item_table_member"),
        ("character_members", "resolved_character_member"),
        ("animation_members", "resolved_animation_member"),
        ("weapon_descriptor_members", "resolved_weapon_descriptor_member"),
        ("weapon_model_members", "resolved_weapon_model_member"),
    ):
        if source not in selected or _member_key(lifecycle[target]) != selected[source]:
            invalid.append(f"lifecycle.{target}")
    if not _valid_convention(convention):
        invalid.append("convention")
    if invalid:
        return {**base, "status": "invalid", "invalid_fields": sorted(set(invalid))}
    if not (
        lifecycle["actor_create"]
        <= lifecycle["actor_resolve"]
        < lifecycle["actor_destroy"]
        and lifecycle["actor_create"]
        <= lifecycle["attachment_create"]
        <= lifecycle["attachment_resolve"]
        < lifecycle["attachment_destroy"]
        <= lifecycle["actor_destroy"]
    ):
        return {**base, "status": "invalid", "invalid_fields": ["lifecycle.order"]}

    row_vectors = convention["vectors"] == "row-vector"
    units = float(convention["units_per_meter"])
    raw_locals: list[Matrix] = []
    normalized_locals: list[Matrix] = []
    bone_actor_rotations = []
    bone_actor_shear = []
    pivots: list[Matrix] = []
    offsets: list[Matrix] = []
    actors: list[Matrix] = []
    bones: list[Matrix] = []
    attachments: list[Matrix] = []
    worlds: list[tuple[Matrix, Matrix, Matrix, Matrix, str]] = []
    phases = []
    states = set()
    sequences: list[int] = []
    actor_residual = 0.0
    actor_residual_absolute = 0.0
    try:
        for index, sample in enumerate(samples):
            if (
                not _index(sample["sequence"])
                or not lifecycle["actor_resolve"]
                < sample["sequence"]
                < lifecycle["actor_destroy"]
                or not lifecycle["attachment_resolve"]
                < sample["sequence"]
                < lifecycle["attachment_destroy"]
                or sample["actor_instance"] != identity["actor_instance"]
                or not _index(sample["actor_generation"])
                or sample["actor_generation"] != identity["actor_generation"]
                or sample["attachment_instance"] != identity["attachment_instance"]
                or not _index(sample["attachment_generation"])
                or sample["attachment_generation"] != identity["attachment_generation"]
                or not _index(sample["socket_ordinal"])
                or sample["socket_ordinal"] != identity["socket_ordinal"]
                or not _index(sample["clip_index"])
                or not _finite(sample["phase"])
                or float(sample["phase"]) < 0
                or sample["pose"] not in ("rest-like", "motion")
                or not _opaque(sample["state_id"])
                or sample["attachment_space"] not in ("instance", "model-record")
                or sample["state_offset_space"] != "bone-local"
            ):
                raise ResearchError(f"samples[{index}].identity_or_phase")
            sequences.append(sample["sequence"])
            actor = _matrix(sample["actor_world"], row_vectors=row_vectors)
            bone = _matrix(sample["bone_world"], row_vectors=row_vectors)
            attachment = _matrix(sample["attachment_world"], row_vectors=row_vectors)
            pivot = _matrix(sample["model_pivot"], row_vectors=row_vectors)
            offset = _matrix(sample["state_offset"], row_vectors=row_vectors)
            # Validate the pivot even when an instance-space observation does not apply it.
            pivot_inverse = inverse(pivot)
            actor_inverse = inverse(actor)
            instance_world = (
                multiply(attachment, pivot_inverse)
                if sample["attachment_space"] == "model-record"
                else attachment
            )
            local = multiply(inverse(bone), instance_world)
            normalized = multiply(inverse(offset), local)
            actor_bone = multiply(actor_inverse, bone)
            actor_attachment = multiply(actor_inverse, instance_world)
            actor_local = multiply(inverse(actor_bone), actor_attachment)
            factorization_error = _distance(local, actor_local)
            actor_residual_absolute = max(actor_residual_absolute, factorization_error)
            actor_residual = max(
                actor_residual, factorization_error / max(1.0, _norm(local))
            )
            rotation, _scale, _determinant, shear = _rotation_scale(actor_bone)
            _rotation_scale(normalized)
            raw_locals.append(local)
            normalized_locals.append(normalized)
            bone_actor_rotations.append(rotation)
            bone_actor_shear.append(shear)
            pivots.append(pivot)
            offsets.append(offset)
            actors.append(actor)
            bones.append(bone)
            attachments.append(attachment)
            worlds.append((bone, attachment, pivot, offset, sample["attachment_space"]))
            phases.append(sample["pose"])
            states.add((type(sample["state_id"]).__name__, sample["state_id"]))
        if sequences != sorted(set(sequences)):
            raise ResearchError("samples.sequence_order")
        raw_metrics = _local_metrics(raw_locals, units)
        normalized_metrics = _local_metrics(normalized_locals, units)
        reconstruction = reconstruction_absolute = 0.0
        reference = normalized_locals[0]
        for bone, attachment, pivot, offset, space in worlds:
            predicted = multiply(multiply(bone, offset), reference)
            if space == "model-record":
                predicted = multiply(predicted, pivot)
            reconstruction_error = _distance(predicted, attachment)
            reconstruction_absolute = max(reconstruction_absolute, reconstruction_error)
            reconstruction = max(
                reconstruction, reconstruction_error / max(1.0, _norm(attachment))
            )
        pivot_variation = max(_distance(pivot, pivots[0]) for pivot in pivots)
        offset_variation = max(_distance(offset, offsets[0]) for offset in offsets)
        rest_indices = [i for i, phase in enumerate(phases) if phase == "rest-like"]
        motion_indices = [i for i, phase in enumerate(phases) if phase == "motion"]
        max_angle = commutator = 0.0
        if rest_indices:
            rest_rotation = bone_actor_rotations[rest_indices[0]]
            relative = [
                _relative_rotation(rest_rotation, bone_actor_rotations[index])
                for index in motion_indices
            ]
            max_angle = max(
                (
                    _angle(rest_rotation, bone_actor_rotations[index])
                    for index in motion_indices
                ),
                default=0.0,
            )
            commutator = max(
                (
                    _commutator(left, right)
                    for i, left in enumerate(relative)
                    for right in relative[i + 1 :]
                ),
                default=0.0,
            )
        motion_sufficient = (
            bool(rest_indices)
            and len(motion_indices) >= 2
            and max_angle >= _LARGE_MOTION_DEGREES
            and commutator >= _NONCOMMUTING
            and max(bone_actor_shear) <= _SHEAR
        )
        stable = (
            _stable(normalized_metrics)
            and reconstruction <= _RELATIVE_MATRIX
            and actor_residual <= _RELATIVE_MATRIX
            and pivot_variation <= _RELATIVE_MATRIX
        )
        status = (
            "unstable"
            if not stable
            else "stable-candidate"
            if motion_sufficient
            else "motion-insufficient"
        )
        return {
            **base,
            "status": status,
            "samples": len(samples),
            "state_count": len(states),
            "clip_count": len({sample["clip_index"] for sample in samples}),
            "rest_like_samples": len(rest_indices),
            "motion_samples": len(motion_indices),
            "motion_sufficient": motion_sufficient,
            "motion_max_degrees": _metric(max_angle),
            "motion_commutator_max": _metric(commutator),
            "actor_relative_bone_shear_max": _metric(max(bone_actor_shear)),
            "raw_inverse_bone_attachment": raw_metrics,
            "state_offset_normalized": normalized_metrics,
            "raw_local_stable": _stable(raw_metrics),
            "model_pivot_variation_frobenius": _metric(pivot_variation),
            "state_offset_variation_frobenius": _metric(offset_variation),
            "component_determinants": {
                "actor_world": _determinant_metrics(actors),
                "bone_world": _determinant_metrics(bones),
                "attachment_world": _determinant_metrics(attachments),
                "model_pivot": _determinant_metrics(pivots),
                "state_offset": _determinant_metrics(offsets),
            },
            "actor_factorization_absolute_residual_max": _metric(
                actor_residual_absolute
            ),
            "actor_factorization_relative_residual_max": _metric(actor_residual),
            "world_reconstruction_absolute_residual_max": _metric(
                reconstruction_absolute
            ),
            "world_reconstruction_relative_residual_max": _metric(reconstruction),
            "reflection_requires_review": normalized_metrics[
                "negative_determinant_observed"
            ],
        }
    except OracleError:
        return {
            **base,
            "status": "invalid",
            "invalid_fields": ["matrix.singular_or_ill_conditioned"],
        }
    except ResearchError as error:
        reason = str(error)
        codes = {
            "invalid matrix dimensions": "matrix.dimensions",
            "invalid matrix component": "matrix.nonfinite_or_nonnumeric",
            "matrix is not affine": "matrix.non_affine",
            "singular matrix": "matrix.singular_or_ill_conditioned",
            "nonfinite metric": "metric.nonfinite",
            "samples.sequence_order": "samples.sequence_order",
        }
        code = codes.get(reason)
        if code is None and re.fullmatch(
            r"samples\[[0-9]+\]\.identity_or_phase", reason
        ):
            code = reason
        return {
            **base,
            "status": "invalid",
            "invalid_fields": [code or "sample.invalid"],
        }
    except (OverflowError, TypeError, ValueError):
        return {**base, "status": "invalid", "invalid_fields": ["sample.invalid"]}


def match_capture_to_corpus(capture: object, corpus: dict[str, Any]) -> dict[str, Any]:
    """Compare full occurrence identities, retaining unresolved table semantics."""
    result: dict[str, Any] = {
        "status": "unavailable",
        "scope": "selected-candidates-only",
        "item_character_relationship": "unknown",
        "binding_is_proven": False,
    }
    if not isinstance(capture, dict) or not isinstance(capture.get("identity"), dict):
        return result
    identity = capture["identity"]
    keys: dict[str, tuple[object, ...]] = {}
    for field in (
        "character_table_members",
        "item_table_members",
        "character_members",
        "animation_members",
        "weapon_descriptor_members",
        "weapon_model_members",
    ):
        values = identity.get(field)
        if not isinstance(values, list) or not values:
            return result
        if len(values) != 1:
            return {**result, "status": "identity-ambiguous"}
        key = _member_key(values[0])
        if key is None:
            return result
        keys[field] = key
    row_index = identity.get("item_row")
    if not _index(row_index) or row_index >= len(corpus["items"]):
        return result
    character_row = identity.get("character_row")
    if not _index(character_row):
        return result
    table_match = keys["item_table_members"] == _member_key(
        corpus["tables"]["item"]["member"]
    ) and keys["character_table_members"] == _member_key(
        corpus["tables"]["character"]["member"]
    )
    item = corpus["items"][row_index]
    alternatives = item["item_skin_lookup"]["alternatives"]
    descriptors = [
        alternative
        for alternative in alternatives
        if _member_key(alternative["member"]) == keys["weapon_descriptor_members"]
    ]
    model_matches = []
    for alternative in descriptors:
        for dependency in alternative["dependencies"]:
            if dependency["target_kind"] == "model":
                model_matches.extend(
                    (dependency["state"], locator)
                    for locator in dependency["alternatives"]
                    if _member_key(locator) == keys["weapon_model_members"]
                )
    character_matches = set()
    for hero in corpus["hero_candidates"]:
        for character in hero["characters"]:
            if character["character_row"] != character_row:
                continue
            for package in character["package_alternatives"]:
                descriptors_in_package = {
                    _member_key(value["member"]) for value in package["descriptors"]
                }
                animations_in_package = {
                    _member_key(value["member"]) for value in package["animations"]
                }
                if (
                    keys["character_members"] in descriptors_in_package
                    and keys["animation_members"] in animations_in_package
                ):
                    character_matches.add(
                        (hero["hero_row"], character["character_row"])
                    )
    matched = bool(table_match and descriptors and model_matches and character_matches)
    return {
        **result,
        "status": (
            "candidate-match"
            if matched
            else "unresolved-incomplete-selected-scope"
            if not corpus.get("complete", False)
            else "no-candidate-match"
        ),
        "table_occurrences_match": table_match,
        "item_descriptor_lookup_state": item["item_skin_lookup"]["state"],
        "matching_descriptor_occurrences": len(descriptors),
        "matching_model_occurrences": len(model_matches),
        "model_lookup_states": sorted({state for state, _ in model_matches}),
        "matching_hero_character_alternatives": len(character_matches),
        "item_character_relationship": "hero-value-encoding-unverified",
        "character_animation_relationship": "same-package-name-candidate-only",
    }


def _selected_member(identity: object, field: str) -> tuple[object, ...] | None:
    if not isinstance(identity, dict):
        return None
    alternatives = identity.get(field)
    if not isinstance(alternatives, list) or len(alternatives) != 1:
        return None
    return _member_key(alternatives[0])


def _control_valid(candidate: dict[str, Any], control: object) -> bool:
    if (
        not isinstance(control, dict)
        or control.get("schema") != CONTROL_SCHEMA
        or type(control.get("version")) is not int
        or control["version"] != 1
        or not _opaque(control.get("capture_id"))
        or control.get("capture_id") == candidate.get("capture_id")
    ):
        return False
    candidate_identity = candidate.get("identity")
    control_identity = control.get("identity")
    lifecycle = control.get("lifecycle")
    slot = control.get("slot_observation")
    if not all(
        isinstance(value, dict)
        for value in (candidate_identity, control_identity, lifecycle, slot)
    ):
        return False
    character = _selected_member(candidate_identity, "character_members")
    animation = _selected_member(candidate_identity, "animation_members")
    character_table = _selected_member(candidate_identity, "character_table_members")
    item_table = _selected_member(candidate_identity, "item_table_members")
    if (
        character is None
        or animation is None
        or character_table is None
        or item_table is None
        or _selected_member(control_identity, "character_members") != character
        or _selected_member(control_identity, "animation_members") != animation
        or _selected_member(control_identity, "character_table_members")
        != character_table
        or _selected_member(control_identity, "item_table_members") != item_table
        or _member_key(lifecycle.get("resolved_character_member")) != character
        or _member_key(lifecycle.get("resolved_animation_member")) != animation
        or _member_key(lifecycle.get("resolved_character_table_member"))
        != character_table
        or _member_key(lifecycle.get("resolved_item_table_member")) != item_table
        or not _index(control_identity.get("character_row"))
        or control_identity.get("character_row")
        != candidate_identity.get("character_row")
        or not _index(control_identity.get("socket_ordinal"))
        or control_identity.get("socket_ordinal")
        != candidate_identity.get("socket_ordinal")
        or not _opaque(control_identity.get("actor_instance"))
        or not _index(control_identity.get("actor_generation"))
        or not _opaque(control_identity.get("loadout"))
        or control_identity.get("loadout") == candidate_identity.get("loadout")
        or not _valid_convention(control.get("convention"))
    ):
        return False
    create, resolve, destroy = (
        lifecycle.get("actor_create"),
        lifecycle.get("actor_resolve"),
        lifecycle.get("actor_destroy"),
    )
    samples = slot.get("samples")
    if (
        not all(_index(value) for value in (create, resolve, destroy))
        or not create <= resolve < destroy
        or slot.get("coverage") != "complete"
        or not isinstance(samples, list)
        or not samples
        or len(samples) > _MAX_SAMPLES
    ):
        return False
    state = slot.get("state")
    if state not in ("empty", "occupied"):
        return False
    sequences = []
    try:
        for sample in samples:
            if not isinstance(sample, dict):
                return False
            sequence = sample.get("sequence")
            phase = sample.get("phase")
            if (
                not _index(sequence)
                or not resolve < sequence < destroy
                or sample.get("actor_instance") != control_identity["actor_instance"]
                or not _index(sample.get("actor_generation"))
                or sample["actor_generation"] != control_identity["actor_generation"]
                or not _index(sample.get("socket_ordinal"))
                or sample["socket_ordinal"] != control_identity["socket_ordinal"]
                or not _index(sample.get("clip_index"))
                or not _finite(phase)
                or float(phase) < 0
                or sample.get("pose") not in ("rest-like", "motion")
                or not _opaque(sample.get("state_id"))
                or sample.get("state") != state
            ):
                return False
            row_vectors = control["convention"]["vectors"] == "row-vector"
            inverse(_matrix(sample.get("actor_world"), row_vectors=row_vectors))
            bone = _matrix(sample.get("bone_world"), row_vectors=row_vectors)
            inverse(bone)
            if state == "empty":
                if (
                    sample.get("absence_observed") is not True
                    or "attachment_instance" not in sample
                    or sample["attachment_instance"] is not None
                    or "attachment_generation" not in sample
                    or sample["attachment_generation"] is not None
                ):
                    return False
            else:
                if (
                    sample.get("candidate_instance_absence_observed") is not True
                    or sample.get("attachment_instance")
                    != slot.get("attachment_instance")
                    or not _index(sample.get("attachment_generation"))
                    or sample["attachment_generation"]
                    != slot.get("attachment_generation")
                    or sample.get("attachment_space")
                    not in ("instance", "model-record")
                    or sample.get("state_offset_space") != "bone-local"
                ):
                    return False
                attachment = _matrix(
                    sample.get("attachment_world"), row_vectors=row_vectors
                )
                pivot = _matrix(sample.get("model_pivot"), row_vectors=row_vectors)
                offset = _matrix(sample.get("state_offset"), row_vectors=row_vectors)
                pivot_inverse, offset_inverse = inverse(pivot), inverse(offset)
                if sample["attachment_space"] == "model-record":
                    attachment = multiply(attachment, pivot_inverse)
                _rotation_scale(
                    multiply(offset_inverse, multiply(inverse(bone), attachment))
                )
            sequences.append(sequence)
    except (ResearchError, OracleError, OverflowError, TypeError, ValueError):
        return False
    if sequences != sorted(set(sequences)):
        return False
    if slot.get("state") == "empty":
        return (
            "item_row" in control_identity
            and control_identity["item_row"] is None
            and slot.get("absence_observed") is True
            and slot.get("weapon_descriptor_members") == []
            and slot.get("weapon_model_members") == []
        )
    if slot.get("state") != "occupied":
        return False
    descriptor = _selected_member(slot, "weapon_descriptor_members")
    model = _selected_member(slot, "weapon_model_members")
    candidate_descriptor = _selected_member(
        candidate_identity, "weapon_descriptor_members"
    )
    candidate_model = _selected_member(candidate_identity, "weapon_model_members")
    attach_create, attach_resolve, attach_destroy = (
        slot.get("attachment_create"),
        slot.get("attachment_resolve"),
        slot.get("attachment_destroy"),
    )
    return bool(
        _index(control_identity.get("item_row"))
        and control_identity["item_row"] != candidate_identity.get("item_row")
        and descriptor is not None
        and model is not None
        and descriptor != candidate_descriptor
        and model != candidate_model
        and slot.get("candidate_instance_absence_observed") is True
        and _opaque(slot.get("attachment_instance"))
        and _index(slot.get("attachment_generation"))
        and all(
            _index(value) for value in (attach_create, attach_resolve, attach_destroy)
        )
        and create
        <= attach_create
        <= attach_resolve
        < sequences[0]
        <= sequences[-1]
        < attach_destroy
        <= destroy
        and _member_key(slot.get("resolved_weapon_descriptor_member")) == descriptor
        and _member_key(slot.get("resolved_weapon_model_member")) == model
    )


def assess_controls(
    candidate: object, control: object, second: object
) -> dict[str, Any]:
    """Check declared negative/alternate and independent second-run conditions."""
    candidate_result = assess_capture(candidate)
    second_result = assess_capture(second)
    control_valid = isinstance(candidate, dict) and _control_valid(candidate, control)
    independent = False
    different_subject = False
    if isinstance(candidate, dict) and isinstance(second, dict):
        first_id, second_id = candidate.get("capture_id"), second.get("capture_id")
        control_id = control.get("capture_id") if isinstance(control, dict) else None
        independent = (
            _opaque(first_id)
            and _opaque(second_id)
            and _opaque(control_id)
            and len(
                {
                    (type(value).__name__, value)
                    for value in (first_id, second_id, control_id)
                }
            )
            == 3
        )
        first_identity, second_identity = (
            candidate.get("identity"),
            second.get("identity"),
        )
        first_character = _selected_member(first_identity, "character_members")
        second_character = _selected_member(second_identity, "character_members")
        if (
            isinstance(first_identity, dict)
            and isinstance(second_identity, dict)
            and first_character is not None
            and second_character is not None
        ):
            different_subject = (
                first_character != second_character
                or first_identity.get("loadout") != second_identity.get("loadout")
            )
    sufficient = (
        candidate_result["status"] == "stable-candidate"
        and second_result["status"] == "stable-candidate"
        and control_valid
        and independent
        and different_subject
    )
    return {
        "candidate_status": candidate_result["status"],
        "control": "declared-eligible" if control_valid else "missing-or-invalid",
        "second_status": second_result["status"],
        "independent_captures": independent,
        "different_character_or_loadout": different_subject,
        "declared_controls_sufficient": sufficient,
        "binding_is_proven": False,
        "qualification": "declarations-and-math-only; provenance-and-game-validation-required",
    }


def summarize_animation_capture(capture: object) -> dict[str, Any]:
    """Summarize v2 animation probes without serializing their source values."""
    if (
        not isinstance(capture, dict)
        or capture.get("schema") != ANIMATION_SCHEMA
        or type(capture.get("version")) is not int
        or capture["version"] != 2
        or type(capture.get("selected")) is not bool
    ):
        raise ResearchError("unsupported animation trace")
    selection_filter = capture.get("filter")
    counts = capture.get("counts")
    if not isinstance(selection_filter, dict) or not isinstance(counts, dict):
        raise ResearchError("invalid animation trace")
    scope = selection_filter.get("scope")
    if scope not in ("actor", "resource"):
        raise ResearchError("invalid animation trace")
    arrays = {}
    clips = set()
    for field, limit in (("controller", 256), ("queue", 64), ("evaluation", 64)):
        samples = capture.get(field)
        if (
            not isinstance(samples, list)
            or len(samples) > limit
            or any(not isinstance(sample, dict) for sample in samples)
        ):
            raise ResearchError("invalid animation trace")
        arrays[field] = len(samples)
        if field != "controller":
            for sample in samples:
                clip = sample.get("clip")
                if not _index(clip) or clip >= 4096:
                    raise ResearchError("invalid animation trace")
                clips.add(clip)
    pose_outputs = counts.get("pose_outputs")
    if not _index(pose_outputs):
        raise ResearchError("invalid animation trace")
    allowed_stops = {
        "none",
        "invalid_mapping",
        "identity_changed",
        "invalid_value",
        "concurrent_actor",
        "concurrent_shared_ba",
        "reentrant",
        "two_transitions",
        "shutdown",
    }
    stop = capture.get("stop_reason")
    if stop not in allowed_stops:
        raise ResearchError("invalid animation trace")
    return {
        "kind": "animation-v2",
        "label": "observed",
        "metadata_validation": "schema-summary-only-route-and-provenance-not-revalidated",
        "scope": scope,
        "selected": capture["selected"],
        "stop_reason": stop,
        "sample_counts": arrays,
        "distinct_clip_indices": len(clips),
        "pose_output_call_count": pose_outputs,
        "matrix_contents_recorded": False,
        "attachment_identity_recorded": False,
        "residual_metrics": None,
        "missing_fields": sorted(_ANIMATION_MISSING),
        "binding_is_proven": False,
    }


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ResearchError("duplicate trace field")
        result[key] = value
    return result


def _read_trace(path: str | Path) -> tuple[object, str]:
    source = Path(os.path.abspath(path))
    before = source.lstat()
    if (
        _root_has_link(source)
        or not stat.S_ISREG(before.st_mode)
        or before.st_size > _MAX_TRACE_BYTES
    ):
        raise ResearchError("invalid trace source")
    with source.open("rb") as stream:
        data = stream.read(_MAX_TRACE_BYTES + 1)
        after = os.fstat(stream.fileno())
    if len(data) > _MAX_TRACE_BYTES or (
        before.st_dev,
        before.st_ino,
        before.st_size,
        before.st_mtime_ns,
    ) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise ResearchError("trace changed while reading")
    try:
        capture = json.loads(
            data,
            object_pairs_hook=_unique_pairs,
            parse_constant=lambda _value: (_ for _ in ()).throw(
                ResearchError("nonfinite trace")
            ),
        )
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ResearchError("invalid trace JSON") from error
    return capture, hashlib.sha256(data).hexdigest()


def summarize_trace(
    capture: object, digest: str, corpus: dict[str, Any]
) -> dict[str, Any]:
    if isinstance(capture, dict) and capture.get("schema") == ANIMATION_SCHEMA:
        result = summarize_animation_capture(capture)
    elif isinstance(capture, dict) and capture.get("schema") == CONTROLLED_SCHEMA:
        if capture.get("origin") != "synthetic":
            raise ResearchError("matrix-bearing trace must be synthetic")
        result = {
            "kind": "controlled-observation-v1",
            "label": "capture-declared",
            "assessment": assess_capture(capture),
            "corpus_candidate_match": match_capture_to_corpus(capture, corpus),
        }
    else:
        raise ResearchError("unsupported trace schema")
    return {"capture_sha256": digest, **result}


def build_report(
    root: str | Path,
    *,
    traces: tuple[str | Path, ...] = (),
    candidate: str | Path | None = None,
    control: str | Path | None = None,
    second: str | Path | None = None,
) -> dict[str, Any]:
    if any(value is not None for value in (candidate, control, second)) and not all(
        value is not None for value in (candidate, control, second)
    ):
        raise ResearchError("all controlled observations are required")
    corpus = build_corpus_report(root)
    captured = [_read_trace(path) for path in traces]
    observations = []
    controlled: dict[str, Any] | None = None
    if candidate is not None and control is not None and second is not None:
        first_doc, first_hash = _read_trace(candidate)
        control_doc, _control_hash = _read_trace(control)
        second_doc, second_hash = _read_trace(second)
        if any(
            not isinstance(document, dict) or document.get("origin") != "synthetic"
            for document in (first_doc, control_doc, second_doc)
        ):
            raise ResearchError("matrix-bearing traces must be synthetic")
        controlled = assess_controls(first_doc, control_doc, second_doc)
        controlled["candidate_corpus_match"] = match_capture_to_corpus(
            first_doc, corpus
        )
        controlled["second_corpus_match"] = match_capture_to_corpus(second_doc, corpus)
        observations.extend(((first_doc, first_hash), (second_doc, second_hash)))
    summaries = _sorted(
        [
            summarize_trace(document, digest, corpus)
            for document, digest in (*captured, *observations)
        ]
    )
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "complete": corpus["complete"],
        "complete_scope": "selected-discovery-and-classification-only",
        "corpus": corpus,
        "traces": summaries,
        "controls": controlled
        if controlled is not None
        else {
            "status": "not-provided",
            "binding_is_proven": False,
        },
        "proven_bindings": 0,
        "runtime_evidence_status": "unproven",
        "imports": "detached",
    }


class _InvalidArguments(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, _message: str) -> NoReturn:
        raise _InvalidArguments


def _emit(value: object) -> None:
    text = (
        json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False)
        + "\n"
    )
    if hasattr(sys.stdout, "buffer"):
        sys.stdout.buffer.write(text.encode("ascii"))
    else:
        sys.stdout.write(text)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(
        prog="attachment_binding_report",
        description="Read-only, path-redacted attachment candidate and residual report.",
        add_help=False,
    )
    parser.add_argument("root", nargs="?", help="Owned packed-resource corpus root")
    parser.add_argument(
        "--trace",
        action="append",
        default=[],
        help="Animation v2 or synthetic observation (repeatable)",
    )
    parser.add_argument("--candidate", help="Synthetic equipped observation")
    parser.add_argument(
        "--control", help="Synthetic empty or alternate-loadout control"
    )
    parser.add_argument("--second", help="Synthetic independent second observation")
    parser.add_argument("-h", "--help", action="store_true")
    try:
        options = parser.parse_args(argv)
        if options.help:
            print(parser.format_help(), file=sys.stderr, end="")
            _emit({"schema": SCHEMA, "version": VERSION, "status": "help"})
            return 0
        if not options.root:
            raise ResearchError("missing root")
        report = build_report(
            options.root,
            traces=tuple(options.trace),
            candidate=options.candidate,
            control=options.control,
            second=options.second,
        )
        _emit(report)
        if not report["complete"]:
            print("Corpus classification is incomplete.", file=sys.stderr)
            return 2
        return 0
    except Exception:  # noqa: BLE001
        print("Invalid or incomplete attachment research request.", file=sys.stderr)
        _emit({"schema": SCHEMA, "version": VERSION, "status": "invalid"})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
