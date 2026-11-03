"""Read-only character corpus reporting and attachment occurrence inventory.

The aggregate report contains no package, member, or bone names; its payload
hashes appear only inside domain-separated multiset fingerprints. The separate
attachment inventory exposes redacted occurrence locators and name hashes.
Unexpected failures are classified without publishing their exception text.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import stat
from collections import Counter
from collections.abc import Iterable
from itertools import pairwise
from pathlib import Path
from typing import Any

from .animation import (
    CHARACTER_BA_FORMAT_PROFILE,
    CHARACTER_HIERARCHY_PROFILE,
    CharacterAnimation,
    parse_character_ba,
)
from .attachment_graph import (
    ArchiveIdentity,
    AttachmentGraph,
    archive_locator,
    build_attachment_graph,
    fingerprint_text,
    inventory_attachment_graph,
)
from .character import (
    CHARACTER_PROFILE,
    CharacterCandidate,
    CharacterDescriptorOutcome,
    CharacterPackagePair,
    _is_optional_environment_texture,
    inventory_character_package_detailed,
    load_character_candidate,
)
from .errors import (
    BA_INVERSE_BIND_PROFILE,
    BA_TRAILING_DATA,
    BM_INVALID_MESH_RECORD,
    BM_UNSUPPORTED_HEADER,
    BM_WEIGHTS_WITHOUT_BONE_INDICES,
    CHARACTER_NON_MARKER_2,
    SKIN_PARSE,
    N3FormatError,
)
from .forensics import FORENSIC_FORMAT_PROFILE, inspect_binary
from .model import BM_FORMAT_PROFILE, ModelFile
from .package import PACKAGE_FORMAT_PROFILE, PackageFile, parse_pak
from .resource_package import STATIC_RESOURCE_PROFILE, inventory_static_resources
from .skin import SKIN_FORMAT_PROFILE

REPORT_SCHEMA = "n3.character-corpus-report"
SNAPSHOT_SCHEMA = "n3.character-corpus-snapshot"
COMPARISON_SCHEMA = "n3.character-corpus-comparison"
SCHEMA_VERSION = 1
ATTACHMENT_INVENTORY_SCHEMA = "n3.attachment-occurrence-inventory"
ATTACHMENT_INVENTORY_VERSION = 1

DESCRIPTOR_STATUSES = (
    "candidate",
    "skin-parse",
    "model-unresolved",
    "model-not-bm",
    "model-lookup-error",
    "dependency-lookup-error",
)
LOOKUP_STATUSES = ("not-attempted", "resolved", "missing", "ambiguous", "error")
LINKAGES = (
    "exact-model-stem",
    "stripped-numeric-model-stem",
    "ambiguous-exact-model-stem",
    "ambiguous-stripped-numeric-model-stem",
    "missing",
)
RESOLVED_LINKAGES = frozenset(LINKAGES[:2])
BA_REJECTIONS = (BA_TRAILING_DATA, BA_INVERSE_BIND_PROFILE, "unclassified")
GATE_REJECTIONS = (
    BA_TRAILING_DATA,
    BA_INVERSE_BIND_PROFILE,
    BM_UNSUPPORTED_HEADER,
    BM_INVALID_MESH_RECORD,
    BM_WEIGHTS_WITHOUT_BONE_INDICES,
    CHARACTER_NON_MARKER_2,
    "unclassified",
)
DIAGNOSTICS = ("none", SKIN_PARSE, *GATE_REJECTIONS)
PAIR_FAILURES = (
    "resource-io",
    "resource-format",
    "resource-unclassified",
    "texture-io",
    "texture-format",
    "texture-unclassified",
    "inventory-unclassified",
)
MEMBER_KINDS = ("skin", "bm", "ba", "bin", "other", "texture")
ERROR_KINDS = (
    "character-pairs",
    "character-descriptors",
    "animation-members",
    "candidate-gates",
    "companion-members",
    "attachment-pairs",
    "attachment-descriptors",
    "attachment-inventory",
)
ROW_FIELDS = (
    "status",
    "lookup",
    "diagnostic",
    "linkage",
    "required_missing",
    "optional_missing",
    "texture_ambiguous",
    "gate",
)
_HASH_RE = re.compile(r"[0-9a-f]{64}\Z")
_MAX_PACKAGE_BYTES = 128 * 1024 * 1024
_MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024
_MAX_COUNT = (1 << 63) - 1
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_PROFILE_PATTERNS = {
    "package": re.compile(r"n3\.pak\.read-v[1-9][0-9]{0,3}\Z"),
    "descriptor": re.compile(r"n3\.skin\.dependencies-v[1-9][0-9]{0,3}\Z"),
    "character": re.compile(r"n3\.character\.inventory-v[1-9][0-9]{0,3}\Z"),
    "animation": re.compile(r"n3\.ba\.character-v[1-9][0-9]{0,3}\Z"),
    "hierarchy": re.compile(r"bind-composition-v[1-9][0-9]{0,3}\Z"),
    "model": re.compile(r"n3\.bm\.read-v[1-9][0-9]{0,3}\Z"),
    "static_resource": re.compile(r"n3\.resource-package\.static-v[1-9][0-9]{0,3}\Z"),
    "opaque_companion": re.compile(r"n3\.binary\.forensic-v[1-9][0-9]{0,3}\Z"),
}


class CorpusReportError(ValueError):
    """A report or snapshot is invalid, incomplete, or unsupported."""


def _buckets(names: Iterable[str]) -> dict[str, int]:
    return {name: 0 for name in names}


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def multiset_fingerprint(records: Iterable[Any]) -> str:
    """Hash a sorted, length-delimited multiset, preserving multiplicity."""
    digest = hashlib.sha256(b"n3.character-corpus.multiset-v1\0")
    for record in sorted(_canonical(value).encode("ascii") for value in records):
        digest.update(len(record).to_bytes(8, "big"))
        digest.update(record)
    return digest.hexdigest()


_EMPTY_FINGERPRINT = multiset_fingerprint(())


def _pair_counts() -> dict[str, int]:
    return {
        "families": 0,
        "paired": 0,
        "missing_resource": 0,
        "missing_texture": 0,
        "ambiguous": 0,
        "resource_archives": 0,
        "texture_archives": 0,
        "unpaired_resource_archives": 0,
        "unpaired_texture_archives": 0,
    }


def _descriptor_counts() -> dict[str, Any]:
    return {
        "statuses": _buckets(DESCRIPTOR_STATUSES),
        "model_lookup": _buckets(LOOKUP_STATUSES),
        "rows": [],
        "fingerprint": _EMPTY_FINGERPRINT,
    }


def _dependencies() -> dict[str, Any]:
    return {
        "complete": 0,
        "incomplete": 0,
        "required_references": _buckets(("resolved", "missing", "ambiguous")),
        "optional_references": _buckets(("resolved", "missing", "ambiguous")),
        "resolved_texture_members": 0,
        "candidates_with_required_missing": 0,
        "candidates_with_optional_missing": 0,
        "candidates_with_ambiguous_texture": 0,
    }


def _padding_stats() -> dict[str, int]:
    return {"fields": 0, "tail_bytes": 0, "nonzero_fields": 0, "nonzero_bytes": 0}


def _animation_stats() -> dict[str, Any]:
    return {
        "bones": 0,
        "clips": 0,
        "frame_slots": 0,
        "tracks": 0,
        "translation_keys": 0,
        "rotation_keys": 0,
        "scale_keys": 0,
        "repeated_translation_keys": 0,
        "repeated_rotation_keys": 0,
        "repeated_scale_keys": 0,
        "tracks_with_repeated_translation": 0,
        "tracks_with_repeated_rotation": 0,
        "tracks_with_repeated_scale": 0,
        "root_bones": 0,
        "root_translation_keys": 0,
        "root_rotation_keys": 0,
        "root_scale_keys": 0,
        "hierarchy_edges": 0,
        "maximum_hierarchy_depth": 0,
        "hierarchy_depth": _buckets(("0", "1", "2-3", "4-7", "8+")),
        "name_padding": _padding_stats(),
        "parent_padding": _padding_stats(),
    }


def _model_stats() -> dict[str, Any]:
    return {
        "models": 0,
        "records": 0,
        "vertices": 0,
        "palette_entries": 0,
        "used_palette_entries": 0,
        "unused_palette_entries": 0,
        "records_with_palette": 0,
        "records_with_unused_palette": 0,
        "maximum_palette_entries": 0,
        "influences": 0,
        "weights": 0,
        "nonzero_weights": 0,
        "zero_weights": 0,
        "influence_arity": _buckets(("1", "2", "4")),
        "nonzero_weight_arity": _buckets(("1", "2", "3", "4")),
    }


def _deformation_stats() -> dict[str, int]:
    return {
        "animation_bones": 0,
        "weighted_bones": 0,
        "unweighted_bones": 0,
        "candidates_with_unweighted_bones": 0,
        "weighted_root_bones": 0,
        "unweighted_root_bones": 0,
    }


def _empty_report() -> dict[str, Any]:
    return {
        "schema": REPORT_SCHEMA,
        "version": SCHEMA_VERSION,
        "complete": False,
        "profiles": {
            "package": PACKAGE_FORMAT_PROFILE,
            "descriptor": SKIN_FORMAT_PROFILE,
            "character": CHARACTER_PROFILE,
            "animation": CHARACTER_BA_FORMAT_PROFILE,
            "hierarchy": CHARACTER_HIERARCHY_PROFILE,
            "model": BM_FORMAT_PROFILE,
            "static_resource": STATIC_RESOURCE_PROFILE,
            "opaque_companion": FORENSIC_FORMAT_PROFILE,
        },
        "discovery": {
            "character": _pair_counts(),
            "attachments": _pair_counts(),
            "attachment_selection": _buckets(("weapon", "accessory", "explicit")),
            "directories": 0,
            "skipped_links": 0,
            "scan_errors": 0,
            "invalid_selections": 0,
        },
        "character": {
            "pairs_loaded": 0,
            "pair_failures": _buckets(PAIR_FAILURES),
            "members": _buckets(MEMBER_KINDS),
            "descriptors": _descriptor_counts(),
            "candidates": {
                "linkage": _buckets(LINKAGES),
                "dependencies": _dependencies(),
                "gate": {
                    "accepted": 0,
                    "not-attempted": 0,
                    "rejections": _buckets(GATE_REJECTIONS),
                },
                "deformation": _deformation_stats(),
                "fingerprint": _EMPTY_FINGERPRINT,
            },
            "models": {
                "member_occurrences": 0,
                "unique_payloads": 0,
                "accepted_unique_payloads": 0,
                "candidate_occurrence_stats": _model_stats(),
                "unique_payload_stats": _model_stats(),
                "member_fingerprint": _EMPTY_FINGERPRINT,
            },
            "animations": {
                "member_occurrences": 0,
                "unique_payloads": 0,
                "occurrence_profile": {
                    "accepted": 0,
                    "rejections": _buckets(BA_REJECTIONS),
                },
                "unique_profile": {
                    "accepted": 0,
                    "rejections": _buckets(BA_REJECTIONS),
                },
                "linked_candidates": 0,
                "referenced_members": 0,
                "unreferenced_members": 0,
                "shared_members": 0,
                "member_link_buckets": _buckets(("0", "1", "2", "3-4", "5+")),
                "member_link_multiplicity": [],
                "referenced_unique_payloads": 0,
                "unreferenced_unique_payloads": 0,
                "exclusively_unreferenced_unique_payloads": 0,
                "bone_clip_profiles": [],
                "accepted_unique_stats": _animation_stats(),
                "accepted_occurrence_stats": _animation_stats(),
                "member_fingerprint": _EMPTY_FINGERPRINT,
            },
            "companions": {
                "member_occurrences": 0,
                "unique_payloads": 0,
                "total_bytes": 0,
                "printable_runs": 0,
                "maximum_printable_run": 0,
                "alignment": _buckets(("512", "2048", "4096")),
                "fingerprint": _EMPTY_FINGERPRINT,
            },
            "pair_fingerprint": _EMPTY_FINGERPRINT,
        },
        "attachments": {
            "pairs_loaded": 0,
            "pair_failures": _buckets(PAIR_FAILURES),
            "members": _buckets(MEMBER_KINDS),
            "descriptors": _descriptor_counts(),
            "dependencies": _dependencies(),
            "static_inventory": {
                "candidates": 0,
                "issues": _buckets(
                    ("skin-parse", "model-lookup", "texture-lookup", "unclassified")
                ),
                "unpaired_models": 0,
                "opaque_members": 0,
            },
            "member_fingerprint": _EMPTY_FINGERPRINT,
            "pair_fingerprint": _EMPTY_FINGERPRINT,
        },
        "errors": _buckets(ERROR_KINDS),
        "unclassified_errors": 0,
    }


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & _REPARSE_POINT
    )


def _safe_file(root: Path, value: str | Path) -> Path:
    path = Path(value)
    if ".." in path.parts:
        raise OSError("parent traversal")
    if not path.is_absolute():
        path = root / path
    path = Path(os.path.abspath(path))
    try:
        relative = path.relative_to(root)
    except ValueError as error:
        raise OSError("selection outside root") from error
    if not relative.parts:
        raise OSError("selection is not a file")
    current = root
    root_info = current.lstat()
    if _is_link(root_info) or not stat.S_ISDIR(root_info.st_mode):
        raise OSError("unsafe root")
    for part in relative.parts:
        current = current / part
        info = current.lstat()
        if _is_link(info):
            raise OSError("link or reparse point")
    if not stat.S_ISREG(info.st_mode):
        raise OSError("selection is not a regular file")
    return path


def _safe_directory(root: Path, directory: Path) -> None:
    relative = directory.relative_to(root)
    current = root
    for part in ("", *relative.parts):
        if part:
            current = current / part
        info = current.lstat()
        if _is_link(info) or not stat.S_ISDIR(info.st_mode):
            raise OSError("unsafe directory")


def _root_has_link(root: Path) -> bool:
    return any(_is_link(path.lstat()) for path in (root, *root.parents))


def _read_package(root: Path, path: Path) -> PackageFile:
    path = _safe_file(root, path)
    before = path.lstat()
    if _is_link(before):
        raise OSError("unsafe package")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        if (
            _is_link(opened)
            or not stat.S_ISREG(opened.st_mode)
            or (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino)
            or opened.st_size > _MAX_PACKAGE_BYTES
        ):
            raise OSError("unsafe or oversized package")
        _safe_file(root, path)
        after = path.lstat()
        if _is_link(after) or (after.st_dev, after.st_ino) != (
            opened.st_dev,
            opened.st_ino,
        ):
            raise OSError("package changed during discovery")
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = -1
            data = stream.read(_MAX_PACKAGE_BYTES + 1)
            final = os.fstat(stream.fileno())
        if (opened.st_size, opened.st_mtime_ns) != (final.st_size, final.st_mtime_ns):
            raise OSError("package changed while reading")
        if len(data) > _MAX_PACKAGE_BYTES:
            raise OSError("oversized package")
    finally:
        if descriptor != -1:
            os.close(descriptor)
    return parse_pak(data, label="package")


def _scan(
    root: Path, discovery: dict[str, Any]
) -> tuple[list[tuple[Path, Path]], list[tuple[Path, Path]], set[Path]]:
    character_groups: dict[tuple[Path, str], list[list[Path]]] = {}
    attachment_groups: dict[tuple[Path, str], list[list[Path]]] = {}
    reserved: set[Path] = set()
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            _safe_directory(root, directory)
            with os.scandir(directory) as entries:
                children = sorted(
                    entries, key=lambda entry: (entry.name.casefold(), entry.name)
                )
        except OSError:
            discovery["scan_errors"] += 1
            continue
        discovery["directories"] += 1
        for entry in children:
            try:
                info = entry.stat(follow_symlinks=False)
                if _is_link(info):
                    discovery["skipped_links"] += 1
                    continue
                if stat.S_ISDIR(info.st_mode):
                    pending.append(Path(entry.path))
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
            except OSError:
                discovery["scan_errors"] += 1
                continue
            name = entry.name.casefold()
            path = Path(entry.path)
            char_role = None
            for role, suffix in enumerate(("_char_res.pak", "_char_tex.pak")):
                if name.endswith(suffix):
                    char_role = role
                    key = (directory, name[: -len(suffix)])
                    character_groups.setdefault(key, [[], []])[role].append(path)
                    reserved.add(path)
                    break
            if char_role is not None:
                continue
            for kind, resource, texture in (
                ("weapon", "res_weapons.pak", "tex_weapons.pak"),
                ("accessory", "res_accessories.pak", "tex_accessories.pak"),
                ("accessory", "res_accessory.pak", "tex_accessory.pak"),
            ):
                if name in (resource, texture):
                    role = 0 if name == resource else 1
                    key = (directory, resource)
                    attachment_groups.setdefault(key, [[], []])[role].append(path)
                    reserved.add(path)
                    break

    def pair_groups(
        groups: dict[tuple[Path, str], list[list[Path]]],
        counts: dict[str, int],
        *,
        attachments: bool,
    ) -> list[tuple[Path, Path]]:
        pairs = []
        for (_directory, name), (resources, textures) in groups.items():
            counts["families"] += 1
            counts["resource_archives"] += len(resources)
            counts["texture_archives"] += len(textures)
            if attachments:
                kind = "weapon" if name == "res_weapons.pak" else "accessory"
                discovery["attachment_selection"][kind] += 1
            if len(resources) > 1 or len(textures) > 1:
                counts["ambiguous"] += 1
            elif not resources:
                counts["missing_resource"] += 1
            elif not textures:
                counts["missing_texture"] += 1
            else:
                counts["paired"] += 1
                pairs.append((resources[0], textures[0]))
        counts["unpaired_resource_archives"] = (
            counts["resource_archives"] - counts["paired"]
        )
        counts["unpaired_texture_archives"] = (
            counts["texture_archives"] - counts["paired"]
        )
        return pairs

    return (
        pair_groups(character_groups, discovery["character"], attachments=False),
        pair_groups(attachment_groups, discovery["attachments"], attachments=True),
        reserved,
    )


def _explicit_pairs(
    root: Path,
    selections: Iterable[tuple[str | Path, str | Path]],
    automatic: list[tuple[Path, Path]],
    reserved: set[Path],
    discovery: dict[str, Any],
) -> list[tuple[Path, Path]]:
    requested: set[tuple[Path, Path]] = set()
    automatic_set = set(automatic)
    for resource, texture in selections:
        try:
            pair = (_safe_file(root, resource), _safe_file(root, texture))
        except (OSError, ValueError):
            discovery["invalid_selections"] += 1
            continue
        if pair in automatic_set:
            continue
        if pair[0] == pair[1] or any(path in reserved for path in pair):
            discovery["invalid_selections"] += 1
            continue
        requested.add(pair)
    uses = Counter(path for pair in requested for path in pair)
    pairs = []
    for pair in requested:
        if any(uses[path] != 1 for path in pair):
            discovery["invalid_selections"] += 1
            continue
        pairs.append(pair)
    counts = discovery["attachments"]
    for _pair in pairs:
        counts["families"] += 1
        counts["paired"] += 1
        counts["resource_archives"] += 1
        counts["texture_archives"] += 1
        discovery["attachment_selection"]["explicit"] += 1
    return pairs


def _discover_pairs(
    root: Path,
    discovery: dict[str, Any],
    selections: Iterable[tuple[str | Path, str | Path]],
) -> tuple[list[tuple[Path, Path]], list[tuple[Path, Path]]]:
    try:
        info = root.lstat()
        if _root_has_link(root):
            discovery["skipped_links"] += 1
            return [], []
        if not stat.S_ISDIR(info.st_mode):
            discovery["scan_errors"] += 1
            return [], []
        character_pairs, attachment_pairs, reserved = _scan(root, discovery)
        attachment_pairs.extend(
            _explicit_pairs(root, selections, attachment_pairs, reserved, discovery)
        )
        return character_pairs, attachment_pairs
    except OSError:
        discovery["scan_errors"] += 1
        return [], []


def _attachment_pair_kind(paths: tuple[Path, Path]) -> str:
    name = paths[0].name.casefold()
    if name == "res_weapons.pak":
        return "weapon"
    if name in {"res_accessories.pak", "res_accessory.pak"}:
        return "accessory"
    return "explicit"


def _build_attachment_inventory(
    root: Path,
    discovery: dict[str, Any],
    character_pairs: list[tuple[Path, Path]],
    attachment_pairs: list[tuple[Path, Path]],
    *,
    loaded_pairs: dict[
        tuple[Path, Path], tuple[PackageFile, PackageFile, AttachmentGraph]
    ]
    | None = None,
) -> dict[str, Any]:
    """Classify selected pairs while retaining failed and unpaired scope limits."""
    pairs = []
    failures = []
    selected = [
        *(("character", paths) for paths in character_pairs),
        *((_attachment_pair_kind(paths), paths) for paths in attachment_pairs),
    ]
    for category, paths in selected:
        relative_paths = tuple(path.relative_to(root).as_posix() for path in paths)
        failure = {
            "category": category,
            "resource_path_sha256": fingerprint_text(relative_paths[0]),
            "texture_path_sha256": fingerprint_text(relative_paths[1]),
            "resource_archive": None,
            "texture_archive": None,
            "state": None,
        }
        cached = loaded_pairs.get(paths) if loaded_pairs else None
        if cached is None:
            packages = []
            for role, path, relative in zip(
                ("resource", "texture"), paths, relative_paths, strict=True
            ):
                try:
                    package = _read_package(root, path)
                    failure[f"{role}_archive"] = archive_locator(
                        ArchiveIdentity(relative, package.source_sha256)
                    )
                    packages.append(package)
                except N3FormatError:
                    failure["state"] = f"{role}-format"
                except OSError:
                    failure["state"] = f"{role}-io"
                except ValueError:
                    failure["state"] = f"{role}-unsupported"
                except Exception:  # noqa: BLE001
                    failure["state"] = f"{role}-unclassified"
                if failure["state"] is not None:
                    failures.append(failure)
                    break
            if failure["state"] is not None:
                continue
            resource, texture = packages
            try:
                graph = build_attachment_graph(
                    resource,
                    texture,
                    resource_path=relative_paths[0],
                    texture_path=relative_paths[1],
                )
            except ValueError:
                failure["state"] = "inventory-unsupported"
                failures.append(failure)
                continue
            except Exception:  # noqa: BLE001
                failure["state"] = "inventory-unclassified"
                failures.append(failure)
                continue
        else:
            resource, texture, graph = cached
        try:
            resource_archive = ArchiveIdentity(
                relative_paths[0], resource.source_sha256
            )
            texture_archive = ArchiveIdentity(relative_paths[1], texture.source_sha256)
            failure["resource_archive"] = archive_locator(resource_archive)
            failure["texture_archive"] = archive_locator(texture_archive)
            pair = inventory_attachment_graph(
                graph,
                resource_archive,
                texture_archive,
            )
        except ValueError:
            failure["state"] = "inventory-unsupported"
            failures.append(failure)
            continue
        except Exception:  # noqa: BLE001
            failure["state"] = "inventory-unclassified"
            failures.append(failure)
            continue
        pairs.append({"category": category, **pair})

    incomplete_discovery = any(
        discovery[name][field]
        for name in ("character", "attachments")
        for field in ("missing_resource", "missing_texture", "ambiguous")
    ) or any(
        discovery[field]
        for field in ("skipped_links", "scan_errors", "invalid_selections")
    )
    lookup_errors = sum(
        dependency["state"] == "error"
        for pair in pairs
        for dependency in pair["dependencies"]
    )
    return {
        "schema": ATTACHMENT_INVENTORY_SCHEMA,
        "version": ATTACHMENT_INVENTORY_VERSION,
        "complete": (
            bool(character_pairs)
            and not incomplete_discovery
            and not failures
            and not lookup_errors
        ),
        "complete_scope": "selected-paired-archive-discovery-and-classification-only",
        "scope": {
            "character": copy.deepcopy(discovery["character"]),
            "attachments": copy.deepcopy(discovery["attachments"]),
            "attachment_selection": copy.deepcopy(discovery["attachment_selection"]),
            "directories": discovery["directories"],
            "skipped_links": discovery["skipped_links"],
            "scan_errors": discovery["scan_errors"],
            "invalid_selections": discovery["invalid_selections"],
            "dependency_lookup_errors": lookup_errors,
            "unpaired_archives_inventoried": False,
            "failed_pairs_inventoried": False,
            "other_archives_inventoried": False,
            "initialization_tables_inventoried": False,
            "global_absence_established": False,
        },
        "pairs": sorted(pairs, key=_canonical),
        "pair_failures": sorted(failures, key=_canonical),
    }


def build_attachment_inventory(
    root: str | Path,
    *,
    attachment_pairs: Iterable[tuple[str | Path, str | Path]] = (),
) -> dict[str, Any]:
    """Inventory selected paired archives independently of aggregate snapshots.

    Completeness is limited to discovery and classification of those selections;
    unsupported members and unpaired or other archives are not evidence of absence.
    """
    root_path = Path(os.path.abspath(root))
    discovery = _empty_report()["discovery"]
    character_pairs, attachment_files = _discover_pairs(
        root_path, discovery, attachment_pairs
    )
    return _build_attachment_inventory(
        root_path, discovery, character_pairs, attachment_files
    )


def _add_stats(target: dict[str, Any], source: dict[str, Any], times: int = 1) -> None:
    for key, value in source.items():
        if isinstance(value, dict):
            _add_stats(target[key], value, times)
        elif key.startswith("maximum_"):
            target[key] = max(target[key], value)
        else:
            target[key] += value * times


def _animation_summary(animation: CharacterAnimation) -> dict[str, Any]:
    result = _animation_stats()
    result["bones"] = len(animation.bones)
    result["clips"] = len(animation.clips)
    depths: list[int] = []
    roots: set[int] = set()
    for bone in animation.bones:
        if bone.parent_index is None:
            roots.add(bone.index)
            depth = 0
        else:
            result["hierarchy_edges"] += 1
            depth = depths[bone.parent_index] + 1
        depths.append(depth)
        result["maximum_hierarchy_depth"] = max(
            result["maximum_hierarchy_depth"], depth
        )
        bucket = (
            "0"
            if depth == 0
            else "1"
            if depth == 1
            else "2-3"
            if depth <= 3
            else "4-7"
            if depth <= 7
            else "8+"
        )
        result["hierarchy_depth"][bucket] += 1
        for field, tail in (
            ("name_padding", bone.name_field_tail),
            ("parent_padding", bone.parent_name_field_tail),
        ):
            padding = result[field]
            padding["fields"] += 1
            padding["tail_bytes"] += len(tail)
            nonzero = sum(byte != 0 for byte in tail)
            padding["nonzero_fields"] += bool(nonzero)
            padding["nonzero_bytes"] += nonzero
    result["root_bones"] = len(roots)
    for clip in animation.clips:
        result["frame_slots"] += clip.frame_count
        result["tracks"] += len(clip.tracks)
        for track in clip.tracks:
            for name, keys in (
                ("translation", track.translation_keys),
                ("rotation", track.rotation_keys),
                ("scale", track.scale_keys),
            ):
                count = len(keys)
                repeated = sum(
                    first.frame == second.frame for first, second in pairwise(keys)
                )
                result[f"{name}_keys"] += count
                result[f"repeated_{name}_keys"] += repeated
                result[f"tracks_with_repeated_{name}"] += bool(repeated)
                if track.bone_index in roots:
                    result[f"root_{name}_keys"] += count
    return result


def _model_summary(model: ModelFile) -> dict[str, Any]:
    result = _model_stats()
    result["models"] = 1
    result["records"] = len(model.records)
    for record in model.records:
        result["vertices"] += len(record.positions)
        palette_size = len(record.bone_palette)
        result["palette_entries"] += palette_size
        result["records_with_palette"] += bool(palette_size)
        result["maximum_palette_entries"] = max(
            result["maximum_palette_entries"], palette_size
        )
        used: set[int] = set()
        for influence in record.skin_influences:
            arity = len(influence.weights)
            positive = sum(weight > 0.0 for weight in influence.weights)
            result["influences"] += 1
            result["weights"] += arity
            result["nonzero_weights"] += positive
            result["zero_weights"] += arity - positive
            result["influence_arity"][str(arity)] += 1
            result["nonzero_weight_arity"][str(positive)] += 1
            used.update(
                index
                for index, weight in zip(
                    influence.bone_indices, influence.weights, strict=True
                )
                if weight > 0.0
            )
        unused = palette_size - len(used)
        result["used_palette_entries"] += len(used)
        result["unused_palette_entries"] += unused
        result["records_with_unused_palette"] += bool(unused)
    return result


def _deformation_summary(
    model: ModelFile, animation: CharacterAnimation
) -> dict[str, int]:
    result = _deformation_stats()
    used = {
        record.bone_palette[index].casefold()
        for record in model.records
        for influence in record.skin_influences
        for index, weight in zip(influence.bone_indices, influence.weights, strict=True)
        if weight > 0.0
    }
    result["animation_bones"] = len(animation.bones)
    result["weighted_bones"] = sum(
        bone.name.casefold() in used for bone in animation.bones
    )
    result["unweighted_bones"] = result["animation_bones"] - result["weighted_bones"]
    result["candidates_with_unweighted_bones"] = bool(result["unweighted_bones"])
    result["weighted_root_bones"] = sum(
        bone.parent_index is None and bone.name.casefold() in used
        for bone in animation.bones
    )
    result["unweighted_root_bones"] = sum(
        bone.parent_index is None and bone.name.casefold() not in used
        for bone in animation.bones
    )
    return result


def _dependency_summary(
    candidate: CharacterCandidate, *, attachment: bool
) -> dict[str, Any]:
    result = _dependencies()
    complete = (
        not candidate.unresolved_textures
        and not candidate.ambiguous_textures
        and (attachment or candidate.animation_entry is not None)
    )
    result["complete" if complete else "incomplete"] = 1
    result["resolved_texture_members"] = len(candidate.texture_entries)
    result["candidates_with_required_missing"] = bool(candidate.unresolved_textures)
    result["candidates_with_optional_missing"] = bool(
        candidate.optional_unresolved_textures
    )
    result["candidates_with_ambiguous_texture"] = bool(candidate.ambiguous_textures)
    missing = set(candidate.unresolved_textures)
    optional_missing = set(candidate.optional_unresolved_textures)
    ambiguous = set(candidate.ambiguous_textures)
    for reference in candidate.skin.references:
        if reference.kind != "texture" or not reference.path:
            continue
        kind = (
            "optional_references"
            if _is_optional_environment_texture(reference.path)
            else "required_references"
        )
        status = (
            "missing"
            if reference.path in missing or reference.path in optional_missing
            else "ambiguous"
            if reference.path in ambiguous
            else "resolved"
        )
        result[kind][status] += 1
    return result


def _known_code(code: str | None, allowed: Iterable[str]) -> str:
    return code if code is not None and code in allowed else "unclassified"


def _lookup_status(outcome: CharacterDescriptorOutcome) -> str:
    if outcome.status == "model-lookup-error":
        return "error"
    return outcome.model_lookup_status or "not-attempted"


def _member_kind(name: str) -> str:
    folded = name.casefold()
    for kind in ("skin", "bm", "ba", "bin"):
        if folded.endswith("." + kind):
            return kind
    return "other"


def _group_rows(rows: Counter[tuple[Any, ...]]) -> list[dict[str, Any]]:
    return [
        {**dict(zip(ROW_FIELDS, key, strict=True)), "count": count}
        for key, count in sorted(rows.items())
    ]


class _ReportBuilder:
    def __init__(self, report: dict[str, Any]) -> None:
        self.report = report
        self.pair_records: dict[str, list[Any]] = {"character": [], "attachments": []}
        self.descriptor_records: dict[str, list[Any]] = {
            "character": [],
            "attachments": [],
        }
        self.descriptor_rows: dict[str, Counter[tuple[Any, ...]]] = {
            "character": Counter(),
            "attachments": Counter(),
        }
        self.candidate_records: list[Any] = []
        self.model_records: list[Any] = []
        self.animation_records: list[Any] = []
        self.companion_records: list[Any] = []
        self.attachment_member_records: list[Any] = []
        self.model_hashes: set[str] = set()
        self.accepted_model_hashes: set[str] = set()
        self.animation_cache: dict[str, tuple[str, dict[str, Any] | None]] = {}
        self.animation_shapes_unique: Counter[tuple[int, int]] = Counter()
        self.animation_shapes_occurrences: Counter[tuple[int, int]] = Counter()
        self.animation_link_multiplicity: Counter[int] = Counter()
        self.referenced_hashes: set[str] = set()
        self.unreferenced_hashes: set[str] = set()
        self.companion_hashes: set[str] = set()
        self.gate_cache: dict[
            tuple[Any, ...], tuple[str, dict[str, Any] | None, dict[str, int] | None]
        ] = {}

    def _load_pair(
        self,
        root: Path,
        paths: tuple[Path, Path],
        section: str,
    ) -> tuple[PackageFile, PackageFile] | None:
        result = []
        for role, path in zip(("resource", "texture"), paths, strict=True):
            try:
                result.append(_read_package(root, path))
            except N3FormatError:
                self.report[section]["pair_failures"][f"{role}-format"] += 1
                return None
            except OSError:
                self.report[section]["pair_failures"][f"{role}-io"] += 1
                return None
            except Exception:  # noqa: BLE001
                self.report[section]["pair_failures"][f"{role}-unclassified"] += 1
                self.report["errors"][
                    "character-pairs" if section == "character" else "attachment-pairs"
                ] += 1
                return None
        return result[0], result[1]

    def _animation_member(
        self,
        package: PackageFile,
        entry: Any,
        pair_id: list[str],
        links: int,
    ) -> None:
        section = self.report["character"]["animations"]
        payload = package.member_bytes(entry)
        digest = hashlib.sha256(payload).hexdigest()
        if digest not in self.animation_cache:
            try:
                animation = parse_character_ba(payload, label="animation")
                category = "accepted"
                summary = _animation_summary(animation)
            except N3FormatError as error:
                category = _known_code(error.code, BA_REJECTIONS[:-1])
                summary = None
            except Exception:  # noqa: BLE001
                category = "unclassified"
                summary = None
            self.animation_cache[digest] = (category, summary)
            if category == "accepted":
                assert summary is not None
                section["unique_profile"]["accepted"] += 1
                _add_stats(section["accepted_unique_stats"], summary)
                self.animation_shapes_unique[(summary["bones"], summary["clips"])] += 1
            else:
                section["unique_profile"]["rejections"][category] += 1
        category, summary = self.animation_cache[digest]
        section["member_occurrences"] += 1
        if category == "accepted":
            assert summary is not None
            section["occurrence_profile"]["accepted"] += 1
            _add_stats(section["accepted_occurrence_stats"], summary)
            self.animation_shapes_occurrences[(summary["bones"], summary["clips"])] += 1
        else:
            section["occurrence_profile"]["rejections"][category] += 1
            if category == "unclassified":
                self.report["errors"]["animation-members"] += 1
        bucket = str(links) if links <= 2 else "3-4" if links <= 4 else "5+"
        section["member_link_buckets"][bucket] += 1
        self.animation_link_multiplicity[links] += 1
        if links:
            section["referenced_members"] += 1
            section["shared_members"] += links > 1
            self.referenced_hashes.add(digest)
        else:
            section["unreferenced_members"] += 1
            self.unreferenced_hashes.add(digest)
        section["linked_candidates"] += links
        self.animation_records.append(
            {"pair": pair_id, "payload": digest, "links": links, "profile": category}
        )

    def _companion_member(
        self, package: PackageFile, entry: Any, pair_id: list[str]
    ) -> None:
        section = self.report["character"]["companions"]
        payload = package.member_bytes(entry)
        digest = hashlib.sha256(payload).hexdigest()
        self.companion_hashes.add(digest)
        section["member_occurrences"] += 1
        section["total_bytes"] += len(payload)
        try:
            inspection = inspect_binary(
                payload, kind="opaque-companion", label="companion"
            )
            section["printable_runs"] += inspection.printable_run_count
            section["maximum_printable_run"] = max(
                section["maximum_printable_run"], inspection.max_printable_run
            )
            for alignment in inspection.alignment:
                section["alignment"][str(alignment)] += 1
        except Exception:  # noqa: BLE001
            self.report["errors"]["companion-members"] += 1
        self.companion_records.append({"pair": pair_id, "payload": digest})

    def _gate(
        self,
        pair: CharacterPackagePair,
        candidate: CharacterCandidate,
    ) -> tuple[str, dict[str, Any] | None, dict[str, int] | None]:
        if not candidate.dependencies_complete:
            return "not-attempted", None, None
        resource, texture = pair.resource_package, pair.texture_package
        animation_entry = candidate.animation_entry
        if animation_entry is None:
            return "unclassified", None, None
        key = (
            resource.member_sha256(candidate.model_entry),
            resource.member_sha256(animation_entry),
            candidate.skin.material_slot_count,
            tuple(
                sorted(
                    texture.member_sha256(entry) for entry in candidate.texture_entries
                )
            ),
        )
        if key not in self.gate_cache:
            value: tuple[str, dict[str, Any] | None, dict[str, int] | None]
            try:
                asset = load_character_candidate(pair, candidate)
                value = (
                    "accepted",
                    _model_summary(asset.model),
                    _deformation_summary(asset.model, asset.animation),
                )
            except N3FormatError as error:
                value = (_known_code(error.code, GATE_REJECTIONS[:-1]), None, None)
            except Exception:  # noqa: BLE001
                value = ("unclassified", None, None)
            self.gate_cache[key] = value
        return self.gate_cache[key]

    def _descriptor(
        self,
        section_name: str,
        pair: CharacterPackagePair,
        outcome: CharacterDescriptorOutcome,
    ) -> None:
        section = self.report[section_name]
        descriptors = section["descriptors"]
        resource, texture = pair.resource_package, pair.texture_package
        attachment = section_name == "attachments"
        candidate = outcome.candidate
        status = outcome.status
        lookup = _lookup_status(outcome)
        diagnostic = (
            SKIN_PARSE
            if status == "skin-parse"
            else _known_code(outcome.error_code, DIAGNOSTICS[1:-1])
            if status in ("model-lookup-error", "dependency-lookup-error")
            else "none"
        )
        if diagnostic == "unclassified":
            self.report["errors"][
                "attachment-descriptors" if attachment else "character-descriptors"
            ] += 1
        linkage = "not-applicable"
        required_missing = optional_missing = texture_ambiguous = False
        gate = "not-a-candidate"
        texture_hashes: list[str] = []
        animation_hash = None
        if candidate is not None:
            linkage = "not-applicable" if attachment else candidate.animation_linkage
            required_missing = bool(candidate.unresolved_textures)
            optional_missing = bool(candidate.optional_unresolved_textures)
            texture_ambiguous = bool(candidate.ambiguous_textures)
            dependencies = _dependency_summary(candidate, attachment=attachment)
            target_dependencies = (
                section["dependencies"]
                if attachment
                else section["candidates"]["dependencies"]
            )
            _add_stats(target_dependencies, dependencies)
            texture_hashes = sorted(
                texture.member_sha256(entry) for entry in candidate.texture_entries
            )
            if not attachment:
                candidates = section["candidates"]
                candidates["linkage"][linkage] += 1
                if candidate.animation_entry is not None:
                    animation_hash = resource.member_sha256(candidate.animation_entry)
                gate, model_stats, deformation = self._gate(pair, candidate)
                if gate in ("accepted", "not-attempted"):
                    candidates["gate"][gate] += 1
                else:
                    candidates["gate"]["rejections"][gate] += 1
                    if gate == "unclassified":
                        self.report["errors"]["candidate-gates"] += 1
                if gate == "accepted":
                    assert model_stats is not None and deformation is not None
                    models = section["models"]
                    _add_stats(models["candidate_occurrence_stats"], model_stats)
                    _add_stats(candidates["deformation"], deformation)
                    model_hash = resource.member_sha256(candidate.model_entry)
                    if model_hash not in self.accepted_model_hashes:
                        self.accepted_model_hashes.add(model_hash)
                        _add_stats(models["unique_payload_stats"], model_stats)
            else:
                gate = "not-attempted"
        row = (
            status,
            lookup,
            diagnostic,
            linkage,
            required_missing,
            optional_missing,
            texture_ambiguous,
            gate,
        )
        descriptors["statuses"][status] += 1
        descriptors["model_lookup"][lookup] += 1
        self.descriptor_rows[section_name][row] += 1
        record = {
            "pair": [resource.source_sha256, texture.source_sha256],
            "descriptor": resource.member_sha256(outcome.skin_entry),
            "matched_models": sorted(
                resource.member_sha256(entry) for entry in outcome.model_matches
            ),
            "outcome": row,
            "source_diagnostic": (
                "none"
                if outcome.source_error_code is None
                else _known_code(outcome.source_error_code, DIAGNOSTICS[1:-1])
            ),
            "animation": animation_hash,
            "textures": texture_hashes,
        }
        self.descriptor_records[section_name].append(record)
        if candidate is not None and not attachment:
            self.candidate_records.append(record)

    def add_character_pair(self, root: Path, paths: tuple[Path, Path]) -> None:
        packages = self._load_pair(root, paths, "character")
        if packages is None:
            return
        resource, texture = packages
        try:
            inventory = inventory_character_package_detailed(resource, texture)
        except Exception:  # noqa: BLE001
            self.report["character"]["pair_failures"]["inventory-unclassified"] += 1
            self.report["errors"]["character-pairs"] += 1
            return
        section = self.report["character"]
        section["pairs_loaded"] += 1
        pair_id = [resource.source_sha256, texture.source_sha256]
        self.pair_records["character"].append(pair_id)
        pair = CharacterPackagePair(
            resource_path=Path("resource"),
            texture_path=Path("texture"),
            resource_package=resource,
            texture_package=texture,
            candidates=inventory.candidates,
        )
        links = Counter(
            candidate.animation_entry.index
            for candidate in inventory.candidates
            if candidate.animation_entry is not None
        )
        section["members"]["texture"] += len(texture.entries)
        for entry in resource.entries:
            kind = _member_kind(entry.name)
            section["members"][kind] += 1
            if kind == "ba":
                self._animation_member(resource, entry, pair_id, links[entry.index])
            elif kind == "bm":
                digest = resource.member_sha256(entry)
                self.model_hashes.add(digest)
                self.model_records.append({"pair": pair_id, "payload": digest})
            elif kind == "bin":
                self._companion_member(resource, entry, pair_id)
        for outcome in inventory.outcomes:
            self._descriptor("character", pair, outcome)

    def add_attachment_pair(self, root: Path, paths: tuple[Path, Path]) -> None:
        packages = self._load_pair(root, paths, "attachments")
        if packages is None:
            return
        resource, texture = packages
        try:
            inventory = inventory_character_package_detailed(resource, texture)
            static = inventory_static_resources(resource, texture)
        except Exception:  # noqa: BLE001
            self.report["attachments"]["pair_failures"]["inventory-unclassified"] += 1
            self.report["errors"]["attachment-pairs"] += 1
            return
        section = self.report["attachments"]
        section["pairs_loaded"] += 1
        pair_id = [resource.source_sha256, texture.source_sha256]
        self.pair_records["attachments"].append(pair_id)
        pair = CharacterPackagePair(
            resource_path=Path("resource"),
            texture_path=Path("texture"),
            resource_package=resource,
            texture_package=texture,
            candidates=inventory.candidates,
        )
        section["members"]["texture"] += len(texture.entries)
        for role, package in (("resource", resource), ("texture", texture)):
            for entry in package.entries:
                kind = _member_kind(entry.name) if role == "resource" else "texture"
                if role == "resource":
                    section["members"][kind] += 1
                self.attachment_member_records.append(
                    {
                        "pair": pair_id,
                        "kind": kind,
                        "payload": package.member_sha256(entry),
                    }
                )
        static_counts = section["static_inventory"]
        static_counts["candidates"] += len(static.candidates)
        static_counts["unpaired_models"] += len(static.unpaired_model_entries)
        static_counts["opaque_members"] += len(static.opaque_entries)
        for issue in static.issues:
            stage = (
                issue.stage
                if issue.stage in static_counts["issues"]
                else "unclassified"
            )
            static_counts["issues"][stage] += 1
            if stage == "unclassified":
                self.report["errors"]["attachment-inventory"] += 1
        for outcome in inventory.outcomes:
            self._descriptor("attachments", pair, outcome)

    def finish(self) -> None:
        character = self.report["character"]
        attachments = self.report["attachments"]
        for name, section in (("character", character), ("attachments", attachments)):
            section["descriptors"]["rows"] = _group_rows(self.descriptor_rows[name])
            section["descriptors"]["fingerprint"] = multiset_fingerprint(
                self.descriptor_records[name]
            )
            section["pair_fingerprint"] = multiset_fingerprint(self.pair_records[name])
        character["candidates"]["fingerprint"] = multiset_fingerprint(
            self.candidate_records
        )
        models = character["models"]
        models["member_occurrences"] = character["members"]["bm"]
        models["unique_payloads"] = len(self.model_hashes)
        models["accepted_unique_payloads"] = len(self.accepted_model_hashes)
        models["member_fingerprint"] = multiset_fingerprint(self.model_records)
        animations = character["animations"]
        animations["unique_payloads"] = len(self.animation_cache)
        animations["referenced_unique_payloads"] = len(self.referenced_hashes)
        animations["unreferenced_unique_payloads"] = len(self.unreferenced_hashes)
        animations["exclusively_unreferenced_unique_payloads"] = len(
            self.unreferenced_hashes - self.referenced_hashes
        )
        animations["member_link_multiplicity"] = [
            {"links": links, "members": members}
            for links, members in sorted(self.animation_link_multiplicity.items())
        ]
        animations["bone_clip_profiles"] = [
            {
                "bones": bones,
                "clips": clips,
                "unique_payloads": count,
                "member_occurrences": self.animation_shapes_occurrences[(bones, clips)],
            }
            for (bones, clips), count in sorted(self.animation_shapes_unique.items())
        ]
        animations["member_fingerprint"] = multiset_fingerprint(self.animation_records)
        character["companions"]["unique_payloads"] = len(self.companion_hashes)
        character["companions"]["fingerprint"] = multiset_fingerprint(
            self.companion_records
        )
        attachments["member_fingerprint"] = multiset_fingerprint(
            self.attachment_member_records
        )
        self.report["unclassified_errors"] = sum(self.report["errors"].values())
        self.report["complete"] = _is_complete(self.report)


def _is_complete(report: dict[str, Any]) -> bool:
    discovery = report["discovery"]
    return (
        discovery["character"]["paired"] > 0
        and not any(
            discovery[name][field]
            for name in ("character", "attachments")
            for field in ("missing_resource", "missing_texture", "ambiguous")
        )
        and not any(
            discovery[field]
            for field in ("skipped_links", "scan_errors", "invalid_selections")
        )
        and not any(
            report[name]["pair_failures"][field]
            for name in ("character", "attachments")
            for field in PAIR_FAILURES
        )
        and report["unclassified_errors"] == 0
    )


def build_report(
    root: str | Path,
    *,
    attachment_pairs: Iterable[tuple[str | Path, str | Path]] = (),
) -> dict[str, Any]:
    """Scan selected archives without extracting members or exposing names."""
    report = _empty_report()
    root_path = Path(os.path.abspath(root))
    character_pairs, attachment_files = _discover_pairs(
        root_path, report["discovery"], attachment_pairs
    )
    builder = _ReportBuilder(report)
    for pair in character_pairs:
        builder.add_character_pair(root_path, pair)
    for pair in attachment_files:
        builder.add_attachment_pair(root_path, pair)
    builder.finish()
    validate_report(report)
    return report


def _require(condition: bool) -> None:
    if not condition:
        raise CorpusReportError("Invalid corpus report or snapshot")


def _validate_shape(value: Any, template: Any, key: str = "") -> None:
    if isinstance(template, dict):
        _require(isinstance(value, dict) and value.keys() == template.keys())
        for name, child in template.items():
            _validate_shape(value[name], child, name)
    elif isinstance(template, list):
        _require(isinstance(value, list) and len(value) <= 10000)
    elif isinstance(template, bool):
        _require(type(value) is bool)
    elif isinstance(template, int):
        _require(type(value) is int and 0 <= value <= _MAX_COUNT)
    elif isinstance(template, str):
        if key.endswith("fingerprint"):
            _require(isinstance(value, str) and _HASH_RE.fullmatch(value) is not None)
        elif key in _PROFILE_PATTERNS:
            _require(
                type(value) is str
                and _PROFILE_PATTERNS[key].fullmatch(value) is not None
            )
        else:
            _require(type(value) is str and value == template)
    else:
        raise TypeError("Unsupported report schema template")


def _validate_pairs(counts: dict[str, int]) -> None:
    _require(
        counts["families"]
        == sum(
            counts[name]
            for name in ("paired", "missing_resource", "missing_texture", "ambiguous")
        )
    )
    _require(
        counts["resource_archives"]
        == counts["paired"] + counts["unpaired_resource_archives"]
    )
    _require(
        counts["texture_archives"]
        == counts["paired"] + counts["unpaired_texture_archives"]
    )
    _require(counts["missing_resource"] <= counts["unpaired_texture_archives"])
    _require(counts["missing_texture"] <= counts["unpaired_resource_archives"])
    _require(
        counts["unpaired_resource_archives"] + counts["unpaired_texture_archives"]
        >= counts["missing_resource"]
        + counts["missing_texture"]
        + 2 * counts["ambiguous"]
    )


def _validate_fingerprint(fingerprint: str, count: int) -> None:
    _require((fingerprint == _EMPTY_FINGERPRINT) == (count == 0))


def _validate_descriptors(
    section: dict[str, Any],
    *,
    attachment: bool,
) -> tuple[int, int]:
    descriptors = section["descriptors"]
    statuses = _buckets(DESCRIPTOR_STATUSES)
    lookups = _buckets(LOOKUP_STATUSES)
    linkages = _buckets(LINKAGES)
    gates: dict[str, Any] = {
        "accepted": 0,
        "not-attempted": 0,
        "rejections": _buckets(GATE_REJECTIONS),
    }
    dependency_counts = {
        "complete": 0,
        "incomplete": 0,
        "candidates_with_required_missing": 0,
        "candidates_with_optional_missing": 0,
        "candidates_with_ambiguous_texture": 0,
    }
    previous: tuple[Any, ...] | None = None
    unclassified = 0
    for row in descriptors["rows"]:
        _require(isinstance(row, dict) and row.keys() == {*ROW_FIELDS, "count"})
        _require(type(row["count"]) is int and 1 <= row["count"] <= _MAX_COUNT)
        _require(
            all(
                type(row[name]) is str
                for name in ("status", "lookup", "diagnostic", "linkage", "gate")
            )
        )
        _require(
            row["status"] in DESCRIPTOR_STATUSES and row["lookup"] in LOOKUP_STATUSES
        )
        _require(row["diagnostic"] in DIAGNOSTICS)
        _require(
            all(
                type(row[name]) is bool
                for name in (
                    "required_missing",
                    "optional_missing",
                    "texture_ambiguous",
                )
            )
        )
        key = tuple(row[name] for name in ROW_FIELDS)
        _require(previous is None or previous < key)
        previous = key
        count = row["count"]
        status, lookup, diagnostic, linkage, required, optional, ambiguous, gate = key
        statuses[status] += count
        lookups[lookup] += count
        if diagnostic == "unclassified":
            unclassified += count
        if status != "candidate":
            _require(
                linkage == "not-applicable"
                and not required
                and not optional
                and not ambiguous
            )
            _require(gate == "not-a-candidate")
            if status == "skin-parse":
                _require(lookup == "not-attempted" and diagnostic == SKIN_PARSE)
            elif status == "model-unresolved":
                _require(lookup in ("missing", "ambiguous") and diagnostic == "none")
            elif status == "model-not-bm":
                _require(lookup == "resolved" and diagnostic == "none")
            elif status == "model-lookup-error":
                _require(lookup == "error" and diagnostic != "none")
            else:
                _require(lookup == "resolved" and diagnostic != "none")
            continue
        _require(lookup == "resolved" and diagnostic == "none")
        if attachment:
            _require(linkage == "not-applicable" and gate == "not-attempted")
            complete = not required and not ambiguous
        else:
            _require(linkage in LINKAGES)
            linkages[linkage] += count
            complete = linkage in RESOLVED_LINKAGES and not required and not ambiguous
            if complete:
                _require(gate == "accepted" or gate in GATE_REJECTIONS)
            else:
                _require(gate == "not-attempted")
            if gate in ("accepted", "not-attempted"):
                gates[gate] += count
            else:
                gates["rejections"][gate] += count
        dependency_counts["complete" if complete else "incomplete"] += count
        dependency_counts["candidates_with_required_missing"] += count * required
        dependency_counts["candidates_with_optional_missing"] += count * optional
        dependency_counts["candidates_with_ambiguous_texture"] += count * ambiguous
    _require(
        descriptors["statuses"] == statuses and descriptors["model_lookup"] == lookups
    )
    total = sum(statuses.values())
    _require(total == section["members"]["skin"])
    _validate_fingerprint(descriptors["fingerprint"], total)
    dependencies = (
        section["dependencies"] if attachment else section["candidates"]["dependencies"]
    )
    for name, count in dependency_counts.items():
        _require(dependencies[name] == count)
    required_refs = dependencies["required_references"]
    optional_refs = dependencies["optional_references"]
    for references, count in (
        (
            required_refs["missing"],
            dependency_counts["candidates_with_required_missing"],
        ),
        (
            optional_refs["missing"],
            dependency_counts["candidates_with_optional_missing"],
        ),
        (
            required_refs["ambiguous"] + optional_refs["ambiguous"],
            dependency_counts["candidates_with_ambiguous_texture"],
        ),
    ):
        _require(references >= count and (count != 0 or references == 0))
    _require(
        dependencies["resolved_texture_members"]
        <= required_refs["resolved"] + optional_refs["resolved"]
    )
    if not statuses["candidate"]:
        _require(dependencies == _dependencies())
    if not attachment:
        candidates = section["candidates"]
        _require(candidates["linkage"] == linkages and candidates["gate"] == gates)
        _validate_fingerprint(candidates["fingerprint"], statuses["candidate"])
    return statuses["candidate"], unclassified


def _validate_animation_stats(stats: dict[str, Any], accepted: int) -> None:
    bones = stats["bones"]
    clips = stats["clips"]
    tracks = stats["tracks"]
    _require(bones >= accepted and clips >= accepted)
    _require(stats["frame_slots"] >= clips and tracks >= max(bones, clips))
    _require(stats["root_bones"] == accepted)
    _require(stats["root_bones"] + stats["hierarchy_edges"] == bones)
    depths = stats["hierarchy_depth"]
    _require(sum(depths.values()) == bones and depths["0"] == stats["root_bones"])
    depth = stats["maximum_hierarchy_depth"]
    if not bones:
        _require(depth == 0)
    else:
        _require(depth < bones)
        bucket = (
            "0"
            if depth == 0
            else "1"
            if depth == 1
            else "2-3"
            if depth <= 3
            else "4-7"
            if depth <= 7
            else "8+"
        )
        _require(depths[bucket] > 0)
        if depth == 0:
            _require(depths["0"] == bones)
        elif depth == 1:
            _require(not (depths["2-3"] or depths["4-7"] or depths["8+"]))
        elif depth <= 3:
            _require(not (depths["4-7"] or depths["8+"]))
        elif depth <= 7:
            _require(not depths["8+"])
    for channel in ("translation", "rotation", "scale"):
        keys = stats[f"{channel}_keys"]
        repeated = stats[f"repeated_{channel}_keys"]
        repeated_tracks = stats[f"tracks_with_repeated_{channel}"]
        _require(repeated_tracks <= min(repeated, tracks))
        _require(repeated <= keys and stats[f"root_{channel}_keys"] <= keys)
    for name in ("name_padding", "parent_padding"):
        padding = stats[name]
        _require(padding["fields"] == bones and padding["tail_bytes"] <= bones * 254)
        _require(padding["nonzero_fields"] <= min(bones, padding["nonzero_bytes"]))
        _require(padding["nonzero_bytes"] <= padding["tail_bytes"])
        _require(bool(padding["nonzero_fields"]) == bool(padding["nonzero_bytes"]))
    if accepted == 0:
        _require(stats == _animation_stats())


def _validate_model_stats(stats: dict[str, Any], models: int) -> None:
    _require(stats["models"] == models)
    _require(stats["influences"] == stats["vertices"])
    arity = stats["influence_arity"]
    nonzero = stats["nonzero_weight_arity"]
    _require(sum(arity.values()) == stats["influences"] == sum(nonzero.values()))
    _require(stats["weights"] == arity["1"] + 2 * arity["2"] + 4 * arity["4"])
    _require(
        stats["nonzero_weights"]
        == sum(int(key) * count for key, count in nonzero.items())
    )
    _require(stats["nonzero_weights"] + stats["zero_weights"] == stats["weights"])
    _require(
        stats["used_palette_entries"] + stats["unused_palette_entries"]
        == stats["palette_entries"]
    )
    _require(
        stats["records_with_unused_palette"]
        <= stats["records_with_palette"]
        <= stats["records"]
    )
    _require(stats["maximum_palette_entries"] <= stats["palette_entries"])
    _require(bool(stats["maximum_palette_entries"]) == bool(stats["palette_entries"]))
    if models == 0:
        _require(stats == _model_stats())


def _validate_weighted_stats(
    unique: dict[str, Any], occurrences: dict[str, Any]
) -> None:
    for key, value in unique.items():
        if isinstance(value, dict):
            _validate_weighted_stats(value, occurrences[key])
        elif key.startswith("maximum_"):
            _require(occurrences[key] == value)
        else:
            _require(occurrences[key] >= value)


def _validate_animation_profiles(animations: dict[str, Any]) -> None:
    totals = {
        "unique_payloads": 0,
        "member_occurrences": 0,
        "unique_bones": 0,
        "occurrence_bones": 0,
        "unique_clips": 0,
        "occurrence_clips": 0,
        "unique_tracks": 0,
        "occurrence_tracks": 0,
    }
    previous = (0, 0)
    for row in animations["bone_clip_profiles"]:
        _require(
            isinstance(row, dict)
            and row.keys()
            == {"bones", "clips", "unique_payloads", "member_occurrences"}
        )
        _require(
            all(type(row[name]) is int and 1 <= row[name] <= _MAX_COUNT for name in row)
        )
        bones, clips = row["bones"], row["clips"]
        _require(1 <= bones <= 1024 and 1 <= clips <= 2048)
        _require(previous < (bones, clips))
        previous = (bones, clips)
        unique, occurrences = row["unique_payloads"], row["member_occurrences"]
        _require(unique <= occurrences)
        totals["unique_payloads"] += unique
        totals["member_occurrences"] += occurrences
        for prefix, count in (("unique", unique), ("occurrence", occurrences)):
            totals[f"{prefix}_bones"] += bones * count
            totals[f"{prefix}_clips"] += clips * count
            totals[f"{prefix}_tracks"] += bones * clips * count
    _require(totals["unique_payloads"] == animations["unique_profile"]["accepted"])
    _require(
        totals["member_occurrences"] == animations["occurrence_profile"]["accepted"]
    )
    for prefix, section in (
        ("unique", "accepted_unique_stats"),
        ("occurrence", "accepted_occurrence_stats"),
    ):
        for name in ("bones", "clips", "tracks"):
            _require(totals[f"{prefix}_{name}"] == animations[section][name])


def _validate_link_multiplicity(animations: dict[str, Any]) -> None:
    buckets = _buckets(("0", "1", "2", "3-4", "5+"))
    links_total = 0
    previous = -1
    for row in animations["member_link_multiplicity"]:
        _require(isinstance(row, dict) and row.keys() == {"links", "members"})
        _require(
            type(row["links"]) is int
            and 0 <= row["links"] <= _MAX_COUNT
            and type(row["members"]) is int
            and 1 <= row["members"] <= _MAX_COUNT
        )
        links, members = row["links"], row["members"]
        _require(links > previous)
        previous = links
        bucket = str(links) if links <= 2 else "3-4" if links <= 4 else "5+"
        buckets[bucket] += members
        links_total += links * members
    _require(buckets == animations["member_link_buckets"])
    _require(links_total == animations["linked_candidates"])


def _validate_character(section: dict[str, Any], errors: dict[str, int]) -> None:
    candidate_count, descriptor_errors = _validate_descriptors(
        section, attachment=False
    )
    _require(errors["character-descriptors"] == descriptor_errors)
    candidates = section["candidates"]
    gate = candidates["gate"]
    accepted = gate["accepted"]
    _require(
        accepted + gate["not-attempted"] + sum(gate["rejections"].values())
        == candidate_count
    )
    _require(errors["candidate-gates"] == gate["rejections"]["unclassified"])
    models = section["models"]
    _require(models["member_occurrences"] == section["members"]["bm"])
    _require(
        models["accepted_unique_payloads"] <= min(models["unique_payloads"], accepted)
    )
    _require(models["unique_payloads"] <= models["member_occurrences"])
    _require(bool(models["unique_payloads"]) == bool(models["member_occurrences"]))
    _require(bool(models["accepted_unique_payloads"]) == bool(accepted))
    _validate_model_stats(models["candidate_occurrence_stats"], accepted)
    _validate_model_stats(
        models["unique_payload_stats"], models["accepted_unique_payloads"]
    )
    _validate_weighted_stats(
        models["unique_payload_stats"], models["candidate_occurrence_stats"]
    )
    _validate_fingerprint(models["member_fingerprint"], models["member_occurrences"])
    deformation = candidates["deformation"]
    _require(
        deformation["weighted_bones"] + deformation["unweighted_bones"]
        == deformation["animation_bones"]
    )
    _require(deformation["animation_bones"] >= accepted)
    _require(
        deformation["weighted_root_bones"] + deformation["unweighted_root_bones"]
        == accepted
    )
    _require(
        deformation["weighted_bones"]
        <= models["candidate_occurrence_stats"]["used_palette_entries"]
    )
    _require(
        deformation["candidates_with_unweighted_bones"]
        <= min(accepted, deformation["unweighted_bones"])
    )
    if accepted == 0:
        _require(deformation == _deformation_stats())
    animations = section["animations"]
    occurrences = animations["member_occurrences"]
    unique = animations["unique_payloads"]
    _require(occurrences == section["members"]["ba"] and unique <= occurrences)
    _require(bool(unique) == bool(occurrences))
    occurrence_profile = animations["occurrence_profile"]
    unique_profile = animations["unique_profile"]
    for profile, total in ((occurrence_profile, occurrences), (unique_profile, unique)):
        _require(profile["accepted"] + sum(profile["rejections"].values()) == total)
    _require(unique_profile["accepted"] <= occurrence_profile["accepted"])
    for code in BA_REJECTIONS:
        _require(
            unique_profile["rejections"][code] <= occurrence_profile["rejections"][code]
        )
    _require(
        errors["animation-members"] == occurrence_profile["rejections"]["unclassified"]
    )
    _validate_animation_stats(
        animations["accepted_unique_stats"], unique_profile["accepted"]
    )
    _validate_animation_stats(
        animations["accepted_occurrence_stats"], occurrence_profile["accepted"]
    )
    _validate_weighted_stats(
        animations["accepted_unique_stats"], animations["accepted_occurrence_stats"]
    )
    _validate_animation_profiles(animations)
    _validate_link_multiplicity(animations)
    buckets = animations["member_link_buckets"]
    _require(sum(buckets.values()) == occurrences)
    _require(animations["unreferenced_members"] == buckets["0"])
    _require(
        animations["referenced_members"] + animations["unreferenced_members"]
        == occurrences
    )
    _require(
        animations["shared_members"] == buckets["2"] + buckets["3-4"] + buckets["5+"]
    )
    links = animations["linked_candidates"]
    _require(links == sum(candidates["linkage"][name] for name in RESOLVED_LINKAGES))
    _require(
        links
        >= buckets["1"] + 2 * buckets["2"] + 3 * buckets["3-4"] + 5 * buckets["5+"]
    )
    if not buckets["5+"]:
        _require(links <= buckets["1"] + 2 * buckets["2"] + 4 * buckets["3-4"])
    _require(
        animations["referenced_unique_payloads"] <= animations["referenced_members"]
    )
    _require(
        animations["unreferenced_unique_payloads"] <= animations["unreferenced_members"]
    )
    _require(
        bool(animations["referenced_unique_payloads"])
        == bool(animations["referenced_members"])
    )
    _require(
        bool(animations["unreferenced_unique_payloads"])
        == bool(animations["unreferenced_members"])
    )
    _require(
        animations["exclusively_unreferenced_unique_payloads"]
        <= animations["unreferenced_unique_payloads"]
    )
    _require(
        animations["referenced_unique_payloads"]
        + animations["exclusively_unreferenced_unique_payloads"]
        == unique
    )
    _validate_fingerprint(animations["member_fingerprint"], occurrences)
    companions = section["companions"]
    _require(companions["member_occurrences"] == section["members"]["bin"])
    _require(companions["unique_payloads"] <= companions["member_occurrences"])
    _require(
        bool(companions["unique_payloads"]) == bool(companions["member_occurrences"])
    )
    _require(companions["total_bytes"] >= companions["member_occurrences"])
    _require(companions["maximum_printable_run"] <= companions["total_bytes"])
    alignment = companions["alignment"]
    _require(
        companions["member_occurrences"]
        >= alignment["512"]
        >= alignment["2048"]
        >= alignment["4096"]
    )
    _require(errors["companion-members"] <= companions["member_occurrences"])
    _validate_fingerprint(companions["fingerprint"], companions["member_occurrences"])


def _validate_attachments(section: dict[str, Any], errors: dict[str, int]) -> None:
    _candidates, descriptor_errors = _validate_descriptors(section, attachment=True)
    _require(errors["attachment-descriptors"] == descriptor_errors)
    static = section["static_inventory"]
    issues = static["issues"]
    _require(
        static["candidates"] + issues["skin-parse"] + issues["model-lookup"]
        == section["members"]["skin"]
    )
    _require(static["unpaired_models"] <= section["members"]["bm"])
    _require(
        static["opaque_members"]
        == sum(section["members"][name] for name in ("ba", "bin", "other"))
    )
    _require(errors["attachment-inventory"] == issues["unclassified"])
    _validate_fingerprint(
        section["member_fingerprint"], sum(section["members"].values())
    )


def validate_report(report: Any, *, require_complete: bool = False) -> None:
    """Validate the exact versioned schema and all report sum invariants."""
    _validate_shape(report, _empty_report())
    _require(report["version"] == SCHEMA_VERSION)
    discovery = report["discovery"]
    for name in ("character", "attachments"):
        _validate_pairs(discovery[name])
        section = report[name]
        _require(
            section["pairs_loaded"] + sum(section["pair_failures"].values())
            == discovery[name]["paired"]
        )
        _require(section["members"]["texture"] >= section["pairs_loaded"])
        _require(
            sum(section["members"][kind] for kind in MEMBER_KINDS if kind != "texture")
            >= section["pairs_loaded"]
        )
        if not section["pairs_loaded"]:
            _require(not any(section["members"].values()))
        _validate_fingerprint(section["pair_fingerprint"], section["pairs_loaded"])
    _require(
        sum(discovery["attachment_selection"].values())
        == discovery["attachments"]["families"]
    )
    errors = report["errors"]
    for name, error_name in (
        ("character", "character-pairs"),
        ("attachments", "attachment-pairs"),
    ):
        failures = report[name]["pair_failures"]
        _require(
            errors[error_name]
            == sum(
                failures[code]
                for code in (
                    "resource-unclassified",
                    "texture-unclassified",
                    "inventory-unclassified",
                )
            )
        )
    _validate_character(report["character"], errors)
    _validate_attachments(report["attachments"], errors)
    _require(report["unclassified_errors"] == sum(errors.values()))
    _require(report["complete"] == _is_complete(report))
    if require_complete:
        _require(report["complete"])


def make_snapshot(report: dict[str, Any]) -> dict[str, Any]:
    validate_report(report, require_complete=True)
    return {
        "schema": SNAPSHOT_SCHEMA,
        "version": SCHEMA_VERSION,
        "report": copy.deepcopy(report),
    }


def validate_snapshot(snapshot: Any) -> None:
    _require(
        isinstance(snapshot, dict)
        and snapshot.keys() == {"schema", "version", "report"}
    )
    _require(snapshot["schema"] == SNAPSHOT_SCHEMA)
    _require(type(snapshot["version"]) is int and snapshot["version"] == SCHEMA_VERSION)
    validate_report(snapshot["report"], require_complete=True)


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        _require(key not in result)
        result[key] = value
    return result


def read_snapshot(path: str | Path) -> dict[str, Any]:
    """Read a bounded UTF-8 snapshot, rejecting duplicate JSON keys."""
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(_MAX_SNAPSHOT_BYTES + 1)
        _require(len(raw) <= _MAX_SNAPSHOT_BYTES)
        snapshot = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_object_without_duplicate_keys,
            parse_constant=lambda _value: (_ for _ in ()).throw(
                CorpusReportError("Invalid JSON")
            ),
        )
        validate_snapshot(snapshot)
        return snapshot
    except (OSError, UnicodeError, ValueError, RecursionError) as error:
        raise CorpusReportError("Invalid corpus report or snapshot") from error


def _flatten(value: Any, path: str = "") -> dict[str, Any]:
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key in sorted(value):
            child_path = f"{path}.{key}" if path else key
            result.update(_flatten(value[key], child_path))
        return result
    if isinstance(value, list):
        result = {f"{path}.length": len(value)}
        for index, child in enumerate(value):
            result.update(_flatten(child, f"{path}[{index}]"))
        return result
    return {path: value}


def compare_report(report: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    """Compare only schema-validated, non-sensitive scalar fields."""
    validate_report(report, require_complete=True)
    validate_snapshot(snapshot)
    actual = _flatten(report)
    expected = _flatten(snapshot["report"])
    changes = []
    for field in sorted(actual.keys() | expected.keys()):
        actual_present = field in actual
        expected_present = field in expected
        if actual_present != expected_present or actual.get(field) != expected.get(
            field
        ):
            changes.append(
                {
                    "field": field,
                    "expected_present": expected_present,
                    "expected": expected.get(field),
                    "actual_present": actual_present,
                    "actual": actual.get(field),
                }
            )
    return {
        "schema": COMPARISON_SCHEMA,
        "version": SCHEMA_VERSION,
        "status": "drift" if changes else "match",
        "changes": changes,
    }
