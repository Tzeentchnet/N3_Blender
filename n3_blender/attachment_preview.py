"""Occurrence-selected, read-only preflight for detached attachment previews.

Logical archive paths and archive occurrence numbers are caller-supplied
inventory labels, not information encoded in a PAK.  They are compared with
the selected inventory locators; member indices and all hashes are checked
against freshly reparsed package bytes.  Nothing here assigns a socket.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from .attachment_graph import (
    ATTACHMENT_GRAPH_PROFILE,
    ArchiveIdentity,
    AttachmentGraph,
    AttachmentPreviewBudgetError,
    Dependency,
    DependencyState,
    EntityIdentity,
    EntityKind,
    MemberIdentity,
    archive_locator,
    build_preview_attachment_graph,
    check_preview_descriptor_budget,
    fingerprint_text,
    member_locator,
)
from .errors import N3FormatError
from .model import ModelFile
from .package import _MAX_SOURCE_SIZE, PackageEntry, PackageFile, load_pak, parse_pak
from .skin import SkinFile, SkinReference, _sized_ascii_at
from .texture import TextureImage, parse_36t

ATTACHMENT_PREVIEW_PROFILE = "n3.attachment.detached-preview-v1"
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def _digest(value: object, label: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{label} must be a lowercase SHA-256 digest")
    return value


def _index(value: object, label: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} must be a nonnegative integer")
    return value


@dataclass(frozen=True)
class ArchiveOccurrence:
    """The redacted archive locator emitted by the attachment inventory."""

    path_sha256: str
    source_sha256: str
    occurrence: int

    def __post_init__(self) -> None:
        _digest(self.path_sha256, "archive path hash")
        _digest(self.source_sha256, "archive hash")
        _index(self.occurrence, "archive occurrence")

    @classmethod
    def from_identity(cls, identity: ArchiveIdentity) -> ArchiveOccurrence:
        return cls(
            fingerprint_text(identity.relative_path),
            identity.source_sha256,
            identity.occurrence,
        )

    @classmethod
    def from_dict(cls, value: object) -> ArchiveOccurrence:
        if not isinstance(value, dict) or set(value) != {
            "archive_path_sha256",
            "archive_sha256",
            "archive_occurrence",
        }:
            raise ValueError("archive locator must contain the three inventory fields")
        return cls(
            value["archive_path_sha256"],
            value["archive_sha256"],
            value["archive_occurrence"],
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "archive_path_sha256": self.path_sha256,
            "archive_sha256": self.source_sha256,
            "archive_occurrence": self.occurrence,
        }


@dataclass(frozen=True)
class MemberOccurrence:
    """A PAK entry index is its member occurrence, even for identical bytes."""

    archive: ArchiveOccurrence
    index: int
    path_sha256: str
    size: int
    source_sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.archive, ArchiveOccurrence):
            raise TypeError("member occurrence requires an archive locator")
        _index(self.index, "member index")
        _digest(self.path_sha256, "member path hash")
        _index(self.size, "member size")
        _digest(self.source_sha256, "member hash")

    @classmethod
    def from_identity(cls, identity: MemberIdentity) -> MemberOccurrence:
        return cls(
            ArchiveOccurrence.from_identity(identity.archive),
            identity.index,
            fingerprint_text(identity.relative_path),
            identity.size,
            identity.source_sha256,
        )

    @classmethod
    def from_inventory(cls, value: object) -> MemberOccurrence:
        if not isinstance(value, dict):
            raise ValueError("descriptor occurrence must be an inventory member object")  # noqa: TRY004
        member = value.get("member")
        if not isinstance(member, dict) or set(member) != {
            "archive_path_sha256",
            "archive_sha256",
            "archive_occurrence",
            "member_index",
            "member_sha256",
        }:
            raise ValueError("descriptor member locator has invalid inventory fields")
        if "kind" in value and value["kind"] != EntityKind.DESCRIPTOR.value:
            raise ValueError("inventory member is not a descriptor")
        if "archive_role" in value and value["archive_role"] != "resource":
            raise ValueError("descriptor must come from the resource archive")
        return cls(
            ArchiveOccurrence.from_dict(
                {
                    key: member[key]
                    for key in (
                        "archive_path_sha256",
                        "archive_sha256",
                        "archive_occurrence",
                    )
                }
            ),
            member["member_index"],
            value.get("member_path_sha256"),
            value.get("size"),
            member["member_sha256"],
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "member": {
                **self.archive.to_dict(),
                "member_index": self.index,
                "member_sha256": self.source_sha256,
            },
            "member_path_sha256": self.path_sha256,
            "size": self.size,
        }


@dataclass(frozen=True)
class AttachmentSelection:
    resource_archive: ArchiveOccurrence
    texture_archive: ArchiveOccurrence
    descriptor: MemberOccurrence

    def __post_init__(self) -> None:
        if not isinstance(self.resource_archive, ArchiveOccurrence) or not isinstance(
            self.texture_archive, ArchiveOccurrence
        ):
            raise TypeError("selection requires two archive locators")
        if not isinstance(self.descriptor, MemberOccurrence):
            raise TypeError("selection requires a descriptor occurrence")
        if self.descriptor.archive != self.resource_archive:
            raise ValueError(
                "descriptor occurrence is not in the selected resource archive"
            )
        if (
            self.resource_archive.path_sha256 == self.texture_archive.path_sha256
            and self.resource_archive.occurrence == self.texture_archive.occurrence
        ):
            raise ValueError(
                "resource and texture must be distinct archive occurrences"
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "resource_archive": self.resource_archive.to_dict(),
            "texture_archive": self.texture_archive.to_dict(),
            "descriptor": self.descriptor.to_dict(),
        }


def parse_attachment_selection(value: str) -> AttachmentSelection:
    """Read explicit locators copied from one occurrence-inventory pair."""

    def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, item in pairs:
            if key in result:
                raise ValueError(f"duplicate selection key {key!r}")
            result[key] = item
        return result

    try:
        data = json.loads(value, object_pairs_hook=unique_keys)
    except (TypeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError(f"invalid occurrence selection JSON: {error}") from error
    if not isinstance(data, dict) or set(data) != {
        "resource_archive",
        "texture_archive",
        "descriptor",
    }:
        raise ValueError(
            "selection requires resource_archive, texture_archive and descriptor"
        )
    return AttachmentSelection(
        ArchiveOccurrence.from_dict(data["resource_archive"]),
        ArchiveOccurrence.from_dict(data["texture_archive"]),
        MemberOccurrence.from_inventory(data["descriptor"]),
    )


@dataclass(frozen=True)
class AttachmentPackagePair:
    resource_archive: ArchiveIdentity
    texture_archive: ArchiveIdentity
    resource_package: PackageFile
    texture_package: PackageFile

    def __post_init__(self) -> None:
        if not isinstance(self.resource_archive, ArchiveIdentity) or not isinstance(
            self.texture_archive, ArchiveIdentity
        ):
            raise TypeError("package pair requires logical archive identities")
        if not isinstance(self.resource_package, PackageFile) or not isinstance(
            self.texture_package, PackageFile
        ):
            raise TypeError("package pair requires two parsed packages")
        if (
            self.resource_archive.relative_path.casefold()
            == self.texture_archive.relative_path.casefold()
            and self.resource_archive.occurrence == self.texture_archive.occurrence
        ):
            raise ValueError(
                "resource and texture must be distinct archive occurrences"
            )


def load_attachment_pair(
    resource_path: str | Path,
    texture_path: str | Path,
    *,
    resource_logical_path: str,
    texture_logical_path: str,
    resource_occurrence: int,
    texture_occurrence: int,
) -> AttachmentPackagePair:
    """Load exactly the two chosen files; never discover a sibling or extract."""
    if not resource_path or not texture_path:
        raise N3FormatError("explicit resource and texture package paths are required")
    resource_source = Path(resource_path)
    texture_source = Path(texture_path)
    if resource_source.samefile(texture_source):
        raise N3FormatError("resource and texture selections refer to the same file")
    resource = load_pak(resource_source)
    texture = load_pak(texture_source)
    resource_archive = ArchiveIdentity(
        resource_logical_path, resource.source_sha256, resource_occurrence
    )
    texture_archive = ArchiveIdentity(
        texture_logical_path, texture.source_sha256, texture_occurrence
    )
    for source, identity in (
        (resource_source, resource_archive),
        (texture_source, texture_archive),
    ):
        if (
            source.name.casefold()
            != PurePosixPath(identity.relative_path).name.casefold()
        ):
            raise N3FormatError(
                "logical archive basename does not match the selected file"
            )
    return AttachmentPackagePair(resource_archive, texture_archive, resource, texture)


@dataclass(frozen=True)
class PreviewDiagnostic:
    code: str
    severity: str
    message: str
    offset: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "offset": self.offset,
        }


@dataclass(frozen=True)
class PreviewTexture:
    reference: SkinReference
    dependency: Dependency
    pass_index: int | None
    slot_index: int | None
    member: MemberIdentity | None
    image: TextureImage | None


@dataclass(frozen=True)
class AttachmentPreflight:
    selection: AttachmentSelection
    pair: AttachmentPackagePair
    graph: AttachmentGraph | None
    descriptor_member: MemberIdentity | None
    descriptor: SkinFile | None
    model_member: MemberIdentity | None
    model: ModelFile | None
    dependencies: tuple[Dependency, ...]
    textures: tuple[PreviewTexture, ...]
    diagnostics: tuple[PreviewDiagnostic, ...]
    partial: bool

    @property
    def can_import(self) -> bool:
        if (
            self.graph is None
            or not self.graph.preview_subset
            or type(self.pair.resource_package) is not PackageFile
            or type(self.pair.texture_package) is not PackageFile
            or self.descriptor_member is None
            or self.descriptor is None
            or self.model_member is None
            or self.model is None
            or any(item.severity == "error" for item in self.diagnostics)
        ):
            return False
        if (
            self.selection.resource_archive
            != ArchiveOccurrence.from_identity(self.pair.resource_archive)
            or self.selection.texture_archive
            != ArchiveOccurrence.from_identity(self.pair.texture_archive)
            or self.selection.descriptor
            != MemberOccurrence.from_identity(self.descriptor_member)
            or self.descriptor.source_sha256 != self.descriptor_member.source_sha256
            or self.descriptor.source_size != self.descriptor_member.size
            or self.model.source_sha256 != self.model_member.source_sha256
            or self.model.source_size != self.model_member.size
            or self.model.file_marker != 1
            or not self.model.records
            or len(self.model.records) != len(self.descriptor.passes)
        ):
            return False
        descriptor_entity = EntityIdentity(
            EntityKind.DESCRIPTOR, self.descriptor_member
        )
        if self.dependencies != tuple(
            item for item in self.graph.dependencies if item.source == descriptor_entity
        ):
            return False
        models = tuple(
            item for item in self.dependencies if item.target_kind is EntityKind.MODEL
        )
        if (
            len(models) != 1
            or models[0].state is not DependencyState.RESOLVED
            or models[0].target_archive != self.pair.resource_archive
            or models[0].alternatives[0].source != self.model_member
        ):
            return False
        references = tuple(
            item for item in self.descriptor.references if item.kind == "texture"
        )
        texture_dependencies = tuple(
            item for item in self.dependencies if item.target_kind is EntityKind.TEXTURE
        )
        if tuple(item.reference for item in self.textures) != references or len(
            texture_dependencies
        ) != len(self.textures):
            return False
        try:
            positions = _pass_slots(self.descriptor)
        except N3FormatError:
            return False
        unresolved = False
        for item in self.textures:
            dependency = item.dependency
            if (
                dependency not in self.dependencies
                or dependency.target_kind is not EntityKind.TEXTURE
                or dependency.target_archive != self.pair.texture_archive
                or dependency.reference_sha256 != fingerprint_text(item.reference.path)
                or dependency.evidence[0].location.offset != item.reference.offset
                or dependency.evidence[0].location.length != item.reference.encoded_size
                or (item.pass_index, item.slot_index)
                != positions.get(item.reference.offset, (None, None))
            ):
                return False
            if dependency.state is DependencyState.RESOLVED:
                if (
                    item.member is None
                    or item.image is None
                    or dependency.alternatives[0].source != item.member
                    or item.image.source_sha256 != item.member.source_sha256
                    or item.image.source_size != item.member.size
                ):
                    return False
            elif dependency.state in {
                DependencyState.MISSING,
                DependencyState.AMBIGUOUS,
            }:
                if item.member is not None or item.image is not None:
                    return False
                unresolved = True
            else:
                return False
        return self.partial == unresolved


def _reparse_package(package: PackageFile, label: str) -> PackageFile:
    source = package.source_bytes
    if type(source) is not bytes:
        try:
            source_view = memoryview(source)
        except (TypeError, ValueError) as error:
            raise N3FormatError(f"{label}: invalid package source buffer") from error
        if source_view.nbytes > _MAX_SOURCE_SIZE:
            raise N3FormatError(f"{label}: PAK file exceeds {_MAX_SOURCE_SIZE} bytes")
        source = source_view.tobytes()
    parsed = parse_pak(source, label=label)
    decompressed = package.decompressed_bytes
    if (
        package.entries != parsed.entries
        or package.source_size != parsed.source_size
        or package.source_sha256 != parsed.source_sha256
        or package.decompressed_size != parsed.decompressed_size
        or package.decompressed_sha256 != parsed.decompressed_sha256
        or decompressed != parsed.decompressed_bytes
        or package.format_profile != parsed.format_profile
        or package.byte_order != parsed.byte_order
    ):
        raise N3FormatError(f"{label}: loaded package identity or contents changed")
    if type(decompressed) is not bytes:
        return parsed
    # Keep canonical parsed metadata but release the verified duplicate byte buffer.
    return replace(parsed, decompressed_bytes=decompressed)


def _member(
    package: PackageFile, archive: ArchiveIdentity, entry: PackageEntry
) -> MemberIdentity:
    return MemberIdentity(
        archive, entry.index, entry.name, entry.size, package.member_sha256(entry)
    )


def _entry_for_member(
    package: PackageFile, archive: ArchiveIdentity, identity: MemberIdentity
) -> PackageEntry:
    if identity.archive != archive or identity.index >= len(package.entries):
        raise N3FormatError("dependency member is outside its selected archive")
    entry = package.entries[identity.index]
    if _member(package, archive, entry) != identity:
        raise N3FormatError("dependency member occurrence no longer matches package")
    return entry


def _pass_slots(skin: SkinFile) -> dict[int, tuple[int, int | None]]:
    references = {
        reference.offset: reference
        for reference in skin.references
        if reference.kind == "texture"
    }
    positions: dict[int, tuple[int, int | None]] = {}
    for pass_index, skin_pass in enumerate(skin.passes):
        cursor = skin_pass.offset + 5 + len(skin_pass.effect.encode("ascii")) + 4
        for slot_index, path in enumerate(skin_pass.textures):
            encoded_size = 5 + len(path.encode("ascii"))
            if path:
                reference = references.get(cursor)
                if (
                    reference is None
                    or reference.path != path
                    or reference.encoded_size != encoded_size
                ):
                    raise N3FormatError(
                        "material pass texture occurrence is not inventoried"
                    )
                positions[cursor] = (pass_index, slot_index)
            cursor += encoded_size
        for reference in skin_pass.tail_references:
            if reference.kind == "texture":
                positions[reference.offset] = (pass_index, None)
    return positions


def _untracked_texture_offsets(skin: SkinFile) -> tuple[int, ...]:
    known = {
        reference.offset for reference in skin.references if reference.kind == "texture"
    }
    offsets = []
    for offset in range(8, max(8, len(skin.source_bytes) - 3)):
        parsed = _sized_ascii_at(skin.source_bytes, offset)
        if parsed is None:
            continue
        path, _ = parsed
        suffix = PurePosixPath(path.replace("\\", "/")).suffix.casefold()
        if suffix in {".dds", ".bmp"} and offset not in known:
            offsets.append(offset)
    return tuple(offsets)


def preflight_attachment_preview(
    pair: AttachmentPackagePair,
    selection: AttachmentSelection,
    *,
    allow_partial_untextured: bool = False,
) -> AttachmentPreflight:
    """Revalidate and decode a selected occurrence before any Blender mutation."""
    if not isinstance(pair, AttachmentPackagePair) or not isinstance(
        selection, AttachmentSelection
    ):
        raise TypeError("preflight requires an explicit pair and occurrence selection")
    if type(allow_partial_untextured) is not bool:
        raise TypeError("partial preview permission must be a boolean")
    diagnostics: list[PreviewDiagnostic] = []
    graph = None
    descriptor_member = None
    descriptor = None
    model_member = None
    model = None
    dependencies: tuple[Dependency, ...] = ()
    textures: list[PreviewTexture] = []
    partial = False

    def result() -> AttachmentPreflight:
        return AttachmentPreflight(
            selection,
            pair,
            graph,
            descriptor_member,
            descriptor,
            model_member,
            model,
            dependencies,
            tuple(textures),
            tuple(diagnostics),
            partial,
        )

    for role, expected, actual in (
        ("resource", selection.resource_archive, pair.resource_archive),
        ("texture", selection.texture_archive, pair.texture_archive),
    ):
        if expected != ArchiveOccurrence.from_identity(actual):
            diagnostics.append(
                PreviewDiagnostic(
                    f"{role}-archive-stale",
                    "error",
                    f"{role} archive logical identity, occurrence, or hash differs from selection",
                )
            )
    if diagnostics:
        return result()
    try:
        resource = _reparse_package(pair.resource_package, "resource package")
        texture = _reparse_package(pair.texture_package, "texture package")
    except N3FormatError as error:
        diagnostics.append(PreviewDiagnostic("package-stale", "error", str(error)))
        return result()
    if (
        resource.source_sha256 != pair.resource_archive.source_sha256
        or texture.source_sha256 != pair.texture_archive.source_sha256
    ):
        diagnostics.append(
            PreviewDiagnostic(
                "package-stale",
                "error",
                "loaded package hash differs from its archive identity",
            )
        )
        return result()

    # Subsequent metadata must use the same verified packages as the scan.
    pair = AttachmentPackagePair(
        pair.resource_archive, pair.texture_archive, resource, texture
    )
    index = selection.descriptor.index
    if index >= len(resource.entries):
        diagnostics.append(
            PreviewDiagnostic(
                "descriptor-stale",
                "error",
                "descriptor member index is outside the resource package",
            )
        )
        return result()
    entry = resource.entries[index]
    try:
        candidate = MemberIdentity(
            pair.resource_archive,
            entry.index,
            entry.name,
            entry.size,
            selection.descriptor.source_sha256,
        )
    except ValueError as error:
        diagnostics.append(PreviewDiagnostic("descriptor-unsafe", "error", str(error)))
        return result()
    if MemberOccurrence.from_identity(candidate) != selection.descriptor:
        diagnostics.append(
            PreviewDiagnostic(
                "descriptor-stale",
                "error",
                "descriptor member index, path, size, or hash differs from selection",
            )
        )
        return result()
    if PurePosixPath(candidate.relative_path).suffix.casefold() != ".skin":
        diagnostics.append(
            PreviewDiagnostic(
                "descriptor-unsupported",
                "error",
                "selected member is not a descriptor",
            )
        )
        return result()
    try:
        check_preview_descriptor_budget(entry)
        descriptor_member = _member(resource, pair.resource_archive, entry)
    except AttachmentPreviewBudgetError as error:
        diagnostics.append(
            PreviewDiagnostic("preview-budget-exceeded", "error", str(error))
        )
        return result()
    except ValueError as error:
        diagnostics.append(PreviewDiagnostic("descriptor-unsafe", "error", str(error)))
        return result()
    if MemberOccurrence.from_identity(descriptor_member) != selection.descriptor:
        diagnostics.append(
            PreviewDiagnostic(
                "descriptor-stale",
                "error",
                "descriptor member index, path, size, or hash differs from selection",
            )
        )
        return result()
    try:
        scan = build_preview_attachment_graph(
            resource,
            texture,
            resource_archive=pair.resource_archive,
            texture_archive=pair.texture_archive,
            descriptor_member=descriptor_member,
        )
    except AttachmentPreviewBudgetError as error:
        diagnostics.append(
            PreviewDiagnostic("preview-budget-exceeded", "error", str(error))
        )
        return result()
    except (N3FormatError, ValueError) as error:
        diagnostics.append(
            PreviewDiagnostic(
                "inventory-unsafe",
                "error",
                f"selected package inventory is unsafe: {error}",
            )
        )
        return result()
    graph = scan.graph
    descriptor = scan.descriptor
    descriptor_entity = EntityIdentity(EntityKind.DESCRIPTOR, descriptor_member)
    dependencies = tuple(
        item for item in graph.dependencies if item.source == descriptor_entity
    )
    models = tuple(
        item for item in dependencies if item.target_kind is EntityKind.MODEL
    )
    if scan.descriptor_error is not None:
        diagnostics.append(
            PreviewDiagnostic(
                "descriptor-parse-unsupported", "error", scan.descriptor_error
            )
        )
    if len(models) != 1:
        diagnostics.append(
            PreviewDiagnostic(
                "model-reference-unsupported",
                "error",
                f"expected one inventoried model reference, found {len(models)}",
            )
        )
        return result()
    model_dependency = models[0]
    if model_dependency.state is not DependencyState.RESOLVED:
        diagnostics.append(
            PreviewDiagnostic(
                f"model-{model_dependency.state.value}",
                "error",
                f"model dependency is {model_dependency.state.value}; "
                f"{len(model_dependency.alternatives)} alternative occurrence(s)",
                model_dependency.evidence[0].location.offset,
            )
        )
        return result()
    if descriptor is None:
        return result()
    for offset in _untracked_texture_offsets(descriptor):
        diagnostics.append(
            PreviewDiagnostic(
                "texture-unsafe-or-uninventoried",
                "error",
                "a texture-like sized string is not a safe inventoried reference",
                offset,
            )
        )
    model_member = model_dependency.alternatives[0].source
    try:
        _entry_for_member(resource, pair.resource_archive, model_member)
        model = scan.model
        if model is None:
            raise N3FormatError("resolved model occurrence was not decoded")
    except N3FormatError as error:
        diagnostics.append(
            PreviewDiagnostic("model-parse-unsupported", "error", str(error))
        )
        return result()
    if model.file_marker != 1 or not model.records:
        diagnostics.append(
            PreviewDiagnostic(
                "model-unsupported",
                "error",
                f"marker {model.file_marker} with {len(model.records)} records is not a supported "
                "nonempty marker-1 model",
            )
        )
        return result()
    if len(model.records) != len(descriptor.passes):
        diagnostics.append(
            PreviewDiagnostic(
                "pass-count-mismatch",
                "error",
                f"model has {len(model.records)} records but descriptor has "
                f"{len(descriptor.passes)} passes; no assignment is inferred",
            )
        )
    try:
        positions = _pass_slots(descriptor)
    except N3FormatError as error:
        diagnostics.append(
            PreviewDiagnostic("pass-occurrence-mismatch", "error", str(error))
        )
        return result()

    by_offset: dict[int, list[Dependency]] = {}
    for dependency in dependencies:
        if dependency.target_kind is EntityKind.TEXTURE:
            location = dependency.evidence[0].location
            by_offset.setdefault(location.offset, []).append(dependency)
    image_cache: dict[MemberIdentity, TextureImage] = {}
    for reference in descriptor.references:
        if reference.kind != "texture":
            continue
        candidates = by_offset.get(reference.offset, [])
        if (
            len(candidates) != 1
            or candidates[0].reference_sha256 != fingerprint_text(reference.path)
            or candidates[0].evidence[0].location.length != reference.encoded_size
            or candidates[0].target_archive != pair.texture_archive
        ):
            diagnostics.append(
                PreviewDiagnostic(
                    "texture-occurrence-mismatch",
                    "error",
                    "texture reference does not match exactly one inventoried occurrence",
                    reference.offset,
                )
            )
            continue
        dependency = candidates[0]
        pass_index, slot_index = positions.get(reference.offset, (None, None))
        texture_member = None
        image = None
        if dependency.state is DependencyState.RESOLVED:
            texture_member = dependency.alternatives[0].source
            try:
                texture_entry = _entry_for_member(
                    texture, pair.texture_archive, texture_member
                )
                image = image_cache.get(texture_member)
                if image is None:
                    image = parse_36t(
                        texture.member_bytes(texture_entry), label="texture occurrence"
                    )
                    image_cache[texture_member] = image
            except N3FormatError as error:
                diagnostics.append(
                    PreviewDiagnostic(
                        "texture-parse-unsupported",
                        "error",
                        str(error),
                        reference.offset,
                    )
                )
        elif dependency.state in {DependencyState.MISSING, DependencyState.AMBIGUOUS}:
            partial = allow_partial_untextured
            diagnostics.append(
                PreviewDiagnostic(
                    f"texture-{dependency.state.value}",
                    "warning" if allow_partial_untextured else "error",
                    f"texture dependency is {dependency.state.value}; "
                    f"{len(dependency.alternatives)} alternative occurrence(s); "
                    "only an explicitly requested untextured diagnostic is permitted",
                    reference.offset,
                )
            )
        else:
            diagnostics.append(
                PreviewDiagnostic(
                    f"texture-{dependency.state.value}",
                    "error",
                    f"texture dependency is {dependency.state.value}",
                    reference.offset,
                )
            )
        textures.append(
            PreviewTexture(
                reference,
                dependency,
                pass_index,
                slot_index,
                texture_member,
                image,
            )
        )
    if sum(len(items) for items in by_offset.values()) != len(textures):
        diagnostics.append(
            PreviewDiagnostic(
                "texture-occurrence-mismatch",
                "error",
                "inventoried texture references do not match descriptor occurrences",
            )
        )
    return result()


def _archive_data(identity: ArchiveIdentity) -> dict[str, object]:
    return {
        **archive_locator(identity),
        "logical_path": identity.relative_path,
    }


def _member_data(
    identity: MemberIdentity, pair: AttachmentPackagePair
) -> dict[str, object]:
    if identity.archive == pair.resource_archive:
        package = pair.resource_package
    elif identity.archive == pair.texture_archive:
        package = pair.texture_package
    else:
        raise ValueError("metadata member is outside the selected package pair")
    entry = _entry_for_member(package, identity.archive, identity)
    return {
        **member_locator(identity),
        "archive": _archive_data(identity.archive),
        "member_path": identity.relative_path,
        "member_path_sha256": fingerprint_text(identity.relative_path),
        "size": identity.size,
        "occurrence_basis": "package-entry-index",
        "offset": entry.offset,
        "offset_basis": "decompressed-package",
        "entry_flags": entry.flags,
    }


def _package_data(package: PackageFile) -> dict[str, object]:
    return {
        "format_profile": package.format_profile,
        "byte_order": package.byte_order,
        "source_size": package.source_size,
        "source_sha256": package.source_sha256,
        "decompressed_size": package.decompressed_size,
        "decompressed_sha256": package.decompressed_sha256,
    }


def preview_metadata(
    preflight: AttachmentPreflight, *, scale: float
) -> dict[str, object]:
    """Serialize provenance and explicitly unresolved attachment semantics."""
    if not preflight.can_import:
        raise ValueError("cannot describe an invalid detached preview")
    if (
        isinstance(scale, bool)
        or not isinstance(scale, (int, float))
        or not math.isfinite(scale)
        or scale <= 0
    ):
        raise ValueError("preview scale must be a positive finite number")
    pair = preflight.pair
    texture_by_offset = {item.reference.offset: item for item in preflight.textures}
    dependencies = []
    for dependency in preflight.dependencies:
        location = dependency.evidence[0].location
        texture = texture_by_offset.get(location.offset)
        dependencies.append(
            {
                "kind": dependency.target_kind.value,
                "state": dependency.state.value,
                "label": dependency.label.value,
                "reference_sha256": dependency.reference_sha256,
                "offset": location.offset,
                "length": location.length,
                "pass_index": texture.pass_index if texture else None,
                "slot_index": texture.slot_index if texture else None,
                "target_archive": _archive_data(dependency.target_archive),
                "alternatives": [
                    {
                        "kind": candidate.kind.value,
                        "member": _member_data(candidate.source, pair),
                    }
                    for candidate in dependency.alternatives
                ],
            }
        )
    return {
        "profile": ATTACHMENT_PREVIEW_PROFILE,
        "graph_profile": ATTACHMENT_GRAPH_PROFILE,
        "graph_scope": "selected-detached-preview-dependencies",
        "selection": preflight.selection.to_dict(),
        "resource_archive": _archive_data(pair.resource_archive),
        "texture_archive": _archive_data(pair.texture_archive),
        "packages": {
            "resource": _package_data(pair.resource_package),
            "texture": _package_data(pair.texture_package),
        },
        "descriptor": _member_data(preflight.descriptor_member, pair),
        "model": _member_data(preflight.model_member, pair),
        "descriptor_profile": preflight.descriptor.format_profile,
        "model_profile": preflight.model.format_profile,
        "model_marker": preflight.model.file_marker,
        "material_passes": [
            {
                "index": index,
                "offset": item.offset,
                "length": item.encoded_size,
                "opaque_tail_offset": item.opaque_tail.offset,
                "opaque_tail_size": item.opaque_tail.size,
            }
            for index, item in enumerate(preflight.descriptor.passes)
        ],
        "model_records": [
            {
                "index": index,
                "name": item.name,
                "flags": item.flags,
                "header_size": item.header_size,
                "has_source_record_transform": item.has_transform,
                "source_record_transform": item.transform
                if item.has_transform
                else None,
                "stream_trailer_count": len(item.stream_trailers),
                "embedded_materials": [
                    {
                        "index": material_index,
                        "name": material.name,
                        "name_tail": material.name_tail,
                        "texture_references": material.textures,
                    }
                    for material_index, material in enumerate(item.materials)
                ],
            }
            for index, item in enumerate(preflight.model.records)
        ],
        "texture_profiles": [
            {
                "reference_offset": item.reference.offset,
                "reference_length": item.reference.encoded_size,
                "pass_index": item.pass_index,
                "slot_index": item.slot_index,
                "member": _member_data(item.member, pair) if item.member else None,
                "profile": item.image.format_profile if item.image else None,
                "byte_order": item.image.byte_order if item.image else None,
                "dimension": item.image.dimension if item.image else None,
                "preview_layer": item.image.preview_layer if item.image else None,
            }
            for item in preflight.textures
        ],
        "dependencies": dependencies,
        "diagnostics": [item.to_dict() for item in preflight.diagnostics],
        "partial_untextured": preflight.partial,
        "axis_conversion": {
            "value": "x,-z,y",
            "evidence": "preview-only",
            "verified": False,
        },
        "scale": {"value": scale, "evidence": "preview-only", "verified": False},
        "material_assignment": "record-order-preview-hypothesis",
        "socket": {"state": "unknown", "identifier": None},
        "attachment_local_transform": {"state": "unknown", "value": None},
        "character_asset_relationship": {"state": "unknown"},
        "limitations": [
            "Detached diagnostic only; no character, socket, or local transform is established.",
            "The preview graph covers selected dependencies only; it is not a research inventory.",
            "Archive logical paths and occurrence numbers are caller-supplied inventory labels.",
            "Axis, scale, record transforms, material roles and pass assignment are preview hypotheses.",
            "Effect and ancillary texture semantics are not established.",
            "Embedded model-material texture references are retained but are not used as a fallback.",
        ],
    }
