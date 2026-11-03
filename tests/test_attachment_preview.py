from __future__ import annotations

import hashlib
import json
import struct
import unittest
import weakref
from dataclasses import replace
from unittest import mock

from n3_blender import attachment_graph, attachment_preview
from n3_blender.animation import parse_character_ba
from n3_blender.attachment_graph import (
    ArchiveIdentity,
    DependencyState,
    EntityIdentity,
    EntityKind,
    MemberIdentity,
    build_attachment_graph,
    build_preview_attachment_graph,
    inventory_attachment_graph,
)
from n3_blender.attachment_preview import (
    ArchiveOccurrence,
    AttachmentPackagePair,
    AttachmentSelection,
    MemberOccurrence,
    parse_attachment_selection,
    preflight_attachment_preview,
    preview_metadata,
)
from n3_blender.errors import N3FormatError
from n3_blender.package import PackageFile, parse_pak
from n3_blender.skin import SKIN_SCAN_RECORD_BUDGET, SkinReference, parse_skin
from tests.fixtures import (
    make_36t_raw,
    make_36t_rgba8,
    make_ba,
    make_bm,
    make_pak,
    make_record,
    make_skin,
)


class UntrustedPackage(PackageFile):
    def lookup(self, name):
        raise AssertionError("untrusted lookup must not be used")

    def member_bytes(self, entry):
        raise AssertionError("untrusted member access must not be used")

    def member_sha256(self, entry):
        raise AssertionError("untrusted member hashing must not be used")


def model(*, marker: int = 1, record_count: int = 1) -> bytes:
    record = make_record(
        name="Synthetic attachment",
        positions=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
        indices=[0, 1, 2],
        bone_palette=("B_ROOT",) if marker == 2 else None,
        bone_indices=[(0,), (0,), (0,)] if marker == 2 else None,
    )
    return make_bm([record] * record_count, marker=marker)


def pair(
    resources: tuple[tuple[str, bytes], ...],
    textures: tuple[tuple[str, bytes], ...] = (("test.36t", make_36t_raw()),),
) -> AttachmentPackagePair:
    resource = parse_pak(make_pak(resources))
    texture = parse_pak(make_pak(textures))
    return AttachmentPackagePair(
        ArchiveIdentity("game/weapon_res.pak", resource.source_sha256, 2),
        ArchiveIdentity("game/weapon_tex.pak", texture.source_sha256, 4),
        resource,
        texture,
    )


def selection(source: AttachmentPackagePair, index: int) -> AttachmentSelection:
    entry = source.resource_package.entries[index]
    member = MemberIdentity(
        source.resource_archive,
        index,
        entry.name,
        entry.size,
        source.resource_package.member_sha256(entry),
    )
    return AttachmentSelection(
        ArchiveOccurrence.from_identity(source.resource_archive),
        ArchiveOccurrence.from_identity(source.texture_archive),
        MemberOccurrence.from_identity(member),
    )


class AttachmentSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.descriptor = make_skin()
        self.pair = pair(
            (
                ("test.bm", model()),
                ("test.skin", self.descriptor),
                ("test.skin", self.descriptor),
            )
        )

    def test_inventory_selection_targets_identical_member_occurrences_by_index(
        self,
    ) -> None:
        graph = build_attachment_graph(
            self.pair.resource_package,
            self.pair.texture_package,
            resource_path=self.pair.resource_archive.relative_path,
            texture_path=self.pair.texture_archive.relative_path,
            resource_occurrence=self.pair.resource_archive.occurrence,
            texture_occurrence=self.pair.texture_archive.occurrence,
        )
        inventory = inventory_attachment_graph(
            graph, self.pair.resource_archive, self.pair.texture_archive
        )
        records = {
            item["member"]["member_index"]: item
            for item in inventory["members"]
            if item["kind"] == "descriptor"
        }
        selected = parse_attachment_selection(
            json.dumps(
                {
                    "resource_archive": inventory["resource_archive"],
                    "texture_archive": inventory["texture_archive"],
                    "descriptor": records[2],
                }
            )
        )
        self.assertEqual(selected, selection(self.pair, 2))
        first = preflight_attachment_preview(self.pair, selection(self.pair, 1))
        second = preflight_attachment_preview(self.pair, selected)
        self.assertTrue(first.can_import, first.diagnostics)
        self.assertTrue(second.can_import, second.diagnostics)
        self.assertEqual(
            first.descriptor_member.source_sha256,
            second.descriptor_member.source_sha256,
        )
        self.assertEqual(
            (first.descriptor_member.index, second.descriptor_member.index), (1, 2)
        )
        self.assertEqual(
            preview_metadata(second, scale=0.01)["descriptor"]["member_index"], 2
        )

    def test_case_colliding_descriptors_remain_independently_selectable(self) -> None:
        source = pair(
            (
                ("test.bm", model()),
                ("Weapon.SKIN", self.descriptor),
                ("weapon.skin", self.descriptor),
            )
        )
        results = [
            preflight_attachment_preview(source, selection(source, index))
            for index in (1, 2)
        ]
        self.assertTrue(all(result.can_import for result in results))
        self.assertEqual(
            [result.descriptor_member.relative_path for result in results],
            ["Weapon.SKIN", "weapon.skin"],
        )

    def test_stale_archive_and_descriptor_identity_fields_fail_closed(self) -> None:
        chosen = selection(self.pair, 2)
        for locator in (
            replace(chosen.resource_archive, path_sha256="0" * 64),
            replace(chosen.resource_archive, source_sha256="0" * 64),
            replace(chosen.resource_archive, occurrence=5),
        ):
            with self.subTest(resource_locator=locator):
                result = preflight_attachment_preview(
                    self.pair,
                    replace(
                        chosen,
                        resource_archive=locator,
                        descriptor=replace(chosen.descriptor, archive=locator),
                    ),
                )
                self.assertFalse(result.can_import)
                self.assertEqual(result.diagnostics[0].code, "resource-archive-stale")
        changed_archives = (
            replace(chosen.texture_archive, path_sha256="0" * 64),
            replace(chosen.texture_archive, source_sha256="0" * 64),
            replace(chosen.texture_archive, occurrence=5),
        )
        for locator in changed_archives:
            with self.subTest(locator=locator):
                result = preflight_attachment_preview(
                    self.pair, replace(chosen, texture_archive=locator)
                )
                self.assertFalse(result.can_import)
                self.assertEqual(result.diagnostics[0].code, "texture-archive-stale")
        for changed in (
            replace(chosen.descriptor, index=1, path_sha256="0" * 64),
            replace(chosen.descriptor, index=99),
            replace(chosen.descriptor, path_sha256="0" * 64),
            replace(chosen.descriptor, size=chosen.descriptor.size + 1),
            replace(chosen.descriptor, source_sha256="0" * 64),
        ):
            with self.subTest(changed=changed):
                result = preflight_attachment_preview(
                    self.pair, replace(chosen, descriptor=changed)
                )
                self.assertFalse(result.can_import)
                self.assertEqual(result.diagnostics[0].code, "descriptor-stale")
        with self.assertRaisesRegex(ValueError, "resource archive"):
            replace(
                chosen,
                descriptor=replace(chosen.descriptor, archive=chosen.texture_archive),
            )

    def test_package_is_reparsed_and_tampered_loaded_contents_are_rejected(
        self,
    ) -> None:
        chosen = selection(self.pair, 2)
        original = self.pair.resource_package
        for altered in (
            replace(original, source_sha256="0" * 64),
            replace(original, decompressed_bytes=original.decompressed_bytes + b"x"),
            replace(original, entries=original.entries[:-1]),
            replace(original, source_bytes=b"invalid"),
        ):
            with self.subTest(altered=altered.source_sha256):
                result = preflight_attachment_preview(
                    replace(self.pair, resource_package=altered), chosen
                )
                self.assertFalse(result.can_import)
                self.assertEqual(result.diagnostics[0].code, "package-stale")

    def test_selection_json_is_explicit_and_strict(self) -> None:
        chosen = selection(self.pair, 2)
        self.assertEqual(
            parse_attachment_selection(json.dumps(chosen.to_dict())), chosen
        )
        with self.assertRaisesRegex(ValueError, "duplicate"):
            parse_attachment_selection('{"resource_archive":{},"resource_archive":{}}')
        for changed in (
            {},
            {"resource_archive": {}},
            {**chosen.to_dict(), "descriptor": {}},
        ):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                parse_attachment_selection(json.dumps(changed))
        with self.assertRaises(ValueError):
            replace(chosen.descriptor, index=True)
        with self.assertRaises(ValueError):
            ArchiveIdentity("../unsafe.pak", "0" * 64)


class AttachmentDependencyTests(unittest.TestCase):
    def test_duplicate_identical_and_case_colliding_models_are_ambiguous(self) -> None:
        for names in (("test.bm", "test.bm"), ("Test.BM", "test.bm")):
            source = pair(
                (
                    (names[0], model()),
                    (names[1], model()),
                    ("object.skin", make_skin()),
                )
            )
            with self.subTest(names=names):
                result = preflight_attachment_preview(
                    source, selection(source, 2), allow_partial_untextured=True
                )
                self.assertFalse(result.can_import)
                self.assertIn(
                    "model-ambiguous", [item.code for item in result.diagnostics]
                )
                dependency = next(
                    item
                    for item in result.dependencies
                    if item.target_kind is EntityKind.MODEL
                )
                self.assertEqual(
                    [item.source.index for item in dependency.alternatives], [0, 1]
                )
                self.assertEqual(
                    dependency.alternatives[0].source.source_sha256,
                    dependency.alternatives[1].source.source_sha256,
                )

    def test_missing_unsafe_and_unsupported_models_never_create_a_preview(self) -> None:
        cases = (
            (make_skin(model="missing.bm"), (), "model-missing"),
            (make_skin(model="../unsafe.bm"), (), "model-unsafe"),
            (make_skin(model="dir/./unsafe.bm"), (), "model-unsafe"),
            (make_skin(), (("test.bm", b"malformed"),), "model-unsupported"),
            (make_skin(), (("test.bm", model(marker=2)),), "model-unsupported"),
            (make_skin(), (("test.bm", model(record_count=0)),), "model-unsupported"),
        )
        for skin, models, code in cases:
            source = pair((*models, ("object.skin", skin)))
            with self.subTest(code=code, skin=skin[:48]):
                result = preflight_attachment_preview(
                    source,
                    selection(source, len(models)),
                    allow_partial_untextured=True,
                )
                self.assertFalse(result.can_import)
                self.assertIn(code, [item.code for item in result.diagnostics])

    def test_unsafe_texture_and_unsafe_other_member_fail_closed(self) -> None:
        for source in (
            pair(
                (
                    ("test.bm", model()),
                    ("test.skin", make_skin(textures=("../test.dds",))),
                )
            ),
            pair(
                (
                    ("test.bm", model()),
                    ("test.skin", make_skin()),
                    ("dir/./other.bin", b"x"),
                )
            ),
        ):
            with self.subTest(entries=len(source.resource_package.entries)):
                result = preflight_attachment_preview(
                    source, selection(source, 1), allow_partial_untextured=True
                )
                self.assertFalse(result.can_import)
                self.assertTrue(result.diagnostics)

    def test_unsafe_texture_like_tail_is_not_silently_discarded(self) -> None:
        source = pair(
            (
                ("test.bm", model()),
                ("test.skin", make_skin(pass_tail_references=("../secret.dds",))),
            )
        )
        result = preflight_attachment_preview(
            source, selection(source, 1), allow_partial_untextured=True
        )
        self.assertFalse(result.can_import)
        self.assertIn(
            "texture-unsafe-or-uninventoried",
            [item.code for item in result.diagnostics],
        )

    def test_tail_texture_is_resolved_and_recorded_without_inventing_a_slot(
        self,
    ) -> None:
        source = pair(
            (
                ("test.bm", model()),
                ("test.skin", make_skin(pass_tail_references=("detail/extra.dds",))),
            ),
            (("test.36t", make_36t_raw()), ("detail/extra.36t", make_36t_rgba8())),
        )
        result = preflight_attachment_preview(source, selection(source, 1))
        self.assertTrue(result.can_import, result.diagnostics)
        self.assertEqual(
            [
                (item.pass_index, item.slot_index, item.member.index)
                for item in result.textures
            ],
            [(0, 0, 0), (0, None, 1)],
        )
        metadata = preview_metadata(result, scale=0.01)
        self.assertEqual(metadata["texture_profiles"][1]["pass_index"], 0)
        self.assertIsNone(metadata["texture_profiles"][1]["slot_index"])
        self.assertEqual(
            metadata["texture_profiles"][1]["member"]["offset"],
            source.texture_package.entries[1].offset,
        )

    def test_missing_and_ambiguous_textures_require_explicit_partial_mode(self) -> None:
        cases = (
            ((("other.36t", make_36t_raw()),), "texture-missing", 0),
            (
                (("test.36t", make_36t_raw()), ("TEST.36T", make_36t_raw())),
                "texture-ambiguous",
                2,
            ),
            (
                (("test.36t", make_36t_raw()), ("test.36t", make_36t_raw())),
                "texture-ambiguous",
                2,
            ),
        )
        for texture_entries, code, alternative_count in cases:
            source = pair(
                (("test.bm", model()), ("test.skin", make_skin())), texture_entries
            )
            chosen = selection(source, 1)
            with self.subTest(code=code, texture_entries=len(texture_entries)):
                strict = preflight_attachment_preview(source, chosen)
                self.assertFalse(strict.can_import)
                self.assertIn(code, [item.code for item in strict.diagnostics])
                partial = preflight_attachment_preview(
                    source, chosen, allow_partial_untextured=True
                )
                self.assertTrue(partial.can_import, partial.diagnostics)
                self.assertTrue(partial.partial)
                self.assertFalse(replace(strict, diagnostics=()).can_import)
                self.assertFalse(replace(partial, partial=False).can_import)
                self.assertEqual(
                    len(partial.textures[0].dependency.alternatives), alternative_count
                )
                metadata = preview_metadata(partial, scale=0.01)
                texture_dep = next(
                    item
                    for item in metadata["dependencies"]
                    if item["kind"] == "texture"
                )
                self.assertEqual(len(texture_dep["alternatives"]), alternative_count)
                self.assertEqual(
                    texture_dep["offset"], partial.textures[0].reference.offset
                )
                if alternative_count:
                    self.assertEqual(
                        [
                            item["member"]["member_index"]
                            for item in texture_dep["alternatives"]
                        ],
                        [0, 1],
                    )

    def test_texture_pass_occurrences_distinguish_same_stem_directories(self) -> None:
        skin = make_skin(
            material_passes=(
                ("first.fx", ("one/shared.dds", "one/shared.dds")),
                ("second.fx", ("two/shared.dds",)),
            )
        )
        source = pair(
            (("test.bm", model(record_count=2)), ("test.skin", skin)),
            (("one/shared.36t", make_36t_raw()), ("two/shared.36t", make_36t_rgba8())),
        )
        result = preflight_attachment_preview(source, selection(source, 1))
        self.assertTrue(result.can_import, result.diagnostics)
        self.assertEqual(
            [
                (item.pass_index, item.slot_index, item.member.index)
                for item in result.textures
            ],
            [(0, 0, 0), (0, 1, 0), (1, 0, 1)],
        )
        self.assertEqual(len({item.reference.offset for item in result.textures}), 3)
        changed_pass = replace(result.textures[0], pass_index=1)
        self.assertFalse(
            replace(result, textures=(changed_pass, *result.textures[1:])).can_import
        )
        self.assertNotEqual(
            result.textures[0].image.source_sha256,
            result.textures[2].image.source_sha256,
        )
        metadata = preview_metadata(result, scale=0.01)
        self.assertEqual(metadata["socket"], {"state": "unknown", "identifier": None})
        self.assertEqual(
            metadata["attachment_local_transform"], {"state": "unknown", "value": None}
        )
        self.assertFalse(metadata["axis_conversion"]["verified"])
        self.assertEqual(metadata["texture_profiles"][2]["member"]["member_index"], 1)
        self.assertEqual(
            metadata["packages"]["resource"]["format_profile"], "n3.pak.read-v1"
        )
        self.assertEqual(metadata["descriptor"]["offset_basis"], "decompressed-package")
        self.assertEqual(
            metadata["material_passes"][0]["offset"], result.descriptor.passes[0].offset
        )
        self.assertTrue(metadata["model_records"][0]["has_source_record_transform"])
        self.assertEqual(
            metadata["model_records"][0]["embedded_materials"][0]["texture_references"],
            ("test.dds",),
        )
        for scale in (0, -1, float("nan"), float("inf"), True):
            with self.subTest(scale=scale), self.assertRaises(ValueError):
                preview_metadata(result, scale=scale)

    def test_malformed_descriptors_and_textures_and_pass_mismatches_fail_closed(
        self,
    ) -> None:
        cases = (
            (b"bad skin", model(), make_36t_raw(), "descriptor-parse-unsupported"),
            (make_skin(), model(), b"bad texture", "texture-parse-unsupported"),
            (make_skin(), model(record_count=2), make_36t_raw(), "pass-count-mismatch"),
        )
        for skin, mesh, texture, code in cases:
            source = pair(
                (("test.bm", mesh), ("test.skin", skin)), (("test.36t", texture),)
            )
            with self.subTest(code=code):
                result = preflight_attachment_preview(
                    source, selection(source, 1), allow_partial_untextured=True
                )
                self.assertFalse(result.can_import)
                self.assertIn(code, [item.code for item in result.diagnostics])

    def test_nonmissing_texture_errors_are_not_relaxed_by_partial_mode(self) -> None:
        source = pair((("test.bm", model()), ("test.skin", make_skin())))
        chosen = selection(source, 1)
        scan = build_preview_attachment_graph(
            source.resource_package,
            source.texture_package,
            resource_archive=source.resource_archive,
            texture_archive=source.texture_archive,
            descriptor_member=MemberIdentity(
                source.resource_archive,
                chosen.descriptor.index,
                source.resource_package.entries[chosen.descriptor.index].name,
                chosen.descriptor.size,
                chosen.descriptor.source_sha256,
            ),
        )
        graph = scan.graph
        for state in (
            DependencyState.UNSAFE,
            DependencyState.ERROR,
            DependencyState.UNSUPPORTED,
        ):
            dependencies = tuple(
                replace(item, state=state, alternatives=())
                if item.target_kind is EntityKind.TEXTURE
                else item
                for item in graph.dependencies
            )
            with (
                self.subTest(state=state),
                mock.patch(
                    "n3_blender.attachment_preview.build_preview_attachment_graph",
                    return_value=replace(
                        scan, graph=replace(graph, dependencies=dependencies)
                    ),
                ),
            ):
                result = preflight_attachment_preview(
                    source, chosen, allow_partial_untextured=True
                )
                self.assertFalse(result.can_import)
                self.assertIn(
                    f"texture-{state.value}", [item.code for item in result.diagnostics]
                )


class PreviewStructuralScanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        frames = tuple(range(512))
        cls.animation = make_ba(
            frame_counts=(512,) * 4,
            include_child=True,
            translation_frames=frames,
            rotation_frames=frames,
        )

    def animated_pair(self) -> AttachmentPackagePair:
        descriptor = make_skin()
        return pair(
            (
                ("first.ba", self.animation),
                ("unused.bm", b"unrelated unsupported model"),
                ("unused.skin", b"unrelated unsupported descriptor"),
                ("second.BA", self.animation),
                ("test.bm", model()),
                ("item.skin", descriptor),
                ("item.skin", descriptor),
                ("third.ba", self.animation),
            )
        )

    def full_graph(self, source: AttachmentPackagePair):
        return build_attachment_graph(
            source.resource_package,
            source.texture_package,
            resource_path=source.resource_archive.relative_path,
            texture_path=source.texture_archive.relative_path,
            resource_occurrence=source.resource_archive.occurrence,
            texture_occurrence=source.texture_archive.occurrence,
        )

    def assert_selected_dependencies_match(
        self, source: AttachmentPackagePair, result
    ) -> None:
        graph = self.full_graph(source)
        entity = EntityIdentity(EntityKind.DESCRIPTOR, result.descriptor_member)
        self.assertEqual(
            result.dependencies,
            tuple(item for item in graph.dependencies if item.source == entity),
        )

    def test_large_unrelated_animations_and_assets_are_never_hashed_or_decoded(
        self,
    ) -> None:
        source = self.animated_pair()
        chosen = selection(source, 6)
        touched_bytes = []
        touched_hashes = []
        original_bytes = PackageFile.member_bytes
        original_hash = PackageFile.member_sha256

        def record_bytes(package, entry):
            touched_bytes.append((package.source_sha256, entry.index))
            return original_bytes(package, entry)

        def record_hash(package, entry):
            touched_hashes.append((package.source_sha256, entry.index))
            return original_hash(package, entry)

        self.assertGreater(len(self.animation), 100_000)
        with (
            mock.patch.object(
                attachment_graph,
                "parse_character_ba",
                side_effect=AssertionError("preview must not decode BA"),
            ) as animation_parser,
            mock.patch.object(
                attachment_graph, "parse_bm", wraps=attachment_graph.parse_bm
            ) as model_parser,
            mock.patch.object(
                attachment_graph, "parse_skin", wraps=attachment_graph.parse_skin
            ) as descriptor_parser,
            mock.patch.object(
                PackageFile, "member_bytes", autospec=True, side_effect=record_bytes
            ),
            mock.patch.object(
                PackageFile, "member_sha256", autospec=True, side_effect=record_hash
            ),
        ):
            result = preflight_attachment_preview(source, chosen)

        self.assertTrue(result.can_import, result.diagnostics)
        self.assertEqual(result.descriptor_member.index, 6)
        self.assertEqual(result.model_member.index, 4)
        animation_parser.assert_not_called()
        self.assertEqual(model_parser.call_count, 1)
        self.assertEqual(descriptor_parser.call_count, 1)
        touched_resources = {
            index
            for package_hash, index in touched_bytes + touched_hashes
            if package_hash == source.resource_archive.source_sha256
        }
        self.assertEqual(touched_resources, {4, 6})
        self.assertFalse(
            any(
                isinstance(node.identity, EntityIdentity)
                and node.identity.kind
                in {EntityKind.ANIMATION, EntityKind.CLIP, EntityKind.BONE}
                for node in result.graph.nodes
            )
        )
        self.assertTrue(result.graph.preview_subset)
        with self.assertRaisesRegex(ValueError, "not a research graph"):
            result.graph.to_dict()
        with self.assertRaisesRegex(ValueError, "not a research inventory"):
            inventory_attachment_graph(
                result.graph, source.resource_archive, source.texture_archive
            )
        self.assertEqual(
            preview_metadata(result, scale=0.01)["graph_scope"],
            "selected-detached-preview-dependencies",
        )
        self.assertIn(
            "not a research inventory",
            " ".join(preview_metadata(result, scale=0.01)["limitations"]),
        )

    def test_full_research_inventory_still_decodes_all_animations_and_releases_them(
        self,
    ) -> None:
        source = self.animated_pair()
        previous = []

        def parse_and_check_lifetime(data, *, label):
            self.assertTrue(all(reference() is None for reference in previous))
            animation = parse_character_ba(data, label=label)
            previous[:] = [
                weakref.ref(animation),
                weakref.ref(animation.clips[-1]),
                weakref.ref(animation.clips[-1].tracks[-1].translation_keys[-1]),
            ]
            return animation

        with mock.patch.object(
            attachment_graph, "parse_character_ba", side_effect=parse_and_check_lifetime
        ) as animation_parser:
            graph = self.full_graph(source)

        self.assertEqual(animation_parser.call_count, 3)
        self.assertTrue(all(reference() is None for reference in previous))
        self.assertFalse(graph.preview_subset)
        self.assertEqual(
            graph.to_dict()["profile"], attachment_graph.ATTACHMENT_GRAPH_PROFILE
        )
        entities = [
            node.identity
            for node in graph.nodes
            if isinstance(node.identity, EntityIdentity)
        ]
        self.assertEqual(sum(item.kind is EntityKind.CLIP for item in entities), 12)
        self.assertEqual(sum(item.kind is EntityKind.BONE for item in entities), 6)
        inventory = inventory_attachment_graph(
            graph, source.resource_archive, source.texture_archive
        )
        self.assertEqual(len(inventory["members"]), 9)
        self.assertEqual(len(inventory["bones"]), 6)

    def test_unrelated_ba_declared_key_counts_never_trigger_allocation(self) -> None:
        animations = []
        key_count_offset = 24 + 4 + 255 * 2 + 64 + 120 + 4
        for count in (999_999, 1_000_000, 4_294_967_295):
            payload = bytearray(make_ba())
            struct.pack_into(">I", payload, key_count_offset, count)
            animations.append(bytes(payload))
        source = pair(
            (
                ("first.ba", animations[0]),
                ("test.bm", model()),
                ("second.ba", animations[1]),
                ("item.skin", make_skin()),
                ("third.ba", animations[2]),
            )
        )
        with mock.patch.object(
            attachment_graph,
            "parse_character_ba",
            side_effect=AssertionError("preview must not decode declared keys"),
        ) as animation_parser:
            result = preflight_attachment_preview(source, selection(source, 3))
        self.assertTrue(result.can_import, result.diagnostics)
        animation_parser.assert_not_called()
        graph = self.full_graph(source)
        self.assertEqual(
            sum(issue.entity.kind is EntityKind.ANIMATION for issue in graph.issues), 3
        )

    def test_package_reparses_are_released_before_checking_the_next_archive(
        self,
    ) -> None:
        source = self.animated_pair()
        chosen = selection(source, 6)
        original_parse = attachment_preview.parse_pak
        previous = []

        def reparse(data, *, label):
            self.assertTrue(all(reference() is None for reference in previous))
            parsed = original_parse(data, label=label)
            previous.append(weakref.ref(parsed))
            return parsed

        with mock.patch.object(
            attachment_preview, "parse_pak", side_effect=reparse
        ) as package_parser:
            result = preflight_attachment_preview(source, chosen)

        self.assertTrue(result.can_import, result.diagnostics)
        self.assertEqual(package_parser.call_count, 2)
        self.assertTrue(all(reference() is None for reference in previous))
        for verified, original in (
            (result.pair.resource_package, source.resource_package),
            (result.pair.texture_package, source.texture_package),
        ):
            self.assertIs(type(verified), PackageFile)
            self.assertIsNot(verified, original)
            self.assertIs(verified.source_bytes, original.source_bytes)
            self.assertIs(verified.decompressed_bytes, original.decompressed_bytes)
        self.assertIs(result.pair.resource_archive, source.resource_archive)
        self.assertIs(result.pair.texture_archive, source.texture_archive)

    def test_reparse_uses_canonical_methods_and_never_reuses_mutable_buffers(
        self,
    ) -> None:
        source = self.animated_pair()
        chosen = selection(source, 6)

        expected = preview_metadata(
            preflight_attachment_preview(source, chosen), scale=0.01
        )
        for resource_forged, texture_forged in (
            (True, False),
            (False, True),
            (True, True),
        ):
            with self.subTest(resource=resource_forged, texture=texture_forged):
                supplied = replace(
                    source,
                    resource_package=UntrustedPackage(**vars(source.resource_package))
                    if resource_forged
                    else source.resource_package,
                    texture_package=UntrustedPackage(**vars(source.texture_package))
                    if texture_forged
                    else source.texture_package,
                )
                result = preflight_attachment_preview(supplied, chosen)
                self.assertTrue(result.can_import, result.diagnostics)
                self.assertEqual(preview_metadata(result, scale=0.01), expected)
                self.assertIs(type(result.pair.resource_package), PackageFile)
                self.assertIs(type(result.pair.texture_package), PackageFile)
                self.assertIs(result.pair.resource_archive, source.resource_archive)
                self.assertIs(result.pair.texture_archive, source.texture_archive)
                self.assertIs(result.selection, chosen)
                self.assertFalse(replace(result, pair=supplied).can_import)
                with self.assertRaisesRegex(ValueError, "invalid detached preview"):
                    preview_metadata(replace(result, pair=supplied), scale=0.01)

        class SwitchingPackage(UntrustedPackage):
            def __getattribute__(self, name):
                value = super().__getattribute__(name)
                if name == "decompressed_bytes":
                    reads = object.__getattribute__(self, "_reads")
                    object.__setattr__(self, "_reads", reads + 1)
                    return value if reads == 0 else b""
                return value

        resource = SwitchingPackage(**vars(source.resource_package))
        texture = SwitchingPackage(**vars(source.texture_package))
        object.__setattr__(resource, "_reads", 0)
        object.__setattr__(texture, "_reads", 0)
        supplied = replace(source, resource_package=resource, texture_package=texture)
        result = preflight_attachment_preview(supplied, chosen)
        self.assertTrue(result.can_import, result.diagnostics)
        self.assertEqual(preview_metadata(result, scale=0.01), expected)
        self.assertEqual(resource._reads, 1)
        self.assertEqual(texture._reads, 1)

        mutable = replace(
            source.resource_package,
            decompressed_bytes=bytearray(source.resource_package.decompressed_bytes),
        )
        verified = attachment_preview._reparse_package(mutable, "resource package")
        self.assertIs(type(verified), PackageFile)
        self.assertIs(type(verified.decompressed_bytes), bytes)
        self.assertIsNot(verified.decompressed_bytes, mutable.decompressed_bytes)
        result = preflight_attachment_preview(
            replace(source, resource_package=mutable), chosen
        )
        self.assertTrue(result.can_import, result.diagnostics)
        self.assertIs(type(result.pair.resource_package.decompressed_bytes), bytes)
        self.assertEqual(preview_metadata(result, scale=0.01), expected)

        mutable_source = bytearray(source.resource_package.source_bytes)
        mutable_pair = replace(
            source,
            resource_package=replace(
                source.resource_package, source_bytes=mutable_source
            ),
        )
        result = preflight_attachment_preview(mutable_pair, chosen)
        self.assertTrue(result.can_import, result.diagnostics)
        self.assertIs(type(result.pair.resource_package.source_bytes), bytes)
        mutable_source[0] ^= 0xFF
        self.assertEqual(
            hashlib.sha256(result.pair.resource_package.source_bytes).hexdigest(),
            result.pair.resource_archive.source_sha256,
        )
        self.assertEqual(preview_metadata(result, scale=0.01), expected)

    def test_mutable_source_snapshot_checks_size_before_copying(self) -> None:
        source = self.animated_pair()
        chosen = selection(source, 6)
        mutable_pair = replace(
            source,
            resource_package=replace(
                source.resource_package,
                source_bytes=bytearray(source.resource_package.source_bytes),
            ),
        )
        fake_view = mock.Mock()
        fake_view.nbytes = attachment_preview._MAX_SOURCE_SIZE + 1
        with (
            mock.patch.object(
                attachment_preview, "memoryview", return_value=fake_view, create=True
            ),
            mock.patch.object(attachment_preview, "parse_pak") as parser,
        ):
            result = preflight_attachment_preview(mutable_pair, chosen)
        self.assertFalse(result.can_import)
        self.assertEqual(result.diagnostics[0].code, "package-stale")
        self.assertIn("PAK file exceeds", result.diagnostics[0].message)
        fake_view.tobytes.assert_not_called()
        parser.assert_not_called()

        invalid_view = memoryview(b"")
        invalid_view.release()
        invalid_pair = replace(
            source,
            resource_package=replace(
                source.resource_package, source_bytes=invalid_view
            ),
        )
        invalid = preflight_attachment_preview(invalid_pair, chosen)
        self.assertFalse(invalid.can_import)
        self.assertEqual(invalid.diagnostics[0].code, "package-stale")
        self.assertIn("invalid package source buffer", invalid.diagnostics[0].message)

    def test_subclass_packages_preserve_occurrences_and_ambiguity_diagnostics(
        self,
    ) -> None:
        descriptor = make_skin(textures=("test.dds", "TEST.DDS"))
        source = pair(
            (
                ("test.bm", model()),
                ("item.skin", descriptor),
                ("item.skin", descriptor),
            ),
            (("test.36t", make_36t_raw()), ("TEST.36T", make_36t_raw())),
        )
        chosen = selection(source, 2)
        supplied = replace(
            source,
            resource_package=UntrustedPackage(**vars(source.resource_package)),
            texture_package=UntrustedPackage(**vars(source.texture_package)),
        )
        expected = preflight_attachment_preview(
            source, chosen, allow_partial_untextured=True
        )
        result = preflight_attachment_preview(
            supplied, chosen, allow_partial_untextured=True
        )
        self.assertTrue(result.can_import, result.diagnostics)
        self.assertTrue(result.partial)
        self.assertEqual(result.diagnostics, expected.diagnostics)
        self.assertEqual(result.dependencies, expected.dependencies)
        metadata = preview_metadata(result, scale=0.01)
        self.assertEqual(metadata, preview_metadata(expected, scale=0.01))
        self.assertEqual(metadata["descriptor"]["member_index"], 2)
        self.assertEqual(metadata["resource_archive"]["archive_occurrence"], 2)
        self.assertEqual(metadata["texture_archive"]["archive_occurrence"], 4)
        textures = [
            item for item in metadata["dependencies"] if item["kind"] == "texture"
        ]
        self.assertEqual(len(textures), 2)
        self.assertEqual(
            [
                [item["member"]["member_index"] for item in dependency["alternatives"]]
                for dependency in textures
            ],
            [[0, 1], [0, 1]],
        )

        stale = replace(
            chosen, descriptor=replace(chosen.descriptor, source_sha256="0" * 64)
        )
        stale_result = preflight_attachment_preview(supplied, stale)
        self.assertFalse(stale_result.can_import)
        self.assertEqual(stale_result.diagnostics[0].code, "descriptor-stale")
        self.assertIs(type(stale_result.pair.resource_package), PackageFile)
        self.assertIs(type(stale_result.pair.texture_package), PackageFile)

        ambiguous = pair(
            (("test.bm", model()), ("TEST.BM", model()), ("item.skin", make_skin()))
        )
        chosen = selection(ambiguous, 2)
        supplied = replace(
            ambiguous,
            resource_package=UntrustedPackage(**vars(ambiguous.resource_package)),
            texture_package=UntrustedPackage(**vars(ambiguous.texture_package)),
        )
        expected = preflight_attachment_preview(ambiguous, chosen)
        result = preflight_attachment_preview(supplied, chosen)
        self.assertFalse(result.can_import)
        self.assertEqual(result.diagnostics, expected.diagnostics)
        self.assertEqual(result.dependencies, expected.dependencies)
        self.assertIn("model-ambiguous", [item.code for item in result.diagnostics])
        self.assertIs(type(result.pair.resource_package), PackageFile)
        self.assertIs(type(result.pair.texture_package), PackageFile)

    def test_selected_occurrences_and_ambiguities_match_full_inventory(self) -> None:
        descriptor = make_skin(textures=("test.dds", "TEST.DDS"))
        textures = (("test.36t", make_36t_raw()), ("TEST.36T", make_36t_raw()))
        ambiguous_model = pair(
            (
                ("first.ba", self.animation),
                ("Test.BM", model()),
                ("test.bm", model()),
                ("item.skin", descriptor),
                ("item.skin", descriptor),
                ("second.ba", self.animation),
            ),
            textures,
        )
        result = preflight_attachment_preview(
            ambiguous_model,
            selection(ambiguous_model, 4),
            allow_partial_untextured=True,
        )
        self.assertFalse(result.can_import)
        self.assertEqual(result.descriptor_member.index, 4)
        self.assertIn("model-ambiguous", [item.code for item in result.diagnostics])
        self.assert_selected_dependencies_match(ambiguous_model, result)
        model_dependency = next(
            item for item in result.dependencies if item.target_kind is EntityKind.MODEL
        )
        self.assertEqual(
            [item.source.index for item in model_dependency.alternatives], [1, 2]
        )

        ambiguous_texture = pair(
            (
                ("test.bm", model()),
                ("item.skin", descriptor),
                ("ITEM.SKIN", descriptor),
                ("third.ba", self.animation),
            ),
            textures,
        )
        result = preflight_attachment_preview(
            ambiguous_texture,
            selection(ambiguous_texture, 2),
            allow_partial_untextured=True,
        )
        self.assertTrue(result.can_import, result.diagnostics)
        self.assertTrue(result.partial)
        self.assert_selected_dependencies_match(ambiguous_texture, result)
        dependencies = [
            item
            for item in result.dependencies
            if item.target_kind is EntityKind.TEXTURE
        ]
        self.assertEqual(len(dependencies), 2)
        self.assertNotEqual(
            dependencies[0].evidence[0].location.offset,
            dependencies[1].evidence[0].location.offset,
        )
        self.assertEqual(
            [
                [item.source.index for item in dependency.alternatives]
                for dependency in dependencies
            ],
            [[0, 1], [0, 1]],
        )
        self.assertEqual(
            [item.code for item in result.diagnostics].count("texture-ambiguous"), 2
        )

    def test_unsafe_unrelated_animation_name_still_fails_inventory_validation(
        self,
    ) -> None:
        source = pair(
            (
                ("test.bm", model()),
                ("item.skin", make_skin()),
                ("dir/./unrelated.ba", self.animation),
            )
        )
        with mock.patch.object(
            attachment_graph,
            "parse_character_ba",
            side_effect=AssertionError("unrelated BA must not be decoded"),
        ):
            result = preflight_attachment_preview(source, selection(source, 1))
        self.assertFalse(result.can_import)
        self.assertEqual(result.diagnostics[0].code, "inventory-unsafe")

    def test_selected_missing_unsafe_and_rejected_dependencies_match_full_graph(
        self,
    ) -> None:
        cases = (
            (make_skin(model="missing.bm"), (), "model-missing"),
            (make_skin(model="../unsafe.bm"), (), "model-unsafe"),
            (make_skin(model="dir/./unsafe.bm"), (), "model-unsafe"),
            (make_skin(), (("test.bm", b"malformed"),), "model-unsupported"),
        )
        for descriptor, models, diagnostic in cases:
            source = pair((*models, ("item.skin", descriptor)))
            with self.subTest(diagnostic=diagnostic, descriptor=descriptor[:32]):
                result = preflight_attachment_preview(
                    source,
                    selection(source, len(models)),
                    allow_partial_untextured=True,
                )
                self.assertFalse(result.can_import)
                self.assertIn(diagnostic, [item.code for item in result.diagnostics])
                self.assert_selected_dependencies_match(source, result)

    def test_combined_member_budget_fails_before_asset_decoding(self) -> None:
        source = pair(
            (("test.bm", model()), ("item.skin", make_skin())),
            (("test.36t", make_36t_raw()), ("unused.36t", make_36t_raw())),
        )
        chosen = selection(source, 1)
        with (
            mock.patch.object(attachment_graph, "PREVIEW_MAX_PACKAGE_MEMBERS", 3),
            mock.patch.object(attachment_graph, "parse_skin") as descriptor_parser,
            mock.patch.object(attachment_graph, "parse_bm") as model_parser,
        ):
            result = preflight_attachment_preview(source, chosen)
        self.assertFalse(result.can_import)
        self.assertIsNone(result.graph)
        self.assertEqual(result.diagnostics[0].code, "preview-budget-exceeded")
        self.assertIn("members", result.diagnostics[0].message)
        descriptor_parser.assert_not_called()
        model_parser.assert_not_called()
        with mock.patch.object(attachment_graph, "PREVIEW_MAX_PACKAGE_MEMBERS", 4):
            self.assertTrue(preflight_attachment_preview(source, chosen).can_import)

    def test_descriptor_byte_budget_fails_before_hashing_or_copying(self) -> None:
        source = pair((("test.bm", model()), ("item.skin", make_skin())))
        chosen = selection(source, 1)
        descriptor_size = source.resource_package.entries[1].size
        with (
            mock.patch.object(
                attachment_graph, "PREVIEW_MAX_DESCRIPTOR_BYTES", descriptor_size - 1
            ),
            mock.patch.object(PackageFile, "member_sha256") as member_hash,
            mock.patch.object(PackageFile, "member_bytes") as member_bytes,
        ):
            result = preflight_attachment_preview(source, chosen)
        self.assertFalse(result.can_import)
        self.assertEqual(result.diagnostics[0].code, "preview-budget-exceeded")
        self.assertIn("byte budget", result.diagnostics[0].message)
        member_hash.assert_not_called()
        member_bytes.assert_not_called()
        stale = replace(
            chosen, descriptor=replace(chosen.descriptor, size=descriptor_size + 1)
        )
        with mock.patch.object(
            attachment_graph, "PREVIEW_MAX_DESCRIPTOR_BYTES", descriptor_size - 1
        ):
            result = preflight_attachment_preview(source, stale)
        self.assertEqual(result.diagnostics[0].code, "descriptor-stale")
        with mock.patch.object(
            attachment_graph, "PREVIEW_MAX_DESCRIPTOR_BYTES", descriptor_size
        ):
            self.assertTrue(preflight_attachment_preview(source, chosen).can_import)

    def test_descriptor_record_budget_stops_during_parse_and_full_path_is_unlimited(
        self,
    ) -> None:
        source = pair((("test.bm", model()), ("item.skin", make_skin())))
        chosen = selection(source, 1)
        with (
            mock.patch.object(attachment_graph, "PREVIEW_MAX_DESCRIPTOR_RECORDS", 1),
            mock.patch(
                "n3_blender.skin.SkinReference", wraps=SkinReference
            ) as reference,
            mock.patch.object(attachment_graph, "parse_bm") as model_parser,
        ):
            result = preflight_attachment_preview(source, chosen)
        self.assertFalse(result.can_import)
        self.assertEqual(result.diagnostics[0].code, "preview-budget-exceeded")
        self.assertIn("record budget", result.diagnostics[0].message)
        self.assertEqual(reference.call_count, 1)
        model_parser.assert_not_called()

        data = make_skin()
        parsed = parse_skin(data)
        record_count = len(parsed.references) + len(parsed.parameters)
        with self.assertRaises(N3FormatError) as raised:
            parse_skin(data, max_scan_records=record_count - 1)
        self.assertEqual(raised.exception.code, SKIN_SCAN_RECORD_BUDGET)
        self.assertEqual(parse_skin(data, max_scan_records=record_count), parsed)
        with mock.patch.object(attachment_graph, "PREVIEW_MAX_DESCRIPTOR_RECORDS", 1):
            graph = self.full_graph(source)
        self.assertTrue(
            any(item.target_kind is EntityKind.MODEL for item in graph.dependencies)
        )

    def test_aggregate_alternative_budget_fails_before_dependency_allocation(
        self,
    ) -> None:
        source = pair(
            (
                ("test.bm", model()),
                ("item.skin", make_skin(textures=("test.dds", "TEST.DDS"))),
            ),
            (("test.36t", make_36t_raw()), ("TEST.36T", make_36t_raw())),
        )
        chosen = selection(source, 1)
        with (
            mock.patch.object(
                attachment_graph, "PREVIEW_MAX_DEPENDENCY_ALTERNATIVES", 4
            ),
            mock.patch.object(
                attachment_graph, "resolve_member_dependency"
            ) as resolver,
            mock.patch.object(attachment_graph, "parse_bm") as model_parser,
        ):
            result = preflight_attachment_preview(source, chosen)
        self.assertFalse(result.can_import)
        self.assertEqual(result.diagnostics[0].code, "preview-budget-exceeded")
        self.assertIn("alternatives", result.diagnostics[0].message)
        resolver.assert_not_called()
        model_parser.assert_not_called()
        with mock.patch.object(
            attachment_graph, "PREVIEW_MAX_DEPENDENCY_ALTERNATIVES", 5
        ):
            result = preflight_attachment_preview(
                source, chosen, allow_partial_untextured=True
            )
        self.assertTrue(result.can_import, result.diagnostics)
        self.assertEqual(len(result.textures), 2)

    def test_aggregate_hash_budget_counts_repeated_occurrences_before_hashing(
        self,
    ) -> None:
        source = pair(
            (
                ("test.bm", model()),
                ("item.skin", make_skin(textures=("test.dds", "test.dds"))),
            )
        )
        chosen = selection(source, 1)
        total = (
            source.resource_package.entries[0].size
            + 2 * source.texture_package.entries[0].size
        )
        with (
            mock.patch.object(
                attachment_graph, "PREVIEW_MAX_DEPENDENCY_HASH_BYTES", total - 1
            ),
            mock.patch.object(
                attachment_graph, "resolve_member_dependency"
            ) as resolver,
            mock.patch.object(attachment_graph, "parse_bm") as model_parser,
        ):
            result = preflight_attachment_preview(source, chosen)
        self.assertFalse(result.can_import)
        self.assertEqual(result.diagnostics[0].code, "preview-budget-exceeded")
        self.assertIn("hashing", result.diagnostics[0].message)
        resolver.assert_not_called()
        model_parser.assert_not_called()
        with mock.patch.object(
            attachment_graph, "PREVIEW_MAX_DEPENDENCY_HASH_BYTES", total
        ):
            result = preflight_attachment_preview(source, chosen)
        self.assertTrue(result.can_import, result.diagnostics)
        self.assertEqual(len(result.textures), 2)

    def test_member_hash_uses_a_bounded_view_and_still_checks_membership(self) -> None:
        source = self.animated_pair()
        package = source.resource_package
        entry = package.entries[0]
        expected = hashlib.sha256(self.animation).hexdigest()
        original_sha256 = hashlib.sha256
        with (
            mock.patch.object(PackageFile, "member_bytes") as copy_member,
            mock.patch(
                "n3_blender.package.hashlib.sha256", wraps=original_sha256
            ) as digest,
        ):
            self.assertEqual(package.member_sha256(entry), expected)
            self.assertIsInstance(digest.call_args.args[0], memoryview)
            with self.assertRaisesRegex(ValueError, "does not belong"):
                package.member_sha256(replace(entry, size=entry.size - 1))
        copy_member.assert_not_called()


if __name__ == "__main__":
    unittest.main()
