from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest

from n3_blender.errors import N3FormatError
from n3_blender.prop_attribute import (
    PROP_ATTRIBUTE_FORMAT_PROFILE,
    PROP_ATTRIBUTE_RECORD_COUNT,
    load_packaged_prop_attributes,
    parse_prop_attributes,
)
from tests.fixtures import make_pak, make_prop_attributes


class PropAttributeTests(unittest.TestCase):
    def test_parses_fixed_catalog_and_grid_values(self) -> None:
        values = bytes((0, 1, 2, 5, 0) * 7)
        data = make_prop_attributes(
            (
                (
                    "Crate.SKIN",
                    (1, 2, 3, 4),
                    0xFFFFFFFF,
                    values,
                ),
            )
        )

        catalog = parse_prop_attributes(data)
        record = catalog.records[0]

        self.assertEqual(
            catalog.format_profile,
            PROP_ATTRIBUTE_FORMAT_PROFILE,
        )
        self.assertEqual(
            len(catalog.records),
            PROP_ATTRIBUTE_RECORD_COUNT,
        )
        self.assertEqual(record.index, 0)
        self.assertEqual(record.offset, 8)
        self.assertEqual(record.skin_name, "Crate.SKIN")
        self.assertEqual(record.extent_values, (1, 2, 3, 4))
        self.assertEqual(record.unassigned_value, 0xFFFFFFFF)
        self.assertEqual(record.unassigned_value_signed, -1)
        self.assertEqual((record.width, record.height), (5, 7))
        self.assertEqual(record.cell_count, 35)
        self.assertEqual(record.values, values)
        self.assertEqual(record.unique_values, (0, 1, 2, 5))
        self.assertEqual(
            record.value_counts,
            ((0, 14), (1, 7), (2, 7), (5, 7)),
        )
        self.assertEqual(len(record.values_sha256), 64)
        self.assertEqual(
            catalog.record_for_name("crate.skin"),
            record,
        )
        self.assertEqual(
            catalog.cell_count,
            35 + PROP_ATTRIBUTE_RECORD_COUNT - 1,
        )
        self.assertIs(catalog.source_bytes, data)

    def test_rejects_header_and_record_damage(self) -> None:
        data = bytearray(make_prop_attributes())
        struct.pack_into(">I", data, 0, 101)
        with self.assertRaisesRegex(N3FormatError, "unsupported BSATTR"):
            parse_prop_attributes(bytes(data))

        data = bytearray(make_prop_attributes())
        struct.pack_into(">I", data, 4, 358)
        with self.assertRaisesRegex(N3FormatError, "expected 359"):
            parse_prop_attributes(bytes(data))

        duplicate = make_prop_attributes(
            (
                ("Duplicate.SKIN", (0, 0, 0, 0), 0, b"\0"),
                ("duplicate.skin", (0, 0, 0, 0), 0, b"\0"),
            )
        )
        with self.assertRaisesRegex(N3FormatError, "duplicated"):
            parse_prop_attributes(duplicate)

        unsafe = make_prop_attributes(
            (("../Unsafe.SKIN", (0, 0, 0, 0), 0, b"\0"),)
        )
        with self.assertRaisesRegex(N3FormatError, "unsafe skin name"):
            parse_prop_attributes(unsafe)

        skin_name = "Crate.SKIN"
        data = bytearray(
            make_prop_attributes(
                ((skin_name, (1, 1, 1, 1), 0, bytes(9)),)
            )
        )
        fields_offset = 12 + len(skin_name)
        struct.pack_into(">I", data, fields_offset + 20, 4)
        with self.assertRaisesRegex(N3FormatError, "opposing extents"):
            parse_prop_attributes(bytes(data))

        data = bytearray(make_prop_attributes())
        first_name_size = struct.unpack_from(">I", data, 8)[0]
        first_values_offset = 12 + first_name_size + 28
        data[first_values_offset] = 3
        with self.assertRaisesRegex(N3FormatError, "unsupported grid values"):
            parse_prop_attributes(bytes(data))

        with self.assertRaisesRegex(N3FormatError, "truncated"):
            parse_prop_attributes(make_prop_attributes()[:-1])

        with self.assertRaisesRegex(N3FormatError, "trailing bytes"):
            parse_prop_attributes(make_prop_attributes() + b"\0")

    def test_loads_single_package_member(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "map_res.pak"
            path.write_bytes(
                make_pak(
                    (
                        (
                            "PROPATTR.BSATTR",
                            make_prop_attributes(),
                        ),
                    )
                )
            )

            packaged = load_packaged_prop_attributes(path)

        self.assertEqual(packaged.entry.name, "PROPATTR.BSATTR")
        self.assertEqual(
            len(packaged.catalog.records),
            PROP_ATTRIBUTE_RECORD_COUNT,
        )

    def test_rejects_missing_or_ambiguous_package_members(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            missing = root / "missing.pak"
            missing.write_bytes(make_pak())
            with self.assertRaisesRegex(N3FormatError, "no .BSATTR"):
                load_packaged_prop_attributes(missing)

            ambiguous = root / "ambiguous.pak"
            data = make_prop_attributes()
            ambiguous.write_bytes(
                make_pak(
                    (
                        ("A.BSATTR", data),
                        ("B.BSATTR", data),
                    )
                )
            )
            with self.assertRaisesRegex(N3FormatError, "ambiguous"):
                load_packaged_prop_attributes(ambiguous)


if __name__ == "__main__":
    unittest.main()
