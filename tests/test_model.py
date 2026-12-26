from __future__ import annotations

import hashlib
import struct
import time
import unittest

from n3_blender.errors import N3FormatError
from n3_blender.model import (
    BM_BYTE_ORDER,
    BM_FORMAT_PROFILE,
    PrimitiveTopology,
    parse_bm,
)
from tests.fixtures import make_bm, make_record


class ModelTests(unittest.TestCase):
    def test_parses_multiple_records_and_record_gap(self) -> None:
        positions = [
            (-1.0, 0.0, 0.0),
            (1.0, 0.0, 0.0),
            (-1.0, 1.0, 0.0),
            (1.0, 1.0, 0.0),
        ]
        first = make_record(
            name="List Mesh",
            positions=positions,
            indices=[0, 1, 2, 2, 1, 3],
            secondary_texture="test_spec.dds",
            extra_stream=True,
        )
        second = make_record(
            name="Strip Mesh",
            positions=positions,
            indices=[0, 1, 2, 3],
            topology=4,
        )
        data = make_bm(
            [first, second],
            gaps=[b"unknown-record-data"],
            opaque_tail=b"unknown-file-tail",
        )
        model = parse_bm(data)

        self.assertEqual(len(model.records), 2)
        self.assertEqual(model.records[0].name, "List Mesh")
        self.assertEqual(
            model.records[0].trailing_data,
            b"unknown-record-data",
        )
        self.assertEqual(
            model.records[0].trailing_data_size,
            len(b"unknown-record-data"),
        )
        self.assertEqual(
            model.records[0].triangles(), ((0, 1, 2), (2, 1, 3))
        )
        self.assertEqual(
            model.records[0].materials[0].textures,
            ("test.dds", "test_spec.dds"),
        )
        self.assertEqual(
            model.records[1].topology,
            PrimitiveTopology.TRIANGLE_STRIP,
        )
        self.assertEqual(
            model.records[1].triangles(), ((0, 1, 2), (2, 1, 3))
        )
        self.assertEqual(model.bounds_min, (-1.0, -2.0, -3.0))
        self.assertEqual(model.bounds_max, (4.0, 5.0, 6.0))
        self.assertEqual(model.opaque_tail, b"unknown-file-tail")
        self.assertEqual(model.source_size, len(data))
        self.assertEqual(
            model.source_sha256,
            hashlib.sha256(data).hexdigest(),
        )
        self.assertEqual(model.format_profile, BM_FORMAT_PROFILE)
        self.assertEqual(model.byte_order, BM_BYTE_ORDER)
        self.assertIs(model.source_bytes, data)

    def test_rejects_out_of_range_index(self) -> None:
        record = make_record(
            name="Broken",
            positions=[(0.0, 0.0, 0.0)] * 3,
            indices=[0, 1, 3],
        )
        with self.assertRaisesRegex(
            N3FormatError, "index 3 exceeds vertex count 3"
        ) as caught:
            parse_bm(make_bm([record]))
        self.assertIsNone(caught.exception.code)

    def test_restart_index_is_only_valid_in_strips(self) -> None:
        positions = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]
        with self.assertRaisesRegex(
            N3FormatError, "index 65535 exceeds vertex count 3"
        ):
            parse_bm(
                make_bm(
                    [
                        make_record(
                            name="List",
                            positions=positions,
                            indices=[0, 1, 0xFFFF],
                        )
                    ]
                )
            )
        strip = parse_bm(
            make_bm(
                [
                    make_record(
                        name="Strip",
                        positions=positions,
                        indices=[0, 1, 2, 0xFFFF, 2, 1, 0],
                        topology=4,
                    )
                ]
            )
        )
        self.assertEqual(
            strip.records[0].triangles(), ((0, 1, 2), (2, 1, 0))
        )

    def test_record_search_is_linear_in_misleading_markers(self) -> None:
        positions = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]
        records = [
            make_record(name=name, positions=positions, indices=[0, 1, 2])
            for name in ("First", "Second")
        ]
        gap = b"\x00\x00\x00\x18" * 65536
        started = time.process_time()
        model = parse_bm(make_bm(records, gaps=[gap]))
        self.assertLess(time.process_time() - started, 5.0)
        self.assertEqual(
            [record.name for record in model.records], ["First", "Second"]
        )
        self.assertEqual(model.records[0].trailing_data, gap)

    def test_parses_compact_headers_and_opaque_format7(self) -> None:
        record = make_record(
            name="Compact",
            positions=[(0.0, 0.0, 0.0)] * 3,
            indices=[0, 1, 2],
            format7_stream=True,
            header_size=0x18,
        )
        model = parse_bm(
            make_bm(
                [record],
                header_size=0x14,
            )
        )

        self.assertEqual(model.header_size, 0x14)
        self.assertIsNone(model.header_reserved)
        self.assertEqual(model.records[0].header_size, 0x18)
        self.assertFalse(model.records[0].has_transform)
        self.assertEqual(
            (
                model.records[0].extra_streams[0].format_code,
                model.records[0].extra_streams[0].semantic,
                model.records[0].extra_streams[0].semantic_index,
            ),
            (7, 2, 40),
        )

    def test_parses_empty_model_and_reserved_header_variant(self) -> None:
        model = parse_bm(make_bm([], reserved=1))

        self.assertEqual(model.records, ())
        self.assertEqual(model.header_reserved, 1)

    def test_preserves_position_stream_trailer_and_material_tail(self) -> None:
        trailer = b"\xA5" * 92
        record = make_record(
            name="Variant",
            positions=[(0.0, 0.0, 0.0)] * 3,
            indices=[0, 1, 2],
            position_stream_trailer=trailer,
            material_name_tail=0xFF,
        )
        model = parse_bm(make_bm([record], reserved=1))

        self.assertEqual(model.records[0].materials[0].name_tail, 0xFF)
        self.assertEqual(
            model.records[0].stream_trailers[0].values,
            trailer,
        )

    def test_rejects_unknown_file_signature(self) -> None:
        record = make_record(
            name="Mesh",
            positions=[(0.0, 0.0, 0.0)] * 3,
            indices=[0, 1, 2],
        )
        data = bytearray(make_bm([record]))
        struct.pack_into(">I", data, 4, 0xDEADBEEF)
        with self.assertRaisesRegex(N3FormatError, "unsupported BM header"):
            parse_bm(bytes(data))

    def test_codes_unsupported_model_headers(self) -> None:
        cases = (
            (0, 0x1C),
            (4, 0xDEADBEEF),
            (8, 16),
            (16, 3),
            (20, 2),
        )
        for offset, value in cases:
            with self.subTest(offset=offset):
                data = bytearray(make_bm([]))
                struct.pack_into(">I", data, offset, value)

                with self.assertRaisesRegex(
                    N3FormatError, "sample.bm: unsupported BM header"
                ) as caught:
                    parse_bm(bytes(data), label="sample.bm")
                self.assertEqual(caught.exception.code, "bm-unsupported-header")
                if offset == 0:
                    self.assertEqual(
                        str(caught.exception),
                        "sample.bm: unsupported BM header size 0x1c",
                    )

    def test_codes_invalid_mesh_record_header(self) -> None:
        record = make_record(
            name="Bad",
            positions=[(0.0, 0.0, 0.0)] * 3,
            indices=[0, 1, 2],
        )
        data = bytearray(make_bm([record]))
        struct.pack_into(">I", data, 0x18 + 8, 2)

        with self.assertRaises(N3FormatError) as caught:
            parse_bm(bytes(data), label="sample.bm")

        self.assertEqual(caught.exception.code, "bm-invalid-mesh-record")
        self.assertEqual(
            str(caught.exception),
            "sample.bm: invalid mesh record 0 at 0x18",
        )

    def test_codes_weights_without_bone_indices(self) -> None:
        record = bytearray(
            make_record(
                name="Bad",
                positions=[(0.0, 0.0, 0.0)] * 3,
                indices=[0, 1, 2],
                bone_palette=("Root", "Arm"),
                bone_indices=[(0, 1)] * 3,
                bone_weights=[(0.5, 0.5)] * 3,
            )
        )
        index_header = record.find(struct.pack(">3I", 6, 2, 20))
        self.assertGreaterEqual(index_header, 0)
        struct.pack_into(">I", record, index_header + 4, 99)

        with self.assertRaises(N3FormatError) as caught:
            parse_bm(make_bm([bytes(record)], marker=2), label="sample.bm")

        self.assertEqual(
            caught.exception.code,
            "bm-weights-without-bone-indices",
        )
        self.assertEqual(
            str(caught.exception),
            "sample.bm: record 0 has weights without bone indices",
        )

    def test_truncated_model_header_is_unclassified(self) -> None:
        with self.assertRaisesRegex(
            N3FormatError, "file is shorter than the BM header"
        ) as caught:
            parse_bm(b"")
        self.assertIsNone(caught.exception.code)

    def test_parses_two_weight_skinned_mesh(self) -> None:
        positions = [(0.0, 0.0, 0.0)] * 3
        record = make_record(
            name="Skinned",
            positions=positions,
            indices=[0, 1, 2],
            bone_palette=("Root", "Arm"),
            bone_indices=[(0, 1), (1, 0), (0, 1)],
            bone_weights=[(0.75, 0.25), (1.0, 0.0), (0.5, 0.5)],
        )

        model = parse_bm(make_bm([record], marker=2))

        self.assertEqual(model.file_marker, 2)
        self.assertEqual(model.records[0].bone_palette, ("Root", "Arm"))
        self.assertEqual(
            model.records[0].skin_influences[0].bone_indices,
            (0, 1),
        )
        self.assertEqual(
            model.records[0].skin_influences[0].weights,
            (0.75, 0.25),
        )

    def test_parses_four_weight_and_rigid_skinning(self) -> None:
        positions = [(0.0, 0.0, 0.0)] * 3
        four_weight = make_record(
            name="Four",
            positions=positions,
            indices=[0, 1, 2],
            bone_palette=("A", "B", "C", "D"),
            bone_indices=[(0, 1, 2, 3)] * 3,
            bone_weights=[(0.4, 0.3, 0.2, 0.1)] * 3,
        )
        rigid = make_record(
            name="Rigid",
            positions=positions,
            indices=[0, 1, 2],
            bone_palette=("A",),
            bone_indices=[(0,)] * 3,
        )

        model = parse_bm(make_bm([four_weight, rigid], marker=2))

        self.assertEqual(
            model.records[0].skin_influences[0].bone_indices,
            (0, 1, 2, 3),
        )
        self.assertAlmostEqual(
            sum(model.records[0].skin_influences[0].weights),
            1.0,
        )
        self.assertEqual(
            model.records[1].skin_influences[0].weights,
            (1.0,),
        )


if __name__ == "__main__":
    unittest.main()
