from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest import mock

from n3_blender.dependencies import list_dependency_files, resolve_dependency


class DependencyTests(unittest.TestCase):
    def test_resolves_texture_extension_mapping(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "data"
            folder = root / "Prop"
            folder.mkdir(parents=True)
            source = folder / "test.skin"
            source.write_bytes(b"")
            texture = folder / "Texture.36t"
            texture.write_bytes(b"")

            resolution = resolve_dependency(
                source,
                "texture.dds",
                replacement_suffix=".36t",
            )

            self.assertEqual(resolution.status, "resolved")
            self.assertEqual(resolution.candidates, (texture,))

    def test_reports_ambiguous_basename_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "data"
            source_folder = root / "Source"
            source_folder.mkdir(parents=True)
            source = source_folder / "test.skin"
            source.write_bytes(b"")
            for folder_name in ("A", "B"):
                folder = root / folder_name
                folder.mkdir()
                (folder / "shared.bm").write_bytes(b"")

            resolution = resolve_dependency(source, "shared.bm")

            self.assertEqual(resolution.status, "ambiguous")
            self.assertEqual(len(resolution.candidates), 2)

    def test_reuses_one_file_listing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "data"
            folder.mkdir()
            source = folder / "test.skin"
            source.write_bytes(b"")
            model = folder / "shared.bm"
            model.write_bytes(b"")
            files = list_dependency_files(source)

            with mock.patch.object(
                Path, "rglob", side_effect=AssertionError("rescanned")
            ):
                resolution = resolve_dependency(
                    source, "shared.bm", files=files
                )

            self.assertEqual(resolution.candidates, (model,))

    def test_rejects_unsafe_reference(self) -> None:
        resolution = resolve_dependency(
            Path("data") / "test.skin",
            "../test.bm",
        )
        self.assertEqual(resolution.status, "unsafe")


if __name__ == "__main__":
    unittest.main()
