from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math
from pathlib import Path
import re
import struct

from .errors import (
    BA_INVERSE_BIND_PROFILE,
    BA_TRAILING_DATA,
    N3FormatError,
)


BA_FORMAT_PROFILE = "n3.ba.inspect-v1"
CHARACTER_BA_FORMAT_PROFILE = "n3.ba.character-v1"
CHARACTER_HIERARCHY_PROFILE = "bind-composition-v1"
BA_BYTE_ORDER = "big-endian-candidate"

_HEADER_PREFIX = (0x18, 0x244D, 0x0C)
_NAME = re.compile(rb"[A-Za-z_][A-Za-z0-9_.-]{3,127}\x00")
_MAX_FILE_SIZE = 16 * 1024 * 1024
_CHARACTER_HEADER = struct.Struct(">6I")
_FIXED_NAME_SIZE = 255
_MAX_CLIPS = 2048
_MAX_BONES = 1024
_MAX_FRAMES = 1_000_000
_MAX_KEYS = 1_000_000
_PARENT_ERROR_TOLERANCE = 1e-3
_BONE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_. -]{0,126}")


@dataclass(frozen=True)
class TextMarker:
    offset: int
    value: str


@dataclass(frozen=True)
class AnimationCompanion:
    header_words: tuple[int, ...]
    text_markers: tuple[TextMarker, ...]
    source_label: str
    source_size: int
    source_sha256: str
    format_profile: str
    byte_order: str
    source_bytes: bytes = field(repr=False, compare=False)


@dataclass(frozen=True)
class AnimationKey:
    frame: int
    value: tuple[float, ...]


@dataclass(frozen=True)
class BoneTrack:
    bone_index: int
    translation_keys: tuple[AnimationKey, ...]
    rotation_keys: tuple[AnimationKey, ...]
    scale_keys: tuple[AnimationKey, ...]
    interpolation_mode: int = 2


@dataclass(frozen=True)
class AnimationClip:
    index: int
    frame_count: int
    tracks: tuple[BoneTrack, ...]


@dataclass(frozen=True)
class AnimationBone:
    index: int
    name: str
    parent_index: int | None
    inverse_bind_matrix: tuple[tuple[float, ...], ...]
    rest_matrix: tuple[tuple[float, ...], ...]
    local_rest_matrix: tuple[tuple[float, ...], ...]
    default_translation: tuple[float, float, float]
    default_rotation_xyzw: tuple[float, float, float, float]
    default_scale: tuple[float, float, float]
    bind_metadata: tuple[float, ...]
    opaque_name_field: bytes = field(repr=False)
    parent_name: str | None = None
    name_field_tail: bytes = field(default=b"", repr=False)
    parent_name_field_tail: bytes = field(default=b"", repr=False)


@dataclass(frozen=True)
class CharacterAnimation:
    bones: tuple[AnimationBone, ...]
    clips: tuple[AnimationClip, ...]
    source_label: str
    source_size: int
    source_sha256: str
    format_profile: str = CHARACTER_BA_FORMAT_PROFILE
    hierarchy_profile: str = CHARACTER_HIERARCHY_PROFILE
    byte_order: str = BA_BYTE_ORDER
    source_bytes: bytes = field(default=b"", repr=False, compare=False)


@dataclass(frozen=True)
class RepresentativeClip:
    role: str
    clip_index: int
    frame_count: int
    motion_per_frame: float
    leg_motion_per_frame: float
    loop_error: float


def _matrix(values: tuple[float, ...]) -> tuple[tuple[float, ...], ...]:
    return (
        values[0:4],
        values[4:8],
        values[8:12],
        values[12:16],
    )


def _decode_bone_name_field(
    raw: bytes,
    field: str,
    label: str,
    *,
    allow_empty: bool,
) -> tuple[str | None, bytes]:
    encoded, separator, tail = raw.partition(b"\0")
    if not separator:
        raise N3FormatError(f"{label}: {field} is not NUL-terminated")
    if not encoded:
        if allow_empty:
            return None, tail
        raise N3FormatError(f"{label}: {field} is empty")
    try:
        name = encoded.decode("ascii")
    except UnicodeDecodeError as error:
        raise N3FormatError(f"{label}: {field} is not ASCII") from error
    if not _BONE_NAME.fullmatch(name):
        raise N3FormatError(f"{label}: {field} is not a safe bone name")
    return name, tail


def _multiply_matrix(
    left: tuple[tuple[float, ...], ...],
    right: tuple[tuple[float, ...], ...],
) -> tuple[tuple[float, ...], ...]:
    return tuple(
        tuple(
            sum(left[row][inner] * right[inner][column] for inner in range(4))
            for column in range(4)
        )
        for row in range(4)
    )


def _invert_orthonormal_affine(
    value: tuple[tuple[float, ...], ...],
    field: str,
    label: str,
) -> tuple[tuple[float, ...], ...]:
    if (
        any(abs(value[row][3]) > 1e-4 for row in range(3))
        or any(
            abs(value[3][column] - expected) > 1e-4
            for column, expected in enumerate((value[3][0], value[3][1], value[3][2], 1.0))
        )
    ):
        raise N3FormatError(
            f"{label}: {field} is not an affine matrix",
            code=BA_INVERSE_BIND_PROFILE,
        )
    rotation = tuple(tuple(value[row][column] for column in range(3)) for row in range(3))
    for row in range(3):
        length = sum(component * component for component in rotation[row])
        if abs(length - 1.0) > 1e-3:
            raise N3FormatError(
                f"{label}: {field} rotation row {row} is not normalized",
                code=BA_INVERSE_BIND_PROFILE,
            )
        for other in range(row):
            dot = sum(
                rotation[row][component] * rotation[other][component]
                for component in range(3)
            )
            if abs(dot) > 1e-3:
                raise N3FormatError(
                    f"{label}: {field} rotation rows are not orthogonal",
                    code=BA_INVERSE_BIND_PROFILE,
                )
    transposed = tuple(
        tuple(rotation[column][row] for column in range(3))
        for row in range(3)
    )
    translation = value[3][:3]
    inverse_translation = tuple(
        -sum(translation[inner] * transposed[inner][column] for inner in range(3))
        for column in range(3)
    )
    return (
        (*transposed[0], 0.0),
        (*transposed[1], 0.0),
        (*transposed[2], 0.0),
        (*inverse_translation, 1.0),
    )


def _matrix_error(
    left: tuple[tuple[float, ...], ...],
    right: tuple[tuple[float, ...], ...],
) -> float:
    return max(
        abs(left[row][column] - right[row][column])
        for row in range(4)
        for column in range(4)
    )


def _read_u32(data: bytes, offset: int, field: str, label: str) -> tuple[int, int]:
    if offset + 4 > len(data):
        raise N3FormatError(f"{label}: truncated {field}")
    return struct.unpack_from(">I", data, offset)[0], offset + 4


def _read_keys(
    data: bytes,
    offset: int,
    *,
    components: int,
    frame_count: int,
    field: str,
    label: str,
) -> tuple[tuple[AnimationKey, ...], int]:
    count, offset = _read_u32(data, offset, f"{field} key count", label)
    if count > _MAX_KEYS:
        raise N3FormatError(
            f"{label}: {field} key count {count} exceeds {_MAX_KEYS}"
        )
    keys = []
    previous_frame = -1
    key_size = 4 + components * 4
    if offset + count * key_size > len(data):
        raise N3FormatError(f"{label}: truncated {field} keys")
    for key_index in range(count):
        frame = struct.unpack_from(">I", data, offset)[0]
        values = struct.unpack_from(f">{components}f", data, offset + 4)
        offset += key_size
        if frame < previous_frame or frame >= frame_count:
            raise N3FormatError(
                f"{label}: {field} key {key_index} has invalid frame "
                f"{frame}"
            )
        if not all(math.isfinite(value) for value in values):
            raise N3FormatError(
                f"{label}: {field} key {key_index} contains a non-finite "
                "value"
            )
        previous_frame = frame
        keys.append(AnimationKey(frame=frame, value=values))
    return tuple(keys), offset


def _infer_parents(
    names: list[str],
    rest_matrices: list[tuple[tuple[float, ...], ...]],
    local_matrices: list[tuple[tuple[float, ...], ...]],
    label: str,
) -> tuple[int | None, ...]:
    parents: list[int | None] = [None]
    root_error = _matrix_error(local_matrices[0], rest_matrices[0])
    if root_error > _PARENT_ERROR_TOLERANCE:
        raise N3FormatError(
            f"{label}: root bone local/rest mismatch is {root_error}"
        )
    for bone_index in range(1, len(names)):
        scored = sorted(
            (
                _matrix_error(
                    _multiply_matrix(
                        local_matrices[bone_index],
                        rest_matrices[parent_index],
                    ),
                    rest_matrices[bone_index],
                ),
                parent_index,
            )
            for parent_index in range(bone_index)
        )
        error, parent_index = scored[0]
        if error > _PARENT_ERROR_TOLERANCE:
            raise N3FormatError(
                f"{label}: could not infer parent of bone "
                f"{names[bone_index]!r}; best bind-composition error is "
                f"{error}"
            )
        parents.append(parent_index)
    return tuple(parents)


def parse_character_ba(
    data: bytes,
    *,
    label: str = "character BA",
) -> CharacterAnimation:
    if len(data) < _CHARACTER_HEADER.size:
        raise N3FormatError(f"{label}: file is shorter than the BA header")
    if len(data) > _MAX_FILE_SIZE:
        raise N3FormatError(
            f"{label}: BA file exceeds {_MAX_FILE_SIZE} bytes"
        )
    (
        header_size,
        signature,
        field_count,
        clip_count,
        bone_count,
        track_mode,
    ) = _CHARACTER_HEADER.unpack_from(data)
    if (header_size, signature, field_count) != _HEADER_PREFIX:
        raise N3FormatError(
            f"{label}: unsupported BA header "
            f"({header_size:#x}, {signature:#x}, {field_count:#x})"
        )
    if not 1 <= clip_count <= _MAX_CLIPS:
        raise N3FormatError(f"{label}: invalid clip count {clip_count}")
    if not 1 <= bone_count <= _MAX_BONES:
        raise N3FormatError(f"{label}: invalid bone count {bone_count}")
    if track_mode != 2:
        raise N3FormatError(
            f"{label}: unsupported BA track mode {track_mode}"
        )

    offset = _CHARACTER_HEADER.size
    duration_size = clip_count * 4
    if offset + duration_size > len(data):
        raise N3FormatError(f"{label}: truncated clip frame counts")
    frame_counts = struct.unpack_from(f">{clip_count}I", data, offset)
    offset += duration_size
    if any(not 1 <= count <= _MAX_FRAMES for count in frame_counts):
        raise N3FormatError(f"{label}: invalid clip frame count")

    names: list[str] = []
    inverse_bind_matrices = []
    rest_matrices = []
    local_matrices = []
    metadata_records = []
    opaque_name_fields = []
    parent_names: list[str | None] = []
    name_field_tails = []
    parent_name_field_tails = []
    clip_tracks: list[list[BoneTrack]] = [
        [] for _ in range(clip_count)
    ]

    for bone_index in range(bone_count):
        if offset + _FIXED_NAME_SIZE * 2 + 64 + 120 > len(data):
            raise N3FormatError(
                f"{label}: truncated bone {bone_index} header"
            )
        name_field = data[offset : offset + _FIXED_NAME_SIZE]
        name, name_field_tail = _decode_bone_name_field(
            name_field,
            f"bone {bone_index} name",
            label,
            allow_empty=False,
        )
        if name is None:
            raise AssertionError("Required bone name decoded as empty")
        names.append(name)
        name_field_tails.append(name_field_tail)
        offset += _FIXED_NAME_SIZE
        parent_name_field = data[offset : offset + _FIXED_NAME_SIZE]
        parent_name, parent_name_field_tail = _decode_bone_name_field(
            parent_name_field,
            f"bone {bone_index} parent name",
            label,
            allow_empty=True,
        )
        parent_names.append(parent_name)
        parent_name_field_tails.append(parent_name_field_tail)
        opaque_name_fields.append(parent_name_field)
        offset += _FIXED_NAME_SIZE

        inverse_values = struct.unpack_from(">16f", data, offset)
        offset += 64
        if not all(math.isfinite(value) for value in inverse_values):
            raise N3FormatError(
                f"{label}: bone {bone_index} inverse bind is non-finite"
            )
        inverse_bind = _matrix(inverse_values)
        rest_matrix = _invert_orthonormal_affine(
            inverse_bind,
            f"bone {bone_index} inverse bind",
            label,
        )
        inverse_bind_matrices.append(inverse_bind)
        rest_matrices.append(rest_matrix)

        metadata = struct.unpack_from(">30f", data, offset)
        offset += 120
        if not all(math.isfinite(value) for value in metadata):
            raise N3FormatError(
                f"{label}: bone {bone_index} bind metadata is non-finite"
            )
        if (
            any(abs(metadata[index]) > 1e-4 for index in (3, 7, 11))
            or abs(metadata[15] - 1.0) > 1e-3
            or any(
                abs(metadata[12 + index] - metadata[16 + index]) > 1e-4
                for index in range(3)
            )
        ):
            raise N3FormatError(
                f"{label}: bone {bone_index} uses an unsupported bind "
                "metadata profile"
            )
        quaternion_length = math.sqrt(
            sum(value * value for value in metadata[19:23])
        )
        if abs(quaternion_length - 1.0) > 1e-3:
            raise N3FormatError(
                f"{label}: bone {bone_index} default rotation is not "
                "normalized"
            )
        local_matrix = (
            (metadata[0], metadata[1], metadata[2], 0.0),
            (metadata[4], metadata[5], metadata[6], 0.0),
            (metadata[8], metadata[9], metadata[10], 0.0),
            (metadata[12], metadata[13], metadata[14], 1.0),
        )
        local_matrices.append(local_matrix)
        metadata_records.append(metadata)

        for clip_index, frame_count in enumerate(frame_counts):
            interpolation_mode, offset = _read_u32(
                data,
                offset,
                f"bone {bone_index} clip {clip_index} interpolation mode",
                label,
            )
            if interpolation_mode != track_mode:
                raise N3FormatError(
                    f"{label}: bone {bone_index} clip {clip_index} uses "
                    f"unsupported interpolation mode {interpolation_mode}"
                )
            translation_keys, offset = _read_keys(
                data,
                offset,
                components=3,
                frame_count=frame_count,
                field=(
                    f"bone {bone_index} clip {clip_index} translation"
                ),
                label=label,
            )
            rotation_keys, offset = _read_keys(
                data,
                offset,
                components=4,
                frame_count=frame_count,
                field=f"bone {bone_index} clip {clip_index} rotation",
                label=label,
            )
            scale_keys, offset = _read_keys(
                data,
                offset,
                components=3,
                frame_count=frame_count,
                field=f"bone {bone_index} clip {clip_index} scale",
                label=label,
            )
            clip_tracks[clip_index].append(
                BoneTrack(
                    bone_index=bone_index,
                    translation_keys=translation_keys,
                    rotation_keys=rotation_keys,
                    scale_keys=scale_keys,
                    interpolation_mode=interpolation_mode,
                )
            )

    if offset != len(data):
        raise N3FormatError(
            f"{label}: {len(data) - offset} trailing bytes remain after "
            "the character animation",
            code=BA_TRAILING_DATA,
        )
    if len({name.casefold() for name in names}) != len(names):
        raise N3FormatError(f"{label}: duplicate character bone names")

    parent_indices = _infer_parents(
        names,
        rest_matrices,
        local_matrices,
        label,
    )
    for bone_index, parent_index in enumerate(parent_indices):
        expected_parent = (
            names[parent_index] if parent_index is not None else None
        )
        if (
            (parent_names[bone_index] or "").casefold()
            != (expected_parent or "").casefold()
        ):
            raise N3FormatError(
                f"{label}: bone {bone_index} parent field "
                f"{parent_names[bone_index]!r} does not match inferred "
                f"parent {expected_parent!r}"
            )
    bones = tuple(
        AnimationBone(
            index=index,
            name=names[index],
            parent_index=parent_indices[index],
            inverse_bind_matrix=inverse_bind_matrices[index],
            rest_matrix=rest_matrices[index],
            local_rest_matrix=local_matrices[index],
            default_translation=metadata_records[index][12:15],
            default_rotation_xyzw=metadata_records[index][19:23],
            default_scale=metadata_records[index][27:30],
            bind_metadata=metadata_records[index],
            opaque_name_field=opaque_name_fields[index],
            parent_name=parent_names[index],
            name_field_tail=name_field_tails[index],
            parent_name_field_tail=parent_name_field_tails[index],
        )
        for index in range(bone_count)
    )
    clips = tuple(
        AnimationClip(
            index=index,
            frame_count=frame_counts[index],
            tracks=tuple(clip_tracks[index]),
        )
        for index in range(clip_count)
    )
    return CharacterAnimation(
        bones=bones,
        clips=clips,
        source_label=label,
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
        source_bytes=data,
    )


def parse_clip_selection(
    value: str,
    clip_count: int,
) -> tuple[int, ...]:
    if clip_count < 1:
        raise ValueError("Clip count must be positive")
    if not value.strip():
        raise ValueError("Clip selection is empty")

    selected = []
    seen = set()
    for part in value.split(","):
        token = part.strip()
        if not token:
            raise ValueError("Clip selection contains an empty item")
        match = re.fullmatch(r"(\d+)(?:\s*-\s*(\d+))?", token)
        if match is None:
            raise ValueError(
                f"Invalid clip selection item {token!r}; use indices or "
                "inclusive ranges such as 0,2-5"
            )
        first = int(match.group(1))
        last = int(match.group(2) or first)
        if last < first:
            raise ValueError(
                f"Clip range {token!r} is descending"
            )
        if last >= clip_count:
            raise ValueError(
                f"Clip index {last} is out of range for {clip_count} clips"
            )
        for index in range(first, last + 1):
            if index in seen:
                raise ValueError(
                    f"Clip index {index} is selected more than once"
                )
            selected.append(index)
            seen.add(index)
    return tuple(selected)


def _quaternion_angle(
    left: tuple[float, ...],
    right: tuple[float, ...],
) -> float:
    left_length = math.sqrt(sum(value * value for value in left))
    right_length = math.sqrt(sum(value * value for value in right))
    if left_length == 0.0 or right_length == 0.0:
        return math.pi
    dot = abs(
        sum(a * b for a, b in zip(left, right, strict=True))
        / (left_length * right_length)
    )
    return 2.0 * math.acos(min(max(dot, -1.0), 1.0))


def select_representative_clips(
    animation: CharacterAnimation,
) -> tuple[RepresentativeClip, RepresentativeClip, RepresentativeClip]:
    if len(animation.clips) < 3:
        raise N3FormatError(
            f"{animation.source_label}: at least three clips are required "
            "for idle, locomotion, and action previews"
        )
    metrics = []
    for clip in animation.clips:
        total_motion = 0.0
        leg_motion = 0.0
        loop_error = 0.0
        animated_body_bones = 0
        for bone, track in zip(
            animation.bones,
            clip.tracks,
            strict=True,
        ):
            if (
                bone.name.startswith("Bip01")
                and (track.translation_keys or track.rotation_keys)
            ):
                animated_body_bones += 1
            translations = (
                bone.default_translation,
                *(key.value for key in track.translation_keys),
            )
            translation_span = math.sqrt(
                sum(
                    (
                        max(value[component] for value in translations)
                        - min(value[component] for value in translations)
                    )
                    ** 2
                    for component in range(3)
                )
            )
            rotations = (
                bone.default_rotation_xyzw,
                *(key.value for key in track.rotation_keys),
            )
            rotation_span = max(
                (
                    _quaternion_angle(rotations[0], rotation)
                    for rotation in rotations
                ),
                default=0.0,
            )
            bone_motion = translation_span / 100.0 + rotation_span
            total_motion += bone_motion
            if any(
                token in bone.name
                for token in (" Thigh", " Calf", " Foot", " Toe")
            ):
                leg_motion += bone_motion
            if track.translation_keys:
                loop_error += (
                    math.dist(
                        track.translation_keys[0].value,
                        track.translation_keys[-1].value,
                    )
                    / 100.0
                )
            if track.rotation_keys:
                loop_error += _quaternion_angle(
                    track.rotation_keys[0].value,
                    track.rotation_keys[-1].value,
                )
        metrics.append(
            (
                clip,
                total_motion / clip.frame_count,
                leg_motion / clip.frame_count,
                loop_error,
                animated_body_bones,
            )
        )

    idle_pool = [
        metric
        for metric in metrics
        if 20 <= metric[0].frame_count <= 180 and metric[4] >= 4
    ]
    if not idle_pool:
        raise N3FormatError(
            f"{animation.source_label}: no bounded idle preview candidate"
        )
    idle = min(
        idle_pool,
        key=lambda metric: (
            metric[1],
            -metric[0].frame_count,
            metric[0].index,
        ),
    )

    locomotion_pool = [
        metric
        for metric in metrics
        if metric[0].index != idle[0].index
        and 15 <= metric[0].frame_count <= 120
        and metric[2] > 0.0
    ]
    if not locomotion_pool:
        raise N3FormatError(
            f"{animation.source_label}: no bounded locomotion preview "
            "candidate"
        )
    locomotion = max(
        locomotion_pool,
        key=lambda metric: (
            metric[2] / (1.0 + metric[3]),
            -metric[0].index,
        ),
    )

    action_pool = [
        metric
        for metric in metrics
        if metric[0].index
        not in {idle[0].index, locomotion[0].index}
        and metric[0].frame_count >= 20
        and metric[3] > 0.5
    ]
    if not action_pool:
        raise N3FormatError(
            f"{animation.source_label}: no bounded action preview candidate"
        )
    action = max(
        action_pool,
        key=lambda metric: (metric[1], -metric[0].index),
    )

    return tuple(
        RepresentativeClip(
            role=role,
            clip_index=metric[0].index,
            frame_count=metric[0].frame_count,
            motion_per_frame=metric[1],
            leg_motion_per_frame=metric[2],
            loop_error=metric[3],
        )
        for role, metric in (
            ("idle-candidate", idle),
            ("locomotion-candidate", locomotion),
            ("action-candidate", action),
        )
    )


def parse_ba(
    data: bytes,
    *,
    label: str = "BA companion",
) -> AnimationCompanion:
    if len(data) < 12:
        raise N3FormatError(f"{label}: file is shorter than the BA header")
    if len(data) > _MAX_FILE_SIZE:
        raise N3FormatError(
            f"{label}: BA file exceeds {_MAX_FILE_SIZE} bytes"
        )
    prefix = struct.unpack_from(">3I", data)
    if prefix != _HEADER_PREFIX:
        raise N3FormatError(
            f"{label}: unsupported BA header "
            f"({prefix[0]:#x}, {prefix[1]:#x}, {prefix[2]:#x})"
        )
    word_count = min(len(data) // 4, 8)
    header_words = struct.unpack_from(">" + "I" * word_count, data)
    markers = tuple(
        TextMarker(match.start(), match.group()[:-1].decode("ascii"))
        for match in _NAME.finditer(data[: min(len(data), 4096)])
    )
    return AnimationCompanion(
        header_words=header_words,
        text_markers=markers,
        source_label=label,
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
        format_profile=BA_FORMAT_PROFILE,
        byte_order=BA_BYTE_ORDER,
        source_bytes=data,
    )


def load_ba(path: str | Path) -> AnimationCompanion:
    source = Path(path)
    try:
        if source.stat().st_size > _MAX_FILE_SIZE:
            raise N3FormatError(
                f"{source}: BA file exceeds {_MAX_FILE_SIZE} bytes"
            )
        data = source.read_bytes()
    except OSError as error:
        raise OSError(
            f"Could not read N3 BA companion {source}: {error}"
        ) from error
    return parse_ba(data, label=str(source))
