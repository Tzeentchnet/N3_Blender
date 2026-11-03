"""Blender representation of a fully preflighted detached asset occurrence."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import PurePosixPath

import bpy

from .attachment_graph import MemberIdentity
from .attachment_preview import (
    ATTACHMENT_PREVIEW_PROFILE,
    AttachmentPackagePair,
    AttachmentPreflight,
    AttachmentSelection,
    PreviewTexture,
    preflight_attachment_preview,
    preview_metadata,
)
from .blender_character import _material_metadata, _parameter, _set_image_role
from .blender_import import _create_mesh_object, create_texture_image
from .errors import N3FormatError
from .model import MaterialRecord
from .skin import SkinPass

DETACHED_BLENDER_PROFILE = "n3.attachment.blender-detached-v1"


@dataclass(frozen=True)
class DetachedAttachmentImport:
    asset_collection: bpy.types.Collection
    instance: bpy.types.Object
    meshes: tuple[bpy.types.Object, ...]
    materials: tuple[bpy.types.Material, ...]
    images: tuple[bpy.types.Image, ...]
    preflight: AttachmentPreflight
    warnings: tuple[str, ...]


def _data_collections() -> dict[str, object]:
    return {
        "objects": bpy.data.objects,
        "collections": bpy.data.collections,
        "meshes": bpy.data.meshes,
        "materials": bpy.data.materials,
        "images": bpy.data.images,
    }


def _snapshot_data() -> dict[str, set[int]]:
    return {
        kind: {item.as_pointer() for item in datablocks}
        for kind, datablocks in _data_collections().items()
    }


def _rollback_data(snapshot: dict[str, set[int]]) -> None:
    for kind, datablocks in _data_collections().items():
        for item in tuple(datablocks):
            if item.as_pointer() not in snapshot[kind]:
                datablocks.remove(item, do_unlink=True)


def _texture_role(reference: str) -> str:
    stem = PurePosixPath(reference.replace("\\", "/")).stem.casefold()
    if stem.startswith("cubemap"):
        return "environment"
    if stem.endswith(("_normal", "_n")):
        return "normal"
    if stem.endswith(("_spec", "_spe")):
        return "specular"
    return "base-color"


def _material(
    asset_name: str,
    skin_pass: SkinPass,
    source: MaterialRecord | None,
    pass_index: int,
    textures: tuple[PreviewTexture, ...],
    image_cache: dict[tuple[MemberIdentity, str], bpy.types.Image],
    warnings: list[str],
    *,
    partial: bool,
) -> bpy.types.Material:
    material = bpy.data.materials.new(
        source.name
        if source is not None and source.name
        else f"{asset_name} {pass_index:02d}"
    )
    _material_metadata(material, skin_pass, pass_index)
    material["n3.skin.pass.assignment"] = "record-order-preview-hypothesis"
    material["n3.attachment.partial_untextured"] = partial
    if source is not None:
        material["n3.material.name_tail"] = source.name_tail
        material["n3.material.model_texture_references"] = json.dumps(
            source.textures, separators=(",", ":")
        )
        material["n3.material.model_texture_assignment"] = "unassigned-metadata-only"
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    shader.name = "N3 Principled Preview"
    diffuse = _parameter(skin_pass, "MaterialDiffuse")
    if diffuse is not None and len(diffuse.values) == 4:
        shader.inputs["Base Color"].default_value = diffuse.values
    elif source is not None:
        shader.inputs["Base Color"].default_value = source.diffuse
    shader.inputs["Roughness"].default_value = 0.5
    links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    if partial:
        return material

    assigned: set[str] = set()
    for occurrence in textures:
        if occurrence.member is None or occurrence.image is None:
            raise N3FormatError("preflight omitted a resolved texture occurrence")
        role = _texture_role(occurrence.reference.path)
        key = (occurrence.member, role)
        image = image_cache.get(key)
        if image is None:
            image = create_texture_image(
                f"{asset_name}_{occurrence.member.index}_{role}",
                occurrence.image,
                source_member=occurrence.member.relative_path,
            )
            _set_image_role(image, role)
            image["n3.attachment.archive.sha256"] = (
                occurrence.member.archive.source_sha256
            )
            image["n3.attachment.archive.logical_path"] = (
                occurrence.member.archive.relative_path
            )
            image["n3.attachment.archive.occurrence"] = (
                occurrence.member.archive.occurrence
            )
            image["n3.attachment.member.index"] = occurrence.member.index
            image_cache[key] = image
        image_node = nodes.new("ShaderNodeTexImage")
        image_node.name = f"N3 Texture Slot {occurrence.slot_index}"
        image_node.label = occurrence.reference.path
        image_node.image = image
        image_node["n3.reference.offset"] = occurrence.reference.offset
        image_node["n3.reference.length"] = occurrence.reference.encoded_size
        image_node["n3.reference.pass"] = pass_index
        image_node["n3.reference.slot"] = occurrence.slot_index
        image_node["n3.member.index"] = occurrence.member.index
        if role == "environment" or role in assigned:
            warnings.append(
                f"{material.name}: texture slot {occurrence.slot_index} remains unconnected "
                f"under the {role} preview hypothesis"
            )
            continue
        if role == "base-color":
            links.new(image_node.outputs["Color"], shader.inputs["Base Color"])
            links.new(image_node.outputs["Alpha"], shader.inputs["Alpha"])
        elif role == "normal":
            normal = nodes.new("ShaderNodeNormalMap")
            normal.name = "N3 Normal Map"
            links.new(image_node.outputs["Color"], normal.inputs["Color"])
            links.new(normal.outputs["Normal"], shader.inputs["Normal"])
        elif role == "specular":
            if (
                _parameter(skin_pass, "MaterialSpecular") is None
                and _parameter(skin_pass, "SpecularPower") is None
            ):
                warnings.append(
                    f"{material.name}: specular slot {occurrence.slot_index} remains "
                    "unconnected without parameter evidence"
                )
                continue
            intensity = nodes.new("ShaderNodeRGBToBW")
            intensity.name = "N3 Specular Value"
            links.new(image_node.outputs["Color"], intensity.inputs["Color"])
            links.new(intensity.outputs["Val"], shader.inputs["Specular IOR Level"])
        assigned.add(role)
    return material


def create_detached_attachment_preview(
    context: bpy.types.Context,
    preflight: AttachmentPreflight,
    *,
    scale: float = 0.01,
) -> DetachedAttachmentImport:
    """Create one unparented collection instance, rolling back new IDs on failure."""
    if not preflight.can_import:
        detail = "; ".join(
            f"{item.code}: {item.message}" for item in preflight.diagnostics
        )
        raise N3FormatError(f"detached preview preflight failed: {detail}")
    if (
        isinstance(scale, bool)
        or not isinstance(scale, (int, float))
        or not math.isfinite(scale)
        or scale <= 0
    ):
        raise ValueError("preview scale must be a positive finite number")
    if context.collection is None:
        raise N3FormatError("detached preview requires a writable context collection")
    metadata = preview_metadata(preflight, scale=float(scale))
    metadata["blender_profile"] = DETACHED_BLENDER_PROFILE
    metadata_json = json.dumps(
        metadata, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    descriptor = preflight.descriptor
    model = preflight.model
    descriptor_member = preflight.descriptor_member
    assert (
        descriptor is not None and model is not None and descriptor_member is not None
    )
    asset_name = f"N3 Detached {PurePosixPath(descriptor_member.relative_path).stem} [{descriptor_member.index}]"
    snapshot = _snapshot_data()
    complete = False
    try:
        collection = bpy.data.collections.new(asset_name)
        instance = bpy.data.objects.new(f"{asset_name} Instance", None)
        instance.instance_type = "COLLECTION"
        instance.instance_collection = collection
        context.collection.objects.link(instance)
        for target in (collection, instance):
            target["n3.attachment.profile"] = ATTACHMENT_PREVIEW_PROFILE
            target["n3.attachment.blender_profile"] = DETACHED_BLENDER_PROFILE
            target["n3.attachment.metadata"] = metadata_json
            target["n3.attachment.bound"] = False
            target["n3.attachment.socket.state"] = "unknown"
            target["n3.attachment.local_transform.state"] = "unknown"
            target["n3.attachment.partial_untextured"] = preflight.partial
            target["n3.attachment.descriptor.index"] = descriptor_member.index
            target["n3.import.axis_conversion"] = "x,-z,y"
            target["n3.import.scale"] = float(scale)
        collection["n3.attachment.role"] = "separate-asset-collection"
        instance["n3.attachment.role"] = "unparented-collection-instance"

        warnings = [item.message for item in preflight.diagnostics]
        image_cache: dict[tuple[MemberIdentity, str], bpy.types.Image] = {}
        materials = []
        meshes = []
        for index, (record, skin_pass) in enumerate(
            zip(model.records, descriptor.passes, strict=True)
        ):
            textures = tuple(
                item
                for item in preflight.textures
                if item.pass_index == index and item.slot_index is not None
            )
            material = _material(
                asset_name,
                skin_pass,
                record.materials[0] if record.materials else None,
                index,
                textures,
                image_cache,
                warnings,
                partial=preflight.partial,
            )
            material["n3.attachment.descriptor.index"] = descriptor_member.index
            materials.append(material)
            mesh = _create_mesh_object(
                record, collection, float(scale), material, warnings
            )
            mesh["n3.attachment.profile"] = ATTACHMENT_PREVIEW_PROFILE
            mesh["n3.attachment.record.index"] = index
            mesh["n3.attachment.descriptor.index"] = descriptor_member.index
            mesh["n3.skin.pass.assignment"] = "record-order-preview-hypothesis"
            if not record.has_transform:
                warnings.append(
                    f"{record.name}: compact record uses an unverified identity transform"
                )
            meshes.append(mesh)
        complete = True
        return DetachedAttachmentImport(
            collection,
            instance,
            tuple(meshes),
            tuple(materials),
            tuple(image_cache.values()),
            preflight,
            tuple(warnings),
        )
    finally:
        if not complete:
            _rollback_data(snapshot)


def import_detached_attachment(
    context: bpy.types.Context,
    pair: AttachmentPackagePair,
    selection: AttachmentSelection,
    *,
    scale: float = 0.01,
    allow_partial_untextured: bool = False,
) -> DetachedAttachmentImport:
    preflight = preflight_attachment_preview(
        pair, selection, allow_partial_untextured=allow_partial_untextured
    )
    return create_detached_attachment_preview(context, preflight, scale=scale)
