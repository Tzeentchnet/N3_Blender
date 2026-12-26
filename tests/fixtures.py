from __future__ import annotations

import math
import struct
import zlib


def _sized_ascii(value: str) -> bytes:
    encoded = value.encode("ascii") + b"\0"
    return struct.pack(">I", len(encoded)) + encoded


def make_pak(
    entries: tuple[tuple[str, bytes], ...] = (
        ("sample.bin", b"sample"),
    ),
) -> bytes:
    table_size = 4 + len(entries) * 0x10C
    payload_offset = (table_size + 0x7FF) & ~0x7FF
    decompressed = bytearray(payload_offset)
    struct.pack_into(">I", decompressed, 0, len(entries))
    for index, (name, payload) in enumerate(entries):
        record_offset = 4 + index * 0x10C
        encoded_name = name.encode("ascii")
        if not encoded_name or len(encoded_name) >= 0x100:
            raise ValueError("Synthetic PAK name must fit its fixed field")
        decompressed[
            record_offset : record_offset + len(encoded_name)
        ] = encoded_name
        member_offset = len(decompressed)
        decompressed += payload
        padding = (-len(decompressed)) % 0x800
        decompressed += bytes(padding)
        struct.pack_into(
            ">3I",
            decompressed,
            record_offset + 0x100,
            0,
            member_offset,
            len(payload),
        )
    compressed = zlib.compress(decompressed)
    package = bytearray(0x800)
    struct.pack_into(">I", package, 0, len(decompressed))
    package += compressed
    package += bytes((-len(package)) % 0x800)
    return bytes(package)


def make_bsmap_placement(
    *,
    instance_id: int,
    skin_id: int,
    position: tuple[float, float, float] = (100.0, 150.0, 100.0),
    parent_id: int | None = None,
    packed_yaw: int = 0,
    packed_scale: tuple[int, int, int] = (50, 50, 50),
    spatial_key: tuple[int, int] = (1, 1),
    source_y_bits: int | None = None,
) -> bytes:
    parent_value = 0xFFFFFFFF if parent_id is None else parent_id
    record = bytearray(
        struct.pack(
            ">3I3f4B2H",
            parent_value,
            instance_id,
            skin_id,
            *position,
            packed_yaw,
            *packed_scale,
            *spatial_key,
        )
    )
    if source_y_bits is not None:
        struct.pack_into(">I", record, 16, source_y_bits)
    return bytes(record)


def make_skin_catalog(
    entries: tuple[tuple[int, str], ...] = (
        (100, "Crate.SKIN"),
    ),
    *,
    opaque_by_id: dict[int, bytes] | None = None,
) -> bytes:
    if len(entries) > 749:
        raise ValueError("Synthetic skin catalog supports 749 records")
    records = list(entries)
    used_ids = {skin_id for skin_id, _name in records}
    used_names = {name.casefold() for _skin_id, name in records}
    filler_id = 100_000
    filler_index = 0
    while len(records) < 749:
        name = f"FILLER_{filler_index:04d}.SKIN"
        filler_index += 1
        while filler_id in used_ids:
            filler_id += 1
        if name.casefold() in used_names:
            continue
        records.append((filler_id, name))
        used_ids.add(filler_id)
        used_names.add(name.casefold())
        filler_id += 1

    result = bytearray(struct.pack(">I", len(records)))
    opaque_values = opaque_by_id or {}
    for skin_id, name in records:
        encoded = name.encode("ascii")
        if not encoded or len(encoded) >= 64:
            raise ValueError(
                "Synthetic skin catalog names must fit 64 bytes"
            )
        opaque = opaque_values.get(skin_id, b"")
        if len(opaque) > 116:
            raise ValueError(
                "Synthetic skin catalog opaque metadata exceeds 116 bytes"
            )
        record = bytearray(184)
        struct.pack_into(">I", record, 0, skin_id)
        record[4 : 4 + len(encoded)] = encoded
        record[4 + len(encoded)] = 0
        record[68 : 68 + len(opaque)] = opaque
        result += record
    return bytes(result)


def make_navigation(
    faces: tuple[
        tuple[
            tuple[
                tuple[float, float, float],
                tuple[float, float, float],
                tuple[float, float, float],
            ],
            int,
            tuple[int | None, int | None, int | None],
        ],
        ...,
    ] = (
        (
            (
                (0.0, 0.0, 0.0),
                (200.0, 1.0, 0.0),
                (0.0, 3.0, 200.0),
            ),
            0,
            (1, None, None),
        ),
        (
            (
                (200.0, 1.0, 0.0),
                (200.0, 4.0, 200.0),
                (0.0, 3.0, 200.0),
            ),
            1,
            (None, 0, None),
        ),
    ),
    *,
    tail_records: tuple[tuple[int, int], ...] = (),
) -> bytes:
    data = bytearray(struct.pack(">5I", 0, 0, 0, 0, len(faces)))
    for vertices, flag, _neighbors in faces:
        data += struct.pack(
            ">9fI",
            *(coordinate for vertex in vertices for coordinate in vertex),
            flag,
        )
    for _vertices, _flag, neighbors in faces:
        data += struct.pack(
            ">3I",
            *(
                0xFFFFFFFF if neighbor is None else neighbor
                for neighbor in neighbors
            ),
        )
    data += struct.pack(">I", len(tail_records))
    for first, second in tail_records:
        data += struct.pack(">2I", first, second)
    return bytes(data)


def make_camera_state(
    *,
    eye: tuple[float, float, float] = (100.0, 200.0, 300.0),
    target: tuple[float, float, float] = (400.0, 500.0, 600.0),
    field_of_view: float = 0.505,
    control_values: tuple[int, int, int] = (0, 0, 1),
    unassigned_scalars: tuple[float, float] = (10.0, 1500.0),
    packed_control: bytes = b"\x7f\x32\x01\x00",
    inner_control: int = 1,
    boolean_controls: tuple[int, int] = (1, 1),
    tail_values: tuple[int, int, int, int, int] = (1, 3, 2, 10, 11),
) -> bytes:
    if len(packed_control) != 4:
        raise ValueError("Synthetic CAM packed control must be 4 bytes")
    return (
        struct.pack(
            ">7f3I2f",
            *eye,
            *target,
            field_of_view,
            *control_values,
            *unassigned_scalars,
        )
        + packed_control
        + struct.pack(">I2B", inner_control, *boolean_controls)
        + bytes(31)
        + struct.pack(">5I", *tail_values)
    )


def make_camera(
    *,
    states: tuple[bytes, ...] | None = None,
    category_counts: tuple[int, int, int, int, int, int] = (
        1,
        0,
        0,
        0,
        0,
        0,
    ),
    prefix: bytes = b"",
    separator: bytes = b"\0\0\0\4",
    tail: bytes = b"",
    empty: bool = False,
) -> bytes:
    magic = b"GenericCamVer2.00\0\0\0"
    if empty:
        return magic + struct.pack(">I", 0)
    if states is None:
        states = (make_camera_state(),)
    if any(len(state) != 109 for state in states):
        raise ValueError("Synthetic CAM states must be 109 bytes")
    return (
        magic
        + struct.pack(">I6I", 100, *category_counts)
        + prefix
        + separator.join(states)
        + tail
    )


def make_prop_attributes(
    records: tuple[
        tuple[
            str,
            tuple[int, int, int, int],
            int,
            bytes,
        ],
        ...,
    ] = (),
) -> bytes:
    all_records = list(records)
    used_names = {
        skin_name.casefold()
        for skin_name, _extents, _unassigned, _values in all_records
    }
    filler_index = 0
    while len(all_records) < 359:
        filler_name = f"FILLER_{filler_index:04d}.SKIN"
        filler_index += 1
        if filler_name.casefold() in used_names:
            continue
        all_records.append(
            (
                filler_name,
                (0, 0, 0, 0),
                0,
                b"\0",
            )
        )
        used_names.add(filler_name.casefold())

    data = bytearray(struct.pack(">2I", 100, len(all_records)))
    for skin_name, extents, unassigned_value, values in all_records:
        encoded_name = skin_name.encode("ascii")
        width = extents[0] + extents[2] + 1
        height = extents[1] + extents[3] + 1
        if len(values) != width * height:
            raise ValueError(
                f"Synthetic BSATTR grid has {len(values)} bytes; "
                f"expected {width * height}"
            )
        data.extend(struct.pack(">I", len(encoded_name)))
        data.extend(encoded_name)
        data.extend(
            struct.pack(
                ">7I",
                *extents,
                unassigned_value,
                width,
                height,
            )
        )
        data.extend(values)
    return bytes(data)


def make_bsmap(
    *,
    width: int = 2,
    height: int = 2,
    heights: tuple[int, ...] | None = None,
    textures: tuple[str, ...] = ("tile.dds",),
    material_width: int = 4,
    material_height: int = 4,
    material_ids: bytes | None = None,
    vertex_colors: tuple[int, ...] | None = None,
    vertex_auxiliary: tuple[int, ...] | None = None,
    fine_flags: bytes | None = None,
    fine_auxiliary: bytes | None = None,
    active_skin_ids: tuple[int, ...] = (),
    placement_records: tuple[bytes, ...] = (),
    placement_tail: bytes = b"",
) -> bytes:
    vertex_count = (width + 1) * (height + 1)
    if heights is None:
        heights = tuple(range(vertex_count))
    if len(heights) != vertex_count:
        raise ValueError(
            "Synthetic BSMAP heights must match the vertex grid"
        )
    texture_section = b"".join(
        struct.pack(">I", len(texture.encode("ascii")))
        + texture.encode("ascii")
        for texture in textures
    )
    texture_section += struct.pack(">4I", 12, 85, 30, 20)
    terrain_payload = struct.pack(f">{vertex_count}H", *heights)
    terrain_section = (
        struct.pack(">3I", width, height, len(terrain_payload))
        + terrain_payload
    )
    if vertex_colors is None:
        vertex_colors = (0x00FFFFFF,) * vertex_count
    if len(vertex_colors) != vertex_count:
        raise ValueError(
            "Synthetic BSMAP vertex colors must match the vertex grid"
        )
    if vertex_auxiliary is None:
        vertex_auxiliary = (0,) * vertex_count
    if len(vertex_auxiliary) != vertex_count:
        raise ValueError(
            "Synthetic BSMAP vertex auxiliary values must match the "
            "vertex grid"
        )
    vertex_payload_size = vertex_count * 4
    vertex_color_section = (
        struct.pack(
            ">3I",
            width,
            height,
            vertex_payload_size,
        )
        + struct.pack(f">{vertex_count}I", *vertex_colors)
    )
    vertex_auxiliary_section = (
        struct.pack(
            ">3I",
            width,
            height,
            vertex_payload_size,
        )
        + struct.pack(f">{vertex_count}I", *vertex_auxiliary)
    )
    fine_width = width * 2
    fine_height = height * 2
    fine_value_count = fine_width * fine_height
    if fine_flags is None:
        fine_flags = bytes(fine_value_count)
    if len(fine_flags) != fine_value_count:
        raise ValueError(
            "Synthetic BSMAP fine flags must match the double-resolution "
            "cell grid"
        )
    if fine_auxiliary is None:
        fine_auxiliary = bytes(fine_value_count)
    if len(fine_auxiliary) != fine_value_count:
        raise ValueError(
            "Synthetic BSMAP fine auxiliary values must match the "
            "double-resolution cell grid"
        )
    fine_flag_section = (
        struct.pack(">3I", 1, fine_width, fine_height) + fine_flags
    )
    fine_auxiliary_section = (
        struct.pack(">3I", 1, fine_width, fine_height) + fine_auxiliary
    )
    material_pixel_count = material_width * material_height
    if material_ids is None:
        material_ids = bytes(material_pixel_count)
    if len(material_ids) != material_pixel_count:
        raise ValueError(
            "Synthetic BSMAP material IDs must match the material map"
        )
    material_section = (
        struct.pack(">3I", 2, material_width, material_height)
        + material_ids
        + bytes(20)
    )
    sections = [texture_section, terrain_section]
    sections.extend(bytes((index,)) for index in range(2, 20))
    sections[2] = vertex_color_section
    sections[3] = vertex_auxiliary_section
    sections[6] = fine_flag_section
    if any(len(record) != 32 for record in placement_records):
        raise ValueError("Synthetic BSMAP placement records must be 32 bytes")
    sections[5] = (
        struct.pack(">I", len(placement_records))
        + b"".join(placement_records)
        + placement_tail
    )
    sections[15] = (
        struct.pack(">I", len(active_skin_ids))
        + struct.pack(f">{len(active_skin_ids)}I", *active_skin_ids)
    )
    sections[16] = material_section
    sections[19] = fine_auxiliary_section
    header_size = 16 + len(sections) * 4
    offsets = []
    offset = header_size
    for section in sections:
        offsets.append(offset)
        offset += len(section)
    return (
        struct.pack(
            ">4s3I",
            b"FCM\0",
            101,
            0x001BFFFF,
            len(sections),
        )
        + struct.pack(f">{len(offsets)}I", *offsets)
        + b"".join(sections)
    )


def make_material(
    *,
    name: str = "Test Material",
    texture: str = "test.dds",
    secondary_texture: str | None = None,
    name_tail: int = 0,
) -> bytes:
    material = bytearray(0x850)
    material[: len(name)] = name.encode("ascii")
    material[0xFF] = name_tail
    struct.pack_into(">4f", material, 0x100, 0.2, 0.2, 0.2, 1.0)
    struct.pack_into(">4f", material, 0x110, 0.8, 0.7, 0.6, 1.0)
    struct.pack_into(">4f", material, 0x120, 0.1, 0.1, 0.1, 1.0)
    struct.pack_into(">f", material, 0x130, 16.0)
    encoded_texture = texture.encode("ascii")
    material[0x150 : 0x150 + len(encoded_texture)] = encoded_texture
    if secondary_texture is not None:
        encoded_secondary = secondary_texture.encode("ascii")
        secondary_offset = 0x150 + 0xFF
        material[
            secondary_offset : secondary_offset + len(encoded_secondary)
        ] = encoded_secondary
    return bytes(material)


def make_record(
    *,
    name: str,
    positions: list[tuple[float, float, float]],
    indices: list[int],
    topology: int = 3,
    texture: str = "test.dds",
    secondary_texture: str | None = None,
    extra_stream: bool = False,
    format7_stream: bool = False,
    header_size: int = 0xB0,
    position_stream_trailer: bytes = b"",
    material_name_tail: int = 0,
    bone_palette: tuple[str, ...] | None = None,
    bone_indices: list[tuple[int, ...]] | None = None,
    bone_weights: list[tuple[float, ...]] | None = None,
    transform: tuple[tuple[float, float, float, float], ...] | None = None,
) -> bytes:
    primitive_count = len(indices) // 3 if topology == 3 else len(indices)
    header = bytearray(header_size)
    struct.pack_into(
        ">6I",
        header,
        0,
        header_size,
        0,
        1,
        topology,
        len(positions),
        primitive_count,
    )
    if header_size >= 0xA0:
        rows = (
            transform
            if transform is not None
            else (
                (1.0, 0.0, 0.0, 0.0),
                (0.0, 1.0, 0.0, 0.0),
                (0.0, 0.0, 1.0, 0.0),
            )
        )
        if len(rows) != 3 or any(len(row) != 4 for row in rows):
            raise ValueError("Synthetic record transform must be 3 by 4")
        struct.pack_into(
            ">12f", header, 0x70, *(value for row in rows for value in row)
        )
    elif transform is not None:
        raise ValueError("Synthetic compact records cannot store a transform")
    normals = [(0.0, 0.0, 1.0)] * len(positions)
    uvs = [
        (float(index & 1), float((index >> 1) & 1))
        for index in range(len(positions))
    ]
    body = bytearray(header)
    body += _sized_ascii("Scene Root")
    body += _sized_ascii(name)
    body += struct.pack(">I", 1)
    body += make_material(
        texture=texture,
        secondary_texture=secondary_texture,
        name_tail=material_name_tail,
    )
    body += struct.pack(">3I", 2, 0, 0)
    for position in positions:
        body += struct.pack(">3f", *position)
    body += position_stream_trailer
    body += struct.pack(">3I", 2, 3, 0)
    for normal in normals:
        body += struct.pack(">3f", *normal)
    body += struct.pack(">3I", 1, 5, 0)
    for uv in uvs:
        body += struct.pack(">2f", *uv)
    if extra_stream:
        body += struct.pack(">3I", 6, 2, 10)
        body += bytes(range(len(positions) * 4))
    if format7_stream:
        body += struct.pack(">3I", 7, 2, 40)
        for _position in positions:
            body += struct.pack(">4H", 0, 0, 0, 0)
        body += struct.pack(">3I", 3, 1, 0)
        for _position in positions:
            body += struct.pack(">4f", 1.0, 0.0, 0.0, 0.0)
    if bone_indices is not None:
        if len(bone_indices) != len(positions):
            raise ValueError("Synthetic bone index count must match vertices")
        influence_count = len(bone_indices[0])
        if any(len(indices) != influence_count for indices in bone_indices):
            raise ValueError("Synthetic bone indices must have equal arity")
        if influence_count == 1:
            body += struct.pack(">3I", 6, 2, 10)
            for vertex_bones in bone_indices:
                body += struct.pack(">2H", vertex_bones[0], 0)
        elif influence_count == 2:
            body += struct.pack(">3I", 6, 2, 20)
            for vertex_bones in bone_indices:
                body += struct.pack(">2H", *vertex_bones)
        elif influence_count == 4:
            body += struct.pack(">3I", 7, 2, 40)
            for vertex_bones in bone_indices:
                body += struct.pack(">4H", *vertex_bones)
        else:
            raise ValueError("Synthetic influences must have 1, 2, or 4 bones")
        if influence_count > 1:
            if bone_weights is None or len(bone_weights) != len(positions):
                raise ValueError(
                    "Synthetic bone weights must match skinned vertices"
                )
            body += struct.pack(">3I", influence_count - 1, 1, 0)
            for weights in bone_weights:
                body += struct.pack(f">{influence_count}f", *weights)
    body += struct.pack(">3I", 0, 0, 999)
    body += struct.pack(f">{len(indices)}H", *indices)
    if bone_palette is not None:
        body += struct.pack(">I", len(bone_palette))
        for bone_name in bone_palette:
            body += _sized_ascii(bone_name)
    return bytes(body)


def make_bm(
    records: list[bytes],
    *,
    gaps: list[bytes] | None = None,
    opaque_tail: bytes = b"",
    header_size: int = 0x18,
    reserved: int = 0,
    marker: int = 1,
) -> bytes:
    gaps = gaps or [b""] * max(len(records) - 1, 0)
    if header_size == 0x18:
        header = struct.pack(
            ">6I",
            header_size,
            0x14AD,
            15,
            len(records),
            marker,
            reserved,
        )
    elif header_size == 0x14:
        header = struct.pack(
            ">5I",
            header_size,
            0x14AD,
            15,
            len(records),
            marker,
        )
    else:
        raise ValueError(f"Unsupported synthetic BM header {header_size:#x}")
    data = bytearray(header)
    for index, record in enumerate(records):
        data += record
        if index < len(records) - 1:
            data += gaps[index]
    data += opaque_tail
    data += struct.pack(">6f", -1.0, -2.0, -3.0, 4.0, 5.0, 6.0)
    return bytes(data)


def make_skin(
    *,
    model: str = "test.bm",
    effect: str = "Diffuse.fx",
    textures: tuple[str, ...] = ("test.dds",),
    parameter_name: str = "MaterialDiffuse",
    parameter_type: int = 0x19,
    parameter_values: tuple[float, ...] = (1.0, 1.0, 1.0, 1.0),
    version: int = 0x1004,
    material_passes: (
        tuple[tuple[str, tuple[str, ...]], ...] | None
    ) = None,
    pass_tail_references: tuple[str, ...] = (),
    pass_tail_parameters: tuple[
        tuple[str, int, tuple[float, ...]],
        ...,
    ] = (),
) -> bytes:
    pass_specs = material_passes or ((effect, textures),)
    data = bytearray(struct.pack(">2I", 0, version))
    data += _sized_ascii(model)
    data += struct.pack(">2I", 1, len(pass_specs))
    for pass_effect, pass_textures in pass_specs:
        data += _sized_ascii(pass_effect)
        data += struct.pack(">I", len(pass_textures))
        for texture in pass_textures:
            data += _sized_ascii(texture)
        data += struct.pack(">I", 1)
        data += _sized_ascii(parameter_name)
        data += struct.pack(">I", parameter_type)
        data += struct.pack(
            f">{len(parameter_values)}f",
            *parameter_values,
        )
        state = bytearray(16)
        for reference in pass_tail_references:
            state += _sized_ascii(reference)
        for tail_name, tail_type, tail_values in pass_tail_parameters:
            state += _sized_ascii(tail_name)
            state += struct.pack(">I", tail_type)
            state += struct.pack(
                f">{len(tail_values)}f",
                *tail_values,
            )
        state_size = 20 if version == 0x1003 else 136
        if len(state) > state_size:
            raise ValueError(f"Synthetic pass state exceeds {state_size} bytes")
        data += state.ljust(state_size, b"\0")
    data += struct.pack(">I", 0xFFFFFFFF)
    return bytes(data)


def make_ba(
    *,
    name: str = "B_ROOT",
    frame_counts: tuple[int, ...] = (8,),
    include_child: bool = False,
    name_field_tail: bytes = b"",
    parent_name_field_tail: bytes = b"",
    translation_frames: tuple[int, ...] | None = None,
    rotation_frames: tuple[int, ...] | None = None,
    include_scale_keys: bool = False,
    scale_frames: tuple[int, ...] | None = None,
) -> bytes:
    def fixed_name(value: str, tail: bytes = b"") -> bytes:
        encoded = value.encode("ascii") + b"\0" + tail
        if len(encoded) > 255:
            raise ValueError("Synthetic BA name field exceeds 255 bytes")
        return encoded + bytes(255 - len(encoded))

    if scale_frames is None:
        scale_frames = (0,) if include_scale_keys else ()

    data = bytearray(
        struct.pack(
            ">6I",
            0x18,
            0x244D,
            0x0C,
            len(frame_counts),
            2 if include_child else 1,
            2,
        )
    )
    data += struct.pack(f">{len(frame_counts)}I", *frame_counts)
    data += fixed_name(name, name_field_tail)
    data += fixed_name("", parent_name_field_tail)
    data += struct.pack(
        ">16f",
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
    )
    data += struct.pack(
        ">30f",
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        1.0,
        1.0,
        1.0,
        1.0,
    )
    for clip_index, frame_count in enumerate(frame_counts):
        final_frame = frame_count - 1
        clip_translation_frames = (
            translation_frames
            if translation_frames is not None
            else (0, final_frame)
        )
        data += struct.pack(">2I", 2, len(clip_translation_frames))
        for index, frame in enumerate(clip_translation_frames):
            x = 0.0 if index == 0 else float(clip_index + 1)
            data += struct.pack(">I3f", frame, x, 0.0, 0.0)
        clip_rotation_frames = (
            rotation_frames
            if rotation_frames is not None
            else (0, final_frame)
        )
        data += struct.pack(">I", len(clip_rotation_frames))
        for frame in clip_rotation_frames:
            data += struct.pack(
                ">I4f",
                frame,
                0.0,
                0.0,
                0.0,
                1.0,
            )
        data += struct.pack(">I", len(scale_frames))
        for frame in scale_frames:
            data += struct.pack(">I3f", frame, 1.0, 1.0, 1.0)
    if include_child:
        data += fixed_name("B_CHILD")
        data += fixed_name(name)
        data += struct.pack(
            ">16f",
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            -1.0,
            0.0,
            0.0,
            1.0,
        )
        data += struct.pack(
            ">30f",
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            1.0,
            0.0,
            0.0,
            1.0,
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            1.0,
            1.0,
        )
        sine = 0.5**0.5
        for frame_count in frame_counts:
            final_frame = frame_count - 1
            clip_translation_frames = (
                translation_frames
                if translation_frames is not None
                else (0, final_frame)
            )
            data += struct.pack(">2I", 2, len(clip_translation_frames))
            for frame in clip_translation_frames:
                data += struct.pack(">I3f", frame, 1.0, 0.0, 0.0)
            clip_rotation_frames = (
                rotation_frames
                if rotation_frames is not None
                else (0, final_frame)
            )
            data += struct.pack(">I", len(clip_rotation_frames))
            for frame in clip_rotation_frames:
                data += struct.pack(
                    ">I4f",
                    frame,
                    0.0,
                    0.0,
                    sine,
                    sine,
                )
            data += struct.pack(">I", len(scale_frames))
            for frame in scale_frames:
                data += struct.pack(">I3f", frame, 1.0, 1.0, 1.0)
    return bytes(data)


def make_deformation_ba() -> bytes:
    """Four synthetic bones with nonidentity binds and three distinct clips."""
    half = math.sqrt(0.5)
    sine = math.sin(3 * math.pi / 8)
    cosine = math.cos(3 * math.pi / 8)
    identity_rotation = (0.0, 0.0, 0.0, 1.0)
    root_rotation = (0.0, 0.0, half, half)
    arm_rotation = (-half, 0.0, 0.0, half)
    hand_rotation = (0.0, half, 0.0, half)
    side_rotation = (0.0, 0.0, -half, half)
    unit_scale = (1.0, 1.0, 1.0)
    bones = (
        (
            "B_ROOT",
            "",
            None,
            ((0, 1, 0, 0), (-1, 0, 0, 0), (0, 0, 1, 0), (12, -8, 4, 1)),
            root_rotation,
        ),
        (
            "B_ARM",
            "b_root",
            0,
            ((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 5, 1, 1)),
            arm_rotation,
        ),
        (
            "B_HAND",
            "b_Arm",
            1,
            ((0, 0, -1, 0), (0, 1, 0, 0), (1, 0, 0, 0), (1, 0, 3, 1)),
            hand_rotation,
        ),
        (
            "B_SIDE",
            "B_root",
            0,
            ((0, -1, 0, 0), (1, 0, 0, 0), (0, 0, 1, 0), (-4, 1, 2, 1)),
            side_rotation,
        ),
    )
    tracks = (
        (
            (
                (
                    (0, (12, -8, 4)),
                    (2, (14, -6, 5)),
                    (2, (15, -7, 6)),
                    (4, (19, -3, 8)),
                ),
                (
                    (0, root_rotation),
                    (2, (0, 0, 1, 0)),
                    (2, (0, 0, sine, cosine)),
                    (4, (0, 0, 1, 0)),
                ),
                (
                    (0, unit_scale),
                    (2, (0.9, 0.9, 0.9)),
                    (2, (1.2, 1.2, 1.2)),
                    (4, (1.5, 1.5, 1.5)),
                ),
            ),
            (
                (),
                ((1, identity_rotation), (4, (0, half, 0, half))),
                (),
            ),
            (
                ((1, (10, -5, 3)), (4, (6, -2, 7))),
                (),
                ((0, (0.8, 0.8, 0.8)), (4, (1.1, 1.1, 1.1))),
            ),
        ),
        (
            (
                (),
                ((0, arm_rotation), (4, identity_rotation)),
                (),
            ),
            (
                ((0, (0, 5, 1)), (4, (2, 8, 2))),
                (),
                ((0, unit_scale), (4, (1.1, 1.1, 1.1))),
            ),
            ((), (), ()),
        ),
        (
            (
                (),
                (),
                ((0, unit_scale), (4, (1.3, 0.7, 1.1))),
            ),
            (
                ((0, (1, 0, 3)), (4, (-1, 2, 4))),
                ((0, hand_rotation), (4, identity_rotation)),
                (),
            ),
            ((), (), ()),
        ),
        (
            (
                ((0, (-4, 1, 2)), (4, (-2, 3, 1))),
                (),
                (),
            ),
            (
                (),
                ((0, side_rotation), (4, identity_rotation)),
                ((0, unit_scale), (4, (0.8, 0.8, 0.8))),
            ),
            ((), (), ()),
        ),
    )

    def fixed_name(value: str) -> bytes:
        encoded = value.encode("ascii") + b"\0"
        return encoded + bytes(255 - len(encoded))

    def multiply(left, right):
        return tuple(
            tuple(
                sum(left[row][k] * right[k][column] for k in range(4))
                for column in range(4)
            )
            for row in range(4)
        )

    def inverse_rigid(matrix):
        rotation = tuple(
            tuple(matrix[column][row] for column in range(3))
            for row in range(3)
        )
        translation = tuple(
            -sum(matrix[3][k] * rotation[k][column] for k in range(3))
            for column in range(3)
        )
        return tuple((*row, 0.0) for row in rotation) + ((*translation, 1.0),)

    frame_counts = (5, 5, 5)
    data = bytearray(
        struct.pack(">6I3I", 0x18, 0x244D, 0x0C, 3, 4, 2, *frame_counts)
    )
    global_binds = []
    for bone, bone_tracks in zip(bones, tracks, strict=True):
        name, parent_name, parent_index, local_bind, default_rotation = bone
        global_bind = (
            local_bind
            if parent_index is None
            else multiply(local_bind, global_binds[parent_index])
        )
        global_binds.append(global_bind)
        data += fixed_name(name) + fixed_name(parent_name)
        data += struct.pack(
            ">16f",
            *(value for row in inverse_rigid(global_bind) for value in row),
        )
        metadata = (
            *(value for row in local_bind for value in row),
            *local_bind[3][:3],
            *default_rotation,
            0.0,
            0.0,
            0.0,
            0.0,
            *unit_scale,
        )
        data += struct.pack(">30f", *metadata)
        for translation_keys, rotation_keys, scale_keys in bone_tracks:
            data += struct.pack(">I", 2)
            for components, keys in (
                (3, translation_keys),
                (4, rotation_keys),
                (3, scale_keys),
            ):
                data += struct.pack(">I", len(keys))
                for frame, value in keys:
                    data += struct.pack(f">I{components}f", frame, *value)
    return bytes(data)


def make_deformation_packages() -> tuple[bytes, bytes]:
    """Three synthetic character candidates referencing the same BA member."""
    transforms = (
        (
            (0.0, -1.5, 0.0, 32.0),
            (2.0, 0.0, 0.0, -11.0),
            (0.0, 0.0, 0.75, 9.0),
        ),
        (
            (-1.0, 0.0, 0.0, -20.0),
            (0.0, 0.0, -0.8, 25.0),
            (0.0, -1.2, 0.0, 5.0),
        ),
    )
    palettes = (
        ("B_SIDE", "B_HAND", "B_ROOT", "B_ARM"),
        ("B_ARM", "B_ROOT", "B_SIDE", "B_HAND"),
    )
    indices = (
        (
            (2, 65535, 65535, 65535),
            (3, 1, 65535, 65535),
            (0, 1, 2, 65535),
            (3, 2, 1, 0),
        ),
        (
            (1, 65535, 65535, 65535),
            (3, 0, 65535, 65535),
            (2, 0, 1, 65535),
            (0, 1, 2, 3),
        ),
    )
    weights = (
        (1.0, 0.0, 0.0, 0.0),
        (0.75, 0.25, 0.0, 0.0),
        (0.5, 0.25, 0.25, 0.0),
        (0.125, 0.25, 0.375, 0.25),
    )
    variants = {
        "B_ROOT": "b_root",
        "B_ARM": "b_Arm",
        "B_HAND": "B_hand",
        "B_SIDE": "b_side",
    }
    entries = [("CAST.Ba", make_deformation_ba())]
    for number in (1, 2, 3):
        choice = 1 if number == 2 else 0
        transform = transforms[choice]
        palette = palettes[choice]
        if number == 3:
            palette = tuple(variants[name] for name in palette)
        positions = [
            (float(number), 0.0, 0.0),
            (8.0 + number, 0.0, 1.0),
            (0.0, 7.0 + number, 2.0),
            (5.0, 8.0, 3.0 + number),
        ]
        weighted = make_record(
            name=f"Cast{number} Weighted",
            positions=positions,
            indices=[0, 1, 2, 2, 1, 3],
            texture="fixture.dds",
            bone_palette=palette,
            bone_indices=list(indices[choice]),
            bone_weights=list(weights),
            transform=transform,
        )
        second_palette = ("B_ARM", "B_ROOT") if choice else ("B_HAND",)
        if number == 3:
            second_palette = tuple(variants[name] for name in second_palette)
        second = make_record(
            name=f"Cast{number} Secondary",
            positions=[
                (0.0, 1.0, 0.0),
                (3.0, 1.0, 1.0),
                (0.0, 4.0, 2.0),
            ],
            indices=[0, 1, 2],
            texture="fixture.dds",
            bone_palette=second_palette,
            bone_indices=(
                [(0, 1), (1, 0), (0, 1)] if choice else [(0,)] * 3
            ),
            bone_weights=(
                [(0.25, 0.75), (0.5, 0.5), (1.0, 0.0)] if choice else None
            ),
            transform=transform,
        )
        entries.extend(
            (
                (f"cAsT{number}.BM", make_bm([weighted, second], marker=2)),
                (
                    f"Cast{number}.SKIN",
                    make_skin(
                        model=f"cast{number}.bm",
                        material_passes=(("Diffuse.fx", ("Fixture.DDS",)),) * 2,
                    ),
                ),
            )
        )
    return (
        make_pak(tuple(entries)),
        make_pak((("fIXTURE.36t", make_36t_raw()),)),
    )


def make_36t() -> bytes:
    source = bytearray(32 * 32 * 8)
    source[:8] = b"\x00\xF8\x00\x00\x00\x00\x00\x00"
    compressed = zlib.compress(source)
    fetch = (
        0x80000002 | (1 << 22),
        18,
        3 | (3 << 13),
        0x688 << 1,
        0,
        1 << 9,
    )
    header = bytearray(0x1000)
    struct.pack_into(
        ">6I",
        header,
        0,
        len(source),
        len(compressed),
        0x00030001,
        0,
        0xFFFF0000,
        0xFFFF0000,
    )
    struct.pack_into(">6I", header, 0x18, *fetch)
    return bytes(header) + compressed


def make_36t_raw() -> bytes:
    compressed = make_36t()
    uncompressed_size = struct.unpack_from(">I", compressed, 0)[0]
    source = bytearray(32 * 32 * 8)
    source[:8] = b"\x00\xF8\x00\x00\x00\x00\x00\x00"
    if len(source) != uncompressed_size:
        raise AssertionError("Synthetic raw texture size mismatch")
    header = bytearray(compressed[:0x1000])
    struct.pack_into(">I", header, 4, len(source))
    return bytes(header) + source


def make_36t_dxt3() -> bytes:
    source = bytearray(32 * 32 * 16)
    source[:16] = (
        b"\xFF" * 8 + b"\x00\xF8\x00\x00\x00\x00\x00\x00"
    )
    compressed = zlib.compress(source)
    fetch = (
        0x80000002 | (1 << 22),
        19,
        3 | (3 << 13),
        0x688 << 1,
        0,
        1 << 9,
    )
    header = bytearray(0x1000)
    struct.pack_into(
        ">6I",
        header,
        0,
        len(source),
        len(compressed),
        0x00030001,
        0,
        0xFFFF0000,
        0xFFFF0000,
    )
    struct.pack_into(">6I", header, 0x18, *fetch)
    return bytes(header) + compressed


def make_36t_rgba8(*, size: int = 1) -> bytes:
    if not 1 <= size <= 32:
        raise ValueError("Synthetic RGBA8 texture size must be 1..32")
    source = bytearray(32 * 32 * 4)
    source[:4] = bytes((255, 0, 255, 0))
    compressed = zlib.compress(source)
    fetch = (
        0x80000002 | (1 << 22),
        6 | (2 << 6),
        (size - 1) | ((size - 1) << 13),
        0x688 << 1,
        0,
        1 << 9,
    )
    header = bytearray(0x1000)
    struct.pack_into(
        ">6I",
        header,
        0,
        len(source),
        len(compressed),
        0x00030001,
        0,
        0xFFFF0000,
        0xFFFF0000,
    )
    struct.pack_into(">6I", header, 0x18, *fetch)
    return bytes(header) + compressed


def make_36t_volume_rgba8() -> bytes:
    source = bytearray(32 * 32 * 4 * 4)
    source[0:4] = bytes((255, 0, 0, 255))
    source[4:8] = bytes((255, 0, 255, 0))
    source[16:20] = bytes((255, 255, 0, 0))
    source[20:24] = bytes((255, 255, 255, 255))
    compressed = zlib.compress(source)
    fetch = (
        0x80000002 | (1 << 22),
        6 | (2 << 6),
        1 | (1 << 11) | (1 << 22),
        0x688 << 1,
        0,
        2 << 9,
    )
    header = bytearray(0x1000)
    struct.pack_into(
        ">6I",
        header,
        0,
        len(source),
        len(compressed),
        0x00030001,
        0,
        0xFFFF0000,
        0xFFFF0000,
    )
    struct.pack_into(">6I", header, 0x18, *fetch)
    return bytes(header) + compressed
