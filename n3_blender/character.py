from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re
from typing import Literal

from .animation import CharacterAnimation, parse_character_ba
from .errors import CHARACTER_NON_MARKER_2, SKIN_PARSE, N3FormatError
from .model import ModelFile, parse_bm
from .package import (
    PackageEntry,
    PackageFile,
    find_case_insensitive_sibling,
    load_pak,
)
from .skin import SkinFile, parse_skin
from .texture import TextureImage, parse_36t


CHARACTER_PROFILE = "n3.character.inventory-v1"


@dataclass(frozen=True)
class CharacterCandidate:
    name: str
    model_entry: PackageEntry
    skin_entry: PackageEntry
    animation_entry: PackageEntry | None
    texture_entries: tuple[PackageEntry, ...]
    unresolved_textures: tuple[str, ...]
    optional_unresolved_textures: tuple[str, ...]
    ambiguous_textures: tuple[str, ...]
    skin: SkinFile
    animation_linkage: str = "missing"

    @property
    def dependencies_complete(self) -> bool:
        return (
            self.animation_entry is not None
            and not self.unresolved_textures
            and not self.ambiguous_textures
        )


CharacterDescriptorStatus = Literal[
    "candidate",
    "skin-parse",
    "model-unresolved",
    "model-not-bm",
    "model-lookup-error",
    "dependency-lookup-error",
]


@dataclass(frozen=True)
class CharacterDescriptorOutcome:
    skin_entry: PackageEntry
    status: CharacterDescriptorStatus
    candidate: CharacterCandidate | None = None
    model_reference: str | None = None
    model_lookup_status: str | None = None
    model_matches: tuple[PackageEntry, ...] = ()
    error_code: str | None = None
    error_message: str | None = None
    source_error_code: str | None = None


@dataclass(frozen=True)
class CharacterInventory:
    candidates: tuple[CharacterCandidate, ...]
    outcomes: tuple[CharacterDescriptorOutcome, ...]


@dataclass(frozen=True)
class CharacterPackagePair:
    resource_path: Path
    texture_path: Path
    resource_package: PackageFile
    texture_package: PackageFile
    candidates: tuple[CharacterCandidate, ...]
    format_profile: str = CHARACTER_PROFILE


@dataclass(frozen=True)
class CharacterTexture:
    entry: PackageEntry
    image: TextureImage


@dataclass(frozen=True)
class CharacterAsset:
    package_pair: CharacterPackagePair
    candidate: CharacterCandidate
    model: ModelFile
    animation: CharacterAnimation
    textures: tuple[CharacterTexture, ...]
    selection_failures: tuple[str, ...] = ()
    format_profile: str = CHARACTER_PROFILE


def resolve_palette_bone_names(
    palette: Iterable[str],
    bone_names: Iterable[str],
) -> tuple[str, ...]:
    """Resolve source palette names to the armature's actual bone names."""
    bones_by_name: dict[str, str] = {}
    for bone_name in bone_names:
        folded = bone_name.casefold()
        if folded in bones_by_name:
            raise N3FormatError(
                "Armature has ambiguous case-insensitive bone names "
                f"{bones_by_name[folded]!r} and {bone_name!r}"
            )
        bones_by_name[folded] = bone_name

    resolved = []
    seen_palette: set[str] = set()
    for name in palette:
        folded = name.casefold()
        if folded in seen_palette:
            raise N3FormatError(
                f"Model palette has duplicate case-insensitive bone {name!r}"
            )
        seen_palette.add(folded)
        if folded not in bones_by_name:
            raise N3FormatError(
                f"Model palette bone {name!r} is missing from the armature"
            )
        resolved.append(bones_by_name[folded])
    return tuple(resolved)


def _replace_suffix(reference: str, suffix: str) -> str:
    normalized = reference.replace("\\", "/")
    return str(PurePosixPath(normalized).with_suffix(suffix))


def _animation_names(model_name: str) -> tuple[str, ...]:
    path = PurePosixPath(model_name.replace("\\", "/"))
    stem = path.stem
    candidates = [str(path.with_suffix(".BA"))]
    stripped = re.sub(r"\d+$", "", stem)
    if stripped and stripped != stem:
        candidates.append(str(path.with_name(stripped + ".BA")))
    return tuple(dict.fromkeys(candidates))


def _is_optional_environment_texture(reference: str) -> bool:
    stem = PurePosixPath(reference.replace("\\", "/")).stem.casefold()
    return stem.startswith("cubemap")


def _resolve_animation(
    package: PackageFile,
    model_name: str,
) -> tuple[PackageEntry | None, str]:
    linkage_profiles = (
        "exact-model-stem",
        "stripped-numeric-model-stem",
    )
    for candidate_name, linkage in zip(
        _animation_names(model_name),
        linkage_profiles,
        strict=False,
    ):
        resolution = package.lookup(candidate_name)
        if resolution.status == "resolved":
            return resolution.candidates[0], linkage
        if resolution.status == "ambiguous":
            return None, f"ambiguous-{linkage}"
    return None, "missing"


def _candidate_from_descriptor(
    resource_package: PackageFile,
    texture_package: PackageFile,
    skin_entry: PackageEntry,
    skin: SkinFile,
    model_entry: PackageEntry,
) -> CharacterCandidate:
    textures: list[PackageEntry] = []
    unresolved: list[str] = []
    optional_unresolved: list[str] = []
    ambiguous: list[str] = []
    seen: set[int] = set()
    for reference in skin.references:
        if reference.kind != "texture" or not reference.path:
            continue
        texture_name = _replace_suffix(reference.path, ".36t")
        resolution = texture_package.lookup(texture_name)
        if resolution.status == "missing":
            target = (
                optional_unresolved
                if _is_optional_environment_texture(reference.path)
                else unresolved
            )
            target.append(reference.path)
        elif resolution.status == "ambiguous":
            ambiguous.append(reference.path)
        else:
            entry = resolution.candidates[0]
            if entry.index not in seen:
                textures.append(entry)
                seen.add(entry.index)

    animation_entry, animation_linkage = _resolve_animation(
        resource_package,
        model_entry.name,
    )
    return CharacterCandidate(
        name=PurePosixPath(skin_entry.name).stem,
        model_entry=model_entry,
        skin_entry=skin_entry,
        animation_entry=animation_entry,
        texture_entries=tuple(textures),
        unresolved_textures=tuple(dict.fromkeys(unresolved)),
        optional_unresolved_textures=tuple(
            dict.fromkeys(optional_unresolved)
        ),
        ambiguous_textures=tuple(dict.fromkeys(ambiguous)),
        skin=skin,
        animation_linkage=animation_linkage,
    )


def _inventory_character_package(
    resource_package: PackageFile,
    texture_package: PackageFile,
    *,
    propagate_lookup_errors: bool,
) -> CharacterInventory:
    candidates: list[CharacterCandidate] = []
    outcomes: list[CharacterDescriptorOutcome] = []
    for skin_entry in resource_package.entries:
        if not skin_entry.name.casefold().endswith(".skin"):
            continue
        try:
            skin = parse_skin(
                resource_package.member_bytes(skin_entry),
                label=(
                    f"{resource_package.source_label}:"
                    f"{skin_entry.name}"
                ),
            )
        except N3FormatError as error:
            outcomes.append(
                CharacterDescriptorOutcome(
                    skin_entry=skin_entry,
                    status="skin-parse",
                    error_code=SKIN_PARSE,
                    error_message=str(error),
                    source_error_code=error.code,
                )
            )
            continue
        try:
            model_resolution = resource_package.lookup(
                skin.model_reference
            )
        except N3FormatError as error:
            if propagate_lookup_errors:
                raise
            outcomes.append(
                CharacterDescriptorOutcome(
                    skin_entry=skin_entry,
                    status="model-lookup-error",
                    model_reference=skin.model_reference,
                    error_code=error.code,
                    error_message=str(error),
                )
            )
            continue
        if model_resolution.status != "resolved":
            outcomes.append(
                CharacterDescriptorOutcome(
                    skin_entry=skin_entry,
                    status="model-unresolved",
                    model_reference=skin.model_reference,
                    model_lookup_status=model_resolution.status,
                    model_matches=model_resolution.candidates,
                    error_message=(
                        f"Model reference {skin.model_reference!r} is "
                        f"{model_resolution.status}"
                    ),
                )
            )
            continue
        model_entry = model_resolution.candidates[0]
        if not model_entry.name.casefold().endswith(".bm"):
            outcomes.append(
                CharacterDescriptorOutcome(
                    skin_entry=skin_entry,
                    status="model-not-bm",
                    model_reference=skin.model_reference,
                    model_lookup_status=model_resolution.status,
                    model_matches=model_resolution.candidates,
                    error_message=(
                        f"Resolved model reference "
                        f"{skin.model_reference!r} is not a .bm member"
                    ),
                )
            )
            continue

        try:
            candidate = _candidate_from_descriptor(
                resource_package,
                texture_package,
                skin_entry=skin_entry,
                skin=skin,
                model_entry=model_entry,
            )
        except N3FormatError as error:
            if propagate_lookup_errors:
                raise
            outcomes.append(
                CharacterDescriptorOutcome(
                    skin_entry=skin_entry,
                    status="dependency-lookup-error",
                    model_reference=skin.model_reference,
                    model_lookup_status=model_resolution.status,
                    model_matches=model_resolution.candidates,
                    error_code=error.code,
                    error_message=str(error),
                )
            )
            continue
        candidates.append(candidate)
        outcomes.append(
            CharacterDescriptorOutcome(
                skin_entry=skin_entry,
                status="candidate",
                candidate=candidate,
                model_reference=skin.model_reference,
                model_lookup_status=model_resolution.status,
                model_matches=model_resolution.candidates,
            )
        )
    return CharacterInventory(
        candidates=tuple(
            sorted(
                candidates,
                key=lambda candidate: (
                    not candidate.dependencies_complete,
                    candidate.name.casefold(),
                    candidate.skin_entry.index,
                ),
            )
        ),
        outcomes=tuple(outcomes),
    )


def inventory_character_package_detailed(
    resource_package: PackageFile,
    texture_package: PackageFile,
) -> CharacterInventory:
    """Record each descriptor in package order, including rejected ones."""
    return _inventory_character_package(
        resource_package,
        texture_package,
        propagate_lookup_errors=False,
    )


def inventory_character_package(
    resource_package: PackageFile,
    texture_package: PackageFile,
) -> tuple[CharacterCandidate, ...]:
    """Return compatible, sorted candidates while preserving lookup errors."""
    return _inventory_character_package(
        resource_package,
        texture_package,
        propagate_lookup_errors=True,
    ).candidates


def load_character_package_pair(
    resource_path: str | Path,
) -> CharacterPackagePair:
    resource_source = Path(resource_path)
    folded = resource_source.name.casefold()
    suffix = "_char_res.pak"
    if not folded.endswith(suffix):
        raise N3FormatError(
            f"{resource_source}: character package name must end in "
            "'_char_res.pak'"
        )
    texture_name = (
        resource_source.name[: -len(suffix)] + "_char_tex.pak"
    )
    texture_source = find_case_insensitive_sibling(
        resource_source,
        texture_name,
        description="paired character texture package",
    )
    resource_package = load_pak(resource_source)
    texture_package = load_pak(texture_source)
    return CharacterPackagePair(
        resource_path=resource_source,
        texture_path=texture_source,
        resource_package=resource_package,
        texture_package=texture_package,
        candidates=inventory_character_package(
            resource_package,
            texture_package,
        ),
    )


def _load_candidate(
    package_pair: CharacterPackagePair,
    candidate: CharacterCandidate,
) -> CharacterAsset:
    if not candidate.dependencies_complete:
        details = (
            *candidate.unresolved_textures,
            *candidate.ambiguous_textures,
        )
        raise N3FormatError(
            f"{package_pair.resource_path}:{candidate.name}: unresolved "
            f"required dependencies {details}"
        )
    if candidate.animation_entry is None:
        raise AssertionError("Complete candidate has no animation")
    model = parse_bm(
        package_pair.resource_package.member_bytes(
            candidate.model_entry
        ),
        label=(
            f"{package_pair.resource_path}:"
            f"{candidate.model_entry.name}"
        ),
    )
    if model.file_marker != 2:
        raise N3FormatError(
            f"{package_pair.resource_path}:{candidate.model_entry.name}: "
            "model is not a marker-2 skinned profile",
            code=CHARACTER_NON_MARKER_2,
        )
    if not model.records:
        raise N3FormatError(
            f"{package_pair.resource_path}:{candidate.model_entry.name}: "
            "model has no mesh records"
        )
    if len(model.records) != candidate.skin.material_slot_count:
        raise N3FormatError(
            f"{package_pair.resource_path}:{candidate.name}: model has "
            f"{len(model.records)} records but the descriptor has "
            f"{candidate.skin.material_slot_count} material slots"
        )
    for record_index, record in enumerate(model.records):
        if len(record.skin_influences) != len(record.positions):
            raise N3FormatError(
                f"{package_pair.resource_path}:{candidate.model_entry.name}: "
                f"record {record_index} has incomplete skin influences"
            )

    animation = parse_character_ba(
        package_pair.resource_package.member_bytes(
            candidate.animation_entry
        ),
        label=(
            f"{package_pair.resource_path}:"
            f"{candidate.animation_entry.name}"
        ),
    )
    animation_bones = {
        bone.name.casefold() for bone in animation.bones
    }
    missing_bones = tuple(
        sorted(
            {
                name
                for record in model.records
                for name in record.bone_palette
                if name.casefold() not in animation_bones
            },
            key=str.casefold,
        )
    )
    if missing_bones:
        raise N3FormatError(
            f"{package_pair.resource_path}:{candidate.name}: model palettes "
            f"reference animation bones that are missing: {missing_bones}"
        )

    textures = tuple(
        CharacterTexture(
            entry=entry,
            image=parse_36t(
                package_pair.texture_package.member_bytes(entry),
                label=(
                    f"{package_pair.texture_path}:{entry.name}"
                ),
            ),
        )
        for entry in candidate.texture_entries
    )
    return CharacterAsset(
        package_pair=package_pair,
        candidate=candidate,
        model=model,
        animation=animation,
        textures=textures,
    )


def load_character_candidate(
    package_pair: CharacterPackagePair,
    candidate: CharacterCandidate,
) -> CharacterAsset:
    """Load one candidate through the complete character import gate."""
    return _load_candidate(package_pair, candidate)


def load_character_asset(
    resource_path: str | Path,
    *,
    candidate_name: str | None = None,
) -> CharacterAsset:
    package_pair = load_character_package_pair(resource_path)
    if candidate_name is not None:
        matches = tuple(
            candidate
            for candidate in package_pair.candidates
            if candidate.name.casefold() == candidate_name.casefold()
        )
        if not matches:
            raise N3FormatError(
                f"{package_pair.resource_path}: character candidate "
                f"{candidate_name!r} was not found"
            )
        if len(matches) > 1:
            raise N3FormatError(
                f"{package_pair.resource_path}: character candidate "
                f"{candidate_name!r} is ambiguous"
            )
        return load_character_candidate(package_pair, matches[0])

    failures = []
    for candidate in package_pair.candidates:
        if not candidate.dependencies_complete:
            continue
        try:
            asset = load_character_candidate(package_pair, candidate)
        except N3FormatError as error:
            failures.append(f"{candidate.name}: {error}")
            continue
        return CharacterAsset(
            package_pair=asset.package_pair,
            candidate=asset.candidate,
            model=asset.model,
            animation=asset.animation,
            textures=asset.textures,
            selection_failures=tuple(failures),
        )
    detail = "; ".join(failures[:8])
    suffix = f": {detail}" if detail else ""
    raise N3FormatError(
        f"{package_pair.resource_path}: no fully recoverable character "
        f"candidate was found{suffix}"
    )
