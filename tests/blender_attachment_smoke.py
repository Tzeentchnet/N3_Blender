"""Synthetic detached-preview transaction, Action, and save/reopen checks."""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path
from unittest import mock

import bpy
from mathutils import Matrix

import n3_blender.blender_attachment as attachment
from n3_blender.attachment_graph import (
    build_attachment_graph,
    inventory_attachment_graph,
)
from n3_blender.attachment_preview import (
    load_attachment_pair,
    parse_attachment_selection,
    preflight_attachment_preview,
)
from n3_blender.blender_character import import_character_package
from n3_blender.errors import N3FormatError
from n3_blender.package import PackageFile
from n3_blender.registration import register, unregister
from tests.fixtures import (
    make_36t_raw,
    make_36t_rgba8,
    make_bm,
    make_deformation_packages,
    make_pak,
    make_record,
    make_skin,
)
from tools.blender_extension_smoke import check_environment


class _UntrustedPackage(PackageFile):
    def lookup(self, name):
        raise AssertionError("untrusted lookup must not be used")

    def member_bytes(self, entry):
        raise AssertionError("untrusted member access must not be used")

    def member_sha256(self, entry):
        raise AssertionError("untrusted member hashing must not be used")


def _snapshot() -> dict[str, set[int]]:
    return {
        "objects": {item.as_pointer() for item in bpy.data.objects},
        "collections": {item.as_pointer() for item in bpy.data.collections},
        "meshes": {item.as_pointer() for item in bpy.data.meshes},
        "materials": {item.as_pointer() for item in bpy.data.materials},
        "images": {item.as_pointer() for item in bpy.data.images},
        "actions": {item.as_pointer() for item in bpy.data.actions},
    }


def _selection(pair, index: int):
    graph = build_attachment_graph(
        pair.resource_package,
        pair.texture_package,
        resource_path=pair.resource_archive.relative_path,
        texture_path=pair.texture_archive.relative_path,
        resource_occurrence=pair.resource_archive.occurrence,
        texture_occurrence=pair.texture_archive.occurrence,
    )
    inventory = inventory_attachment_graph(
        graph, pair.resource_archive, pair.texture_archive
    )
    descriptor = next(
        item
        for item in inventory["members"]
        if item["member"]["member_index"] == index
        and item["archive_role"] == "resource"
    )
    return parse_attachment_selection(
        json.dumps(
            {
                "resource_archive": inventory["resource_archive"],
                "texture_archive": inventory["texture_archive"],
                "descriptor": descriptor,
            }
        )
    )


def _pair(folder: Path, prefix: str):
    return load_attachment_pair(
        folder / f"{prefix}_res.pak",
        folder / f"{prefix}_tex.pak",
        resource_logical_path=f"synthetic/{prefix}_res.pak",
        texture_logical_path=f"synthetic/{prefix}_tex.pak",
        resource_occurrence=2,
        texture_occurrence=4,
    )


def _matrix_values(matrix) -> tuple[float, ...]:
    return tuple(float(value) for row in matrix for value in row)


def _action_switch(character, instance) -> None:
    armature = character.armature
    poses = []
    instance_matrices = []
    for action in (character.actions[0], character.actions[1], character.actions[0]):
        armature.animation_data.action = action
        bpy.context.scene.frame_set(3)
        bpy.context.view_layer.update()
        poses.append(
            tuple(
                value
                for bone in armature.pose.bones
                for value in _matrix_values(bone.matrix)
            )
        )
        instance_matrices.append(_matrix_values(instance.matrix_world))
    assert max(abs(a - b) for a, b in zip(poses[0], poses[1], strict=True)) > 1e-3
    assert poses[0] == poses[2]
    assert instance_matrices[0] == instance_matrices[1] == instance_matrices[2]
    assert instance_matrices[0] == _matrix_values(Matrix.Identity(4))
    assert instance.parent is None and not instance.constraints


def _image_slots(material):
    return {
        node["n3.reference.slot"]: node
        for node in material.node_tree.nodes
        if node.type == "TEX_IMAGE"
    }


def main() -> None:
    profile = check_environment()
    folder = profile / "synthetic-attachment"
    folder.mkdir()
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        record = make_record(
            name="Synthetic weapon",
            positions=[(0, 0, 0), (1, 0, 0), (0, 1, 0)],
            indices=[0, 1, 2],
        )
        descriptor = make_skin(
            model="geometry/weapon.bm",
            material_passes=(
                ("first.fx", ("one/shared.dds", "one/shared.dds")),
                ("second.fx", ("two/shared.dds",)),
            ),
        )
        resource_path = folder / "weapon_res.pak"
        texture_path = folder / "weapon_tex.pak"
        resource_path.write_bytes(
            make_pak(
                (
                    ("geometry/weapon.bm", make_bm([record, record])),
                    ("item.skin", descriptor),
                    ("item.skin", descriptor),
                )
            )
        )
        texture_path.write_bytes(
            make_pak(
                (
                    ("one/shared.36t", make_36t_raw()),
                    ("two/shared.36t", make_36t_rgba8()),
                )
            )
        )
        pair = _pair(folder, "weapon")
        selected = _selection(pair, 2)
        untrusted_pair = replace(
            pair,
            resource_package=_UntrustedPackage(**vars(pair.resource_package)),
            texture_package=_UntrustedPackage(**vars(pair.texture_package)),
        )
        prepared = preflight_attachment_preview(untrusted_pair, selected)
        assert prepared.can_import and prepared.descriptor_member.index == 2, (
            prepared.diagnostics
        )
        assert type(prepared.pair.resource_package) is PackageFile
        assert type(prepared.pair.texture_package) is PackageFile
        assert prepared.pair.resource_archive is pair.resource_archive
        assert prepared.pair.texture_archive is pair.texture_archive

        before = _snapshot()
        try:
            attachment.create_detached_attachment_preview(
                bpy.context, replace(prepared, pair=untrusted_pair)
            )
        except N3FormatError:
            pass
        else:
            raise AssertionError("a reintroduced package subclass must be rejected")
        assert _snapshot() == before

        character_resource, character_texture = make_deformation_packages()
        (folder / "synthetic_char_res.pak").write_bytes(character_resource)
        (folder / "synthetic_char_tex.pak").write_bytes(character_texture)
        character = import_character_package(
            bpy.context,
            folder / "synthetic_char_res.pak",
            candidate_name="Cast1",
            animation_mode="ALL",
        )
        assert len(character.actions) == 3
        sentinel_action = character.armature.animation_data.action
        baseline = _snapshot()
        stale = replace(
            selected,
            descriptor=replace(selected.descriptor, source_sha256="0" * 64),
        )
        try:
            attachment.import_detached_attachment(bpy.context, pair, stale)
        except N3FormatError as error:
            assert "descriptor-stale" in str(error)
        else:
            raise AssertionError("A stale occurrence was imported")
        assert _snapshot() == baseline
        assert character.armature.animation_data.action == sentinel_action

        rejected_models = (
            (
                "ambiguous",
                (
                    ("test.bm", make_bm([record])),
                    ("TEST.BM", make_bm([record])),
                    ("item.skin", make_skin()),
                ),
                2,
                "model-ambiguous",
            ),
            (
                "unsafe",
                (
                    ("test.bm", make_bm([record])),
                    ("item.skin", make_skin(model="../unsafe.bm")),
                ),
                1,
                "model-unsafe",
            ),
            (
                "unsupported",
                (("test.bm", b"malformed"), ("item.skin", make_skin())),
                1,
                "model-unsupported",
            ),
        )
        for prefix, members, index, expected in rejected_models:
            (folder / f"{prefix}_res.pak").write_bytes(make_pak(members))
            (folder / f"{prefix}_tex.pak").write_bytes(
                make_pak((("test.36t", make_36t_raw()),))
            )
            bad_pair = _pair(folder, prefix)
            bad_selection = _selection(bad_pair, index)
            try:
                attachment.import_detached_attachment(
                    bpy.context,
                    bad_pair,
                    bad_selection,
                    allow_partial_untextured=True,
                )
            except N3FormatError as error:
                assert expected in str(error), error
            else:
                raise AssertionError(f"{expected} created preview geometry")
            assert _snapshot() == baseline

        original_mesh = attachment._create_mesh_object
        original_image = attachment.create_texture_image

        def fail_after_mesh(*args, **kwargs):
            original_mesh(*args, **kwargs)
            raise RuntimeError("synthetic mesh failure")

        def fail_after_image(*args, **kwargs):
            original_image(*args, **kwargs)
            raise RuntimeError("synthetic image failure")

        for target, failure in (
            ("_create_mesh_object", fail_after_mesh),
            ("create_texture_image", fail_after_image),
        ):
            with mock.patch.object(attachment, target, side_effect=failure):
                try:
                    attachment.import_detached_attachment(bpy.context, pair, selected)
                except RuntimeError as error:
                    assert "synthetic" in str(error)
                else:
                    raise AssertionError("Injected Blender mutation failure succeeded")
            assert _snapshot() == baseline, target
            assert character.armature.animation_data.action == sentinel_action

        result = attachment.import_detached_attachment(
            bpy.context, untrusted_pair, selected
        )
        instance = result.instance
        assert type(result.preflight.pair.resource_package) is PackageFile
        assert type(result.preflight.pair.texture_package) is PackageFile
        assert instance.instance_type == "COLLECTION"
        assert instance.instance_collection == result.asset_collection
        assert instance.parent is None and not instance.constraints
        assert instance.name in bpy.context.scene.objects
        assert all(obj.name not in bpy.context.scene.objects for obj in result.meshes)
        assert all(
            obj.parent is None
            and not obj.constraints
            and not obj.modifiers
            and not obj.vertex_groups
            for obj in result.meshes
        )
        assert len(result.meshes) == 2 and len(result.images) == 2
        slots0, slots1 = map(_image_slots, result.materials)
        assert json.loads(
            result.materials[0]["n3.material.model_texture_references"]
        ) == ["test.dds"]
        assert (
            result.materials[0]["n3.material.model_texture_assignment"]
            == "unassigned-metadata-only"
        )
        assert set(slots0) == {0, 1} and set(slots1) == {0}
        assert slots0[0].image == slots0[1].image
        assert slots0[0]["n3.reference.offset"] != slots0[1]["n3.reference.offset"]
        assert slots0[0].image["n3.attachment.member.index"] == 0
        assert slots1[0].image["n3.attachment.member.index"] == 1
        assert (
            slots0[0].image["n3.source.sha256"] != slots1[0].image["n3.source.sha256"]
        )
        metadata = json.loads(instance["n3.attachment.metadata"])
        assert metadata["descriptor"]["member_index"] == 2
        assert metadata["model"]["member_index"] == 0
        assert metadata["selection"] == selected.to_dict()
        assert (
            metadata["resource_archive"]["archive_occurrence"]
            == pair.resource_archive.occurrence
        )
        assert (
            metadata["texture_archive"]["archive_occurrence"]
            == pair.texture_archive.occurrence
        )
        assert metadata["socket"]["state"] == "unknown"
        assert metadata["attachment_local_transform"]["state"] == "unknown"
        assert not metadata["axis_conversion"]["verified"]
        _action_switch(character, instance)

        partial_descriptor = make_skin(textures=("missing.dds", "shared.dds"))
        (folder / "partial_res.pak").write_bytes(
            make_pak(
                (
                    ("test.bm", make_bm([record])),
                    ("partial.skin", partial_descriptor),
                )
            )
        )
        (folder / "partial_tex.pak").write_bytes(
            make_pak(
                (
                    ("shared.36t", make_36t_raw()),
                    ("SHARED.36T", make_36t_raw()),
                )
            )
        )
        partial_pair = _pair(folder, "partial")
        partial_selection = _selection(partial_pair, 1)
        baseline = _snapshot()
        try:
            attachment.import_detached_attachment(
                bpy.context, partial_pair, partial_selection
            )
        except N3FormatError as error:
            assert "texture-missing" in str(error) and "texture-ambiguous" in str(error)
        else:
            raise AssertionError("Incomplete textures were imported without permission")
        assert _snapshot() == baseline
        partial = attachment.import_detached_attachment(
            bpy.context, partial_pair, partial_selection, allow_partial_untextured=True
        )
        assert partial.preflight.partial and not partial.images
        assert all(not _image_slots(material) for material in partial.materials)
        partial_metadata = json.loads(partial.instance["n3.attachment.metadata"])
        assert partial_metadata["partial_untextured"]
        ambiguous = next(
            item
            for item in partial_metadata["dependencies"]
            if item["state"] == "ambiguous"
        )
        assert [
            item["member"]["member_index"] for item in ambiguous["alternatives"]
        ] == [0, 1]

        register()
        try:
            assert (
                bpy.ops.import_scene.n3_detached_attachment.get_rna_type() is not None
            )
            operator_arguments = {
                "filepath": str(resource_path),
                "texture_filepath": str(texture_path),
                "resource_logical_path": "synthetic/weapon_res.pak",
                "texture_logical_path": "synthetic/weapon_tex.pak",
                "resource_occurrence": 2,
                "texture_occurrence": 4,
            }
            before_operator = _snapshot()
            try:
                rejected = bpy.ops.import_scene.n3_detached_attachment(
                    **operator_arguments,
                    selection_json=json.dumps(stale.to_dict()),
                )
            except RuntimeError as error:
                assert "descriptor-stale" in str(error), error
            else:
                assert rejected == {"CANCELLED"}, rejected
            assert _snapshot() == before_operator
            status = bpy.ops.import_scene.n3_detached_attachment(
                **operator_arguments,
                selection_json=json.dumps(selected.to_dict()),
            )
            assert status == {"FINISHED"}, status
            before_partial_operator = _snapshot()
            partial_arguments = {
                "filepath": str(folder / "partial_res.pak"),
                "texture_filepath": str(folder / "partial_tex.pak"),
                "resource_logical_path": "synthetic/partial_res.pak",
                "texture_logical_path": "synthetic/partial_tex.pak",
                "resource_occurrence": 2,
                "texture_occurrence": 4,
                "selection_json": json.dumps(partial_selection.to_dict()),
            }
            try:
                rejected = bpy.ops.import_scene.n3_detached_attachment(
                    **partial_arguments
                )
            except RuntimeError as error:
                assert "texture-missing" in str(error), error
            else:
                assert rejected == {"CANCELLED"}, rejected
            assert _snapshot() == before_partial_operator
            status = bpy.ops.import_scene.n3_detached_attachment(
                **partial_arguments, allow_partial_untextured=True
            )
            assert status == {"FINISHED"}, status
        finally:
            unregister()

        instance_name = instance.name
        collection_name = result.asset_collection.name
        material_names = tuple(material.name for material in result.materials)
        image_names = tuple(image.name for image in result.images)
        pixels = {image.name: tuple(image.pixels[:4]) for image in result.images}
        character_name = character.armature.name
        action_names = tuple(action.name for action in character.actions)
        metadata_json = instance["n3.attachment.metadata"]
        partial_name = partial.instance.name
        saved_path = folder / "attachment-preview.blend"
        assert bpy.ops.wm.save_as_mainfile(filepath=str(saved_path)) == {"FINISHED"}
        for path in folder.glob("*.pak"):
            path.unlink()
        assert bpy.ops.wm.open_mainfile(filepath=str(saved_path)) == {"FINISHED"}
        persisted = bpy.data.objects[instance_name]
        assert persisted.instance_collection == bpy.data.collections[collection_name]
        assert persisted["n3.attachment.metadata"] == metadata_json
        assert persisted.parent is None and not persisted.constraints
        assert all(
            obj.parent is None
            and not obj.constraints
            and not obj.modifiers
            and not obj.vertex_groups
            for obj in persisted.instance_collection.objects
        )
        for name in image_names:
            image = bpy.data.images[name]
            assert image.packed_file is not None
            assert (
                max(
                    abs(a - b)
                    for a, b in zip(image.pixels[:4], pixels[name], strict=True)
                )
                < 1e-6
            )
        assert (
            _image_slots(bpy.data.materials[material_names[0]])[0].image[
                "n3.attachment.member.index"
            ]
            == 0
        )
        assert (
            _image_slots(bpy.data.materials[material_names[1]])[0].image[
                "n3.attachment.member.index"
            ]
            == 1
        )
        persisted_partial = bpy.data.objects[partial_name]
        assert persisted_partial["n3.attachment.partial_untextured"]
        assert (
            json.loads(persisted_partial["n3.attachment.metadata"]) == partial_metadata
        )
        persisted_character = type(
            "Character",
            (),
            {
                "armature": bpy.data.objects[character_name],
                "actions": tuple(bpy.data.actions[name] for name in action_names),
            },
        )()
        _action_switch(persisted_character, persisted)
        print(
            "Detached attachment occurrence, rollback, Action, and save/reopen checks passed"
        )
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        shutil.rmtree(folder)


if __name__ == "__main__":
    main()
