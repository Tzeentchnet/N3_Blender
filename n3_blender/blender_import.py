from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
import json
from pathlib import Path, PureWindowsPath
import struct
from typing import TypeVar
import zlib

import bpy
from mathutils import Matrix

from .identity import game_relative_path, shareable_path
from .model import MaterialRecord, MeshRecord, load_bm
from .texture import TextureImage, load_36t


_GAME_TO_BLENDER = Matrix(
    (
        (1.0, 0.0, 0.0, 0.0),
        (0.0, 0.0, -1.0, 0.0),
        (0.0, 1.0, 0.0, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    )
)


_Import = TypeVar("_Import", bound=Callable)


def _data_collections() -> dict[str, object]:
    return {
        "objects": bpy.data.objects,
        "collections": bpy.data.collections,
        "meshes": bpy.data.meshes,
        "armatures": bpy.data.armatures,
        "cameras": bpy.data.cameras,
        "actions": bpy.data.actions,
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


def rollback_on_error(function: _Import) -> _Import:
    """Remove every datablock a failed import created before re-raising."""

    @wraps(function)
    def wrapper(*args, **kwargs):
        snapshot = _snapshot_data()
        try:
            return function(*args, **kwargs)
        except BaseException:
            _rollback_data(snapshot)
            raise

    return wrapper


def signed_u32(value: int) -> int:
    """Reinterpret a u32 as i32, the widest integer Blender IDs can store."""
    return value - 0x100000000 if value > 0x7FFFFFFF else value


@dataclass(frozen=True)
class ImportResult:
    collection: bpy.types.Collection
    objects: tuple[bpy.types.Object, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class _TextureCandidates:
    unique: dict[str, Path]
    ambiguous: dict[str, tuple[Path, ...]]


def _convert_vector(
    value: tuple[float, float, float], scale: float
) -> tuple[float, float, float]:
    x, y, z = value
    return x * scale, -z * scale, y * scale


def _convert_normal(
    value: tuple[float, float, float]
) -> tuple[float, float, float]:
    x, y, z = value
    return x, -z, y


def _texture_candidates(folder: Path) -> _TextureCandidates:
    grouped: dict[str, list[Path]] = {}
    children = sorted(
        folder.iterdir(),
        key=lambda child: (child.name.casefold(), child.name),
    )
    for child in children:
        if child.is_file() and child.suffix.casefold() == ".36t":
            grouped.setdefault(child.stem.casefold(), []).append(child)
    return _TextureCandidates(
        unique={
            key: paths[0]
            for key, paths in grouped.items()
            if len(paths) == 1
        },
        ambiguous={
            key: tuple(paths)
            for key, paths in grouped.items()
            if len(paths) > 1
        },
    )


def _texture_role(reference: str) -> str:
    stem = PureWindowsPath(reference).stem.casefold()
    if stem.startswith("cubemap"):
        return "environment"
    if stem.endswith(("_normal", "_n")):
        return "normal"
    if stem.endswith(("_spec", "_spe")):
        return "specular"
    return "base-color"


def _diffuse_reference(material: MaterialRecord) -> str | None:
    for texture in material.textures:
        if _texture_role(texture) == "base-color" and not PureWindowsPath(
            texture
        ).stem.casefold().endswith("_mask"):
            return texture
    return None


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(
            ">I",
            zlib.crc32(kind + payload) & 0xFFFFFFFF,
        )
    )


def _encode_rgba_png(
    width: int,
    height: int,
    rgba: bytes,
) -> bytes:
    row_size = width * 4
    if len(rgba) != row_size * height:
        raise ValueError(
            f"RGBA payload has {len(rgba)} bytes; expected "
            f"{row_size * height}"
        )
    scanlines = b"".join(
        b"\0" + rgba[offset : offset + row_size]
        for offset in range(0, len(rgba), row_size)
    )
    header = struct.pack(
        ">IIBBBBB",
        width,
        height,
        8,
        6,
        0,
        0,
        0,
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(scanlines))
        + _png_chunk(b"IEND", b"")
    )


def create_texture_image(
    name: str,
    texture: TextureImage,
    *,
    source_path: Path | None = None,
    source_member: str | None = None,
) -> bpy.types.Image:
    image = bpy.data.images.new(
        name=name,
        width=texture.width,
        height=texture.height,
        alpha=True,
    )
    image.colorspace_settings.name = "sRGB"
    encoded = _encode_rgba_png(
        texture.width,
        texture.height,
        texture.rgba,
    )
    image.pack(data=encoded, data_len=len(encoded))
    image.source = "FILE"
    image.filepath_raw = f"{name}.png"
    image["n3.source.sha256"] = texture.source_sha256
    image["n3.source.size"] = texture.source_size
    image["n3.format.profile"] = texture.format_profile
    image["n3.format.byte_order"] = texture.byte_order
    image["n3.texture.dimension"] = texture.dimension
    image["n3.texture.depth"] = texture.depth
    image["n3.texture.preview_layer"] = texture.preview_layer
    image["n3.texture.payload_mode"] = texture.payload_mode
    if source_path is not None:
        normalized_path = game_relative_path(source_path)
        if normalized_path is not None:
            image["n3.source.path"] = normalized_path
        else:
            image["n3.source.container"] = shareable_path(source_path)
    if source_member is not None:
        image["n3.source.member"] = source_member
    image["n3.texture.packed_format"] = "PNG"
    return image


def _create_material(
    source: MaterialRecord,
    folder: Path,
    texture_files: _TextureCandidates,
    image_cache: dict[Path, bpy.types.Image],
    warnings: list[str],
) -> bpy.types.Material:
    material = bpy.data.materials.new(source.name or "N3 Material")
    material["n3.material.name_tail"] = source.name_tail
    material["n3.material.texture_references"] = json.dumps(
        source.textures,
        separators=(",", ":"),
    )
    material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    shader.inputs["Base Color"].default_value = source.diffuse
    shader.inputs["Roughness"].default_value = 0.5
    shader.inputs["Specular IOR Level"].default_value = min(
        max(source.specular_power / 128.0, 0.0), 1.0
    )
    material.node_tree.links.new(
        shader.outputs["BSDF"], output.inputs["Surface"]
    )

    reference = _diffuse_reference(source)
    if reference is None:
        if source.textures:
            warnings.append(
                f"{source.name or 'Material'}: no base-color texture among "
                f"{', '.join(source.textures)}; references remain metadata"
            )
        return material
    texture_key = Path(reference).stem.casefold()
    ambiguous = texture_files.ambiguous.get(texture_key)
    if ambiguous is not None:
        warnings.append(
            f"{source.name or 'Material'}: texture {reference!r} is "
            "ambiguous under case-insensitive Windows matching: "
            + ", ".join(path.name for path in ambiguous)
        )
        return material
    texture_path = texture_files.unique.get(texture_key)
    if texture_path is None:
        warnings.append(
            f"{source.name or 'Material'}: texture {reference!r} is not "
            f"available as a loose .36t beside {folder.name}"
        )
        return material

    image = image_cache.get(texture_path)
    if image is None:
        texture = load_36t(texture_path)
        image = create_texture_image(
            texture_path.stem,
            texture,
            source_path=texture_path,
        )
        image_cache[texture_path] = image
    image_node = nodes.new("ShaderNodeTexImage")
    image_node.image = image
    material.node_tree.links.new(
        image_node.outputs["Color"], shader.inputs["Base Color"]
    )
    material.node_tree.links.new(
        image_node.outputs["Alpha"], shader.inputs["Alpha"]
    )
    return material


def _create_mesh_object(
    record: MeshRecord,
    collection: bpy.types.Collection,
    scale: float,
    material: bpy.types.Material | None,
    warnings: list[str],
) -> bpy.types.Object:
    mesh = bpy.data.meshes.new(record.name)
    vertices = [
        _convert_vector(position, scale) for position in record.positions
    ]
    mesh.from_pydata(vertices, [], record.triangles())
    mesh.update()

    if record.uvs:
        uv_layer = mesh.uv_layers.new(name="UVMap")
        for loop in mesh.loops:
            u, v = record.uvs[loop.vertex_index]
            uv_layer.data[loop.index].uv = (u, 1.0 - v)

    for polygon in mesh.polygons:
        polygon.use_smooth = True
    if record.normals:
        converted_normals = [
            _convert_normal(normal) for normal in record.normals
        ]
        normal_setter = getattr(
            mesh, "normals_split_custom_set_from_vertices", None
        )
        if normal_setter is not None:
            normal_setter(converted_normals)
        else:
            warnings.append(
                f"{record.name}: Blender does not expose per-vertex custom "
                "normal assignment; normals were recalculated"
            )

    if material is not None:
        mesh.materials.append(material)
    obj = bpy.data.objects.new(record.name, mesh)
    if record.has_transform:
        # Kept as evidence only: the game's own prop collision extents match
        # the untransformed vertices, so applying this distorts the model.
        obj["n3.record.source_transform"] = json.dumps(
            record.transform, separators=(",", ":")
        )
    collection.objects.link(obj)
    return obj


@rollback_on_error
def import_bm(
    context: bpy.types.Context,
    path: str | Path,
    *,
    scale: float = 0.01,
    load_textures: bool = True,
) -> ImportResult:
    source_path = Path(path)
    model = load_bm(source_path)
    normalized_path = game_relative_path(source_path)
    warnings: list[str] = []
    if normalized_path is None:
        warnings.append(
            "The model is not beneath a data directory; game-relative "
            "source path metadata is unavailable"
        )
    if model.header_reserved not in {None, 0}:
        warnings.append(
            f"The model uses unresolved file-header field "
            f"{model.header_reserved}"
        )
    if not model.records:
        warnings.append("The model is a valid zero-mesh placeholder")

    collection = bpy.data.collections.new(source_path.stem)
    context.collection.children.link(collection)
    collection["n3.source.sha256"] = model.source_sha256
    collection["n3.source.size"] = model.source_size
    collection["n3.format.profile"] = model.format_profile
    collection["n3.format.byte_order"] = model.byte_order
    collection["n3.file.header_size"] = model.header_size
    collection["n3.file.header_reserved"] = (
        signed_u32(model.header_reserved)
        if model.header_reserved is not None
        else -1
    )
    collection["n3.import.scale"] = scale
    collection["n3.import.axis_conversion"] = "x,-z,y"
    collection["n3.unresolved.file_tail_bytes"] = len(model.opaque_tail)
    if normalized_path is not None:
        collection["n3.source.path"] = normalized_path

    texture_files = (
        _texture_candidates(source_path.parent)
        if load_textures
        else _TextureCandidates({}, {})
    )
    image_cache: dict[Path, bpy.types.Image] = {}
    objects = []
    for record_index, record in enumerate(model.records):
        material = None
        if record.materials:
            material = _create_material(
                record.materials[0],
                source_path.parent,
                texture_files,
                image_cache,
                warnings,
            )
        obj = _create_mesh_object(
            record, collection, scale, material, warnings
        )
        obj["n3.source.sha256"] = model.source_sha256
        obj["n3.format.profile"] = model.format_profile
        obj["n3.record.index"] = record_index
        obj["n3.record.flags"] = record.flags
        obj["n3.record.header_size"] = record.header_size
        obj["n3.record.has_transform"] = record.has_transform
        obj["n3.unresolved.record_gap_bytes"] = (
            record.trailing_data_size
        )
        obj["n3.unresolved.extra_streams"] = json.dumps(
            [
                [
                    stream.format_code,
                    stream.semantic,
                    stream.semantic_index,
                ]
                for stream in record.extra_streams
            ],
            separators=(",", ":"),
        )
        obj["n3.unresolved.stream_trailers"] = json.dumps(
            [
                [
                    stream.format_code,
                    stream.semantic,
                    stream.semantic_index,
                    len(stream.values),
                ]
                for stream in record.stream_trailers
            ],
            separators=(",", ":"),
        )
        if record.stream_trailers:
            warnings.append(
                f"{record.name}: retained unresolved position-stream "
                f"trailer data"
            )
        if normalized_path is not None:
            obj["n3.source.path"] = normalized_path
        objects.append(obj)

    return ImportResult(collection, tuple(objects), tuple(warnings))
