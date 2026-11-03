from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest

from n3_blender.errors import N3FormatError
from n3_blender.forensics import inspect_binary, inspect_package_pair


class ForensicInspectionTests(unittest.TestCase):
    def test_summarizes_binary_without_exposing_printable_content(self) -> None:
        data = b"\0\0\0\x01test-path\0" + bytes(2034)
        summary = inspect_binary(data, kind="pak")

        self.assertEqual(summary.source_size, 2048)
        self.assertIn(2048, summary.alignment)
        self.assertEqual(summary.printable_run_count, 1)
        self.assertEqual(summary.max_printable_run, 9)
        self.assertEqual(summary.printable_runs[0].offset, 4)

    def test_rejects_empty_binary(self) -> None:
        with self.assertRaisesRegex(N3FormatError, "file is empty"):
            inspect_binary(b"", kind="pak")

    def test_reports_paired_package_header_relationship(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            resource = root / "map_res.pak"
            texture = root / "map_tex.pak"
            resource.write_bytes(
                struct.pack(">4I", 10, 1, 2, 3) + bytes(2032)
            )
            texture.write_bytes(
                struct.pack(">4I", 20, 1, 2, 3) + bytes(2032)
            )

            pair = inspect_package_pair(resource)

            self.assertEqual(pair.status, "paired")
            self.assertEqual(pair.role, "resource")
            self.assertEqual(pair.counterpart_name, "map_tex.pak")
            self.assertTrue(pair.both_2048_aligned)
            self.assertTrue(pair.shared_words_1_through_3)
            self.assertEqual(pair.source_word_0_be, 10)
            self.assertEqual(pair.counterpart_word_0_be, 20)


if __name__ == "__main__":
    unittest.main()
