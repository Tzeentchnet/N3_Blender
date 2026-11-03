"""Read-only, occurrence-based evidence for attachment research.

The graph never derives an attachment from matching names or hashes.  Its
serialized form contains hashes and structural locations, not source data or
host paths.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import PurePosixPath

from .animation import CHARACTER_HIERARCHY_PROFILE, parse_character_ba
from .binary import BinaryReader
from .errors import N3FormatError
from .model import ModelFile, parse_bm
from .package import PackageEntry, PackageFile
from .skin import SKIN_SCAN_RECORD_BUDGET, SkinFile, parse_skin

ATTACHMENT_GRAPH_PROFILE = "n3.attachment-evidence-graph-v2"
ATTACHMENT_INVENTORY_PROFILE = "n3.attachment-pair-inventory-v1"
PREVIEW_MAX_PACKAGE_MEMBERS = 4096
PREVIEW_MAX_DESCRIPTOR_BYTES = 256 * 1024
PREVIEW_MAX_DESCRIPTOR_RECORDS = 512
PREVIEW_MAX_DEPENDENCY_ALTERNATIVES = 4096
PREVIEW_MAX_DEPENDENCY_HASH_BYTES = 128 * 1024 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_SUFFIX = re.compile(r"\.[A-Za-z0-9]{1,16}\Z")
_WINDOWS_DEVICES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "CONIN$",
    "CONOUT$",
    *(f"COM{index}" for index in "123456789¹²³"),
    *(f"LPT{index}" for index in "123456789¹²³"),
}


class EvidenceLabel(str, Enum):
    OBSERVED = "observed"
    INFERRED = "inferred"
    PREVIEW_ONLY = "preview-only"
    UNKNOWN = "unknown"


class EvidenceBasis(str, Enum):
    SOURCE_RECORD = "source-record"
    RELATIONSHIP_RECORD = "relationship-record"
    RUNTIME_OBSERVATION = "runtime-observation"
    NAME_MATCH = "name-match"
    HASH_MATCH = "hash-match"
    HEURISTIC = "heuristic"


class EvidenceSourceKind(str, Enum):
    RESEARCH_RECORD = "research-record"
    RUNTIME_CAPTURE = "runtime-capture"


class DependencyState(str, Enum):
    RESOLVED = "resolved"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    UNSAFE = "unsafe"
    UNSUPPORTED = "unsupported"
    ERROR = "error"


class EntityKind(str, Enum):
    DESCRIPTOR = "descriptor"
    MODEL = "model"
    TEXTURE = "texture"
    EFFECT = "effect"
    ANIMATION = "animation"
    CLIP = "clip"
    BONE = "bone"
    PALETTE = "palette"
    PALETTE_ENTRY = "palette-entry"
    TABLE = "table"
    TABLE_ROW = "table-row"
    OPAQUE_COMPANION = "opaque-companion"
    CHARACTER = "character"
    LOADOUT = "loadout"
    ASSET_INSTANCE = "asset-instance"
    RUNTIME_INSTANCE = "runtime-instance"
    SOCKET = "socket"


class EdgeKind(str, Enum):
    ARCHIVE_MEMBER = "archive-member"
    MEMBER_ENTITY = "member-entity"
    EVIDENCE_SOURCE_ENTITY = "evidence-source-entity"
    DESCRIPTOR_MODEL = "descriptor-model"
    DESCRIPTOR_TEXTURE = "descriptor-texture"
    DESCRIPTOR_EFFECT = "descriptor-effect"
    ANIMATION_CLIP = "animation-clip"
    ANIMATION_BONE = "animation-bone"
    MODEL_PALETTE = "model-palette"
    PALETTE_ENTRY = "palette-entry"


class PaletteWeightBasis(str, Enum):
    RIGID_IMPLICIT_UNIT = "rigid-implicit-unit"
    SOURCE_WEIGHT_STREAM = "source-weight-stream"


class IssueKind(str, Enum):
    DESCRIPTOR_PARSE_REJECTED = "descriptor-parse-rejected"
    MODEL_PARSE_REJECTED = "model-parse-rejected"
    ANIMATION_PARSE_REJECTED = "animation-parse-rejected"


class BindingClaim(str, Enum):
    CHARACTER_ASSET = "character-asset"
    ASSET_SOCKET = "asset-socket"
    LOCAL_TRANSFORM = "local-transform"
    TRANSFORM_CONVENTION = "transform-convention"


class MatrixLayout(str, Enum):
    ROW_MAJOR_3X4 = "row-major-3x4"
    COLUMN_MAJOR_3X4 = "column-major-3x4"
    ROW_MAJOR_4X4 = "row-major-4x4"
    COLUMN_MAJOR_4X4 = "column-major-4x4"


class VectorConvention(str, Enum):
    ROW = "row-vector"
    COLUMN = "column-vector"


class Handedness(str, Enum):
    LEFT = "left"
    RIGHT = "right"


class Axis(str, Enum):
    X = "x"
    NEGATIVE_X = "-x"
    Y = "y"
    NEGATIVE_Y = "-y"
    Z = "z"
    NEGATIVE_Z = "-z"


class TransformSpace(str, Enum):
    BONE_LOCAL = "bone-local"
    SOCKET_LOCAL = "socket-local"


def _relative_identity(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("identity path must be a string")
    normalized = value.replace("\\", "/")
    parts = normalized.split("/")
    if (
        not normalized
        or len(normalized) > 4096
        or any(
            character in '<>:"|?*' or unicodedata.category(character).startswith("C")
            for character in normalized
        )
        or any(
            part in {"", ".", ".."}
            or part.rstrip(" .") != part
            or part.split(".", 1)[0].rstrip(" ").upper() in _WINDOWS_DEVICES
            for part in parts
        )
    ):
        raise ValueError("unsafe relative identity")
    return normalized


def fingerprint_text(value: str) -> str:
    """Hash an untrusted name or reference without retaining it in the graph."""
    if not isinstance(value, str):
        raise TypeError("fingerprinted value must be a string")
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()


def _check_digest(value: str) -> None:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError("expected a lowercase SHA-256 digest")


def _check_index(value: int) -> None:
    if type(value) is not int or value < 0:
        raise ValueError("indices and offsets must be nonnegative integers")


def _check_indices(value: tuple[int, ...], *, required: bool = False) -> None:
    if not isinstance(value, tuple) or (required and not value):
        raise ValueError("indices must be an immutable tuple")
    for item in value:
        _check_index(item)


def _check_enum(value: object, enum_type: type[Enum]) -> None:
    if not isinstance(value, enum_type):
        raise TypeError(f"expected {enum_type.__name__}")


@dataclass(frozen=True)
class ArchiveIdentity:
    relative_path: str
    source_sha256: str
    occurrence: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "relative_path", _relative_identity(self.relative_path)
        )
        _check_digest(self.source_sha256)
        _check_index(self.occurrence)


@dataclass(frozen=True)
class MemberIdentity:
    archive: ArchiveIdentity
    index: int
    relative_path: str
    size: int
    source_sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.archive, ArchiveIdentity):
            raise TypeError("member requires an archive identity")
        _check_index(self.index)
        object.__setattr__(
            self, "relative_path", _relative_identity(self.relative_path)
        )
        _check_index(self.size)
        _check_digest(self.source_sha256)


@dataclass(frozen=True)
class EvidenceSourceIdentity:
    kind: EvidenceSourceKind
    relative_path: str
    source_sha256: str
    occurrence: int = 0

    def __post_init__(self) -> None:
        _check_enum(self.kind, EvidenceSourceKind)
        object.__setattr__(
            self, "relative_path", _relative_identity(self.relative_path)
        )
        _check_digest(self.source_sha256)
        _check_index(self.occurrence)


_INDEXED_ENTITIES = {
    EntityKind.CLIP,
    EntityKind.BONE,
    EntityKind.PALETTE,
    EntityKind.PALETTE_ENTRY,
    EntityKind.TABLE_ROW,
    EntityKind.CHARACTER,
    EntityKind.LOADOUT,
    EntityKind.ASSET_INSTANCE,
    EntityKind.RUNTIME_INSTANCE,
    EntityKind.SOCKET,
}
_ENTITY_INDEX_ARITY = {
    EntityKind.CLIP: 1,
    EntityKind.BONE: 1,
    EntityKind.PALETTE: 1,
    EntityKind.PALETTE_ENTRY: 2,
}


@dataclass(frozen=True)
class EntityIdentity:
    kind: EntityKind
    source: MemberIdentity | EvidenceSourceIdentity
    indices: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        _check_enum(self.kind, EntityKind)
        if not isinstance(self.source, (MemberIdentity, EvidenceSourceIdentity)):
            raise TypeError("entity requires a member or evidence source")
        _check_indices(self.indices, required=self.kind in _INDEXED_ENTITIES)
        arity = _ENTITY_INDEX_ARITY.get(self.kind)
        if arity is not None and len(self.indices) != arity:
            raise ValueError("entity indices do not match its type")


GraphIdentity = (
    ArchiveIdentity | MemberIdentity | EvidenceSourceIdentity | EntityIdentity
)
EvidenceSource = ArchiveIdentity | MemberIdentity | EvidenceSourceIdentity


@dataclass(frozen=True)
class SourceLocation:
    source: EvidenceSource
    indices: tuple[int, ...] = ()
    offset: int | None = None
    length: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(
            self.source, (ArchiveIdentity, MemberIdentity, EvidenceSourceIdentity)
        ):
            raise TypeError("location requires a source identity")
        _check_indices(self.indices)
        if (self.offset is None) != (self.length is None):
            raise ValueError("offset and length must be provided together")
        if self.offset is None:
            if not self.indices:
                raise ValueError("location requires indices or a byte range")
        else:
            _check_index(self.offset)
            _check_index(self.length)
            if self.length == 0:
                raise ValueError("location range must be nonempty")
            if isinstance(self.source, MemberIdentity) and (
                self.offset + self.length > self.source.size
            ):
                raise ValueError("location exceeds its member")


def _check_tuple_items(value: tuple, item_type: type) -> None:
    if not isinstance(value, tuple) or not all(
        isinstance(item, item_type) for item in value
    ):
        raise TypeError(f"expected a tuple of {item_type.__name__}")


@dataclass(frozen=True)
class EvidenceReference:
    location: SourceLocation
    label: EvidenceLabel
    basis: EvidenceBasis
    claims: tuple[BindingClaim, ...] = ()
    subjects: tuple[EntityIdentity, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.location, SourceLocation):
            raise TypeError("evidence requires a source location")
        _check_enum(self.label, EvidenceLabel)
        _check_enum(self.basis, EvidenceBasis)
        _check_tuple_items(self.claims, BindingClaim)
        _check_tuple_items(self.subjects, EntityIdentity)
        if len(set(self.claims)) != len(self.claims) or (
            len(set(self.subjects)) != len(self.subjects)
        ):
            raise ValueError("duplicate evidence claims or subjects")


@dataclass(frozen=True)
class GraphNode:
    identity: GraphIdentity
    label: EvidenceLabel
    evidence: tuple[EvidenceReference, ...] = ()
    symbol_sha256: str | None = None
    symbol_casefold_sha256: str | None = None
    parent_ordinal: int | None = None
    positive_weight_references: int | None = None
    positive_weight_vertices: int | None = None
    palette_usage_available: bool | None = None
    palette_weight_basis: PaletteWeightBasis | None = None
    model_marker: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(
            self.identity,
            (ArchiveIdentity, MemberIdentity, EvidenceSourceIdentity, EntityIdentity),
        ):
            raise TypeError("node requires a typed identity")
        _check_enum(self.label, EvidenceLabel)
        _check_tuple_items(self.evidence, EvidenceReference)
        if self.symbol_sha256 is not None:
            _check_digest(self.symbol_sha256)
        if self.symbol_casefold_sha256 is not None:
            _check_digest(self.symbol_casefold_sha256)
            if self.symbol_sha256 is None:
                raise ValueError("case-folded symbol requires a source symbol")
        if self.parent_ordinal is not None:
            _check_index(self.parent_ordinal)
            if (
                not isinstance(self.identity, EntityIdentity)
                or self.identity.kind is not EntityKind.BONE
                or self.parent_ordinal >= self.identity.indices[0]
            ):
                raise ValueError("parent ordinal must precede its bone")
        counts = (self.positive_weight_references, self.positive_weight_vertices)
        if any(value is not None for value in counts):
            if (
                not isinstance(self.identity, EntityIdentity)
                or self.identity.kind is not EntityKind.PALETTE_ENTRY
                or any(value is None for value in counts)
            ):
                raise ValueError("weight counts require a palette entry")
            for value in counts:
                _check_index(value)
            if self.positive_weight_vertices > self.positive_weight_references:
                raise ValueError("weighted vertices exceed positive references")
        if self.palette_usage_available is not None and (
            type(self.palette_usage_available) is not bool
            or not isinstance(self.identity, EntityIdentity)
            or self.identity.kind is not EntityKind.PALETTE
        ):
            raise ValueError("palette usage availability requires a palette")
        if self.palette_weight_basis is not None:
            _check_enum(self.palette_weight_basis, PaletteWeightBasis)
        if (self.palette_weight_basis is not None) != (
            self.palette_usage_available is True
        ):
            raise ValueError("palette weight basis requires available usage")
        if self.model_marker is not None and (
            type(self.model_marker) is not int
            or self.model_marker not in {1, 2}
            or not isinstance(self.identity, EntityIdentity)
            or self.identity.kind is not EntityKind.MODEL
        ):
            raise ValueError("model marker requires a parsed model")


@dataclass(frozen=True)
class SymbolVariant:
    symbol_sha256: str
    bones: tuple[EntityIdentity, ...] = ()
    palette_entries: tuple[EntityIdentity, ...] = ()

    def __post_init__(self) -> None:
        _check_digest(self.symbol_sha256)
        for values, kind in (
            (self.bones, EntityKind.BONE),
            (self.palette_entries, EntityKind.PALETTE_ENTRY),
        ):
            _check_tuple_items(values, EntityIdentity)
            if any(value.kind is not kind for value in values):
                raise ValueError("symbol variant has the wrong entity type")
        identities = (*self.bones, *self.palette_entries)
        if not identities or len(set(identities)) != len(identities):
            raise ValueError("symbol variant requires distinct occurrences")


@dataclass(frozen=True)
class SymbolGroup:
    symbol_casefold_sha256: str
    variants: tuple[SymbolVariant, ...]

    def __post_init__(self) -> None:
        _check_digest(self.symbol_casefold_sha256)
        _check_tuple_items(self.variants, SymbolVariant)
        if not self.variants:
            raise ValueError("symbol group requires at least one variant")


_ENTITY_EDGES = {
    EdgeKind.DESCRIPTOR_MODEL: (EntityKind.DESCRIPTOR, EntityKind.MODEL),
    EdgeKind.DESCRIPTOR_TEXTURE: (EntityKind.DESCRIPTOR, EntityKind.TEXTURE),
    EdgeKind.DESCRIPTOR_EFFECT: (EntityKind.DESCRIPTOR, EntityKind.EFFECT),
    EdgeKind.ANIMATION_CLIP: (EntityKind.ANIMATION, EntityKind.CLIP),
    EdgeKind.ANIMATION_BONE: (EntityKind.ANIMATION, EntityKind.BONE),
    EdgeKind.MODEL_PALETTE: (EntityKind.MODEL, EntityKind.PALETTE),
    EdgeKind.PALETTE_ENTRY: (EntityKind.PALETTE, EntityKind.PALETTE_ENTRY),
}
_STRUCTURAL_EDGES = {
    EdgeKind.ANIMATION_CLIP,
    EdgeKind.ANIMATION_BONE,
    EdgeKind.MODEL_PALETTE,
    EdgeKind.PALETTE_ENTRY,
}


@dataclass(frozen=True)
class GraphEdge:
    kind: EdgeKind
    source: GraphIdentity
    target: GraphIdentity
    label: EvidenceLabel
    evidence: tuple[EvidenceReference, ...] = ()

    def __post_init__(self) -> None:
        _check_enum(self.kind, EdgeKind)
        _check_enum(self.label, EvidenceLabel)
        _check_tuple_items(self.evidence, EvidenceReference)
        if self.kind is EdgeKind.ARCHIVE_MEMBER:
            valid = (
                isinstance(self.source, ArchiveIdentity)
                and isinstance(self.target, MemberIdentity)
                and self.target.archive == self.source
            )
        elif self.kind is EdgeKind.MEMBER_ENTITY:
            valid = (
                isinstance(self.source, MemberIdentity)
                and isinstance(self.target, EntityIdentity)
                and self.target.source == self.source
            )
        elif self.kind is EdgeKind.EVIDENCE_SOURCE_ENTITY:
            valid = (
                isinstance(self.source, EvidenceSourceIdentity)
                and isinstance(self.target, EntityIdentity)
                and self.target.source == self.source
            )
        else:
            source_kind, target_kind = _ENTITY_EDGES[self.kind]
            valid = (
                isinstance(self.source, EntityIdentity)
                and isinstance(self.target, EntityIdentity)
                and self.source.kind is source_kind
                and self.target.kind is target_kind
                and (
                    self.kind not in _STRUCTURAL_EDGES
                    or self.source.source == self.target.source
                )
                and (
                    self.kind is not EdgeKind.PALETTE_ENTRY
                    or self.target.indices[:1] == self.source.indices
                )
            )
        if not valid:
            raise ValueError("edge identities do not match its type")


@dataclass(frozen=True)
class Dependency:
    source: EntityIdentity
    target_kind: EntityKind
    target_archive: ArchiveIdentity
    reference_sha256: str
    state: DependencyState
    alternatives: tuple[EntityIdentity, ...]
    label: EvidenceLabel
    evidence: tuple[EvidenceReference, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.source, EntityIdentity):
            raise TypeError("dependency requires a source entity")
        _check_enum(self.target_kind, EntityKind)
        if not isinstance(self.target_archive, ArchiveIdentity):
            raise TypeError("dependency requires a target archive occurrence")
        _check_digest(self.reference_sha256)
        _check_enum(self.state, DependencyState)
        _check_enum(self.label, EvidenceLabel)
        _check_tuple_items(self.alternatives, EntityIdentity)
        _check_tuple_items(self.evidence, EvidenceReference)
        if not any(
            reference.location.source == self.source.source
            for reference in self.evidence
        ):
            raise ValueError("dependency requires evidence from its source")
        count = len(self.alternatives)
        if len(set(self.alternatives)) != count:
            raise ValueError("dependency alternatives must be distinct occurrences")
        if any(
            not isinstance(candidate.source, MemberIdentity)
            or candidate.source.archive != self.target_archive
            for candidate in self.alternatives
        ):
            raise ValueError("dependency alternative is outside its target archive")
        if (
            len(
                {
                    (candidate.source.index, candidate.indices)
                    for candidate in self.alternatives
                }
            )
            != count
        ):
            raise ValueError("dependency alternatives repeat an occurrence")
        if (
            (self.state is DependencyState.RESOLVED and count != 1)
            or (self.state is DependencyState.AMBIGUOUS and count < 2)
            or (
                self.state
                in {
                    DependencyState.MISSING,
                    DependencyState.UNSAFE,
                    DependencyState.ERROR,
                }
                and count
            )
        ):
            raise ValueError("dependency state does not match its alternatives")
        if self.state in {DependencyState.RESOLVED, DependencyState.AMBIGUOUS} and any(
            candidate.kind is not self.target_kind for candidate in self.alternatives
        ):
            raise ValueError("resolved alternatives have the wrong entity type")


@dataclass(frozen=True)
class GraphIssue:
    entity: EntityIdentity
    kind: IssueKind
    state: DependencyState = DependencyState.UNSUPPORTED

    def __post_init__(self) -> None:
        if not isinstance(self.entity, EntityIdentity):
            raise TypeError("issue requires an entity")
        _check_enum(self.kind, IssueKind)
        if self.state is not DependencyState.UNSUPPORTED:
            raise ValueError("parse rejection must retain unsupported state")


@dataclass(frozen=True)
class TransformConvention:
    layout: MatrixLayout
    vector_convention: VectorConvention
    handedness: Handedness
    up_axis: Axis
    forward_axis: Axis
    space: TransformSpace
    units_per_meter: float

    def __post_init__(self) -> None:
        _check_enum(self.layout, MatrixLayout)
        _check_enum(self.vector_convention, VectorConvention)
        _check_enum(self.handedness, Handedness)
        _check_enum(self.up_axis, Axis)
        _check_enum(self.forward_axis, Axis)
        _check_enum(self.space, TransformSpace)
        if self.up_axis.value.lstrip("-") == self.forward_axis.value.lstrip("-"):
            raise ValueError("up and forward axes must be distinct")
        if isinstance(self.units_per_meter, bool) or not isinstance(
            self.units_per_meter, (int, float)
        ):
            raise TypeError("units per meter must be numeric")
        try:
            value = float(self.units_per_meter)
        except OverflowError as error:
            raise ValueError("units per meter must be finite") from error
        if not math.isfinite(value) or value <= 0:
            raise ValueError("units per meter must be finite and positive")
        object.__setattr__(self, "units_per_meter", value)


@dataclass(frozen=True)
class LocalTransform:
    values: tuple[float, ...]
    convention: TransformConvention | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.values, tuple) or len(self.values) not in {12, 16}:
            raise ValueError("local transform must contain 12 or 16 values")
        if any(
            isinstance(value, bool) or not isinstance(value, (int, float))
            for value in self.values
        ):
            raise TypeError("local transform values must be numeric")
        try:
            values = tuple(float(value) for value in self.values)
        except OverflowError as error:
            raise ValueError("local transform values must be finite") from error
        if not all(math.isfinite(value) for value in values):
            raise ValueError("local transform values must be finite")
        object.__setattr__(self, "values", values)
        if self.convention is not None:
            if not isinstance(self.convention, TransformConvention):
                raise TypeError("invalid transform convention")
            is_3x4 = self.convention.layout in {
                MatrixLayout.ROW_MAJOR_3X4,
                MatrixLayout.COLUMN_MAJOR_3X4,
            }
            if len(values) != (12 if is_3x4 else 16):
                raise ValueError("transform dimensions do not match convention")


@dataclass(frozen=True)
class BindingRecord:
    character_or_loadout: EntityIdentity | None = None
    asset_instance: EntityIdentity | None = None
    bone_or_socket: EntityIdentity | None = None
    local_transform: LocalTransform | None = None
    evidence: tuple[EvidenceReference, ...] = ()

    def __post_init__(self) -> None:
        for value, kinds in (
            (self.character_or_loadout, {EntityKind.CHARACTER, EntityKind.LOADOUT}),
            (
                self.asset_instance,
                {EntityKind.ASSET_INSTANCE, EntityKind.RUNTIME_INSTANCE},
            ),
            (self.bone_or_socket, {EntityKind.BONE, EntityKind.SOCKET}),
        ):
            if value is not None and (
                not isinstance(value, EntityIdentity) or value.kind not in kinds
            ):
                raise TypeError("binding field has the wrong identity type")
        if self.local_transform is not None and not isinstance(
            self.local_transform, LocalTransform
        ):
            raise TypeError("binding requires a local transform")
        _check_tuple_items(self.evidence, EvidenceReference)

    @property
    def is_proven(self) -> bool:
        character = self.character_or_loadout
        instance = self.asset_instance
        socket = self.bone_or_socket
        if (
            character is None
            or instance is None
            or socket is None
            or self.local_transform is None
            or self.local_transform.convention is None
            or (
                socket.kind is EntityKind.BONE
                and self.local_transform.convention.space
                is not TransformSpace.BONE_LOCAL
            )
            or (
                socket.kind is EntityKind.SOCKET
                and self.local_transform.convention.space
                is not TransformSpace.SOCKET_LOCAL
            )
        ):
            return False
        needed = {
            BindingClaim.CHARACTER_ASSET: {character, instance},
            BindingClaim.ASSET_SOCKET: {character, instance, socket},
            BindingClaim.LOCAL_TRANSFORM: {character, instance, socket},
            BindingClaim.TRANSFORM_CONVENTION: {character, instance, socket},
        }
        covered = set()
        for reference in self.evidence:
            source = reference.location.source
            direct_record = reference.basis is EvidenceBasis.RELATIONSHIP_RECORD and (
                isinstance(source, MemberIdentity)
                or (
                    isinstance(source, EvidenceSourceIdentity)
                    and source.kind is EvidenceSourceKind.RESEARCH_RECORD
                )
            )
            runtime = (
                reference.basis is EvidenceBasis.RUNTIME_OBSERVATION
                and isinstance(source, EvidenceSourceIdentity)
                and source.kind is EvidenceSourceKind.RUNTIME_CAPTURE
            )
            if reference.label is EvidenceLabel.OBSERVED and (direct_record or runtime):
                subjects = set(reference.subjects)
                covered.update(
                    claim for claim in reference.claims if needed[claim] <= subjects
                )
        return covered == set(needed)


def _identity_data(identity: GraphIdentity) -> dict:
    if isinstance(identity, ArchiveIdentity):
        return {
            "type": "archive",
            "path_sha256": fingerprint_text(identity.relative_path),
            "source_sha256": identity.source_sha256,
            "occurrence": identity.occurrence,
        }
    if isinstance(identity, MemberIdentity):
        return {
            "type": "member",
            "archive": _identity_key(identity.archive),
            "index": identity.index,
            "path_sha256": fingerprint_text(identity.relative_path),
            "size": identity.size,
            "source_sha256": identity.source_sha256,
        }
    if isinstance(identity, EvidenceSourceIdentity):
        return {
            "type": "evidence-source",
            "kind": identity.kind.value,
            "path_sha256": fingerprint_text(identity.relative_path),
            "source_sha256": identity.source_sha256,
            "occurrence": identity.occurrence,
        }
    return {
        "type": "entity",
        "kind": identity.kind.value,
        "source": _identity_key(identity.source),
        "indices": list(identity.indices),
    }


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _identity_key(identity: GraphIdentity) -> str:
    return fingerprint_text(_canonical(_identity_data(identity)))


def _sorted_records(records: list[dict]) -> list[dict]:
    return sorted(records, key=_canonical)


def _evidence_data(reference: EvidenceReference) -> dict:
    return {
        "source": _identity_key(reference.location.source),
        "indices": list(reference.location.indices),
        "offset": reference.location.offset,
        "length": reference.location.length,
        "label": reference.label.value,
        "basis": reference.basis.value,
        "claims": sorted(claim.value for claim in reference.claims),
        "subjects": sorted(_identity_key(subject) for subject in reference.subjects),
    }


def _transform_data(transform: LocalTransform | None) -> dict | None:
    if transform is None:
        return None
    convention = transform.convention
    return {
        "values": list(transform.values),
        "convention": None
        if convention is None
        else {
            "layout": convention.layout.value,
            "vector_convention": convention.vector_convention.value,
            "handedness": convention.handedness.value,
            "up_axis": convention.up_axis.value,
            "forward_axis": convention.forward_axis.value,
            "space": convention.space.value,
            "units_per_meter": convention.units_per_meter,
        },
    }


@dataclass(frozen=True)
class AttachmentGraph:
    nodes: tuple[GraphNode, ...]
    edges: tuple[GraphEdge, ...]
    dependencies: tuple[Dependency, ...]
    issues: tuple[GraphIssue, ...] = ()
    bindings: tuple[BindingRecord, ...] = ()
    symbol_groups: tuple[SymbolGroup, ...] = ()
    preview_subset: bool = False

    def __post_init__(self) -> None:
        if type(self.preview_subset) is not bool:
            raise TypeError("preview subset marker must be a boolean")
        for value, item_type in (
            (self.nodes, GraphNode),
            (self.edges, GraphEdge),
            (self.dependencies, Dependency),
            (self.issues, GraphIssue),
            (self.bindings, BindingRecord),
            (self.symbol_groups, SymbolGroup),
        ):
            _check_tuple_items(value, item_type)
        identities = {node.identity for node in self.nodes}
        if len(identities) != len(self.nodes):
            raise ValueError("graph has duplicate node identities")
        archive_occurrences = set()
        member_occurrences = set()
        evidence_occurrences = set()
        for identity in identities:
            if isinstance(identity, ArchiveIdentity):
                occurrence = (identity.relative_path.casefold(), identity.occurrence)
                if occurrence in archive_occurrences:
                    raise ValueError("conflicting archive occurrence")
                archive_occurrences.add(occurrence)
            if (
                isinstance(identity, MemberIdentity)
                and identity.archive not in identities
            ):
                raise ValueError("member archive is absent from graph")
            if isinstance(identity, MemberIdentity):
                occurrence = (identity.archive, identity.index)
                if occurrence in member_occurrences:
                    raise ValueError("conflicting member occurrence")
                member_occurrences.add(occurrence)
            if isinstance(identity, EvidenceSourceIdentity):
                occurrence = (
                    identity.kind,
                    identity.relative_path.casefold(),
                    identity.occurrence,
                )
                if occurrence in evidence_occurrences:
                    raise ValueError("conflicting evidence source occurrence")
                evidence_occurrences.add(occurrence)
            if (
                isinstance(identity, EntityIdentity)
                and identity.source not in identities
            ):
                raise ValueError("entity source is absent from graph")
        for edge in self.edges:
            if edge.source not in identities or edge.target not in identities:
                raise ValueError("edge endpoint is absent from graph")
        for dependency in self.dependencies:
            if (
                dependency.source not in identities
                or dependency.target_archive not in identities
                or any(
                    candidate not in identities for candidate in dependency.alternatives
                )
            ):
                raise ValueError("dependency endpoint is absent from graph")
        if any(issue.entity not in identities for issue in self.issues):
            raise ValueError("issue entity is absent from graph")
        for binding in self.bindings:
            if any(
                identity is not None and identity not in identities
                for identity in (
                    binding.character_or_loadout,
                    binding.asset_instance,
                    binding.bone_or_socket,
                )
            ):
                raise ValueError("binding identity is absent from graph")
        nodes_by_identity = {node.identity: node for node in self.nodes}
        grouped: set[EntityIdentity] = set()
        for group in self.symbol_groups:
            archives = set()
            for variant in group.variants:
                for identity in (*variant.bones, *variant.palette_entries):
                    if identity in grouped or identity not in identities:
                        raise ValueError("symbol group repeats or lacks an occurrence")
                    node = nodes_by_identity[identity]
                    if (
                        node.symbol_sha256 != variant.symbol_sha256
                        or node.symbol_casefold_sha256 != group.symbol_casefold_sha256
                        or not isinstance(identity.source, MemberIdentity)
                    ):
                        raise ValueError("symbol group does not match its node")
                    grouped.add(identity)
                    archives.add(identity.source.archive)
            if len(archives) != 1:
                raise ValueError("symbol group spans archive occurrences")
        named = {
            node.identity
            for node in self.nodes
            if isinstance(node.identity, EntityIdentity)
            and node.identity.kind in {EntityKind.BONE, EntityKind.PALETTE_ENTRY}
            and node.symbol_casefold_sha256 is not None
        }
        if grouped != named:
            raise ValueError("symbol groups must cover every inventoried occurrence")
        all_evidence = (
            *(reference for node in self.nodes for reference in node.evidence),
            *(reference for edge in self.edges for reference in edge.evidence),
            *(
                reference
                for dependency in self.dependencies
                for reference in dependency.evidence
            ),
            *(reference for binding in self.bindings for reference in binding.evidence),
        )
        for reference in all_evidence:
            if reference.location.source not in identities or any(
                subject not in identities for subject in reference.subjects
            ):
                raise ValueError("evidence source or subject is absent from graph")

    def to_dict(self) -> dict:
        """Return a deterministic, name-redacted and path-redacted representation."""
        if self.preview_subset:
            raise ValueError("a detached-preview subset is not a research graph")
        nodes = [
            {
                "id": _identity_key(node.identity),
                "identity": _identity_data(node.identity),
                "label": node.label.value,
                "symbol_sha256": node.symbol_sha256,
                "symbol_casefold_sha256": node.symbol_casefold_sha256,
                "parent_ordinal": node.parent_ordinal,
                "parent_basis": (
                    CHARACTER_HIERARCHY_PROFILE
                    if isinstance(node.identity, EntityIdentity)
                    and node.identity.kind is EntityKind.BONE
                    and node.symbol_casefold_sha256 is not None
                    else None
                ),
                "parent_label": (
                    EvidenceLabel.INFERRED.value
                    if isinstance(node.identity, EntityIdentity)
                    and node.identity.kind is EntityKind.BONE
                    and node.symbol_casefold_sha256 is not None
                    else None
                ),
                "positive_weight_references": node.positive_weight_references,
                "positive_weight_vertices": node.positive_weight_vertices,
                "palette_usage_available": node.palette_usage_available,
                "palette_weight_basis": (
                    node.palette_weight_basis.value
                    if node.palette_weight_basis is not None
                    else None
                ),
                "model_marker": node.model_marker,
                "evidence": _sorted_records(
                    [_evidence_data(ref) for ref in node.evidence]
                ),
            }
            for node in self.nodes
        ]
        edges = [
            {
                "kind": edge.kind.value,
                "source": _identity_key(edge.source),
                "target": _identity_key(edge.target),
                "label": edge.label.value,
                "evidence": _sorted_records(
                    [_evidence_data(ref) for ref in edge.evidence]
                ),
            }
            for edge in self.edges
        ]
        dependencies = [
            {
                "source": _identity_key(dependency.source),
                "target_kind": dependency.target_kind.value,
                "target_archive": _identity_key(dependency.target_archive),
                "reference_sha256": dependency.reference_sha256,
                "state": dependency.state.value,
                "alternatives": sorted(
                    _identity_key(item) for item in dependency.alternatives
                ),
                "label": dependency.label.value,
                "evidence": _sorted_records(
                    [_evidence_data(ref) for ref in dependency.evidence]
                ),
            }
            for dependency in self.dependencies
        ]
        issues = [
            {
                "entity": _identity_key(issue.entity),
                "kind": issue.kind.value,
                "state": issue.state.value,
            }
            for issue in self.issues
        ]
        bindings = [
            {
                "character_or_loadout": (
                    _identity_key(binding.character_or_loadout)
                    if binding.character_or_loadout is not None
                    else None
                ),
                "asset_instance": (
                    _identity_key(binding.asset_instance)
                    if binding.asset_instance is not None
                    else None
                ),
                "bone_or_socket": (
                    _identity_key(binding.bone_or_socket)
                    if binding.bone_or_socket is not None
                    else None
                ),
                "local_transform": _transform_data(binding.local_transform),
                "evidence": _sorted_records(
                    [_evidence_data(ref) for ref in binding.evidence]
                ),
                "is_proven": binding.is_proven,
            }
            for binding in self.bindings
        ]
        symbol_groups = _symbol_group_data(self.symbol_groups)
        return {
            "profile": ATTACHMENT_GRAPH_PROFILE,
            "nodes": _sorted_records(nodes),
            "edges": _sorted_records(edges),
            "dependencies": _sorted_records(dependencies),
            "issues": _sorted_records(issues),
            "bindings": _sorted_records(bindings),
            "symbol_groups": symbol_groups,
        }

    def to_json(self) -> str:
        return _canonical(self.to_dict())


def archive_locator(archive: ArchiveIdentity) -> dict[str, object]:
    """Return a path-redacted archive occurrence identity."""
    return {
        "archive_sha256": archive.source_sha256,
        "archive_path_sha256": fingerprint_text(archive.relative_path),
        "archive_occurrence": archive.occurrence,
    }


def member_locator(member: MemberIdentity) -> dict[str, object]:
    """Return a path-redacted member occurrence identity."""
    return {
        **archive_locator(member.archive),
        "member_index": member.index,
        "member_sha256": member.source_sha256,
    }


def _symbol_group_data(groups: tuple[SymbolGroup, ...]) -> list[dict]:
    return _sorted_records(
        [
            {
                "symbol_casefold_sha256": group.symbol_casefold_sha256,
                "basis": EvidenceBasis.NAME_MATCH.value,
                "label": EvidenceLabel.INFERRED.value,
                "match_state": (
                    "name-candidates"
                    if any(variant.bones for variant in group.variants)
                    and any(variant.palette_entries for variant in group.variants)
                    else "unmatched-in-selected-eligible-members"
                ),
                "variants": _sorted_records(
                    [
                        {
                            "symbol_sha256": variant.symbol_sha256,
                            "bones": sorted(
                                _identity_key(identity) for identity in variant.bones
                            ),
                            "palette_entries": sorted(
                                _identity_key(identity)
                                for identity in variant.palette_entries
                            ),
                        }
                        for variant in group.variants
                    ]
                ),
            }
            for group in groups
        ]
    )


def inventory_attachment_graph(
    graph: AttachmentGraph,
    resource_archive: ArchiveIdentity,
    texture_archive: ArchiveIdentity,
) -> dict:
    """Project a selected pair without exposing names or assuming a binding.

    Symbol groups retain exact variants and all case-folded occurrence IDs.
    They compare names within the resource archive, not model/animation links.
    Weight counts are per palette entry; unavailable counts remain null.
    """
    if not isinstance(graph, AttachmentGraph) or not all(
        isinstance(archive, ArchiveIdentity)
        for archive in (resource_archive, texture_archive)
    ):
        raise TypeError("inventory requires a graph and two archive identities")
    if graph.preview_subset:
        raise ValueError("a detached-preview subset is not a research inventory")
    if resource_archive == texture_archive:
        raise ValueError("inventory requires distinct archive occurrences")
    nodes = {node.identity: node for node in graph.nodes}
    if resource_archive not in nodes or texture_archive not in nodes:
        raise ValueError("inventory archives are absent from graph")
    roles = {resource_archive: "resource", texture_archive: "texture"}
    issues = {issue.entity: issue for issue in graph.issues}

    def parse_state(identity: EntityIdentity) -> str:
        if identity in issues:
            return "unsupported"
        node = nodes[identity]
        if (
            identity.kind
            in {EntityKind.DESCRIPTOR, EntityKind.MODEL, EntityKind.ANIMATION}
            and isinstance(identity.source, MemberIdentity)
            and identity.source.archive == resource_archive
            and node.label is EvidenceLabel.OBSERVED
        ):
            return "parsed"
        return "not-parsed"

    members = []
    bones = []
    palettes = []
    palette_members = []
    entries = []
    palette_sizes: dict[tuple[MemberIdentity, int], int] = defaultdict(int)
    for node in graph.nodes:
        identity = node.identity
        if not isinstance(identity, EntityIdentity) or not isinstance(
            identity.source, MemberIdentity
        ):
            continue
        member = identity.source
        if member.archive not in roles:
            continue
        if (
            identity.kind
            in {EntityKind.BONE, EntityKind.PALETTE, EntityKind.PALETTE_ENTRY}
            and member.archive != resource_archive
        ):
            continue
        if identity.kind is EntityKind.BONE:
            bones.append(
                {
                    "id": _identity_key(identity),
                    "member": member_locator(member),
                    "ordinal": identity.indices[0],
                    "name_sha256": node.symbol_sha256,
                    "name_casefold_sha256": node.symbol_casefold_sha256,
                    "parent_ordinal": node.parent_ordinal,
                    "parent_basis": CHARACTER_HIERARCHY_PROFILE,
                    "parent_label": EvidenceLabel.INFERRED.value,
                }
            )
        elif identity.kind is EntityKind.PALETTE:
            palette_members.append(member)
            palettes.append(
                {
                    "id": _identity_key(identity),
                    "member": member_locator(member),
                    "record_ordinal": identity.indices[0],
                    "usage_state": (
                        "observed" if node.palette_usage_available else "unavailable"
                    ),
                    "weight_basis": (
                        node.palette_weight_basis.value
                        if node.palette_weight_basis is not None
                        else None
                    ),
                }
            )
        elif identity.kind is EntityKind.PALETTE_ENTRY:
            record_ordinal, palette_ordinal = identity.indices
            palette_node = nodes[
                EntityIdentity(EntityKind.PALETTE, member, (record_ordinal,))
            ]
            palette_sizes[(member, record_ordinal)] += 1
            entries.append(
                {
                    "id": _identity_key(identity),
                    "member": member_locator(member),
                    "record_ordinal": record_ordinal,
                    "palette_ordinal": palette_ordinal,
                    "name_sha256": node.symbol_sha256,
                    "name_casefold_sha256": node.symbol_casefold_sha256,
                    "usage": {
                        "state": (
                            "observed"
                            if node.positive_weight_references is not None
                            else "unavailable"
                        ),
                        "positive_weight_references": node.positive_weight_references,
                        "positive_weight_vertices": node.positive_weight_vertices,
                        "basis": (
                            palette_node.palette_weight_basis.value
                            if palette_node.palette_weight_basis is not None
                            else None
                        ),
                    },
                }
            )
        elif not identity.indices:
            issue = issues.get(identity)
            members.append(
                {
                    "member": member_locator(member),
                    "member_path_sha256": fingerprint_text(member.relative_path),
                    "size": member.size,
                    "archive_role": roles[member.archive],
                    "kind": identity.kind.value,
                    "parse_state": parse_state(identity),
                    "issue": issue.kind.value if issue is not None else None,
                    "model_marker": node.model_marker,
                }
            )
    for palette, member in zip(palettes, palette_members, strict=True):
        palette["entry_count"] = palette_sizes[(member, palette["record_ordinal"])]

    dependencies = []
    for dependency in graph.dependencies:
        source = dependency.source.source
        if not isinstance(source, MemberIdentity) or source.archive not in roles:
            continue
        dependencies.append(
            {
                "source": member_locator(source),
                "source_kind": dependency.source.kind.value,
                "target_archive": archive_locator(dependency.target_archive),
                "target_archive_role": roles.get(
                    dependency.target_archive, "outside-selected-pair"
                ),
                "target_kind": dependency.target_kind.value,
                "reference_sha256": dependency.reference_sha256,
                "state": dependency.state.value,
                "label": dependency.label.value,
                "alternatives": _sorted_records(
                    [
                        {
                            "member": member_locator(alternative.source),
                            "kind": alternative.kind.value,
                            "parse_state": parse_state(alternative),
                        }
                        for alternative in dependency.alternatives
                    ]
                ),
                "evidence": _sorted_records(
                    [
                        {
                            "indices": list(reference.location.indices),
                            "offset": reference.location.offset,
                            "length": reference.location.length,
                            "label": reference.label.value,
                            "basis": reference.basis.value,
                        }
                        for reference in dependency.evidence
                    ]
                ),
            }
        )
    return {
        "profile": ATTACHMENT_INVENTORY_PROFILE,
        "scope": {
            "members": "selected-resource-and-texture-archives",
            "bones": "parsed-animation-members-in-selected-resource-archive",
            "palettes": "parsed-marker-2-models-in-selected-resource-archive",
            "symbol_groups": "casefold-name-only-within-selected-resource-archive",
            "symbol_group_relationship": "candidate-not-model-animation-or-attachment-binding",
            "weight_usage": "positive-source-weights-or-implicit-rigid-unit-weights",
            "unsupported_members_excluded_from_symbol_groups": True,
            "global_absence_established": False,
        },
        "resource_archive": archive_locator(resource_archive),
        "texture_archive": archive_locator(texture_archive),
        "members": _sorted_records(members),
        "bones": _sorted_records(bones),
        "palettes": _sorted_records(palettes),
        "palette_entries": _sorted_records(entries),
        "symbol_groups": _symbol_group_data(
            tuple(
                group
                for group in graph.symbol_groups
                if any(
                    identity.source.archive == resource_archive
                    for variant in group.variants
                    for identity in (*variant.bones, *variant.palette_entries)
                )
            )
        ),
        "dependencies": _sorted_records(dependencies),
    }


_MEMBER_KINDS = {
    ".skin": EntityKind.DESCRIPTOR,
    ".bm": EntityKind.MODEL,
    ".36t": EntityKind.TEXTURE,
    ".fx": EntityKind.EFFECT,
    ".ba": EntityKind.ANIMATION,
    ".sox": EntityKind.TABLE,
}
_REFERENCE_EDGES = {
    EntityKind.MODEL: EdgeKind.DESCRIPTOR_MODEL,
    EntityKind.TEXTURE: EdgeKind.DESCRIPTOR_TEXTURE,
    EntityKind.EFFECT: EdgeKind.DESCRIPTOR_EFFECT,
}


def _member_kind(name: str) -> EntityKind:
    suffix = PurePosixPath(name.replace("\\", "/")).suffix.casefold()
    return _MEMBER_KINDS.get(suffix, EntityKind.OPAQUE_COMPANION)


def _member_identity(
    package: PackageFile, archive: ArchiveIdentity, entry: PackageEntry
) -> MemberIdentity:
    if archive.source_sha256 != package.source_sha256:
        raise ValueError("archive digest does not match package")
    return MemberIdentity(
        archive, entry.index, entry.name, entry.size, package.member_sha256(entry)
    )


def resolve_member_dependency(
    source: EntityIdentity,
    reference: str,
    target_kind: EntityKind,
    package: PackageFile,
    archive: ArchiveIdentity,
    location: SourceLocation,
    *,
    replacement_suffix: str | None = None,
) -> Dependency:
    """Resolve all matching occurrences in one package, without filesystem access."""
    if not isinstance(source, EntityIdentity) or not isinstance(
        location, SourceLocation
    ):
        raise TypeError("dependency requires a source entity and location")
    _check_enum(target_kind, EntityKind)
    if not isinstance(package, PackageFile) or not isinstance(archive, ArchiveIdentity):
        raise TypeError("dependency requires a package and archive identity")
    if archive.source_sha256 != package.source_sha256:
        raise ValueError("archive digest does not match package")
    if replacement_suffix is not None and (
        not isinstance(replacement_suffix, str)
        or _SUFFIX.fullmatch(replacement_suffix) is None
    ):
        raise ValueError("unsupported replacement suffix")
    digest = fingerprint_text(reference)
    evidence = (
        EvidenceReference(
            location, EvidenceLabel.OBSERVED, EvidenceBasis.SOURCE_RECORD
        ),
    )
    label = (
        EvidenceLabel.INFERRED
        if replacement_suffix is not None
        else EvidenceLabel.OBSERVED
    )
    try:
        normalized = _relative_identity(reference)
    except ValueError:
        return Dependency(
            source,
            target_kind,
            archive,
            digest,
            DependencyState.UNSAFE,
            (),
            label,
            evidence,
        )
    if replacement_suffix is not None:
        normalized = str(PurePosixPath(normalized).with_suffix(replacement_suffix))
    try:
        result = package.lookup(normalized)
    except N3FormatError:
        return Dependency(
            source,
            target_kind,
            archive,
            digest,
            DependencyState.ERROR,
            (),
            label,
            evidence,
        )
    alternatives = tuple(
        EntityIdentity(
            _member_kind(entry.name), _member_identity(package, archive, entry)
        )
        for entry in result.candidates
    )
    if any(item.kind is not target_kind for item in alternatives):
        state = DependencyState.UNSUPPORTED
    else:
        state = DependencyState(result.status)
    return Dependency(
        source, target_kind, archive, digest, state, alternatives, label, evidence
    )


def _source_evidence(
    source: EvidenceSource, indices: tuple[int, ...]
) -> EvidenceReference:
    return EvidenceReference(
        SourceLocation(source, indices=indices),
        EvidenceLabel.OBSERVED,
        EvidenceBasis.SOURCE_RECORD,
    )


def _unsafe_header_reference(
    payload: bytes,
    descriptor: EntityIdentity,
    package: PackageFile,
    archive: ArchiveIdentity,
) -> Dependency | None:
    reader = BinaryReader(payload)
    try:
        if reader.read_u32("reserved") != 0 or reader.read_u32("version") not in {
            0x1003,
            0x1004,
        }:
            return None
        value = reader.read_sized_ascii("model reference", max_size=512)
    except N3FormatError:
        return None
    try:
        _relative_identity(value)
    except ValueError:
        return resolve_member_dependency(
            descriptor,
            value,
            EntityKind.MODEL,
            package,
            archive,
            SourceLocation(descriptor.source, offset=8, length=reader.offset - 8),
        )
    return None


class AttachmentPreviewBudgetError(N3FormatError):
    """A detached-preview structural scan exceeded its resource budget."""


@dataclass(frozen=True)
class AttachmentPreviewGraphScan:
    graph: AttachmentGraph
    descriptor: SkinFile | None
    descriptor_error: str | None
    model: ModelFile | None


def check_preview_descriptor_budget(entry: PackageEntry) -> None:
    if entry.size > PREVIEW_MAX_DESCRIPTOR_BYTES:
        raise AttachmentPreviewBudgetError(
            f"descriptor exceeds preview byte budget {PREVIEW_MAX_DESCRIPTOR_BYTES}"
        )


def build_preview_attachment_graph(
    resource_package: PackageFile,
    texture_package: PackageFile,
    *,
    resource_archive: ArchiveIdentity,
    texture_archive: ArchiveIdentity,
    descriptor_member: MemberIdentity,
) -> AttachmentPreviewGraphScan:
    """Scan only the selected descriptor and its dependency occurrences.

    This is a partial graph for a static preview, not a research inventory:
    all member names are checked, but unrelated payloads (including every BA)
    are neither hashed nor decoded. Candidate and scan budgets are checked
    before the corresponding dependency objects are allocated.
    """
    if not isinstance(resource_package, PackageFile) or not isinstance(
        texture_package, PackageFile
    ):
        raise TypeError("preview scan requires two parsed packages")
    if not isinstance(resource_archive, ArchiveIdentity) or not isinstance(
        texture_archive, ArchiveIdentity
    ):
        raise TypeError("preview scan requires two archive identities")
    if not isinstance(descriptor_member, MemberIdentity):
        raise TypeError("preview scan requires a descriptor member identity")
    if (
        resource_archive.source_sha256 != resource_package.source_sha256
        or texture_archive.source_sha256 != texture_package.source_sha256
    ):
        raise ValueError("archive digest does not match package")
    if (
        resource_archive.relative_path.casefold()
        == texture_archive.relative_path.casefold()
        and resource_archive.occurrence == texture_archive.occurrence
    ):
        raise ValueError("resource and texture must be distinct archive occurrences")
    if (
        len(resource_package.entries) + len(texture_package.entries)
        > PREVIEW_MAX_PACKAGE_MEMBERS
    ):
        raise AttachmentPreviewBudgetError(
            f"package members exceed preview budget {PREVIEW_MAX_PACKAGE_MEMBERS}"
        )
    if (
        descriptor_member.archive != resource_archive
        or descriptor_member.index >= len(resource_package.entries)
    ):
        raise ValueError("descriptor occurrence is outside the resource package")
    entry = resource_package.entries[descriptor_member.index]
    check_preview_descriptor_budget(entry)
    if (
        _member_kind(entry.name) is not EntityKind.DESCRIPTOR
        or _member_identity(resource_package, resource_archive, entry)
        != descriptor_member
    ):
        raise ValueError("descriptor occurrence does not match the resource package")
    for package in (resource_package, texture_package):
        for member_entry in package.entries:
            _relative_identity(member_entry.name)

    payload = resource_package.member_bytes(entry)
    descriptor = None
    descriptor_error = None
    try:
        descriptor = parse_skin(
            payload,
            label="descriptor occurrence",
            max_scan_records=PREVIEW_MAX_DESCRIPTOR_RECORDS,
        )
    except N3FormatError as error:
        if error.code == SKIN_SCAN_RECORD_BUDGET:
            raise AttachmentPreviewBudgetError(str(error)) from error
        descriptor_error = str(error)

    kinds = {
        "model": EntityKind.MODEL,
        "texture": EntityKind.TEXTURE,
        "effect": EntityKind.EFFECT,
    }
    if descriptor is not None:
        alternative_count = 0
        hash_bytes = 0
        for reference in descriptor.references:
            kind = kinds.get(reference.kind)
            if kind is None or not reference.path:
                continue
            package = (
                texture_package if kind is EntityKind.TEXTURE else resource_package
            )
            try:
                normalized = _relative_identity(reference.path)
                if kind is EntityKind.TEXTURE:
                    normalized = str(PurePosixPath(normalized).with_suffix(".36t"))
                candidates = package.lookup(normalized).candidates
            except ValueError:
                continue
            alternative_count += len(candidates)
            hash_bytes += sum(candidate.size for candidate in candidates)
            if alternative_count > PREVIEW_MAX_DEPENDENCY_ALTERNATIVES:
                raise AttachmentPreviewBudgetError(
                    "dependency alternatives exceed preview budget "
                    f"{PREVIEW_MAX_DEPENDENCY_ALTERNATIVES}"
                )
            if hash_bytes > PREVIEW_MAX_DEPENDENCY_HASH_BYTES:
                raise AttachmentPreviewBudgetError(
                    "dependency hashing exceeds preview byte budget "
                    f"{PREVIEW_MAX_DEPENDENCY_HASH_BYTES}"
                )

    nodes: dict[GraphIdentity, GraphNode] = {
        resource_archive: GraphNode(resource_archive, EvidenceLabel.OBSERVED),
        texture_archive: GraphNode(texture_archive, EvidenceLabel.OBSERVED),
    }
    edges: list[GraphEdge] = []
    dependencies: list[Dependency] = []
    issues: list[GraphIssue] = []
    descriptor_entity = EntityIdentity(EntityKind.DESCRIPTOR, descriptor_member)

    def add_member_entity(entity: EntityIdentity) -> None:
        member = entity.source
        if not isinstance(member, MemberIdentity):
            raise TypeError("preview dependencies require package members")
        evidence = (_source_evidence(member.archive, (member.index,)),)
        if member not in nodes:
            nodes[member] = GraphNode(member, EvidenceLabel.OBSERVED, evidence)
            edges.append(
                GraphEdge(
                    EdgeKind.ARCHIVE_MEMBER,
                    member.archive,
                    member,
                    EvidenceLabel.OBSERVED,
                    evidence,
                )
            )
        if entity not in nodes:
            nodes[entity] = GraphNode(entity, EvidenceLabel.INFERRED, evidence)
            edges.append(
                GraphEdge(
                    EdgeKind.MEMBER_ENTITY,
                    member,
                    entity,
                    EvidenceLabel.INFERRED,
                    evidence,
                )
            )

    def mark_parsed(entity: EntityIdentity, *, model_marker: int | None = None) -> None:
        member = entity.source
        if not isinstance(member, MemberIdentity):
            raise TypeError("preview entities require package members")
        evidence = (
            EvidenceReference(
                SourceLocation(member, offset=0, length=member.size),
                EvidenceLabel.OBSERVED,
                EvidenceBasis.SOURCE_RECORD,
            ),
        )
        nodes[entity] = GraphNode(
            entity, EvidenceLabel.OBSERVED, evidence, model_marker=model_marker
        )

    add_member_entity(descriptor_entity)
    model = None
    if descriptor is None:
        issues.append(
            GraphIssue(descriptor_entity, IssueKind.DESCRIPTOR_PARSE_REJECTED)
        )
        unsafe = _unsafe_header_reference(
            payload, descriptor_entity, resource_package, resource_archive
        )
        if unsafe is not None:
            dependencies.append(unsafe)
    else:
        mark_parsed(descriptor_entity)
        for reference in descriptor.references:
            kind = kinds.get(reference.kind)
            if kind is None or not reference.path:
                continue
            is_texture = kind is EntityKind.TEXTURE
            package = texture_package if is_texture else resource_package
            archive = texture_archive if is_texture else resource_archive
            dependency = resolve_member_dependency(
                descriptor_entity,
                reference.path,
                kind,
                package,
                archive,
                SourceLocation(
                    descriptor_member,
                    offset=reference.offset,
                    length=reference.encoded_size,
                ),
                replacement_suffix=".36t" if is_texture else None,
            )
            for alternative in dependency.alternatives:
                add_member_entity(alternative)
            if (
                kind is EntityKind.MODEL
                and dependency.state is DependencyState.RESOLVED
            ):
                target = dependency.alternatives[0]
                model_entry = resource_package.entries[target.source.index]
                try:
                    model = parse_bm(
                        resource_package.member_bytes(model_entry),
                        label="model occurrence",
                    )
                except N3FormatError:
                    issues.append(GraphIssue(target, IssueKind.MODEL_PARSE_REJECTED))
                    dependency = replace(dependency, state=DependencyState.UNSUPPORTED)
                else:
                    mark_parsed(target, model_marker=model.file_marker)
            dependencies.append(dependency)
            for alternative in dependency.alternatives:
                if alternative.kind is kind:
                    edges.append(
                        GraphEdge(
                            _REFERENCE_EDGES[kind],
                            descriptor_entity,
                            alternative,
                            dependency.label,
                            dependency.evidence,
                        )
                    )
    return AttachmentPreviewGraphScan(
        AttachmentGraph(
            tuple(nodes.values()),
            tuple(edges),
            tuple(dependencies),
            tuple(issues),
            preview_subset=True,
        ),
        descriptor,
        descriptor_error,
        model,
    )


def build_attachment_graph(
    resource_package: PackageFile,
    texture_package: PackageFile,
    *,
    resource_path: str,
    texture_path: str,
    resource_occurrence: int = 0,
    texture_occurrence: int = 0,
) -> AttachmentGraph:
    """Inventory a selected pair in memory; paths are logical, relative identities."""
    if not isinstance(resource_package, PackageFile) or not isinstance(
        texture_package, PackageFile
    ):
        raise TypeError("attachment inventory requires two parsed packages")
    resource_archive = ArchiveIdentity(
        resource_path, resource_package.source_sha256, resource_occurrence
    )
    texture_archive = ArchiveIdentity(
        texture_path, texture_package.source_sha256, texture_occurrence
    )
    if (
        resource_archive.relative_path.casefold()
        == texture_archive.relative_path.casefold()
        and resource_archive.occurrence == texture_archive.occurrence
    ):
        raise ValueError("resource and texture must be distinct archive occurrences")
    nodes: dict[GraphIdentity, GraphNode] = {}
    edges: list[GraphEdge] = []
    dependencies: list[Dependency] = []
    issues: list[GraphIssue] = []
    descriptors: list[tuple[EntityIdentity, SkinFile]] = []
    unsupported: set[EntityIdentity] = set()
    symbols: dict[str, dict[str, dict[EntityKind, list[EntityIdentity]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )

    def add_structural_entity(
        parent: EntityIdentity,
        kind: EntityKind,
        indices: tuple[int, ...],
        edge_kind: EdgeKind,
        symbol: str | None = None,
        *,
        parent_ordinal: int | None = None,
        weight_counts: tuple[int, int] | None = None,
        palette_usage_available: bool | None = None,
        palette_weight_basis: PaletteWeightBasis | None = None,
    ) -> EntityIdentity:
        identity = EntityIdentity(kind, parent.source, indices)
        evidence = (_source_evidence(parent.source, indices),)
        nodes[identity] = GraphNode(
            identity,
            EvidenceLabel.OBSERVED,
            evidence,
            fingerprint_text(symbol) if symbol is not None else None,
            fingerprint_text(symbol.casefold()) if symbol is not None else None,
            parent_ordinal,
            weight_counts[0] if weight_counts is not None else None,
            weight_counts[1] if weight_counts is not None else None,
            palette_usage_available,
            palette_weight_basis,
        )
        if symbol is not None:
            symbols[symbol.casefold()][symbol][kind].append(identity)
        edges.append(
            GraphEdge(edge_kind, parent, identity, EvidenceLabel.OBSERVED, evidence)
        )
        return identity

    for package, archive, is_resource in (
        (resource_package, resource_archive, True),
        (texture_package, texture_archive, False),
    ):
        nodes[archive] = GraphNode(archive, EvidenceLabel.OBSERVED)
        for entry in package.entries:
            member = _member_identity(package, archive, entry)
            evidence = (_source_evidence(archive, (entry.index,)),)
            nodes[member] = GraphNode(member, EvidenceLabel.OBSERVED, evidence)
            edges.append(
                GraphEdge(
                    EdgeKind.ARCHIVE_MEMBER,
                    archive,
                    member,
                    EvidenceLabel.OBSERVED,
                    evidence,
                )
            )
            entity = EntityIdentity(_member_kind(entry.name), member)
            nodes[entity] = GraphNode(entity, EvidenceLabel.INFERRED, evidence)
            edges.append(
                GraphEdge(
                    EdgeKind.MEMBER_ENTITY,
                    member,
                    entity,
                    EvidenceLabel.INFERRED,
                    evidence,
                )
            )
            if not is_resource or entity.kind not in {
                EntityKind.DESCRIPTOR,
                EntityKind.MODEL,
                EntityKind.ANIMATION,
            }:
                continue
            payload = package.member_bytes(entry)
            model_marker = None
            try:
                if entity.kind is EntityKind.DESCRIPTOR:
                    descriptors.append(
                        (entity, parse_skin(payload, label="descriptor member"))
                    )
                elif entity.kind is EntityKind.MODEL:
                    model = parse_bm(payload, label="model member")
                    model_marker = model.file_marker
                    if model.file_marker == 2:
                        for record_index, record in enumerate(model.records):
                            usage_available = bool(record.skin_influences) and len(
                                record.skin_influences
                            ) == len(record.positions)
                            weight_basis = None
                            if usage_available:
                                first_influence = record.skin_influences[0]
                                weight_basis = (
                                    PaletteWeightBasis.RIGID_IMPLICIT_UNIT
                                    if len(first_influence.source_weights) == 1
                                    else PaletteWeightBasis.SOURCE_WEIGHT_STREAM
                                )
                            palette = add_structural_entity(
                                entity,
                                EntityKind.PALETTE,
                                (record_index,),
                                EdgeKind.MODEL_PALETTE,
                                palette_usage_available=usage_available,
                                palette_weight_basis=weight_basis,
                            )
                            references = [0] * len(record.bone_palette)
                            vertices = [0] * len(record.bone_palette)
                            if usage_available:
                                for influence in record.skin_influences:
                                    used_in_vertex = set()
                                    for index, weight in zip(
                                        influence.bone_indices,
                                        influence.source_weights,
                                        strict=True,
                                    ):
                                        if weight > 0.0:
                                            references[index] += 1
                                            used_in_vertex.add(index)
                                    for index in used_in_vertex:
                                        vertices[index] += 1
                            for palette_index, name in enumerate(record.bone_palette):
                                add_structural_entity(
                                    palette,
                                    EntityKind.PALETTE_ENTRY,
                                    (record_index, palette_index),
                                    EdgeKind.PALETTE_ENTRY,
                                    name,
                                    weight_counts=(
                                        references[palette_index],
                                        vertices[palette_index],
                                    )
                                    if usage_available
                                    else None,
                                )
                else:
                    animation = parse_character_ba(payload, label="animation member")
                    for clip in animation.clips:
                        add_structural_entity(
                            entity,
                            EntityKind.CLIP,
                            (clip.index,),
                            EdgeKind.ANIMATION_CLIP,
                        )
                    for bone in animation.bones:
                        add_structural_entity(
                            entity,
                            EntityKind.BONE,
                            (bone.index,),
                            EdgeKind.ANIMATION_BONE,
                            bone.name,
                            parent_ordinal=bone.parent_index,
                        )
                    animation = clip = bone = None
            except N3FormatError:
                unsupported.add(entity)
                issue_kind = {
                    EntityKind.DESCRIPTOR: IssueKind.DESCRIPTOR_PARSE_REJECTED,
                    EntityKind.MODEL: IssueKind.MODEL_PARSE_REJECTED,
                    EntityKind.ANIMATION: IssueKind.ANIMATION_PARSE_REJECTED,
                }[entity.kind]
                issues.append(GraphIssue(entity, issue_kind))
                if entity.kind is EntityKind.DESCRIPTOR:
                    unsafe = _unsafe_header_reference(
                        payload, entity, resource_package, resource_archive
                    )
                    if unsafe is not None:
                        dependencies.append(unsafe)
                continue
            content_evidence = (
                EvidenceReference(
                    SourceLocation(member, offset=0, length=member.size),
                    EvidenceLabel.OBSERVED,
                    EvidenceBasis.SOURCE_RECORD,
                ),
            )
            nodes[entity] = GraphNode(
                entity,
                EvidenceLabel.OBSERVED,
                content_evidence,
                model_marker=model_marker,
            )

    for descriptor, skin in descriptors:
        for reference in skin.references:
            target_kind = {
                "model": EntityKind.MODEL,
                "texture": EntityKind.TEXTURE,
                "effect": EntityKind.EFFECT,
            }.get(reference.kind)
            if target_kind is None or not reference.path:
                continue
            is_texture = target_kind is EntityKind.TEXTURE
            dependency = resolve_member_dependency(
                descriptor,
                reference.path,
                target_kind,
                texture_package if is_texture else resource_package,
                texture_archive if is_texture else resource_archive,
                SourceLocation(
                    descriptor.source,
                    offset=reference.offset,
                    length=reference.encoded_size,
                ),
                replacement_suffix=".36t" if is_texture else None,
            )
            if (
                dependency.state is DependencyState.RESOLVED
                and dependency.alternatives[0] in unsupported
            ):
                dependency = replace(dependency, state=DependencyState.UNSUPPORTED)
            dependencies.append(dependency)
            for alternative in dependency.alternatives:
                if alternative.kind is target_kind:
                    edges.append(
                        GraphEdge(
                            _REFERENCE_EDGES[target_kind],
                            descriptor,
                            alternative,
                            dependency.label,
                            dependency.evidence,
                        )
                    )

    groups = tuple(
        SymbolGroup(
            fingerprint_text(folded),
            tuple(
                SymbolVariant(
                    fingerprint_text(name),
                    tuple(entities[EntityKind.BONE]),
                    tuple(entities[EntityKind.PALETTE_ENTRY]),
                )
                for name, entities in variants.items()
            ),
        )
        for folded, variants in symbols.items()
    )
    return AttachmentGraph(
        tuple(nodes.values()),
        tuple(edges),
        tuple(dependencies),
        tuple(issues),
        symbol_groups=groups,
    )
