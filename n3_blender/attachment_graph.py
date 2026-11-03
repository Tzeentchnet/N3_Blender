"""Read-only, occurrence-based evidence for attachment research.

The graph never derives an attachment from matching names or hashes.  Its
serialized form contains hashes and structural locations, not source data or
host paths.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
import hashlib
import json
import math
from pathlib import PurePosixPath
import re
import unicodedata

from .animation import parse_character_ba
from .binary import BinaryReader
from .errors import N3FormatError
from .model import parse_bm
from .package import PackageEntry, PackageFile
from .skin import SkinFile, parse_skin


ATTACHMENT_GRAPH_PROFILE = "n3.attachment-evidence-graph-v1"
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
                self.state in {DependencyState.MISSING, DependencyState.UNSAFE}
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

    def __post_init__(self) -> None:
        for value, item_type in (
            (self.nodes, GraphNode),
            (self.edges, GraphEdge),
            (self.dependencies, Dependency),
            (self.issues, GraphIssue),
            (self.bindings, BindingRecord),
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
        nodes = [
            {
                "id": _identity_key(node.identity),
                "identity": _identity_data(node.identity),
                "label": node.label.value,
                "symbol_sha256": node.symbol_sha256,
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
        return {
            "profile": ATTACHMENT_GRAPH_PROFILE,
            "nodes": _sorted_records(nodes),
            "edges": _sorted_records(edges),
            "dependencies": _sorted_records(dependencies),
            "issues": _sorted_records(issues),
            "bindings": _sorted_records(bindings),
        }

    def to_json(self) -> str:
        return _canonical(self.to_dict())


_MEMBER_KINDS = {
    ".skin": EntityKind.DESCRIPTOR,
    ".bm": EntityKind.MODEL,
    ".36t": EntityKind.TEXTURE,
    ".fx": EntityKind.EFFECT,
    ".ba": EntityKind.ANIMATION,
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
    result = package.lookup(normalized)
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

    def add_structural_entity(
        parent: EntityIdentity,
        kind: EntityKind,
        indices: tuple[int, ...],
        edge_kind: EdgeKind,
        symbol: str | None = None,
    ) -> EntityIdentity:
        identity = EntityIdentity(kind, parent.source, indices)
        evidence = (_source_evidence(parent.source, indices),)
        nodes[identity] = GraphNode(
            identity,
            EvidenceLabel.OBSERVED,
            evidence,
            fingerprint_text(symbol) if symbol is not None else None,
        )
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
            try:
                if entity.kind is EntityKind.DESCRIPTOR:
                    descriptors.append(
                        (entity, parse_skin(payload, label="descriptor member"))
                    )
                elif entity.kind is EntityKind.MODEL:
                    model = parse_bm(payload, label="model member")
                    if model.file_marker == 2:
                        for record_index, record in enumerate(model.records):
                            palette = add_structural_entity(
                                entity,
                                EntityKind.PALETTE,
                                (record_index,),
                                EdgeKind.MODEL_PALETTE,
                            )
                            for palette_index, name in enumerate(record.bone_palette):
                                add_structural_entity(
                                    palette,
                                    EntityKind.PALETTE_ENTRY,
                                    (record_index, palette_index),
                                    EdgeKind.PALETTE_ENTRY,
                                    name,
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
                        )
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
            nodes[entity] = GraphNode(entity, EvidenceLabel.OBSERVED, content_evidence)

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

    return AttachmentGraph(
        tuple(nodes.values()), tuple(edges), tuple(dependencies), tuple(issues)
    )
