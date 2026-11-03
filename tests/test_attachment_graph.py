from __future__ import annotations

import json
import unittest
from dataclasses import FrozenInstanceError, replace
from unittest import mock

from n3_blender.attachment_graph import (
    ArchiveIdentity,
    AttachmentGraph,
    Axis,
    BindingClaim,
    BindingRecord,
    DependencyState,
    EdgeKind,
    EntityIdentity,
    EntityKind,
    EvidenceBasis,
    EvidenceLabel,
    EvidenceReference,
    EvidenceSourceIdentity,
    EvidenceSourceKind,
    GraphEdge,
    GraphNode,
    Handedness,
    LocalTransform,
    MatrixLayout,
    MemberIdentity,
    SourceLocation,
    TransformConvention,
    TransformSpace,
    VectorConvention,
    build_attachment_graph,
    fingerprint_text,
    inventory_attachment_graph,
    resolve_member_dependency,
)
from n3_blender.errors import N3FormatError
from n3_blender.package import PackageFile, parse_pak
from tests.fixtures import (
    make_36t_raw,
    make_ba,
    make_bm,
    make_pak,
    make_record,
    make_skin,
)


def _package(
    entries: tuple[tuple[str, bytes], ...], *, label: str = "synthetic"
) -> PackageFile:
    return parse_pak(make_pak(entries), label=label)


def _model(*, skinned: bool = False) -> bytes:
    record = make_record(
        name="synthetic mesh",
        positions=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
        indices=[0, 1, 2],
        texture="fiction.dds",
        bone_palette=("B_ROOT",) if skinned else None,
        bone_indices=[(0,), (0,), (0,)] if skinned else None,
    )
    return make_bm([record], marker=2 if skinned else 1)


def _sample_graph(*, label: str = "synthetic") -> AttachmentGraph:
    descriptor = make_skin(model="FICTION.BM", textures=("shared.dds", "missing.dds"))
    resources = _package(
        (
            ("Fiction.BM", _model()),
            ("Fiction.BM", _model()),
            ("copy.skin", descriptor),
            ("COPY.SKIN", descriptor),
            ("unsupported.bm", b"not a supported model"),
            ("unsupported.skin", make_skin(model="unsupported.bm", textures=())),
            ("absent.skin", make_skin(model="absent.bm", textures=("absent.dds",))),
            ("illegal.skin", make_skin(model="../unsafe.bm")),
            ("companion.bin", b"TOP_SECRET_SYNTHETIC_PAYLOAD"),
            ("animation.ba", make_ba(frame_counts=(8, 12), include_child=True)),
            ("skinned.bm", _model(skinned=True)),
        ),
        label=label,
    )
    textures = _package(
        (("shared.36t", make_36t_raw()), ("SHARED.36T", make_36t_raw())),
        label=label,
    )
    return build_attachment_graph(
        resources,
        textures,
        resource_path=r"game\res_weapons.pak",
        texture_path=r"game\tex_weapons.pak",
    )


class AttachmentInventoryTests(unittest.TestCase):
    def test_resolved_repeated_references_keep_offsets_and_typed_edges(self) -> None:
        resources = _package(
            (
                ("object.bm", _model()),
                ("effect.fx", b"opaque effect"),
                (
                    "object.skin",
                    make_skin(
                        model="OBJECT.BM",
                        effect="EFFECT.FX",
                        textures=("shared.dds", "shared.dds"),
                    ),
                ),
            )
        )
        textures = _package((("SHARED.36T", b"unparsed texture"),))
        graph = build_attachment_graph(
            resources,
            textures,
            resource_path="resource.pak",
            texture_path="texture.pak",
        )

        self.assertEqual(len(graph.dependencies), 4)
        self.assertTrue(
            all(item.state is DependencyState.RESOLVED for item in graph.dependencies)
        )
        texture_dependencies = [
            item
            for item in graph.dependencies
            if item.target_kind is EntityKind.TEXTURE
        ]
        self.assertEqual(len(texture_dependencies), 2)
        self.assertEqual(
            texture_dependencies[0].alternatives, texture_dependencies[1].alternatives
        )
        self.assertNotEqual(
            texture_dependencies[0].evidence[0].location.offset,
            texture_dependencies[1].evidence[0].location.offset,
        )
        self.assertTrue(
            all(item.label is EvidenceLabel.INFERRED for item in texture_dependencies)
        )
        effect = next(
            item for item in graph.dependencies if item.target_kind is EntityKind.EFFECT
        )
        self.assertEqual(effect.label, EvidenceLabel.OBSERVED)
        self.assertEqual(effect.alternatives[0].kind, EntityKind.EFFECT)
        self.assertEqual(
            sum(edge.kind is EdgeKind.DESCRIPTOR_TEXTURE for edge in graph.edges), 2
        )
        self.assertEqual(graph.issues, ())
        self.assertEqual(graph.bindings, ())

    def test_retains_duplicate_occurrences_and_all_dependency_alternatives(
        self,
    ) -> None:
        graph = _sample_graph()
        models = [d for d in graph.dependencies if d.target_kind is EntityKind.MODEL]
        textures = [
            d for d in graph.dependencies if d.target_kind is EntityKind.TEXTURE
        ]
        effects = [d for d in graph.dependencies if d.target_kind is EntityKind.EFFECT]

        self.assertEqual(
            [item.state for item in models].count(DependencyState.AMBIGUOUS), 2
        )
        self.assertEqual(
            [item.state for item in models].count(DependencyState.MISSING), 1
        )
        self.assertEqual(
            [item.state for item in models].count(DependencyState.UNSAFE), 1
        )
        self.assertEqual(
            [item.state for item in models].count(DependencyState.UNSUPPORTED), 1
        )
        ambiguous = next(
            item for item in models if item.state is DependencyState.AMBIGUOUS
        )
        first, second = ambiguous.alternatives
        self.assertNotEqual(first, second)
        self.assertEqual((first.source.index, second.source.index), (0, 1))
        self.assertEqual(first.source.relative_path, second.source.relative_path)
        self.assertEqual(first.source.source_sha256, second.source.source_sha256)
        self.assertEqual(
            [item.state for item in textures].count(DependencyState.AMBIGUOUS), 2
        )
        self.assertEqual(
            [item.state for item in textures].count(DependencyState.MISSING), 3
        )
        self.assertTrue(all(item.state is DependencyState.MISSING for item in effects))
        self.assertTrue(all(item.label is EvidenceLabel.INFERRED for item in textures))
        rejected = next(
            item for item in models if item.state is DependencyState.UNSUPPORTED
        )
        self.assertEqual(len(rejected.alternatives), 1)
        self.assertEqual(rejected.alternatives[0].kind, EntityKind.MODEL)
        self.assertEqual(len(graph.issues), 2)
        self.assertEqual(graph.bindings, ())

    def test_animation_bones_and_model_palettes_do_not_create_bindings(self) -> None:
        graph = _sample_graph()
        entities = [
            node for node in graph.nodes if isinstance(node.identity, EntityIdentity)
        ]
        kinds = [node.identity.kind for node in entities]
        self.assertEqual(kinds.count(EntityKind.CLIP), 2)
        self.assertEqual(kinds.count(EntityKind.BONE), 2)
        self.assertEqual(kinds.count(EntityKind.PALETTE), 1)
        self.assertEqual(kinds.count(EntityKind.PALETTE_ENTRY), 1)
        self.assertEqual(kinds.count(EntityKind.OPAQUE_COMPANION), 1)
        root_hash = fingerprint_text("B_ROOT")
        same_name = [node for node in entities if node.symbol_sha256 == root_hash]
        self.assertEqual(
            {node.identity.kind for node in same_name},
            {EntityKind.BONE, EntityKind.PALETTE_ENTRY},
        )
        self.assertFalse(
            any(
                edge.source in {node.identity for node in same_name}
                and edge.target in {node.identity for node in same_name}
                for edge in graph.edges
            )
        )
        self.assertEqual(graph.bindings, ())

    def test_inventory_preserves_occurrences_casefold_groups_and_weight_usage(
        self,
    ) -> None:
        animation = make_ba(include_child=True)
        duplicate_bones = bytearray(animation)
        child_offset = duplicate_bones.index(b"B_CHILD\0")
        duplicate_bones[child_offset : child_offset + 7] = b"b_root\0"
        positions = [(0.0, 0.0, 0.0)] * 3
        weighted = make_record(
            name="weighted",
            positions=positions,
            indices=[0, 1, 2],
            bone_palette=("b_root", "B_CHILD", "NO_MATCH"),
            bone_indices=[(0, 0), (0, 1), (999, 0)],
            bone_weights=[(0.5, 0.5), (0.25, 0.75), (0.0, 1.0)],
        )
        without_influences = make_record(
            name="unavailable",
            positions=positions,
            indices=[0, 1, 2],
            bone_palette=("B_ROOT",),
        )
        model = make_bm([weighted, without_influences], marker=2)
        duplicate_palette = make_bm(
            [
                make_record(
                    name="rejected",
                    positions=positions,
                    indices=[0, 1, 2],
                    bone_palette=("B_ROOT", "b_root"),
                    bone_indices=[(0,)] * 3,
                )
            ],
            marker=2,
        )
        resources = _package(
            (
                ("one.ba", animation),
                ("ONE.BA", animation),
                ("case.ba", make_ba(name="b_root", include_child=True)),
                ("bad.ba", b"malformed"),
                ("duplicate.ba", bytes(duplicate_bones)),
                ("mesh.bm", model),
                ("MESH.BM", model),
                ("duplicate.bm", duplicate_palette),
                (
                    "candidate.skin",
                    make_skin(model="mesh.bm", effect="missing.fx", textures=()),
                ),
                ("bad.skin", b"malformed"),
                ("some.fx", b"opaque"),
                ("table.sox", b"opaque"),
                ("unknown.bin", b"opaque"),
            )
        )
        textures = _package((("unused.36t", b"opaque"),))
        graph = build_attachment_graph(
            resources,
            textures,
            resource_path="resource.pak",
            texture_path="texture.pak",
            resource_occurrence=3,
        )
        resource_archive = ArchiveIdentity("resource.pak", resources.source_sha256, 3)
        texture_archive = ArchiveIdentity("texture.pak", textures.source_sha256)
        inventory = inventory_attachment_graph(graph, resource_archive, texture_archive)

        self.assertEqual(inventory["profile"], "n3.attachment-pair-inventory-v1")
        self.assertEqual(len(inventory["bones"]), 6)
        roots = [
            bone
            for bone in inventory["bones"]
            if bone["name_casefold_sha256"] == fingerprint_text("b_root")
        ]
        self.assertEqual({bone["member"]["member_index"] for bone in roots}, {0, 1, 2})
        self.assertEqual(len({bone["id"] for bone in roots}), 3)
        self.assertEqual(roots[0]["member"]["archive_occurrence"], 3)
        self.assertTrue(all(bone["parent_ordinal"] is None for bone in roots))
        children = [bone for bone in inventory["bones"] if bone["ordinal"] == 1]
        self.assertTrue(all(bone["parent_ordinal"] == 0 for bone in children))
        self.assertTrue(all(bone["parent_label"] == "inferred" for bone in children))
        child_node = next(
            node
            for node in graph.to_dict()["nodes"]
            if node["identity"].get("kind") == "bone"
            and node["identity"]["indices"] == [1]
        )
        self.assertEqual(child_node["parent_basis"], "bind-composition-v1")
        self.assertEqual(child_node["parent_label"], "inferred")

        entries = [
            entry
            for entry in inventory["palette_entries"]
            if entry["member"]["member_index"] == 5
        ]
        self.assertEqual(len(inventory["palette_entries"]), 8)
        by_position = {
            (entry["record_ordinal"], entry["palette_ordinal"]): entry
            for entry in entries
        }
        self.assertEqual(
            by_position[(0, 0)]["usage"],
            {
                "state": "observed",
                "positive_weight_references": 4,
                "positive_weight_vertices": 3,
                "basis": "source-weight-stream",
            },
        )
        self.assertEqual(by_position[(0, 1)]["usage"]["positive_weight_vertices"], 1)
        self.assertEqual(by_position[(0, 2)]["usage"]["positive_weight_references"], 0)
        self.assertEqual(
            by_position[(1, 0)]["usage"],
            {
                "state": "unavailable",
                "positive_weight_references": None,
                "positive_weight_vertices": None,
                "basis": None,
            },
        )
        group = next(
            group
            for group in inventory["symbol_groups"]
            if group["symbol_casefold_sha256"] == fingerprint_text("b_root")
        )
        self.assertEqual(group["match_state"], "name-candidates")
        self.assertEqual(len(group["variants"]), 2)
        self.assertEqual(sum(len(item["bones"]) for item in group["variants"]), 3)
        self.assertEqual(
            sum(len(item["palette_entries"]) for item in group["variants"]), 4
        )
        unmatched = next(
            group
            for group in inventory["symbol_groups"]
            if group["symbol_casefold_sha256"] == fingerprint_text("no_match")
        )
        self.assertEqual(
            unmatched["match_state"], "unmatched-in-selected-eligible-members"
        )
        self.assertFalse(inventory["scope"]["global_absence_established"])
        self.assertTrue(
            inventory["scope"]["unsupported_members_excluded_from_symbol_groups"]
        )
        states = {
            member["member"]["member_index"]: member
            for member in inventory["members"]
            if member["archive_role"] == "resource"
        }
        self.assertEqual(
            [states[index]["parse_state"] for index in (3, 4, 7, 9)],
            ["unsupported"] * 4,
        )
        self.assertEqual(states[11]["kind"], "table")
        self.assertEqual(states[12]["kind"], "opaque-companion")
        model_dependency = next(
            dependency
            for dependency in inventory["dependencies"]
            if dependency["target_kind"] == "model"
        )
        self.assertEqual(model_dependency["state"], "ambiguous")
        self.assertEqual(len(model_dependency["alternatives"]), 2)
        self.assertEqual(
            len(
                {
                    item["member"]["member_sha256"]
                    for item in model_dependency["alternatives"]
                }
            ),
            1,
        )
        self.assertTrue(
            any(
                dependency["target_kind"] == "effect"
                and dependency["state"] == "missing"
                for dependency in inventory["dependencies"]
            )
        )
        self.assertEqual(graph.bindings, ())
        self.assertNotIn("B_ROOT", json.dumps(inventory))
        self.assertNotIn("NO_MATCH", json.dumps(inventory))

        reordered = replace(
            graph,
            nodes=tuple(reversed(graph.nodes)),
            edges=tuple(reversed(graph.edges)),
            dependencies=tuple(reversed(graph.dependencies)),
            issues=tuple(reversed(graph.issues)),
            symbol_groups=tuple(
                replace(
                    group,
                    variants=tuple(
                        replace(
                            variant,
                            bones=tuple(reversed(variant.bones)),
                            palette_entries=tuple(reversed(variant.palette_entries)),
                        )
                        for variant in reversed(group.variants)
                    ),
                )
                for group in reversed(graph.symbol_groups)
            ),
        )
        self.assertEqual(graph.to_json(), reordered.to_json())
        self.assertEqual(
            inventory,
            inventory_attachment_graph(reordered, resource_archive, texture_archive),
        )

    def test_equal_symbol_hashes_do_not_merge_distinct_name_groups(self) -> None:
        model = make_bm(
            [
                make_record(
                    name="mesh",
                    positions=[(0.0, 0.0, 0.0)] * 3,
                    indices=[0, 1, 2],
                    bone_palette=("B_ROOT", "B_CHILD"),
                    bone_indices=[(0,)] * 3,
                )
            ],
            marker=2,
        )
        resources = _package((("a.ba", make_ba(include_child=True)), ("a.bm", model)))
        textures = _package((("a.36t", b"opaque"),))
        colliding_names = {"B_ROOT", "B_CHILD", "b_root", "b_child"}

        def collision(value: str) -> str:
            return "a" * 64 if value in colliding_names else fingerprint_text(value)

        with mock.patch(
            "n3_blender.attachment_graph.fingerprint_text", side_effect=collision
        ):
            graph = build_attachment_graph(
                resources,
                textures,
                resource_path="resource.pak",
                texture_path="texture.pak",
            )
            inventory = inventory_attachment_graph(
                graph,
                ArchiveIdentity("resource.pak", resources.source_sha256),
                ArchiveIdentity("texture.pak", textures.source_sha256),
            )
        groups = [
            group
            for group in inventory["symbol_groups"]
            if group["symbol_casefold_sha256"] == "a" * 64
        ]
        self.assertEqual(len(groups), 2)
        self.assertTrue(
            all(group["match_state"] == "name-candidates" for group in groups)
        )
        self.assertTrue(
            all(
                len(group["variants"]) == 1
                and len(group["variants"][0]["bones"]) == 1
                and len(group["variants"][0]["palette_entries"]) == 1
                for group in groups
            )
        )
        self.assertNotEqual(
            groups[0]["variants"][0]["bones"], groups[1]["variants"][0]["bones"]
        )
        self.assertTrue(
            all(
                item["usage"]["basis"] == "rigid-implicit-unit"
                for item in inventory["palette_entries"]
            )
        )

    def test_inventory_metadata_and_symbol_groups_reject_inconsistent_data(
        self,
    ) -> None:
        graph = _sample_graph()
        child = next(
            node
            for node in graph.nodes
            if isinstance(node.identity, EntityIdentity)
            and node.identity.kind is EntityKind.BONE
            and node.identity.indices == (1,)
        )
        entry = next(
            node
            for node in graph.nodes
            if isinstance(node.identity, EntityIdentity)
            and node.identity.kind is EntityKind.PALETTE_ENTRY
        )
        with self.assertRaises(ValueError):
            replace(child, parent_ordinal=1)
        with self.assertRaises(ValueError):
            replace(
                entry, positive_weight_vertices=entry.positive_weight_references + 1
            )
        with self.assertRaises(ValueError):
            replace(graph, symbol_groups=())
        group = next(
            group
            for group in graph.symbol_groups
            if any(variant.bones for variant in group.variants)
        )
        variant = next(variant for variant in group.variants if variant.bones)
        with self.assertRaises(ValueError):
            replace(variant, bones=variant.bones * 2)

    def test_inventory_projection_excludes_other_archive_occurrences(self) -> None:
        resources = _package((("a.ba", make_ba()), ("a.bm", _model(skinned=True))))
        textures = _package((("a.36t", b"opaque"),))
        first = build_attachment_graph(
            resources,
            textures,
            resource_path="one/resource.pak",
            texture_path="one/texture.pak",
        )
        second = build_attachment_graph(
            resources,
            textures,
            resource_path="two/resource.pak",
            texture_path="two/texture.pak",
        )
        combined = AttachmentGraph(
            first.nodes + second.nodes,
            first.edges + second.edges,
            first.dependencies + second.dependencies,
            first.issues + second.issues,
            first.bindings + second.bindings,
            first.symbol_groups + second.symbol_groups,
        )
        resource = ArchiveIdentity("one/resource.pak", resources.source_sha256)
        texture = ArchiveIdentity("one/texture.pak", textures.source_sha256)
        self.assertEqual(
            inventory_attachment_graph(combined, resource, texture),
            inventory_attachment_graph(first, resource, texture),
        )

    def test_dependency_lookup_error_preserves_other_asset_occurrences(self) -> None:
        resources = _package(
            (
                ("valid.bm", _model()),
                ("bad.skin", make_skin(model="broken.bm", textures=())),
                ("valid.skin", make_skin(model="valid.bm", textures=())),
            )
        )
        textures = _package((("unused.36t", b"opaque"),))
        original_lookup = PackageFile.lookup

        def lookup(package: PackageFile, name: str):
            if name.casefold() == "broken.bm":
                raise N3FormatError("SECRET_LOOKUP_FAILURE")
            return original_lookup(package, name)

        with mock.patch.object(PackageFile, "lookup", lookup):
            graph = build_attachment_graph(
                resources,
                textures,
                resource_path="resource.pak",
                texture_path="texture.pak",
            )
        models = [
            item for item in graph.dependencies if item.target_kind is EntityKind.MODEL
        ]
        self.assertEqual(
            {item.state for item in models},
            {DependencyState.ERROR, DependencyState.RESOLVED},
        )
        error = next(item for item in models if item.state is DependencyState.ERROR)
        self.assertEqual(error.alternatives, ())
        self.assertNotIn("SECRET_LOOKUP_FAILURE", graph.to_json())
        self.assertEqual(graph.bindings, ())

    def test_unsafe_reference_recognized_even_if_skin_parser_normalizes_dot(
        self,
    ) -> None:
        resources = _package((("bad.skin", make_skin(model="dir/./fiction.bm")),))
        textures = _package((("unused.36t", make_36t_raw()),))
        graph = build_attachment_graph(
            resources,
            textures,
            resource_path="resource.pak",
            texture_path="texture.pak",
        )
        model = next(d for d in graph.dependencies if d.target_kind is EntityKind.MODEL)
        self.assertEqual(model.state, DependencyState.UNSAFE)
        self.assertEqual(model.alternatives, ())

    def test_sanitized_serialization_is_order_independent_and_never_uses_source_labels(
        self,
    ) -> None:
        graph = _sample_graph(label=r"C:\Users\PrivatePerson\secret\res_weapons.pak")
        serialized = graph.to_json()
        reordered = replace(
            graph,
            nodes=tuple(reversed(graph.nodes)),
            edges=tuple(reversed(graph.edges)),
            dependencies=tuple(
                replace(item, alternatives=tuple(reversed(item.alternatives)))
                for item in reversed(graph.dependencies)
            ),
            issues=tuple(reversed(graph.issues)),
        )
        self.assertEqual(serialized, reordered.to_json())
        self.assertEqual(
            serialized, _sample_graph(label="/different/host/path").to_json()
        )
        self.assertEqual(
            json.loads(serialized)["profile"], "n3.attachment-evidence-graph-v2"
        )
        for forbidden in (
            "PrivatePerson",
            "res_weapons.pak",
            "tex_weapons.pak",
            "Fiction.BM",
            "fiction.dds",
            "shared.36t",
            "companion.bin",
            "TOP_SECRET",
            "B_ROOT",
            "unsafe.bm",
            "different/host",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, serialized)
        detached = graph.to_dict()
        detached["nodes"].clear()
        self.assertTrue(graph.nodes)
        self.assertEqual(serialized, graph.to_json())


class IdentityAndDependencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.package = _package(
            (
                ("same.bm", b"model"),
                ("SAME.BM", b"model"),
                ("other.bin", b"opaque"),
                ("OTHER.BIN", b"opaque"),
            )
        )
        self.target_archive = ArchiveIdentity("target.pak", self.package.source_sha256)
        self.archive = ArchiveIdentity("source.pak", "a" * 64)
        self.member = MemberIdentity(self.archive, 0, "source.skin", 32, "b" * 64)
        self.source = EntityIdentity(EntityKind.DESCRIPTOR, self.member)
        self.location = SourceLocation(self.member, offset=0, length=4)

    def test_rejects_unsafe_archive_member_and_evidence_source_identities(self) -> None:
        unsafe = (
            "",
            "../file",
            "dir/../file",
            "dir/./file",
            "dir//file",
            "/absolute",
            r"\rooted",
            r"\\server\share",
            r"C:\Users\private",
            "a:b",
            "nul.txt",
            "CON .txt",
            "CONIN$",
            "CONOUT$",
            "COM¹.bin",
            "LPT².bin",
            "file.",
            "a/\x00",
            "a/\x7f",
        )
        for path in unsafe:
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    ArchiveIdentity(path, "a" * 64)
                with self.assertRaises(ValueError):
                    MemberIdentity(self.archive, 1, path, 1, "b" * 64)
                with self.assertRaises(ValueError):
                    EvidenceSourceIdentity(
                        EvidenceSourceKind.RESEARCH_RECORD, path, "c" * 64
                    )
        self.assertEqual(
            ArchiveIdentity(r"data\package.pak", "a" * 64).relative_path,
            "data/package.pak",
        )

    def test_unsafe_references_never_reach_lookup(self) -> None:
        with mock.patch.object(
            PackageFile, "lookup", side_effect=AssertionError("unsafe lookup")
        ):
            for reference in (
                "",
                "../same.bm",
                r"C:\secret\same.bm",
                "/same.bm",
                r"\\server\share\same.bm",
                "a//same.bm",
                "a/./same.bm",
            ):
                with self.subTest(reference=reference):
                    result = resolve_member_dependency(
                        self.source,
                        reference,
                        EntityKind.MODEL,
                        self.package,
                        self.target_archive,
                        self.location,
                    )
                    self.assertEqual(result.state, DependencyState.UNSAFE)
                    self.assertEqual(result.alternatives, ())
                    if reference:
                        self.assertNotIn(reference, repr(result))

    def test_all_lookup_states_preserve_occurrences(self) -> None:
        def lookup(name: str, kind: EntityKind = EntityKind.MODEL):
            return resolve_member_dependency(
                self.source,
                name,
                kind,
                self.package,
                self.target_archive,
                self.location,
            )

        ambiguous = lookup("same.bm")
        self.assertEqual(ambiguous.state, DependencyState.AMBIGUOUS)
        self.assertEqual([item.source.index for item in ambiguous.alternatives], [0, 1])
        missing = lookup("missing.bm")
        self.assertEqual(missing.state, DependencyState.MISSING)
        self.assertEqual(missing.target_archive, self.target_archive)
        unsupported = lookup("other.bin")
        self.assertEqual(unsupported.state, DependencyState.UNSUPPORTED)
        self.assertEqual(len(unsupported.alternatives), 2)
        self.assertTrue(
            all(
                item.kind is EntityKind.OPAQUE_COMPANION
                for item in unsupported.alternatives
            )
        )
        with self.assertRaises(ValueError):
            replace(ambiguous, state=DependencyState.RESOLVED)
        with self.assertRaises(ValueError):
            replace(ambiguous, state=DependencyState.ERROR)
        with self.assertRaises(ValueError):
            replace(ambiguous, alternatives=(ambiguous.alternatives[0],) * 2)
        duplicate_occurrence = replace(
            ambiguous.alternatives[1],
            source=replace(ambiguous.alternatives[1].source, index=0),
        )
        with self.assertRaisesRegex(ValueError, "repeat an occurrence"):
            replace(
                ambiguous,
                alternatives=(ambiguous.alternatives[0], duplicate_occurrence),
            )
        with self.assertRaises(ValueError):
            resolve_member_dependency(
                self.source,
                "same.bm",
                EntityKind.MODEL,
                self.package,
                replace(self.target_archive, source_sha256="c" * 64),
                self.location,
            )

    def test_rejects_unsafe_member_names_even_if_package_reader_normalizes_them(
        self,
    ) -> None:
        resources = _package((("dir/./unsafe.bm", b"content"),))
        textures = _package((("unused.36t", b"texture"),))
        with self.assertRaisesRegex(ValueError, "unsafe"):
            build_attachment_graph(
                resources,
                textures,
                resource_path="resource.pak",
                texture_path="texture.pak",
            )

    def test_same_logical_archive_requires_a_distinct_occurrence(self) -> None:
        with self.assertRaisesRegex(ValueError, "distinct archive"):
            build_attachment_graph(
                self.package,
                self.package,
                resource_path="data/source.pak",
                texture_path="DATA/SOURCE.PAK",
            )
        graph = build_attachment_graph(
            self.package,
            self.package,
            resource_path="data/source.pak",
            texture_path="DATA/SOURCE.PAK",
            texture_occurrence=1,
        )
        self.assertEqual(
            sum(isinstance(node.identity, ArchiveIdentity) for node in graph.nodes), 2
        )

    def test_immutable_typed_structural_identifiers_and_provenance(self) -> None:
        with self.assertRaises(FrozenInstanceError):
            self.archive.relative_path = "changed.pak"
        with self.assertRaises(ValueError):
            EntityIdentity(EntityKind.BONE, self.member)
        with self.assertRaises(ValueError):
            EntityIdentity(EntityKind.PALETTE_ENTRY, self.member, (0,))
        with self.assertRaises(ValueError):
            EntityIdentity(EntityKind.TABLE_ROW, self.member, (True,))
        with self.assertRaises(ValueError):
            SourceLocation(self.member, offset=31, length=2)
        with self.assertRaises(ValueError):
            SourceLocation(self.member)
        table_row = EntityIdentity(EntityKind.TABLE_ROW, self.member, (2, 4))
        companion = EntityIdentity(EntityKind.OPAQUE_COMPANION, self.member)
        self.assertNotEqual(table_row, companion)
        with self.assertRaises(TypeError):
            AttachmentGraph([], (), ())

    def test_graph_rejects_conflicting_occurrences_and_dangling_edges(self) -> None:
        with self.assertRaisesRegex(ValueError, "conflicting archive"):
            AttachmentGraph(
                (
                    GraphNode(self.archive, EvidenceLabel.OBSERVED),
                    GraphNode(
                        replace(self.archive, source_sha256="c" * 64),
                        EvidenceLabel.OBSERVED,
                    ),
                ),
                (),
                (),
            )
        with self.assertRaisesRegex(ValueError, "conflicting member"):
            AttachmentGraph(
                (
                    GraphNode(self.archive, EvidenceLabel.OBSERVED),
                    GraphNode(self.member, EvidenceLabel.OBSERVED),
                    GraphNode(
                        replace(self.member, relative_path="different.skin"),
                        EvidenceLabel.OBSERVED,
                    ),
                ),
                (),
                (),
            )
        with self.assertRaisesRegex(ValueError, "absent from graph"):
            AttachmentGraph((GraphNode(self.member, EvidenceLabel.OBSERVED),), (), ())
        other = MemberIdentity(self.archive, 1, "other.skin", 1, "c" * 64)
        with self.assertRaisesRegex(ValueError, "absent from graph"):
            AttachmentGraph(
                (GraphNode(self.archive, EvidenceLabel.OBSERVED),),
                (
                    GraphEdge(
                        EdgeKind.ARCHIVE_MEMBER,
                        self.archive,
                        other,
                        EvidenceLabel.OBSERVED,
                    ),
                ),
                (),
            )
        with self.assertRaisesRegex(ValueError, "edge identities"):
            GraphEdge(
                EdgeKind.ARCHIVE_MEMBER, other, self.archive, EvidenceLabel.OBSERVED
            )


class BindingEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.archive = ArchiveIdentity("source/character.pak", "a" * 64)
        self.member = MemberIdentity(self.archive, 0, "character.ba", 64, "b" * 64)
        self.character = EntityIdentity(EntityKind.CHARACTER, self.member, (0,))
        self.instance = EntityIdentity(EntityKind.ASSET_INSTANCE, self.member, (1,))
        self.bone = EntityIdentity(EntityKind.BONE, self.member, (2,))
        self.convention = TransformConvention(
            MatrixLayout.ROW_MAJOR_4X4,
            VectorConvention.COLUMN,
            Handedness.RIGHT,
            Axis.Z,
            Axis.Y,
            TransformSpace.BONE_LOCAL,
            1.0,
        )
        self.transform = LocalTransform(
            (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1),
            self.convention,
        )
        self.reference = EvidenceReference(
            SourceLocation(self.member, offset=4, length=4),
            EvidenceLabel.OBSERVED,
            EvidenceBasis.RELATIONSHIP_RECORD,
            tuple(BindingClaim),
            (self.character, self.instance, self.bone),
        )
        self.binding = BindingRecord(
            self.character, self.instance, self.bone, self.transform, (self.reference,)
        )

    def test_every_field_claim_and_subject_is_required_for_proof(self) -> None:
        self.assertTrue(self.binding.is_proven)
        for field in (
            "character_or_loadout",
            "asset_instance",
            "bone_or_socket",
            "local_transform",
        ):
            with self.subTest(field=field):
                self.assertFalse(replace(self.binding, **{field: None}).is_proven)
        self.assertFalse(replace(self.binding, evidence=()).is_proven)
        self.assertFalse(
            replace(
                self.binding, local_transform=LocalTransform(self.transform.values)
            ).is_proven
        )
        for claim in BindingClaim:
            incomplete = replace(
                self.reference,
                claims=tuple(item for item in BindingClaim if item is not claim),
            )
            with self.subTest(missing_claim=claim):
                self.assertFalse(
                    replace(self.binding, evidence=(incomplete,)).is_proven
                )
        for subject in (self.character, self.instance, self.bone):
            incomplete = replace(
                self.reference,
                subjects=tuple(
                    item for item in self.reference.subjects if item != subject
                ),
            )
            with self.subTest(missing_subject=subject):
                self.assertFalse(
                    replace(self.binding, evidence=(incomplete,)).is_proven
                )

    def test_name_hash_inferred_and_preview_evidence_cannot_prove_binding(self) -> None:
        for basis in (
            EvidenceBasis.NAME_MATCH,
            EvidenceBasis.HASH_MATCH,
            EvidenceBasis.SOURCE_RECORD,
        ):
            with self.subTest(basis=basis):
                reference = replace(self.reference, basis=basis)
                self.assertFalse(replace(self.binding, evidence=(reference,)).is_proven)
        for label in (
            EvidenceLabel.INFERRED,
            EvidenceLabel.PREVIEW_ONLY,
            EvidenceLabel.UNKNOWN,
        ):
            with self.subTest(label=label):
                reference = replace(self.reference, label=label)
                self.assertFalse(replace(self.binding, evidence=(reference,)).is_proven)
        archive_only = replace(
            self.reference, location=SourceLocation(self.archive, indices=(0,))
        )
        self.assertFalse(replace(self.binding, evidence=(archive_only,)).is_proven)

    def test_claims_can_be_supported_by_separate_records(self) -> None:
        references = tuple(
            replace(self.reference, claims=(claim,))
            for claim in reversed(tuple(BindingClaim))
        )
        self.assertTrue(replace(self.binding, evidence=references).is_proven)

    def test_runtime_evidence_requires_a_capture_and_correct_transform_space(
        self,
    ) -> None:
        capture = EvidenceSourceIdentity(
            EvidenceSourceKind.RUNTIME_CAPTURE, "capture/recording.bin", "c" * 64
        )
        runtime = replace(
            self.reference,
            location=SourceLocation(capture, indices=(3,)),
            basis=EvidenceBasis.RUNTIME_OBSERVATION,
        )
        self.assertTrue(replace(self.binding, evidence=(runtime,)).is_proven)
        self.assertFalse(
            replace(
                self.binding,
                evidence=(
                    replace(
                        runtime, location=SourceLocation(self.member, indices=(3,))
                    ),
                ),
            ).is_proven
        )
        wrong_space = replace(self.convention, space=TransformSpace.SOCKET_LOCAL)
        self.assertFalse(
            replace(
                self.binding,
                local_transform=LocalTransform(self.transform.values, wrong_space),
            ).is_proven
        )

    def test_explicit_loadout_runtime_instance_and_socket_identity(self) -> None:
        capture = EvidenceSourceIdentity(
            EvidenceSourceKind.RUNTIME_CAPTURE, "capture/recording.bin", "c" * 64
        )
        loadout = EntityIdentity(EntityKind.LOADOUT, self.member, (5,))
        instance = EntityIdentity(EntityKind.RUNTIME_INSTANCE, capture, (6,))
        socket = EntityIdentity(EntityKind.SOCKET, self.member, (7,))
        reference = replace(
            self.reference,
            location=SourceLocation(capture, indices=(4,)),
            basis=EvidenceBasis.RUNTIME_OBSERVATION,
            subjects=(loadout, instance, socket),
        )
        transform = LocalTransform(
            self.transform.values,
            replace(self.convention, space=TransformSpace.SOCKET_LOCAL),
        )
        binding = BindingRecord(loadout, instance, socket, transform, (reference,))
        self.assertTrue(binding.is_proven)
        graph = AttachmentGraph(
            tuple(
                GraphNode(identity, EvidenceLabel.OBSERVED)
                for identity in (
                    self.archive,
                    self.member,
                    capture,
                    loadout,
                    instance,
                    socket,
                )
            ),
            (
                GraphEdge(
                    EdgeKind.EVIDENCE_SOURCE_ENTITY,
                    capture,
                    instance,
                    EvidenceLabel.OBSERVED,
                ),
            ),
            (),
            (),
            (binding,),
        )
        self.assertTrue(json.loads(graph.to_json())["bindings"][0]["is_proven"])

    def test_invalid_transforms_and_wrong_identity_types_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            replace(self.convention, forward_axis=Axis.NEGATIVE_Z)
        with self.assertRaises(ValueError):
            LocalTransform((float("nan"),) * 16, self.convention)
        with self.assertRaises(ValueError):
            LocalTransform((1,) * 12, self.convention)
        with self.assertRaises(TypeError):
            replace(self.binding, asset_instance=self.bone)

    def test_binding_serialization_contains_no_original_names_or_paths(self) -> None:
        graph = AttachmentGraph(
            tuple(
                GraphNode(identity, EvidenceLabel.OBSERVED)
                for identity in (
                    self.archive,
                    self.member,
                    self.character,
                    self.instance,
                    self.bone,
                )
            ),
            (),
            (),
            (),
            (self.binding,),
        )
        data = json.loads(graph.to_json())
        self.assertTrue(data["bindings"][0]["is_proven"])
        self.assertEqual(
            data["bindings"][0]["local_transform"]["values"],
            list(self.transform.values),
        )
        self.assertNotIn("character.ba", graph.to_json())
        self.assertNotIn("character.pak", graph.to_json())


if __name__ == "__main__":
    unittest.main()
