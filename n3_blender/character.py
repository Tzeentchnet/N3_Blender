from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re

from .animation import CharacterAnimation, parse_character_ba
from .errors import N3FormatError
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


def inventory_character_package(
    resource_package: PackageFile,
    texture_package: PackageFile,
) -> tuple[CharacterCandidate, ...]:
    candidates = []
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
        except N3FormatError:
            continue
        model_resolution = resource_package.lookup(
            skin.model_reference
        )
        if model_resolution.status != "resolved":
            continue
        model_entry = model_resolution.candidates[0]
        if not model_entry.name.casefold().endswith(".bm"):
            continue

        textures = []
        unresolved = []
        optional_unresolved = []
        ambiguous = []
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
        candidates.append(
            CharacterCandidate(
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
        )
    return tuple(
        sorted(
            candidates,
            key=lambda candidate: (
                not candidate.dependencies_complete,
                candidate.name.casefold(),
                candidate.skin_entry.index,
            ),
        )
    )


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
            "model is not a marker-2 skinned profile"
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
        return _load_candidate(package_pair, matches[0])

    failures = []
    for candidate in package_pair.candidates:
        if not candidate.dependencies_complete:
            continue
        try:
            asset = _load_candidate(package_pair, candidate)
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
