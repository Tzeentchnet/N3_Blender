from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import copy
import hashlib
import io
import json
from pathlib import Path
import unittest
from unittest import mock

from tools import check_consistency as checks


ROOT = Path(__file__).resolve().parent.parent


class MemoryTree(checks.FileTree):
    """A synthetic checkout; tests never write files or depend on the recomp."""

    def __init__(self, name: str, files: dict[str, str]):
        self.root = (ROOT / "tests" / name).resolve()
        self.files = {self.path(name): value for name, value in files.items()}

    def path(self, name: str) -> Path:
        return (self.root / name).resolve()

    def read(self, path: Path) -> str:
        try:
            return self.files[path.resolve()]
        except KeyError as error:
            raise checks.ConsistencyError(f"cannot read {path}") from error

    def is_file(self, path: Path) -> bool:
        return path.resolve() in self.files

    def is_dir(self, path: Path) -> bool:
        return any(path.resolve() in item.parents for item in self.files)

    def resolve(self, path: Path) -> Path:
        path = path.resolve()
        return next((item for item in self.files if str(item).casefold() == str(path).casefold()), path)

    def markdown_files(self) -> list[Path]:
        docs = self.path("docs")
        return sorted(
            path for path in self.files
            if path.suffix.lower() in {".md", ".markdown"}
            and (path.parent == self.root or docs in path.parents)
        )

    def python_files(self) -> list[Path]:
        package = self.path("n3_blender")
        return sorted(path for path in self.files if path.suffix == ".py" and package in path.parents)

    def put(self, name: str, value: str) -> None:
        self.files[self.path(name)] = value


def synthetic_schema() -> dict:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Synthetic café",
        "type": "object",
        "additionalProperties": False,
        "required": ["schemaVersion", "modId", "target", "producer", "exports"],
        "properties": {
            "schemaVersion": {"const": 1},
            "modId": {"type": "string"},
            "target": {"type": "object"},
            "producer": {"type": "object"},
            "exports": {"type": "array"},
        },
    }


def schema_digest(schema: dict) -> str:
    canonical = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def synthetic_marker(schema: dict) -> dict:
    return {
        "marker_version": 1,
        "addon_version": "1.2.3",
        "blender_minimum": "5.2.0",
        "read_only": True,
        "import_operator_count": len(checks.IMPORT_OPERATORS),
        "import_operators": list(checks.IMPORT_OPERATORS),
        "package_members": "in-memory",
        "redistributable_fixtures": "synthetic",
        "exporter": False,
        "native_writer": False,
        "recomp_receipt_consumer": False,
        "receipt_schema_version": 1,
        "receipt_schema_sha256": schema_digest(schema),
        "visual_gates_passed": False,
        "runtime_gates_passed": False,
    }


def marker_comment(marker: dict) -> str:
    return f"<!-- n3-blender-baseline\n{json.dumps(marker, indent=2)}\n-->\n"


def operator_table() -> str:
    lines = ["| Read-only import | Operator |", "| --- | --- |"]
    lines.extend(f"| Synthetic {index} | `{operator}` |" for index, operator in enumerate(checks.IMPORT_OPERATORS))
    return "\n".join(lines) + "\n"


def registration_source() -> str:
    classes = [f"N3_OT_import_{index}" for index in range(len(checks.IMPORT_OPERATORS))]
    source = ["import bpy", ""]
    for name, operator in zip(classes, checks.IMPORT_OPERATORS):
        source.extend((f"class {name}(bpy.types.Operator):", f"    bl_idname = {operator!r}", ""))
    source.extend(("def _import_menu(self, context):",))
    source.extend(f"    self.layout.operator({name}.bl_idname, text='Synthetic')" for name in classes)
    source.extend(("", "_CLASSES = ("))
    source.extend(f"    {name}," for name in classes)
    source.extend(
        (
            ")",
            "",
            "def register():",
            "    for cls in _CLASSES:",
            "        bpy.utils.register_class(cls)",
            "    bpy.types.TOPBAR_MT_file_import.append(_import_menu)",
            "",
            "def unregister():",
            "    bpy.types.TOPBAR_MT_file_import.remove(_import_menu)",
            "    for cls in reversed(_CLASSES):",
            "        bpy.utils.unregister_class(cls)",
            "",
        )
    )
    return "\n".join(source)


def synthetic_trees() -> tuple[MemoryTree, MemoryTree, dict]:
    schema = synthetic_schema()
    marker = synthetic_marker(schema)
    readme = (
        "# Synthetic add-on\n\n"
        "## Historical read-only baseline\n\n"
        "The shared 1.2.3 baseline is historical.\n\n"
        + marker_comment(marker)
        + "\n"
        + operator_table()
        + "\n## Current read-only research status\n\n"
        "[Guide](docs/guide.md#sample-heading)\n\n"
        "## Export boundary\n\n"
        "No export operator is registered, and no native N3 writer is implemented. "
        "The current recomp stager deliberately does not consume that optional receipt.\n\n"
        "## Install and release policy\n\n"
        "Version `1.2.4` is an ungated candidate.\n"
    )
    entrypoint = (
        "def register():\n"
        "    from .n3_blender.registration import register as register_addon\n"
        "    register_addon()\n\n"
        "def unregister():\n"
        "    from .n3_blender.registration import unregister as unregister_addon\n"
        "    unregister_addon()\n"
    )
    addon = MemoryTree(
        "_virtual_addon",
        {
            "README.md": readme,
            "blender_manifest.toml": (
                'version = "1.2.4"\nblender_version_min = "5.2.0"\n'
                '[build]\npaths = ["README.md", "docs/guide.md", "docs/RELEASE.md"]\n'
            ),
            "__init__.py": entrypoint,
            "n3_blender/registration.py": registration_source(),
            "docs/guide.md": "# Sample heading\n",
            "docs/RELEASE.md": "The source version `1.2.4` is an ungated candidate.\n",
        },
    )
    recomp = MemoryTree(
        "_virtual_recomp",
        {
            "docs/BLENDER-MODDING.md": (
                "## Status and selected scope\n\n"
                + marker_comment(marker)
                + "\n"
                + operator_table()
            ),
            checks.SCHEMA_PATH: json.dumps(schema),
        },
    )
    return addon, recomp, schema


class MarkdownLinkTests(unittest.TestCase):
    def tree(self, source: str) -> MemoryTree:
        return MemoryTree(
            "_virtual_markdown",
            {
                "README.md": source,
                "docs/target file.md": (
                    "# Document\n\n"
                    "## Duplicate\n\n"
                    "## Duplicate\n\n"
                    "## Duplicate-1\n\n"
                    "## Duplicate\n\n"
                    "## Heading *with* `code` & Café!\n\n"
                    "Setext title\n------------\n\n"
                    "> ## Quoted heading\n\n"
                    "- ### List heading\n\n"
                    '<a id="custom-id"></a>\n'
                    '<a name="legacy-anchor"></a>\n<div name="not-an-anchor" data-id="not-an-id"></div>\n'
                    '```\n# Invisible heading\n<a id="invisible"></a>\n```\n'
                    '<pre>\n# Invisible HTML heading\n<a id="html-invisible"></a>\n</pre>\n'
                    '`<a id="inline-invisible">`\n'
                ),
                "images/snap(1).png": "synthetic image",
            },
        )

    def check(self, source: str) -> None:
        tree = self.tree(source)
        checks.check_markdown(tree, [tree.path("README.md")])

    def test_inline_reference_image_fragments_and_visible_headings(self) -> None:
        self.check(
            "[heading](<docs/target file.md#heading-with-code--caf%C3%A9> \"title\")\n"
            "[duplicate](docs/target%20file.md#duplicate-1)\n"
            "[collision](docs/target%20file.md#duplicate-2)\n"
            "[setext](docs/target%20file.md#setext-title)\n"
            "[explicit](docs/target%20file.md#custom-id)\n"
            "[legacy](docs/target%20file.md#legacy-anchor)\n"
            "[quote](docs/target%20file.md#quoted-heading)\n"
            "[list](docs/target%20file.md#list-heading)\n"
            "[ref][DOC] ![image][pic] [doc] [pic][]\n"
            "[![nested](images/snap(1).png)](docs/target%20file.md#document)\n\n"
            "[doc]: <docs/target file.md#duplicate> \"title\"\n"
            "[pic]: images/snap(1).png\n"
        )

    def test_ignores_external_urls_comments_and_code_blocks(self) -> None:
        self.check(
            "[http](https://example.invalid/missing.md#bad)\n"
            "[mail](mailto:nobody@example.invalid)\n"
            "[network](//example.invalid/nope)\n"
            "`[inline](missing-inline.md)`\n"
            "``[more](missing-inline-2.md)``\n"
            "<!-- [comment](missing-comment.md) -->\n"
            "```md\n[code](missing-fenced.md)\n```\n"
            "~~~\n![bad](missing-tilde.png)\n~~~\n"
            "<pre>[bad](missing-html.md)</pre>\n"
            "<code>![bad](missing-inline-html.png)</code>\n"
            '<span data-note="[bad](missing-attribute.md)">visible text</span>\n'
            "    [indented](missing-indented.md)\n\n"
            "> ```md\n> [quoted](missing-quoted.md)\n> ```\n\n"
            "- list item\n  ```md\n  [nested](missing-nested.md)\n  ```\n"
            "  [real continuation](<docs/target file.md#document>)\n"
        )

    def test_literal_comment_opener_in_inline_code_does_not_hide_later_links(self) -> None:
        with self.assertRaisesRegex(checks.ConsistencyError, "missing local link target"):
            self.check("`<!--` then [missing](missing-after-code.md)\n")

    def test_reports_broken_local_links_fragments_and_references(self) -> None:
        cases = (
            ("[bad](missing.md)\n", "missing local link target"),
            ("![bad](missing.png)\n", "missing local link target"),
            ("[bad](<docs/target file.md#missing>)\n", "missing fragment"),
            ("[bad](<docs/Target file.md>)\n", "incorrect case"),
            ("[bad](<docs/target file.md#invisible-heading>)\n", "missing fragment"),
            ("[bad](<docs/target file.md#html-invisible>)\n", "missing fragment"),
            ("[bad](<docs/target file.md#invisible-html-heading>)\n", "missing fragment"),
            ("[bad](<docs/target file.md#inline-invisible>)\n", "missing fragment"),
            ("[bad](<docs/target file.md#not-an-anchor>)\n", "missing fragment"),
            ("[bad](<docs/target file.md#not-an-id>)\n", "missing fragment"),
            ("[bad][undefined]\n", "undefined reference"),
            ("![bad][picture]\n[picture]: missing.png\n", "missing local link target"),
            ("[bad](../outside.md)\n", "escapes repository"),
            ("[bad](C:%5Coutside.md)\n", "absolute local file link"),
            ("[bad](file:///outside.md)\n", "absolute local file link"),
            ("[bad](missing.md\n", "malformed inline link"),
        )
        for source, message in cases:
            with self.subTest(source=source), self.assertRaisesRegex(checks.ConsistencyError, message):
                self.check(source)

    def test_neighboring_links_are_not_misread_as_a_reference(self) -> None:
        self.check(
            "[ordinary bracket text]\n"
            "[real](<docs/target file.md#document>)\n"
        )

    def test_reference_definition_in_multiline_inline_code_is_ignored(self) -> None:
        self.check(
            "``inline code\n"
            "[fake]: missing.md\n"
            "still code``\n"
            "[real](<docs/target file.md#document>)\n"
        )


class BaselineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.addon, self.recomp, self.schema = synthetic_trees()

    def test_standalone_and_cross_repository_success(self) -> None:
        checks.check_repository(self.addon)
        checks.check_repository(self.addon, self.recomp)
        stdout = io.StringIO()
        with mock.patch.object(checks, "FileTree", return_value=self.addon), redirect_stdout(stdout):
            self.assertEqual(checks.main(["--root", str(self.addon.root)]), 0)
        self.assertIn("not checked", stdout.getvalue())

    def test_explicit_missing_recomp_fails_instead_of_skipping_parity(self) -> None:
        missing = MemoryTree("_missing_recomp", {})
        stderr = io.StringIO()
        with mock.patch.object(checks, "FileTree", side_effect=[self.addon, missing]), redirect_stderr(stderr):
            result = checks.main(["--root", str(self.addon.root), "--recomp-root", str(missing.root)])
        self.assertEqual(result, 1)
        self.assertIn("cannot read", stderr.getvalue())

    def test_manifest_current_version_and_blender_minimum_are_checked(self) -> None:
        original = self.addon.read(self.addon.path("blender_manifest.toml"))
        for changed, expected in (
            (original.replace("1.2.4", "1.2.5"), "current candidate version"),
            (original.replace("5.2.0", "5.3.0"), "minimum Blender version"),
            (original.replace("1.2.4", "invalid"), "version must be"),
            (original.replace("1.2.4", "1.2.2"), "current candidate version"),
        ):
            with self.subTest(changed=changed):
                self.addon.put("blender_manifest.toml", changed)
                with self.assertRaisesRegex(checks.ConsistencyError, expected):
                    checks.check_repository(self.addon)

    def test_historical_baseline_cannot_be_newer_than_manifest(self) -> None:
        manifest = self.addon.read(self.addon.path("blender_manifest.toml")).replace("1.2.4", "1.2.2")
        readme = self.addon.read(self.addon.path("README.md")).replace("Version `1.2.4`", "Version `1.2.2`")
        self.addon.put("blender_manifest.toml", manifest)
        self.addon.put("README.md", readme)
        with self.assertRaisesRegex(checks.ConsistencyError, "baseline cannot be newer"):
            checks.check_repository(self.addon)

    def test_release_document_must_describe_the_current_candidate(self) -> None:
        self.addon.put("docs/RELEASE.md", "The source version `1.2.3` is an ungated candidate.\n")
        with self.assertRaisesRegex(checks.ConsistencyError, "RELEASE.md: current candidate version"):
            checks.check_repository(self.addon)

    def test_shipped_links_must_point_to_shipped_files(self) -> None:
        manifest = self.addon.read(self.addon.path("blender_manifest.toml"))
        self.addon.put("blender_manifest.toml", manifest.replace('"docs/guide.md", ', ""))
        with self.assertRaisesRegex(checks.ConsistencyError, "shipped documentation links"):
            checks.check_repository(self.addon)

    def test_shipped_directory_links_require_shipped_members(self) -> None:
        self.addon.put("docs/source-only/notes.md", "# Source only\n")
        readme = self.addon.read(self.addon.path("README.md"))
        self.addon.put("README.md", readme + "\n[Source only](docs/source-only)\n")
        with self.assertRaisesRegex(checks.ConsistencyError, "shipped documentation links"):
            checks.check_repository(self.addon)

    def test_shipped_link_to_implicit_manifest_is_valid(self) -> None:
        readme = self.addon.read(self.addon.path("README.md"))
        self.addon.put("README.md", readme + "\n[Manifest](blender_manifest.toml)\n")
        checks.check_repository(self.addon)

    def test_empty_or_unsafe_shipped_paths_are_rejected(self) -> None:
        manifest = self.addon.read(self.addon.path("blender_manifest.toml"))
        for paths in ("[]", '["../outside.md"]', '["C:/outside.md"]'):
            with self.subTest(paths=paths):
                self.addon.put(
                    "blender_manifest.toml",
                    manifest.replace(
                        '["README.md", "docs/guide.md", "docs/RELEASE.md"]',
                        paths,
                    ),
                )
                with self.assertRaisesRegex(checks.ConsistencyError, "invalid build.paths"):
                    checks.check_repository(self.addon)

    def test_uppercase_markdown_extensions_are_scanned(self) -> None:
        self.addon.put("docs/EXTRA.MD", "[missing](absent.md)\n")
        with self.assertRaisesRegex(checks.ConsistencyError, "missing local link target"):
            checks.check_repository(self.addon)

    def test_read_only_no_writer_and_receipt_claims_cannot_drift(self) -> None:
        original = self.addon.read(self.addon.path("README.md"))
        for old, new, message in (
            ("Current read-only research status", "Current writing status", "missing section"),
            ("No export operator is registered", "An export operator is registered", "no-export"),
            ("no native N3 writer is implemented", "a native N3 writer is implemented", "no-native-writer"),
            ("does not consume that optional receipt", "consumes that optional receipt", "non-consumption"),
        ):
            with self.subTest(claim=old):
                self.addon.put("README.md", original.replace(old, new))
                with self.assertRaisesRegex(checks.ConsistencyError, message):
                    checks.check_repository(self.addon)

    def test_conflicting_or_code_only_claims_are_rejected(self) -> None:
        original = self.addon.read(self.addon.path("README.md"))
        changes = (
            original.replace(
                "No export operator is registered",
                "An export operator is registered\n\n```\nNo export operator is registered\n```",
            ),
            original.replace(
                "No export operator is registered,",
                "No export operator is registered. An export operator is registered,",
            ),
            original.replace(
                "does not consume that optional receipt.",
                "does not consume that optional receipt. The stager consumes the receipt.",
            ),
        )
        for changed in changes:
            with self.subTest(changed=changed[-400:]):
                self.addon.put("README.md", changed)
                with self.assertRaises(checks.ConsistencyError):
                    checks.check_repository(self.addon)

    def test_operator_table_missing_extra_and_duplicate_rows_fail(self) -> None:
        original = self.addon.read(self.addon.path("README.md"))
        row = "| Synthetic 0 | `import_scene.n3_bm` |\n"
        for changed in (
            original.replace(row, ""),
            original.replace(row, row + row),
            original.replace(row, row + "| Extra | `export_scene.n3` |\n"),
        ):
            with self.subTest(changed=changed[-100:]):
                self.addon.put("README.md", changed)
                with self.assertRaisesRegex(checks.ConsistencyError, "operator table"):
                    checks.check_repository(self.addon)

    def test_malformed_and_non_boolean_marker_fields_fail(self) -> None:
        text = self.addon.read(self.addon.path("README.md"))
        marker = marker_comment(synthetic_marker(self.schema))
        cases = (
            text.replace(marker, ""),
            text + marker,
            text.replace(marker, "<!-- n3-blender-baseline\n{ broken json }\n-->\n"),
            text.replace(marker, "<!-- n3-blender-baseline\n{}"),
            text.replace('"marker_version": 1,', '"marker_version": 1, "marker_version": 1,'),
            text.replace('"recomp_receipt_consumer": false', '"recomp_receipt_consumer": 0'),
            text.replace('"receipt_schema_version": 1', '"receipt_schema_version": true'),
            text.replace('"native_writer": false', '"native_writer": true'),
            text.replace('"marker_version": 1,', '"marker_version": 1, "extra": 1,'),
            text.replace(schema_digest(self.schema), "bad"),
        )
        for changed in cases:
            with self.subTest(changed=changed[:100]):
                with self.assertRaises(checks.ConsistencyError):
                    checks.parse_marker(changed, "synthetic README")

    def test_exact_cross_repository_marker_parity(self) -> None:
        path = self.recomp.path("docs/BLENDER-MODDING.md")
        self.recomp.put("docs/BLENDER-MODDING.md", self.recomp.read(path).replace('"addon_version": "1.2.3"', '"addon_version": "1.2.2"'))
        with self.assertRaisesRegex(checks.ConsistencyError, "marker mismatch: addon_version"):
            checks.check_repository(self.addon, self.recomp)

    def test_authoritative_schema_version_shape_and_fingerprint_are_checked(self) -> None:
        changes = (
            (lambda value: value["properties"]["schemaVersion"].update(const=2), "schemaVersion 1"),
            (lambda value: value["properties"]["schemaVersion"].update(const=True), "schemaVersion 1"),
            (lambda value: value["required"].remove("schemaVersion"), "schemaVersion 1"),
            (lambda value: value["required"].append({}), "schemaVersion 1"),
            (lambda value: value.update(description="semantic schema drift"), "fingerprint mismatch"),
        )
        for change, message in changes:
            with self.subTest(message=message):
                schema = copy.deepcopy(self.schema)
                change(schema)
                self.recomp.put(checks.SCHEMA_PATH, json.dumps(schema))
                with self.assertRaisesRegex(checks.ConsistencyError, message):
                    checks.check_repository(self.addon, self.recomp)
        self.recomp.put(checks.SCHEMA_PATH, json.dumps(self.schema, indent=4))
        checks.check_repository(self.addon, self.recomp)
        self.recomp.put(checks.SCHEMA_PATH, '{"type":"object","type":"array"}')
        with self.assertRaisesRegex(checks.ConsistencyError, "duplicate JSON key"):
            checks.check_repository(self.addon, self.recomp)


class RegistrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.addon, _, _ = synthetic_trees()
        self.path = "n3_blender/registration.py"
        self.source = self.addon.read(self.addon.path(self.path))

    def assert_rejected(self, source: str, message: str) -> None:
        self.addon.put(self.path, source)
        with self.assertRaisesRegex(checks.ConsistencyError, message):
            checks.check_registration(self.addon)

    def test_exact_operator_ids_and_static_menu_are_accepted(self) -> None:
        checks.check_registration(self.addon)

    def test_operator_and_menu_drift_are_detected(self) -> None:
        mutations = (
            (self.source.replace("import_scene.n3_bm", "import_scene.n3_wrong"), "exact nine"),
            (self.source.replace("    N3_OT_import_0,\n", ""), "exact nine"),
            (self.source.replace("    N3_OT_import_0,\n", "    N3_OT_import_0,\n    N3_OT_import_0,\n"), "duplicate registered"),
            (self.source.replace("self.layout.operator(N3_OT_import_1.bl_idname", "self.layout.operator(N3_OT_import_0.bl_idname"), "exactly once"),
            (self.source.replace("self.layout.operator(N3_OT_import_1.bl_idname", "self.layout.operator('import_scene.n3_wrong'"), "exactly once"),
            (self.source.replace("self.layout.operator(N3_OT_import_0.bl_idname", "self.layout.operator(getattr(N3_OT_import_0, 'bl_idname')"), "unsupported dynamic"),
        )
        for changed, message in mutations:
            with self.subTest(message=message):
                self.assert_rejected(changed, message)

    def test_export_operator_and_export_menu_are_rejected(self) -> None:
        export = "\nclass N3_OT_export(bpy.types.Operator):\n    bl_idname = 'export_scene.n3'\n"
        with_class = self.source.replace("def _import_menu", export + "\ndef _import_menu")
        registered = with_class.replace("    N3_OT_import_0,\n", "    N3_OT_import_0,\n    N3_OT_export,\n")
        self.assert_rejected(registered, "registered export operators")
        extra_call = with_class.replace(
            "    bpy.types.TOPBAR_MT_file_import.append(_import_menu)",
            "    bpy.utils.register_class(N3_OT_export)\n    bpy.types.TOPBAR_MT_file_import.append(_import_menu)",
        )
        self.assert_rejected(extra_call, "registered export operators")
        export_menu = self.source.replace(
            "    bpy.types.TOPBAR_MT_file_import.append(_import_menu)",
            "    bpy.types.TOPBAR_MT_file_import.append(_import_menu)\n"
            "    bpy.types.TOPBAR_MT_file_export.append(_import_menu)",
        )
        self.assert_rejected(export_menu, "export menu registration")

    def test_unsupported_dynamic_registration_fails_explicitly(self) -> None:
        mutations = (
            self.source.replace("_CLASSES = (", "_CLASSES = tuple((").replace(")\n\ndef register():", "))\n\ndef register():"),
            self.source.replace(
                "    bpy.types.TOPBAR_MT_file_import.append(_import_menu)",
                "    register_more()\n    bpy.types.TOPBAR_MT_file_import.append(_import_menu)",
            ),
            self.source.replace(")\n\ndef register():", ")\n_CLASSES += ()\n\ndef register():"),
            self.source.replace("def register():", "@decorator\ndef register():"),
            self.source.replace("def register():", "def register() -> side_effect():"),
            self.source.replace("bl_idname = 'import_scene.n3_bm'", "bl_idname = make_id()"),
            self.source.replace("bl_idname = 'import_scene.n3_bm'", "bl_idname = 'import_scene.n3_bm'\n    del bl_idname"),
            self.source.replace("text='Synthetic'", "text=register_extra()", 1),
        )
        for changed in mutations:
            with self.subTest(source=changed[-500:]):
                self.assert_rejected(changed, "unsupported dynamic")

    def test_dynamic_entrypoint_and_other_registration_module_fail(self) -> None:
        entry = self.addon.read(self.addon.path("__init__.py"))
        self.addon.put("__init__.py", entry.replace("    register_addon()\n", "    register_addon()\n    register_more()\n"))
        with self.assertRaisesRegex(checks.ConsistencyError, "unsupported dynamic registration"):
            checks.check_registration(self.addon)
        self.addon.put("__init__.py", entry.replace("def register():", "def register() -> side_effect():"))
        with self.assertRaisesRegex(checks.ConsistencyError, "unsupported dynamic"):
            checks.check_registration(self.addon)
        self.addon.put("__init__.py", entry)
        self.addon.put("n3_blender/extra.py", "import bpy\nbpy.utils.register_class(SomeExport)\n")
        with self.assertRaisesRegex(checks.ConsistencyError, "registration outside"):
            checks.check_registration(self.addon)
        self.addon.put(
            "n3_blender/extra.py",
            "from bpy import utils as helpers\ngetattr(helpers, 'register_class')(SomeExport)\n",
        )
        with self.assertRaisesRegex(checks.ConsistencyError, "registration outside"):
            checks.check_registration(self.addon)
        self.addon.put("n3_blender/extra.py", "exec('dynamic code')\n")
        with self.assertRaisesRegex(checks.ConsistencyError, "registration outside"):
            checks.check_registration(self.addon)


if __name__ == "__main__":
    unittest.main()
