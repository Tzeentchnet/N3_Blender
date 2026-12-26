from __future__ import annotations

import json
from pathlib import Path

import bpy

from .blender_import import ImportResult, import_bm, rollback_on_error
from .dependencies import (
    DependencyResolution,
    list_dependency_files,
    resolve_dependency,
)
from .errors import N3FormatError
from .identity import game_relative_path
from .skin import SkinReference, load_skin


def _resolve_reference(
    source_path: Path,
    reference: SkinReference,
    files: tuple[Path, ...],
) -> DependencyResolution:
    replacement_suffix = (
        ".36t" if reference.kind == "texture" else None
    )
    return resolve_dependency(
        source_path,
        reference.path,
        replacement_suffix=replacement_suffix,
        files=files,
    )


def _candidate_labels(
    candidates: tuple[Path, ...],
) -> list[str]:
    return [
        game_relative_path(candidate) or candidate.name
        for candidate in candidates
    ]


@rollback_on_error
def import_skin(
    context: bpy.types.Context,
    path: str | Path,
    *,
    scale: float = 0.01,
    load_textures: bool = True,
) -> ImportResult:
    source_path = Path(path)
    skin = load_skin(source_path)
    model_reference = next(
        reference
        for reference in skin.references
        if reference.kind == "model"
    )
    dependency_files = list_dependency_files(source_path)
    model_resolution = _resolve_reference(
        source_path,
        model_reference,
        dependency_files,
    )
    if model_resolution.status != "resolved":
        candidates = ", ".join(
            _candidate_labels(model_resolution.candidates)
        )
        detail = f": {candidates}" if candidates else ""
        raise N3FormatError(
            f"{source_path}: model dependency "
            f"{model_reference.path!r} is "
            f"{model_resolution.status}{detail}"
        )

    result = import_bm(
        context,
        model_resolution.candidates[0],
        scale=scale,
        load_textures=load_textures,
    )
    warnings = list(result.warnings)
    dependency_metadata = []
    unresolved: dict[str, list[str]] = {
        "effect": [],
        "texture": [],
    }
    for reference in skin.references:
        resolution = _resolve_reference(
            source_path, reference, dependency_files
        )
        dependency_metadata.append(
            {
                "kind": reference.kind,
                "path": reference.path,
                "offset": reference.offset,
                "status": resolution.status,
                "candidates": _candidate_labels(
                    resolution.candidates
                ),
            }
        )
        if (
            reference.kind in unresolved
            and resolution.status != "resolved"
        ):
            unresolved[reference.kind].append(
                f"{reference.path} ({resolution.status})"
            )

    for kind, references in unresolved.items():
        if references:
            warnings.append(
                f"SKIN {kind} dependencies not resolved: "
                + ", ".join(references)
            )

    parameters = [
        {
            "name": parameter.name,
            "type": parameter.type_code,
            "values": parameter.values,
            "offset": parameter.offset,
        }
        for parameter in skin.parameters
    ]
    opaque_ranges = [
        [opaque.offset, opaque.size]
        for opaque in skin.opaque_ranges
    ]
    passes = [
        {
            "effect": skin_pass.effect,
            "textures": skin_pass.textures,
            "parameters": [
                {
                    "name": parameter.name,
                    "type": parameter.type_code,
                    "values": parameter.values,
                }
                for parameter in skin_pass.parameters
            ],
            "tailReferences": [
                {
                    "kind": reference.kind,
                    "path": reference.path,
                    "offset": reference.offset,
                }
                for reference in skin_pass.tail_references
            ],
            "tailParameters": [
                {
                    "name": parameter.name,
                    "type": parameter.type_code,
                    "values": parameter.values,
                    "offset": parameter.offset,
                }
                for parameter in skin_pass.tail_parameters
            ],
            "offset": skin_pass.offset,
            "opaqueTail": [
                skin_pass.opaque_tail.offset,
                skin_pass.opaque_tail.size,
            ],
        }
        for skin_pass in skin.passes
    ]
    pass_metadata_assigned = (
        len(skin.passes) == len(result.objects)
    )
    if pass_metadata_assigned:
        for pass_index, (skin_pass, obj) in enumerate(
            zip(skin.passes, result.objects, strict=True)
        ):
            parameter_metadata = [
                {
                    "name": parameter.name,
                    "type": parameter.type_code,
                    "values": parameter.values,
                }
                for parameter in skin_pass.parameters
            ]
            tail_reference_metadata = [
                {
                    "kind": reference.kind,
                    "path": reference.path,
                    "offset": reference.offset,
                }
                for reference in skin_pass.tail_references
            ]
            tail_parameter_metadata = [
                {
                    "name": parameter.name,
                    "type": parameter.type_code,
                    "values": parameter.values,
                    "offset": parameter.offset,
                }
                for parameter in skin_pass.tail_parameters
            ]
            obj["n3.skin.pass.index"] = pass_index
            obj["n3.skin.pass.effect"] = skin_pass.effect
            obj["n3.skin.pass.texture_references"] = json.dumps(
                skin_pass.textures,
                separators=(",", ":"),
            )
            obj["n3.skin.pass.parameters"] = json.dumps(
                parameter_metadata,
                separators=(",", ":"),
            )
            obj["n3.skin.pass.tail_references"] = json.dumps(
                tail_reference_metadata,
                separators=(",", ":"),
            )
            obj["n3.skin.pass.tail_parameters"] = json.dumps(
                tail_parameter_metadata,
                separators=(",", ":"),
            )
            obj["n3.skin.pass.assignment"] = (
                "record-order-observed-v1"
            )
            if len(obj.data.materials) == 1:
                material = obj.data.materials[0]
                material["n3.skin.effect"] = skin_pass.effect
                material["n3.skin.texture_references"] = json.dumps(
                    skin_pass.textures,
                    separators=(",", ":"),
                )
                material["n3.skin.parameters"] = json.dumps(
                    parameter_metadata,
                    separators=(",", ":"),
                )
                material["n3.skin.tail_references"] = json.dumps(
                    tail_reference_metadata,
                    separators=(",", ":"),
                )
                material["n3.skin.tail_parameters"] = json.dumps(
                    tail_parameter_metadata,
                    separators=(",", ":"),
                )
                material["n3.skin.pass_assignment"] = (
                    "record-order-observed-v1"
                )
                material["n3.skin.source.sha256"] = skin.source_sha256
    else:
        warnings.append(
            f"SKIN has {len(skin.passes)} material passes for "
            f"{len(result.objects)} model records; pass metadata was not "
            "assigned"
        )

    normalized_path = game_relative_path(source_path)
    ids: tuple[bpy.types.ID, ...] = (
        result.collection,
        *result.objects,
    )
    for data_block in ids:
        data_block["n3.skin.source.sha256"] = skin.source_sha256
        data_block["n3.skin.source.size"] = skin.source_size
        data_block["n3.skin.format.profile"] = skin.format_profile
        data_block["n3.skin.format.byte_order"] = skin.byte_order
        data_block["n3.skin.version"] = skin.version
        data_block["n3.skin.group_count"] = skin.group_count
        data_block["n3.skin.material_slot_count"] = (
            skin.material_slot_count
        )
        data_block["n3.skin.dependencies"] = json.dumps(
            dependency_metadata,
            separators=(",", ":"),
        )
        data_block["n3.skin.parameters"] = json.dumps(
            parameters,
            separators=(",", ":"),
        )
        data_block["n3.skin.parameters_assigned"] = False
        data_block["n3.skin.passes"] = json.dumps(
            passes,
            separators=(",", ":"),
        )
        data_block["n3.skin.pass_metadata_assigned"] = (
            pass_metadata_assigned
        )
        data_block["n3.skin.opaque_ranges"] = json.dumps(
            opaque_ranges,
            separators=(",", ":"),
        )
        if normalized_path is not None:
            data_block["n3.skin.source.path"] = normalized_path

    return ImportResult(
        result.collection,
        result.objects,
        tuple(warnings),
    )
