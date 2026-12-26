from __future__ import annotations

import json
from pathlib import Path

import bpy

from .blender_import import _encode_rgba_png
from .identity import game_relative_path, shareable_path
from .prop_attribute import (
    PackagedPropAttributes,
    PropAttributeRecord,
)


PROP_ATTRIBUTE_BLENDER_PROFILE = (
    "n3.bsattr.blender-diagnostic-images-v1"
)

_VALUE_COLORS = {
    0: (0, 0, 0, 255),
    1: (255, 64, 64, 255),
    2: (64, 255, 64, 255),
    5: (255, 64, 255, 255),
}


def assign_prop_attribute_metadata(
    data_block: bpy.types.ID,
    packaged: PackagedPropAttributes,
    record: PropAttributeRecord,
    *,
    image: bpy.types.Image,
) -> None:
    data_block["n3.prop_attribute.blender_profile"] = (
        PROP_ATTRIBUTE_BLENDER_PROFILE
    )
    data_block["n3.prop_attribute.format_profile"] = (
        packaged.catalog.format_profile
    )
    data_block["n3.prop_attribute.available"] = True
    data_block["n3.prop_attribute.record_index"] = record.index
    data_block["n3.prop_attribute.record_offset"] = record.offset
    data_block["n3.prop_attribute.record_size"] = record.encoded_size
    data_block["n3.prop_attribute.skin_name"] = record.skin_name
    data_block["n3.prop_attribute.extent_values"] = record.extent_values
    data_block["n3.prop_attribute.extent_relation"] = (
        "width=e0+e2+1;height=e1+e3+1"
    )
    data_block["n3.prop_attribute.model_bounds_profile"] = (
        "100-source-unit-cell-extents-inferred-v1"
    )
    data_block["n3.prop_attribute.unassigned_value"] = (
        f"0x{record.unassigned_value:08X}"
    )
    data_block["n3.prop_attribute.unassigned_value_signed"] = (
        record.unassigned_value_signed
    )
    data_block["n3.prop_attribute.grid_width"] = record.width
    data_block["n3.prop_attribute.grid_height"] = record.height
    data_block["n3.prop_attribute.grid_values_sha256"] = (
        record.values_sha256
    )
    data_block["n3.prop_attribute.grid_unique_values"] = json.dumps(
        record.unique_values,
        separators=(",", ":"),
    )
    data_block["n3.prop_attribute.grid_value_counts"] = json.dumps(
        record.value_counts,
        separators=(",", ":"),
    )
    data_block["n3.prop_attribute.grid_runtime_semantics_assigned"] = False
    data_block["n3.prop_attribute.grid_applied"] = False
    data_block["n3.prop_attribute.diagnostic_image"] = image.name
    data_block["n3.source.container"] = shareable_path(
        packaged.package_path
    )
    data_block["n3.source.member"] = packaged.entry.name
    data_block["n3.source.sha256"] = packaged.catalog.source_sha256
    normalized_path = game_relative_path(packaged.package_path)
    if normalized_path is not None:
        data_block["n3.source.path"] = normalized_path


def create_prop_attribute_image(
    packaged: PackagedPropAttributes,
    record: PropAttributeRecord,
) -> bpy.types.Image:
    rgba = bytearray(record.cell_count * 4)
    for index, value in enumerate(record.values):
        offset = index * 4
        rgba[offset : offset + 4] = bytes(_VALUE_COLORS[value])

    name = f"{Path(record.skin_name).stem} Prop Attribute"
    image = bpy.data.images.new(
        name=name,
        width=record.width,
        height=record.height,
        alpha=True,
    )
    encoded = _encode_rgba_png(
        record.width,
        record.height,
        bytes(rgba),
    )
    image.pack(data=encoded, data_len=len(encoded))
    image.source = "FILE"
    image.filepath_raw = f"{name}.png"
    image.use_fake_user = True
    image.alpha_mode = "CHANNEL_PACKED"
    image.colorspace_settings.name = "Non-Color"
    image["n3.prop_attribute.image_role"] = (
        "unassigned-grid-false-color-diagnostic"
    )
    image["n3.prop_attribute.palette"] = json.dumps(
        {
            str(value): color
            for value, color in _VALUE_COLORS.items()
        },
        separators=(",", ":"),
    )
    image["n3.prop_attribute.source_row_order"] = (
        "stored-order-orientation-unassigned"
    )
    assign_prop_attribute_metadata(
        image,
        packaged,
        record,
        image=image,
    )
    return image
