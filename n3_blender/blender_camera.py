from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path

import bpy
from mathutils import Vector

from .blender_import import _convert_vector, rollback_on_error
from .camera import (
    CameraFile,
    PackagedCamera,
    PackagedCameraSet,
    load_packaged_cameras,
)
from .errors import N3FormatError
from .identity import game_relative_path, shareable_path


CAMERA_BLENDER_PROFILE = "n3.cam.blender-static-state-preview-v1"


@dataclass(frozen=True)
class CameraImportResult:
    collection: bpy.types.Collection
    member_collections: tuple[bpy.types.Collection, ...]
    objects: tuple[bpy.types.Object, ...]
    cameras: tuple[bpy.types.Camera, ...]
    warnings: tuple[str, ...]


def _opaque_manifest(camera: CameraFile) -> tuple[str, str]:
    records = [
        {
            "offset": opaque.offset,
            "size": opaque.size,
            "sha256": opaque.sha256,
        }
        for opaque in camera.opaque_ranges
    ]
    manifest = json.dumps(records, separators=(",", ":"))
    return manifest, hashlib.sha256(manifest.encode("ascii")).hexdigest()


def _set_member_metadata(
    data_block: bpy.types.ID,
    packaged: PackagedCamera,
    *,
    scale: float,
    opaque: tuple[str, str],
    include_opaque_manifest: bool = False,
) -> None:
    camera = packaged.camera
    opaque_manifest, opaque_manifest_sha256 = opaque
    data_block["n3.camera.blender_profile"] = CAMERA_BLENDER_PROFILE
    data_block["n3.camera.format_profile"] = camera.format_profile
    data_block["n3.camera.category_counts"] = camera.category_counts
    data_block["n3.camera.category_semantics_assigned"] = False
    data_block["n3.camera.header_padding_hex"] = (
        camera.header_padding.hex()
    )
    data_block["n3.camera.state_count"] = camera.state_count
    data_block["n3.camera.run_count"] = camera.run_count
    data_block["n3.camera.payload_size"] = camera.payload_size
    data_block["n3.camera.recognized_state_bytes"] = (
        camera.recognized_state_bytes
    )
    data_block["n3.camera.recognized_state_ratio"] = (
        camera.recognized_state_ratio
    )
    data_block["n3.camera.opaque_bytes"] = camera.opaque_bytes
    data_block["n3.camera.opaque_ranges_manifest_sha256"] = (
        opaque_manifest_sha256
    )
    if include_opaque_manifest:
        data_block["n3.camera.opaque_ranges"] = opaque_manifest
    data_block["n3.camera.static_state_samples_only"] = True
    data_block["n3.camera.timing_assigned"] = False
    data_block["n3.camera.unassigned_scalars_applied"] = False
    data_block["n3.camera.opaque_bytes_applied"] = False
    data_block["n3.source.sha256"] = camera.source_sha256
    data_block["n3.source.size"] = camera.source_size
    data_block["n3.source.container"] = shareable_path(
        packaged.package_path
    )
    data_block["n3.source.member"] = packaged.entry.name
    data_block["n3.package.sha256"] = packaged.package.source_sha256
    data_block["n3.import.scale"] = scale
    data_block["n3.import.axis_conversion"] = "x,-z,y"
    normalized_path = game_relative_path(packaged.package_path)
    if normalized_path is not None:
        data_block["n3.source.path"] = normalized_path


def _create_state_camera(
    collection: bpy.types.Collection,
    packaged: PackagedCamera,
    state_index: int,
    *,
    scale: float,
    opaque: tuple[str, str],
) -> tuple[bpy.types.Object, bpy.types.Camera]:
    state = packaged.camera.states[state_index]
    member_stem = Path(packaged.entry.name).stem
    name = (
        f"{member_stem} Run {state.run_index:04d} "
        f"State {state.index_in_run:04d}"
    )
    camera_data = bpy.data.cameras.new(name)
    camera_data.lens_unit = "FOV"
    camera_data.angle = state.field_of_view

    eye = Vector(_convert_vector(state.eye_position, scale))
    target = Vector(_convert_vector(state.target_position, scale))
    direction = target - eye
    camera_data.display_size = max(
        0.1,
        min(5.0, direction.length * 0.05),
    )

    obj = bpy.data.objects.new(name, camera_data)
    collection.objects.link(obj)
    obj.location = eye
    obj.rotation_mode = "QUATERNION"
    obj.rotation_quaternion = direction.to_track_quat("-Z", "Y")
    obj.show_name = False
    obj.show_in_front = True
    obj.hide_render = True

    for data_block in (obj, camera_data):
        _set_member_metadata(
            data_block, packaged, scale=scale, opaque=opaque
        )
        data_block["n3.camera.state_index"] = state.index
        data_block["n3.camera.state_offset"] = state.offset
        data_block["n3.camera.run_index"] = state.run_index
        data_block["n3.camera.index_in_run"] = state.index_in_run
        data_block["n3.camera.field_of_view_candidate_radians"] = (
            state.field_of_view
        )
        data_block["n3.camera.field_of_view_semantics"] = (
            "preview-angle-unverified-axis"
        )
        data_block["n3.camera.control_values"] = state.control_values
        data_block["n3.camera.unassigned_scalars"] = (
            state.unassigned_scalars
        )
        data_block["n3.camera.unassigned_scalars_applied"] = False
        data_block["n3.camera.source_eye"] = state.eye_position
        data_block["n3.camera.source_target"] = state.target_position
        data_block["n3.camera.state_sha256"] = state.sha256
        data_block["n3.camera.opaque_tail_sha256"] = (
            state.opaque_tail_sha256
        )

    return obj, camera_data


@rollback_on_error
def import_camera_asset(
    context: bpy.types.Context,
    asset: PackagedCameraSet,
    *,
    scale: float = 0.01,
    include_shared: bool = False,
) -> CameraImportResult:
    if not math.isfinite(scale) or scale <= 0.0:
        raise ValueError("Camera import scale must be finite and positive")
    selected = asset.cameras if include_shared else asset.user_cameras
    if not selected:
        raise N3FormatError(
            f"{asset.package_path}: no USER_*.CAM members; enable shared "
            "camera import to include all .CAM members"
        )
    state_count = sum(item.camera.state_count for item in selected)
    if state_count == 0:
        raise N3FormatError(
            f"{asset.package_path}: selected CAM members contain no bounded "
            "camera states"
        )

    collection = bpy.data.collections.new(
        f"{asset.package_path.stem} Camera States"
    )
    context.collection.children.link(collection)
    collection.hide_render = True
    collection["n3.camera.blender_profile"] = CAMERA_BLENDER_PROFILE
    collection["n3.camera.member_selection"] = (
        "all-cam-members" if include_shared else "user-members-only"
    )
    collection["n3.camera.member_count"] = len(selected)
    collection["n3.camera.state_count"] = state_count
    collection["n3.camera.static_state_samples_only"] = True
    collection["n3.camera.timing_assigned"] = False
    collection["n3.camera.category_semantics_assigned"] = False
    collection["n3.camera.unassigned_scalars_applied"] = False
    collection["n3.camera.opaque_bytes_applied"] = False
    collection["n3.source.container"] = shareable_path(
        asset.package_path
    )
    collection["n3.package.sha256"] = asset.package.source_sha256
    collection["n3.import.scale"] = scale
    collection["n3.import.axis_conversion"] = "x,-z,y"
    normalized_path = game_relative_path(asset.package_path)
    if normalized_path is not None:
        collection["n3.source.path"] = normalized_path

    member_collections = []
    objects = []
    cameras = []
    for packaged in selected:
        if packaged.camera.empty:
            continue
        member_collection = bpy.data.collections.new(
            f"{Path(packaged.entry.name).stem} Camera States"
        )
        collection.children.link(member_collection)
        member_collection.hide_render = True
        opaque = _opaque_manifest(packaged.camera)
        _set_member_metadata(
            member_collection,
            packaged,
            scale=scale,
            opaque=opaque,
            include_opaque_manifest=True,
        )
        member_collections.append(member_collection)
        for state_index in range(packaged.camera.state_count):
            obj, camera_data = _create_state_camera(
                member_collection,
                packaged,
                state_index,
                scale=scale,
                opaque=opaque,
            )
            objects.append(obj)
            cameras.append(camera_data)

    warnings = [
        "CAM import exposes bounded static eye/target/FOV state samples; "
        "category meanings and animation timing remain unassigned",
        "The FOV field is used as a preview angle with an unverified "
        "horizontal/vertical axis; clip-like scalar candidates are not "
        "applied",
        "Opaque gaps and state tails are not interpreted; their offsets "
        "and SHA-256 identities are retained as metadata",
    ]
    if not include_shared:
        warnings.append(
            "Only USER_*.CAM members were imported; shared DEFAULT CAM "
            "members remain available through the operator option"
        )
    return CameraImportResult(
        collection=collection,
        member_collections=tuple(member_collections),
        objects=tuple(objects),
        cameras=tuple(cameras),
        warnings=tuple(warnings),
    )


def import_camera_package(
    context: bpy.types.Context,
    path: str | Path,
    *,
    scale: float = 0.01,
    include_shared: bool = False,
) -> CameraImportResult:
    return import_camera_asset(
        context,
        load_packaged_cameras(path),
        scale=scale,
        include_shared=include_shared,
    )
