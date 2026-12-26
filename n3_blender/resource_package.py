from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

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


STATIC_RESOURCE_PROFILE = "n3.resource-package.static-v1"


@dataclass(frozen=True)
class ResourcePackageIssue:
    member_name: str
    stage: str
    message: str


@dataclass(frozen=True)
class StaticResourceCandidate:
    name: str
    model_entry: PackageEntry
    skin_entry: PackageEntry
    texture_entries: tuple[PackageEntry, ...]
    unresolved_textures: tuple[str, ...]
    optional_unresolved_textures: tuple[str, ...]
    ambiguous_textures: tuple[str, ...]
    skin: SkinFile

    @property
    def dependencies_complete(self) -> bool:
        return not self.unresolved_textures and not self.ambiguous_textures

    @property
    def unused_unresolved_textures(self) -> tuple[str, ...]:
        """Missing textures named only outside the declared material passes."""
        used = {
            texture.casefold()
            for skin_pass in self.skin.passes
            for texture in skin_pass.textures
        }
        return tuple(
            reference
            for reference in self.unresolved_textures
            if reference.casefold() not in used
        )


@dataclass(frozen=True)
class StaticResourceInventory:
    candidates: tuple[StaticResourceCandidate, ...]
    issues: tuple[ResourcePackageIssue, ...]
    unpaired_model_entries: tuple[PackageEntry, ...]
    opaque_entries: tuple[PackageEntry, ...]


@dataclass(frozen=True)
class StaticResourcePackagePair:
    resource_path: Path
    texture_path: Path
    resource_package: PackageFile
    texture_package: PackageFile
    inventory: StaticResourceInventory
    format_profile: str = STATIC_RESOURCE_PROFILE


@dataclass(frozen=True)
class StaticResourceTexture:
    entry: PackageEntry
    image: TextureImage


@dataclass(frozen=True)
class StaticResourceAsset:
    package_pair: StaticResourcePackagePair
    candidate: StaticResourceCandidate
    model: ModelFile
    textures: tuple[StaticResourceTexture, ...]
    format_profile: str = STATIC_RESOURCE_PROFILE


@dataclass(frozen=True)
class StaticResourceLibrary:
    package_pair: StaticResourcePackagePair
    assets: tuple[StaticResourceAsset, ...]
    issues: tuple[ResourcePackageIssue, ...]
    format_profile: str = STATIC_RESOURCE_PROFILE


def _replace_suffix(reference: str, suffix: str) -> str:
    normalized = reference.replace("\\", "/")
    return str(PurePosixPath(normalized).with_suffix(suffix))


def _is_optional_environment_texture(reference: str) -> bool:
    stem = PurePosixPath(reference.replace("\\", "/")).stem.casefold()
    return stem.startswith("cubemap")


def inventory_static_resources(
    resource_package: PackageFile,
    texture_package: PackageFile,
) -> StaticResourceInventory:
    candidates = []
    issues = []
    paired_model_indices = set()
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
            issues.append(
                ResourcePackageIssue(
                    skin_entry.name,
                    "skin-parse",
                    str(error),
                )
            )
            continue

        try:
            model_resolution = resource_package.lookup(
                skin.model_reference
            )
        except N3FormatError as error:
            issues.append(
                ResourcePackageIssue(
                    skin_entry.name,
                    "model-lookup",
                    str(error),
                )
            )
            continue
        if model_resolution.status != "resolved":
            issues.append(
                ResourcePackageIssue(
                    skin_entry.name,
                    "model-lookup",
                    f"Model reference {skin.model_reference!r} is "
                    f"{model_resolution.status}",
                )
            )
            continue
        model_entry = model_resolution.candidates[0]
        if not model_entry.name.casefold().endswith(".bm"):
            issues.append(
                ResourcePackageIssue(
                    skin_entry.name,
                    "model-lookup",
                    f"Resolved model reference {skin.model_reference!r} "
                    "is not a .bm member",
                )
            )
            continue
        paired_model_indices.add(model_entry.index)

        textures = []
        unresolved = []
        optional_unresolved = []
        ambiguous = []
        seen: set[int] = set()
        for reference in skin.references:
            if reference.kind != "texture" or not reference.path:
                continue
            texture_name = _replace_suffix(reference.path, ".36t")
            try:
                resolution = texture_package.lookup(texture_name)
            except N3FormatError as error:
                issues.append(
                    ResourcePackageIssue(
                        skin_entry.name,
                        "texture-lookup",
                        str(error),
                    )
                )
                unresolved.append(reference.path)
                continue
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

        candidates.append(
            StaticResourceCandidate(
                name=PurePosixPath(skin_entry.name).stem,
                model_entry=model_entry,
                skin_entry=skin_entry,
                texture_entries=tuple(textures),
                unresolved_textures=tuple(dict.fromkeys(unresolved)),
                optional_unresolved_textures=tuple(
                    dict.fromkeys(optional_unresolved)
                ),
                ambiguous_textures=tuple(dict.fromkeys(ambiguous)),
                skin=skin,
            )
        )

    model_entries = tuple(
        entry
        for entry in resource_package.entries
        if entry.name.casefold().endswith(".bm")
    )
    opaque_entries = tuple(
        entry
        for entry in resource_package.entries
        if not entry.name.casefold().endswith((".bm", ".skin"))
    )
    return StaticResourceInventory(
        candidates=tuple(
            sorted(
                candidates,
                key=lambda candidate: (
                    candidate.name.casefold(),
                    candidate.skin_entry.index,
                ),
            )
        ),
        issues=tuple(issues),
        unpaired_model_entries=tuple(
            entry
            for entry in model_entries
            if entry.index not in paired_model_indices
        ),
        opaque_entries=opaque_entries,
    )


def load_static_resource_pair(
    resource_path: str | Path,
    texture_path: str | Path | None = None,
) -> StaticResourcePackagePair:
    resource_source = Path(resource_path)
    if texture_path is None:
        suffix = "_res.pak"
        if not resource_source.name.casefold().endswith(suffix):
            raise N3FormatError(
                f"{resource_source}: static resource package name must end "
                "in '_res.pak'"
            )
        texture_name = resource_source.name[: -len(suffix)] + "_tex.pak"
        texture_source = find_case_insensitive_sibling(
            resource_source,
            texture_name,
            description="paired static texture package",
        )
    else:
        requested_texture = Path(texture_path)
        texture_source = find_case_insensitive_sibling(
            requested_texture,
            requested_texture.name,
            description="explicit static texture package",
        )
        if resource_source.exists() and resource_source.samefile(texture_source):
            raise N3FormatError(
                "Resource and texture package selections refer to the same file"
            )
    resource_package = load_pak(resource_source)
    texture_package = load_pak(texture_source)
    return StaticResourcePackagePair(
        resource_path=resource_source,
        texture_path=texture_source,
        resource_package=resource_package,
        texture_package=texture_package,
        inventory=inventory_static_resources(
            resource_package,
            texture_package,
        ),
    )


def load_static_resource_library_from_pair(
    package_pair: StaticResourcePackagePair,
    *,
    skin_members: set[str] | None = None,
) -> StaticResourceLibrary:
    normalized_members = (
        None
        if skin_members is None
        else {member.casefold() for member in skin_members}
    )
    issues = list(package_pair.inventory.issues)
    assets = []
    texture_cache: dict[int, StaticResourceTexture] = {}
    for candidate in package_pair.inventory.candidates:
        if (
            normalized_members is not None
            and candidate.skin_entry.name.casefold()
            not in normalized_members
        ):
            continue
        try:
            model = parse_bm(
                package_pair.resource_package.member_bytes(
                    candidate.model_entry
                ),
                label=(
                    f"{package_pair.resource_path}:"
                    f"{candidate.model_entry.name}"
                ),
            )
        except N3FormatError as error:
            issues.append(
                ResourcePackageIssue(
                    candidate.model_entry.name,
                    "model-parse",
                    str(error),
                )
            )
            continue
        if model.file_marker != 1:
            issues.append(
                ResourcePackageIssue(
                    candidate.model_entry.name,
                    "model-profile",
                    f"Marker {model.file_marker} is not the supported "
                    "static marker-1 profile",
                )
            )
            continue
        if not model.records:
            issues.append(
                ResourcePackageIssue(
                    candidate.model_entry.name,
                    "model-profile",
                    "Static model has no mesh records",
                )
            )
            continue
        if len(model.records) != len(candidate.skin.passes):
            issues.append(
                ResourcePackageIssue(
                    candidate.model_entry.name,
                    "material-assignment",
                    f"Model has {len(model.records)} records but "
                    f"{candidate.skin_entry.name} has "
                    f"{len(candidate.skin.passes)} material passes",
                )
            )

        textures = []
        texture_error = False
        for entry in candidate.texture_entries:
            texture = texture_cache.get(entry.index)
            if texture is None:
                try:
                    image = parse_36t(
                        package_pair.texture_package.member_bytes(entry),
                        label=f"{package_pair.texture_path}:{entry.name}",
                    )
                except N3FormatError as error:
                    issues.append(
                        ResourcePackageIssue(
                            entry.name,
                            "texture-parse",
                            str(error),
                        )
                    )
                    texture_error = True
                    continue
                texture = StaticResourceTexture(entry, image)
                texture_cache[entry.index] = texture
            textures.append(texture)
        if texture_error:
            continue

        assets.append(
            StaticResourceAsset(
                package_pair=package_pair,
                candidate=candidate,
                model=model,
                textures=tuple(textures),
            )
        )
    return StaticResourceLibrary(
        package_pair=package_pair,
        assets=tuple(assets),
        issues=tuple(issues),
    )


def load_static_resource_library(
    resource_path: str | Path,
    texture_path: str | Path | None = None,
    *,
    skin_members: set[str] | None = None,
) -> StaticResourceLibrary:
    return load_static_resource_library_from_pair(
        load_static_resource_pair(resource_path, texture_path),
        skin_members=skin_members,
    )
