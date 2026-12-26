from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

import bpy

from .blender_character import _create_package_material
from .blender_import import _create_mesh_object, rollback_on_error
from .errors import N3FormatError
from .identity import redact_paths, shareable_path
from .resource_package import (
    ResourcePackageIssue,
    StaticResourceLibrary,
    load_static_resource_library,
)


STATIC_RESOURCE_BLENDER_PROFILE = "n3.resource-package.blender-v2"
STATIC_PLACEMENT_PROFILE = "unplaced-model-library-v1"


@dataclass(frozen=True)
class StaticResourceImportResult:
    collection: bpy.types.Collection
    asset_collections: tuple[bpy.types.Collection, ...]
    objects: tuple[bpy.types.Object, ...]
    materials: tuple[bpy.types.Material, ...]
    warnings: tuple[str, ...]


def _issue_dict(
    issue: ResourcePackageIssue,
    *package_paths: Path,
) -> dict[str, str]:
    return {
        "member": issue.member_name,
        "stage": issue.stage,
        "message": redact_paths(issue.message, *package_paths),
    }


@rollback_on_error
def import_static_resource_library(
    context: bpy.types.Context,
    library: StaticResourceLibrary,
    *,
    scale: float = 0.01,
    link_to_context: bool = True,
) -> StaticResourceImportResult:
    warnings = [
        f"{issue.member_name} [{issue.stage}]: {issue.message}"
        for issue in library.issues
    ]
    package_pair = library.package_pair
    root = bpy.data.collections.new(
        package_pair.resource_path.stem
    )
    if link_to_context:
        context.collection.children.link(root)
    root["n3.resource.profile"] = STATIC_RESOURCE_BLENDER_PROFILE
    root["n3.resource.placement_profile"] = STATIC_PLACEMENT_PROFILE
    root["n3.resource.semantic_placement_applied"] = False
    root["n3.package.resource"] = shareable_path(
        package_pair.resource_path
    )
    root["n3.package.texture"] = shareable_path(
        package_pair.texture_path
    )
    root["n3.package.resource.sha256"] = (
        package_pair.resource_package.source_sha256
    )
    root["n3.package.texture.sha256"] = (
        package_pair.texture_package.source_sha256
    )
    root["n3.package.format.profile"] = (
        package_pair.resource_package.format_profile
    )
    root["n3.package.static.profile"] = library.format_profile
    root["n3.import.scale"] = scale
    root["n3.import.axis_conversion"] = "x,-z,y"
    root["n3.package.issues"] = json.dumps(
        [
            _issue_dict(
                issue,
                package_pair.resource_path,
                package_pair.texture_path,
            )
            for issue in library.issues
        ],
        separators=(",", ":"),
    )
    root["n3.package.unpaired_models"] = json.dumps(
        [
            {
                "name": entry.name,
                "bytes": entry.size,
            }
            for entry in package_pair.inventory.unpaired_model_entries
        ],
        separators=(",", ":"),
    )
    root["n3.package.opaque_members"] = json.dumps(
        [
            {
                "name": entry.name,
                "bytes": entry.size,
            }
            for entry in package_pair.inventory.opaque_entries
        ],
        separators=(",", ":"),
    )

    image_cache: dict[str, bpy.types.Image] = {}
    asset_collections = []
    objects = []
    materials = []
    for asset in library.assets:
        candidate = asset.candidate
        model = asset.model
        collection = bpy.data.collections.new(candidate.name)
        root.children.link(collection)
        asset_collections.append(collection)

        pass_metadata_assigned = (
            len(model.records) == len(candidate.skin.passes)
        )
        assignment_profile = (
            "record-order-observed-v1"
            if pass_metadata_assigned
            else "unassigned-pass-count-mismatch"
        )
        collection["n3.resource.profile"] = (
            STATIC_RESOURCE_BLENDER_PROFILE
        )
        collection["n3.resource.placement_profile"] = (
            STATIC_PLACEMENT_PROFILE
        )
        collection["n3.package.resource_member"] = (
            candidate.model_entry.name
        )
        collection["n3.package.skin_member"] = (
            candidate.skin_entry.name
        )
        collection["n3.model.source.sha256"] = model.source_sha256
        collection["n3.model.source.size"] = model.source_size
        collection["n3.model.format.profile"] = model.format_profile
        collection["n3.skin.source.sha256"] = (
            candidate.skin.source_sha256
        )
        collection["n3.skin.source.size"] = candidate.skin.source_size
        collection["n3.skin.format.profile"] = (
            candidate.skin.format_profile
        )
        collection["n3.skin.pass_metadata_assigned"] = (
            pass_metadata_assigned
        )
        collection["n3.skin.pass.assignment"] = assignment_profile
        unused_textures = candidate.unused_unresolved_textures
        collection["n3.unresolved.required_textures"] = json.dumps(
            [
                reference
                for reference in candidate.unresolved_textures
                if reference not in unused_textures
            ],
            separators=(",", ":"),
        )
        collection["n3.unresolved.unused_textures"] = json.dumps(
            unused_textures,
            separators=(",", ":"),
        )
        collection["n3.unresolved.optional_environment_textures"] = (
            json.dumps(
                candidate.optional_unresolved_textures,
                separators=(",", ":"),
            )
        )
        collection["n3.unresolved.ambiguous_textures"] = json.dumps(
            candidate.ambiguous_textures,
            separators=(",", ":"),
        )
        for reference in candidate.unresolved_textures:
            if reference in unused_textures:
                continue
            warnings.append(
                f"{candidate.name}: required texture "
                f"{reference!r} is missing"
            )
        for reference in candidate.ambiguous_textures:
            warnings.append(
                f"{candidate.name}: texture {reference!r} is ambiguous"
            )
        for reference in candidate.optional_unresolved_textures:
            warnings.append(
                f"{candidate.name}: optional environment texture "
                f"{reference!r} is missing; reflection remains metadata"
            )
        if model.header_reserved not in {None, 0}:
            warnings.append(
                f"{candidate.name}: model uses unresolved file-header "
                f"field {model.header_reserved}"
            )

        for record_index, record in enumerate(model.records):
            skin_pass = (
                candidate.skin.passes[record_index]
                if pass_metadata_assigned
                else None
            )
            material = _create_package_material(
                asset_name=candidate.name,
                texture_path=package_pair.texture_path,
                textures=asset.textures,
                skin_pass=skin_pass,
                source=(
                    record.materials[0] if record.materials else None
                ),
                pass_index=record_index,
                image_cache=image_cache,
                warnings=warnings,
            )
            material["n3.package.resource_member"] = (
                candidate.model_entry.name
            )
            material["n3.package.skin_member"] = (
                candidate.skin_entry.name
            )
            material["n3.skin.pass.assignment"] = assignment_profile
            materials.append(material)

            obj = _create_mesh_object(
                record,
                collection,
                scale,
                material,
                warnings,
            )
            obj["n3.resource.profile"] = (
                STATIC_RESOURCE_BLENDER_PROFILE
            )
            obj["n3.resource.placement_profile"] = (
                STATIC_PLACEMENT_PROFILE
            )
            obj["n3.package.resource_member"] = (
                candidate.model_entry.name
            )
            obj["n3.package.skin_member"] = candidate.skin_entry.name
            obj["n3.source.sha256"] = model.source_sha256
            obj["n3.format.profile"] = model.format_profile
            obj["n3.record.index"] = record_index
            obj["n3.record.flags"] = record.flags
            obj["n3.record.header_size"] = record.header_size
            obj["n3.record.has_transform"] = record.has_transform
            obj["n3.skin.pass.assignment"] = assignment_profile
            if skin_pass is not None:
                obj["n3.skin.pass.index"] = record_index
                obj["n3.skin.pass.effect"] = skin_pass.effect
            if record.stream_trailers:
                warnings.append(
                    f"{candidate.name}/{record.name}: retained unresolved "
                    "position-stream trailer data"
                )
            objects.append(obj)

    root["n3.resource.asset_count"] = len(asset_collections)
    root["n3.resource.object_count"] = len(objects)
    root["n3.resource.material_count"] = len(materials)
    root["n3.resource.image_count"] = len(image_cache)
    return StaticResourceImportResult(
        collection=root,
        asset_collections=tuple(asset_collections),
        objects=tuple(objects),
        materials=tuple(materials),
        warnings=tuple(warnings),
    )


def import_static_resource_package(
    context: bpy.types.Context,
    path: str | Path,
    *,
    scale: float = 0.01,
) -> StaticResourceImportResult:
    library = load_static_resource_library(path)
    if not library.assets:
        details = "; ".join(
            f"{issue.member_name} [{issue.stage}]: {issue.message}"
            for issue in library.issues[:8]
        )
        suffix = f": {details}" if details else ""
        raise N3FormatError(
            f"{library.package_pair.resource_path}: no supported static "
            f"model and descriptor pairs were found{suffix}"
        )
    return import_static_resource_library(
        context,
        library,
        scale=scale,
    )
