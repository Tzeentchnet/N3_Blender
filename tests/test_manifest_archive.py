from __future__ import annotations

import copy
import io
from pathlib import Path
import stat
import struct
import tomllib
from types import SimpleNamespace
import unittest
from unittest import mock
import warnings
import zipfile

from tools import build_ci_archive, check_extension_archive, check_manifest
from tools.check_manifest import ContractError, ExtensionManifest


ROOT = Path(__file__).resolve().parent.parent
SYNTHETIC_MANIFEST = ExtensionManifest(
    "synthetic",
    "1.2.3",
    ("__init__.py", "docs/README.md"),
)
SYNTHETIC_FILES = {
    "blender_manifest.toml": b"synthetic manifest payload",
    "__init__.py": b"synthetic entry point",
    "docs/README.md": b"synthetic documentation",
}


def make_zip(entries: list[tuple[str | zipfile.ZipInfo, bytes]]) -> bytes:
    output = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
            for name, data in entries:
                archive.writestr(name, data)
    return output.getvalue()


def archive_entries() -> list[tuple[str | zipfile.ZipInfo, bytes]]:
    return list(SYNTHETIC_FILES.items())


def validate_bytes(data: bytes, source: dict[str, bytes] | None = None) -> int:
    if source is None:
        source = SYNTHETIC_FILES
    return check_extension_archive.validate_zip(
        io.BytesIO(data), SYNTHETIC_MANIFEST, source.__getitem__
    )


class ManifestContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = tomllib.loads((ROOT / "blender_manifest.toml").read_text(encoding="utf-8"))

    def test_real_manifest_has_all_required_regular_files_and_implicit_manifest(self) -> None:
        manifest = check_manifest.load_manifest(ROOT)
        self.assertEqual(manifest.identifier, "n3_asset_tools")
        self.assertEqual(manifest.version, self.data["version"])
        self.assertNotIn(check_manifest.MANIFEST_PATH, manifest.build_paths)
        self.assertEqual(manifest.archive_paths[0], check_manifest.MANIFEST_PATH)
        self.assertEqual(len(manifest.build_paths), 52)
        self.assertEqual(len(manifest.archive_paths), 53)
        self.assertIn("n3_blender/signal_capture.py", manifest.build_paths)
        self.assertIn("n3_blender/signals.py", manifest.build_paths)
        self.assertIn("n3_blender/attachment_preview.py", manifest.build_paths)
        self.assertIn("n3_blender/blender_attachment.py", manifest.build_paths)
        self.assertEqual(set(manifest.build_paths), set(check_manifest.REQUIRED_BUILD_PATHS))
        self.assertEqual(
            {f"n3_blender/{path.name}" for path in (ROOT / "n3_blender").glob("*.py")},
            {path for path in manifest.build_paths if path.startswith("n3_blender/")},
        )

    def test_shipped_evidence_docs_are_path_free_and_private_inputs_are_excluded(self) -> None:
        manifest = check_manifest.load_manifest(ROOT)
        documentation = {
            "docs/ATTACHMENT-EVIDENCE.md",
            "docs/DEVELOPMENT.md",
            "docs/FORMATS.md",
            "docs/RELEASE.md",
            "docs/ROADMAP.md",
            "docs/ROOT-MOTION.md",
            "docs/RUNTIME-ANIMATION.md",
            "docs/images/n3-character-animation.gif",
            "docs/images/n3-character-import.png",
            "docs/images/n3-character-rig.png",
            "docs/images/n3-inphyy-render.png",
            "docs/images/n3-level-import.png",
            "docs/images/n3-navigation-import.png",
            "docs/images/n3-prop-import.png",
        }
        self.assertEqual(
            {path for path in manifest.build_paths if path.startswith("docs/")},
            documentation,
        )
        text_paths = (
            path for path in manifest.archive_paths
            if path.endswith((".md", ".py", ".toml"))
        )
        for path in text_paths:
            with self.subTest(path=path):
                text = (ROOT / path).read_text(encoding="utf-8")
                self.assertNotRegex(
                    text,
                    r"(?<![A-Za-z0-9])(?:[A-Za-z]:[\\/]|/(?:Users|home|tmp|var/tmp)/)",
                )
                if path.endswith(".md"):
                    self.assertNotRegex(text, r"\\\\[A-Za-z0-9_.-]+[\\/]")
        for path in manifest.archive_paths:
            with self.subTest(path=path):
                self.assertFalse(
                    path.casefold().startswith(
                        ("private/", "docs/snapshots/", "tests/", "tools/", "dist/")
                    )
                )

    def test_rejects_missing_extra_and_implicit_manifest_paths(self) -> None:
        for mutation, message in (
            ("missing", "missing"),
            ("missing-signal", "missing"),
            ("missing-signal-capture", "missing"),
            ("missing-preview", "missing"),
            ("missing-preview-blender", "missing"),
            ("unexpected", "unexpected"),
            ("manifest", "implicit"),
            ("duplicate", "duplicate"),
            ("case", "case-colliding"),
            ("directory-case", "case-colliding"),
            ("file-directory", "file/directory"),
        ):
            with self.subTest(mutation=mutation):
                data = copy.deepcopy(self.data)
                paths = data["build"]["paths"]
                if mutation == "missing":
                    paths.remove("LICENSE")
                elif mutation == "missing-signal":
                    paths.remove("n3_blender/signals.py")
                elif mutation == "missing-signal-capture":
                    paths.remove("n3_blender/signal_capture.py")
                elif mutation == "missing-preview":
                    paths.remove("n3_blender/attachment_preview.py")
                elif mutation == "missing-preview-blender":
                    paths.remove("n3_blender/blender_attachment.py")
                elif mutation == "unexpected":
                    paths.append("tests/fixture.py")
                elif mutation == "manifest":
                    paths.append("blender_manifest.toml")
                elif mutation == "duplicate":
                    paths.append("README.md")
                elif mutation == "case":
                    paths.append("readme.md")
                elif mutation == "directory-case":
                    paths.append("Docs/other.md")
                else:
                    paths.append("README.md/child")
                with self.assertRaisesRegex(ContractError, message):
                    check_manifest.validate_manifest_data(data)

    def test_rejects_unsafe_paths(self) -> None:
        bad_paths = (
            "",
            "/absolute",
            "//server/share",
            "C:/absolute",
            "C:relative",
            r"folder\file",
            r"\\server\share",
            "../escape",
            "docs/../escape",
            "docs/./file",
            "docs//file",
            "docs/",
            ".",
            "docs/\x00file",
            "docs/\nfile",
            17,
        )
        for path in bad_paths:
            with self.subTest(path=path):
                data = copy.deepcopy(self.data)
                data["build"]["paths"].append(path)
                with self.assertRaises(ContractError):
                    check_manifest.validate_manifest_data(data)

    def test_rejects_nonliteral_build_and_implicit_wheels(self) -> None:
        mutations = (
            {"paths_exclude_pattern": ["tests/"]},
            {"paths": []},
            {"paths": "n3_blender/*.py"},
            {"paths": list(self.data["build"]["paths"]), "generated": {}},
        )
        for build in mutations:
            with self.subTest(build=build):
                data = copy.deepcopy(self.data)
                data["build"] = build
                with self.assertRaises(ContractError):
                    check_manifest.validate_manifest_data(data)
        for key in ("wheels", "platforms"):
            with self.subTest(implicit=key):
                data = copy.deepcopy(self.data)
                data[key] = []
                with self.assertRaisesRegex(ContractError, "implicit"):
                    check_manifest.validate_manifest_data(data)

    def test_rejects_invalid_project_metadata(self) -> None:
        for key, value in (
            ("id", "other"),
            ("schema_version", "2.0.0"),
            ("type", "theme"),
            ("blender_version_min", "5.1.0"),
            ("version", "01.2.3"),
            ("version", "1.2"),
            ("license", ["SPDX:MIT"]),
            ("name", ""),
            ("tags", []),
            ("permissions", {"files": ""}),
            ("permissions", {"files": "Read selected files", "network": "Unexpected"}),
        ):
            with self.subTest(key=key, value=value):
                data = copy.deepcopy(self.data)
                data[key] = value
                with self.assertRaises(ContractError):
                    check_manifest.validate_manifest_data(data)

    def test_rejects_missing_file_and_nonregular_source(self) -> None:
        with self.assertRaisesRegex(ContractError, "missing or inaccessible"):
            check_manifest.checked_source_file(ROOT, "docs/does-not-exist-contract.md")
        with self.assertRaisesRegex(ContractError, "not a regular file"):
            check_manifest.checked_source_file(ROOT, "docs")

    def test_rejects_symlink_or_reparse_point_in_source_and_parent(self) -> None:
        original_lstat = Path.lstat
        for relative, link_at, file_attributes in (
            ("n3_blender/animation.py", ROOT.parent, 0),
            ("n3_blender/animation.py", ROOT / "n3_blender", 0),
            ("n3_blender/animation.py", ROOT / "n3_blender" / "animation.py", 0),
            ("n3_blender/animation.py", ROOT / "n3_blender", 0x400),
        ):
            with self.subTest(link_at=link_at, file_attributes=file_attributes):
                def fake_lstat(path: Path) -> object:
                    if path == link_at:
                        mode = stat.S_IFDIR if file_attributes else stat.S_IFLNK
                        return SimpleNamespace(st_mode=mode | 0o777, st_file_attributes=file_attributes)
                    return original_lstat(path)

                with mock.patch.object(Path, "lstat", fake_lstat):
                    with self.assertRaisesRegex(ContractError, "symlink or reparse"):
                        check_manifest.checked_source_file(ROOT, relative)

    def test_rejects_invalid_toml_and_incomplete_license(self) -> None:
        with mock.patch.object(check_manifest, "read_source_bytes", return_value=b"not = ["):
            with self.assertRaisesRegex(ContractError, "invalid manifest TOML"):
                check_manifest.load_manifest(ROOT)
        actual_read = check_manifest.read_source_bytes

        def fake_read(root: Path, path: str) -> bytes:
            return b"incomplete" if path == "LICENSE" else actual_read(root, path)

        with mock.patch.object(check_manifest, "read_source_bytes", side_effect=fake_read):
            with self.assertRaisesRegex(ContractError, "LICENSE is missing"):
                check_manifest.load_manifest(ROOT)


class ArchiveContractTests(unittest.TestCase):
    def test_valid_candidate_is_deterministic_and_matches_synthetic_source(self) -> None:
        outputs = []
        for _ in range(2):
            destination = io.BytesIO()
            build_ci_archive.write_candidate(
                destination, SYNTHETIC_MANIFEST, SYNTHETIC_FILES.__getitem__
            )
            outputs.append(destination.getvalue())
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(validate_bytes(outputs[0]), len(SYNTHETIC_FILES))
        with zipfile.ZipFile(io.BytesIO(outputs[0])) as archive:
            self.assertEqual(archive.namelist(), list(SYNTHETIC_MANIFEST.archive_paths))

    def test_rejects_missing_and_unexpected_members(self) -> None:
        missing = archive_entries()[1:]
        extra = archive_entries() + [("tests/private.bin", b"private")]
        for entries, message in ((missing, "missing"), (extra, "unexpected")):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ContractError, message):
                    validate_bytes(make_zip(entries))

    def test_rejects_duplicate_case_and_file_directory_collisions(self) -> None:
        extras = (
            ("__init__.py", "duplicate"),
            ("__INIT__.py", "case-colliding"),
            ("Docs/another.md", "case-colliding"),
            ("__init__.py/child", "file/directory"),
        )
        for name, message in extras:
            with self.subTest(name=name):
                with self.assertRaisesRegex(ContractError, message):
                    validate_bytes(make_zip(archive_entries() + [(name, b"extra")]))

    def test_rejects_unsafe_member_paths(self) -> None:
        names = (
            "/absolute", "//server/share", "C:/absolute", "C:relative",
            "../escape", "docs/../escape", "docs/./file", "docs//file",
            "folder/", "docs/\nfile",
        )
        for name in names:
            with self.subTest(name=name):
                with self.assertRaises(ContractError):
                    validate_bytes(make_zip(archive_entries() + [(name, b"extra")]))

    def test_rejects_raw_backslash_and_nul_before_zipfile_normalizes_them(self) -> None:
        for placeholder, raw_name in (
            (b"bad/path", b"bad\\path"),
            (b"bad_path", b"bad\x00path"),
        ):
            with self.subTest(raw_name=raw_name):
                data = make_zip(archive_entries() + [(placeholder.decode(), b"extra")])
                self.assertEqual(data.count(placeholder), 2)
                data = data.replace(placeholder, raw_name)
                with self.assertRaisesRegex(ContractError, "unsafe"):
                    validate_bytes(data)

    def test_rejects_symlink_reparse_directory_and_other_nonregular_members(self) -> None:
        for label, attributes, system in (
            ("unix symlink", (stat.S_IFLNK | 0o777) << 16, 3),
            ("reparse", 0x400, 0),
            ("fifo", (stat.S_IFIFO | 0o600) << 16, 3),
            ("directory attribute", 0x10, 0),
        ):
            with self.subTest(label=label):
                info = zipfile.ZipInfo("blender_manifest.toml")
                info.create_system = system
                info.external_attr = attributes
                entries = [(info, SYNTHETIC_FILES["blender_manifest.toml"])] + archive_entries()[1:]
                with self.assertRaises(ContractError):
                    validate_bytes(make_zip(entries))

    def test_rejects_encrypted_flags(self) -> None:
        for flag in (0x0001, 0x0040, 0x2000):
            for central_flag in (False, True):
                with self.subTest(flag=flag, central_flag=central_flag):
                    data = bytearray(make_zip(archive_entries()))
                    local = data.index(b"PK\x03\x04")
                    central = data.index(b"PK\x01\x02")
                    struct.pack_into("<H", data, local + 6, struct.unpack_from("<H", data, local + 6)[0] | flag)
                    if central_flag:
                        struct.pack_into("<H", data, central + 8, struct.unpack_from("<H", data, central + 8)[0] | flag)
                    with self.assertRaisesRegex(ContractError, "encrypted"):
                        validate_bytes(bytes(data))

    def test_rejects_inconsistent_local_header_crc_flags_and_sizes(self) -> None:
        for offset, size, mask in ((6, 2, 0x800), (8, 2, 1), (14, 4, 1), (18, 4, 1), (22, 4, 1)):
            with self.subTest(offset=offset):
                data = bytearray(make_zip(archive_entries()))
                local = data.index(b"PK\x03\x04")
                fmt = "<H" if size == 2 else "<I"
                struct.pack_into(fmt, data, local + offset, struct.unpack_from(fmt, data, local + offset)[0] ^ mask)
                with self.assertRaisesRegex(ContractError, "local ZIP header"):
                    validate_bytes(bytes(data))

    def test_rejects_extra_fields_comments_and_trailing_or_leading_payload(self) -> None:
        for kind in ("extra", "member-comment", "archive-comment", "trailing", "leading", "gap"):
            with self.subTest(kind=kind):
                info = zipfile.ZipInfo("blender_manifest.toml")
                if kind == "extra":
                    info.extra = struct.pack("<HH2s", 0xCAFE, 2, b"xx")
                elif kind == "member-comment":
                    info.comment = b"private"
                destination = io.BytesIO()
                with zipfile.ZipFile(destination, "w") as archive:
                    archive.writestr(info, SYNTHETIC_FILES["blender_manifest.toml"])
                    if kind == "gap":
                        destination.write(b"unlisted payload")
                        archive.start_dir = destination.tell()
                    for name, content in archive_entries()[1:]:
                        archive.writestr(name, content)
                    if kind == "archive-comment":
                        archive.comment = b"private"
                data = destination.getvalue()
                if kind == "trailing":
                    data += b"private"
                elif kind == "leading":
                    data = b"private" + data
                with self.assertRaises(ContractError):
                    validate_bytes(data)

    def test_validates_streaming_data_descriptor_and_its_crc(self) -> None:
        class NonSeekableBuffer(io.BytesIO):
            def seek(self, offset: int, whence: int = 0) -> int:
                raise io.UnsupportedOperation("non-seekable synthetic stream")

        destination = NonSeekableBuffer()
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, content in archive_entries():
                archive.writestr(name, content)
        data = destination.getvalue()
        self.assertEqual(validate_bytes(data), len(SYNTHETIC_FILES))
        damaged = bytearray(data)
        descriptor = damaged.index(b"PK\x07\x08")
        damaged[descriptor + 4] ^= 0x01
        with self.assertRaisesRegex(ContractError, "data descriptor"):
            validate_bytes(bytes(damaged))

    def test_rejects_crc_failure(self) -> None:
        data = bytearray(make_zip(archive_entries()))
        offset = data.index(SYNTHETIC_FILES["blender_manifest.toml"])
        data[offset] ^= 0x01
        with self.assertRaisesRegex(ContractError, "CRC failed"):
            validate_bytes(bytes(data))

    def test_rejects_equal_length_and_size_source_mismatch(self) -> None:
        archived = make_zip(archive_entries())
        for replacement in (b"X" * len(SYNTHETIC_FILES["__init__.py"]), b"short"):
            with self.subTest(replacement=replacement):
                source = dict(SYNTHETIC_FILES)
                source["__init__.py"] = replacement
                with self.assertRaisesRegex(ContractError, "byte mismatch"):
                    validate_bytes(archived, source)

    def test_rejects_invalid_zip_and_archive_symlink(self) -> None:
        with self.assertRaisesRegex(ContractError, "invalid or unreadable"):
            validate_bytes(b"not a zip")
        fake_stat = SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_file_attributes=0)
        archive_path = ROOT / "dist" / "fake.zip"
        original_lstat = Path.lstat

        def fake_lstat(path: Path) -> object:
            return fake_stat if path == archive_path else original_lstat(path)

        with mock.patch.object(Path, "lstat", fake_lstat):
            with self.assertRaisesRegex(ContractError, "not a symlink"):
                check_extension_archive.check_archive(archive_path, ROOT)

    def test_ci_builder_refuses_to_replace_an_existing_candidate(self) -> None:
        with (
            mock.patch.object(build_ci_archive, "load_manifest", return_value=SYNTHETIC_MANIFEST),
            mock.patch.object(Path, "open", side_effect=FileExistsError("already exists")),
        ):
            with self.assertRaisesRegex(ContractError, "refusing to overwrite"):
                build_ci_archive.build_candidate(ROOT)


if __name__ == "__main__":
    unittest.main()
