"""Check the documented read-only baseline without importing Blender."""

from __future__ import annotations

import argparse
import ast
from collections import Counter
import hashlib
import html
import json
import os
from pathlib import Path
import re
import sys
import tomllib
import unicodedata
from urllib.parse import unquote, urlsplit


PROJECT_ROOT = Path(__file__).resolve().parent.parent
IMPORT_OPERATORS = (
    "import_scene.n3_bm",
    "import_scene.n3_skin",
    "import_scene.n3_character_package",
    "import_scene.n3_static_resource_package",
    "import_scene.n3_bsmap_terrain_package",
    "import_scene.n3_level_package",
    "import_scene.n3_navigation_package",
    "import_scene.n3_camera_package",
    "import_scene.n3_detached_attachment",
)
MARKER_NAME = "n3-blender-baseline"
SCHEMA_PATH = "docs/schemas/n3-blender-export-v1.schema.json"
_SEMVER = re.compile(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\Z")


class ConsistencyError(ValueError):
    """The repository does not satisfy the documented consistency contract."""


class FileTree:
    def __init__(self, root: Path):
        self.root = root.resolve()

    def read(self, path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise ConsistencyError(f"cannot read {path}: {error}") from error

    def is_file(self, path: Path) -> bool:
        return path.is_file()

    def is_dir(self, path: Path) -> bool:
        return path.is_dir()

    def resolve(self, path: Path) -> Path:
        return path.resolve()

    def markdown_files(self) -> list[Path]:
        candidates = list(self.root.iterdir())
        docs = self.root / "docs"
        if docs.is_dir():
            candidates.extend(docs.rglob("*"))
        return sorted(
            path for path in candidates
            if path.is_file() and path.suffix.lower() in {".md", ".markdown"}
        )

    def python_files(self) -> list[Path]:
        return sorted((self.root / "n3_blender").rglob("*.py"))


class ShippedFileTree(FileTree):
    def __init__(self, source: FileTree, paths: list[str]):
        self.root = source.root
        self.source = source
        members = [source.resolve(source.root / path) for path in paths]
        if any(not path.is_relative_to(self.root) for path in members):
            raise ConsistencyError("blender_manifest.toml: shipped path escapes repository")
        self.members = frozenset(members)

    def read(self, path: Path) -> str:
        return self.source.read(path)

    def is_file(self, path: Path) -> bool:
        return path in self.members and self.source.is_file(path)

    def is_dir(self, path: Path) -> bool:
        return self.source.is_dir(path) and any(path in member.parents for member in self.members)

    def resolve(self, path: Path) -> Path:
        return self.source.resolve(path)

    def markdown_files(self) -> list[Path]:
        return sorted(
            path for path in self.members
            if path.suffix.lower() in {".md", ".markdown"}
        )


def _blank(text: str) -> str:
    return "".join(char if char in "\r\n" else " " for char in text)


def _unquote_container(line: str) -> str:
    while match := re.match(r"^ {0,3}>[ \t]?", line):
        line = line[match.end() :]
    return line


def _mask_blocks(text: str) -> str:
    """Mask fenced/indented code and HTML comments while retaining offsets."""
    masked: list[str] = []
    fence: tuple[str, int, int] | None = None
    lists: list[tuple[int, int]] = []
    for line in text.splitlines(keepends=True):
        content = _unquote_container(line)
        if fence is not None:
            char, length, base = fence
            candidate = content[base:] if content.startswith(" " * base) else content
            if re.match(rf"^ {{0,3}}{re.escape(char)}{{{length},}}[ \t]*(?:\r?\n)?$", candidate):
                fence = None
            masked.append(_blank(line))
            continue

        indent = len(content) - len(content.lstrip(" "))
        item = re.match(r"^( *)(?:[-+*]|\d{1,9}[.)])[ \t]+", content)
        if item and (indent < 4 or (lists and indent >= lists[-1][1])):
            while lists and lists[-1][0] >= indent:
                lists.pop()
            lists.append((indent, item.end()))
            logical, base = content[item.end() :], item.end()
        else:
            if content.strip():
                while lists and indent < lists[-1][1]:
                    lists.pop()
            base = lists[-1][1] if lists and indent >= lists[-1][1] else 0
            logical = content[base:]

        if logical.startswith(("    ", "\t")):
            masked.append(_blank(line))
            continue
        opening = re.match(r"^ {0,3}(`{3,}|~{3,})([^\r\n]*)", logical)
        if opening and not (opening.group(1)[0] == "`" and "`" in opening.group(2)):
            fence = (opening.group(1)[0], len(opening.group(1)), base)
            masked.append(_blank(line))
        else:
            masked.append(line)
    without_code = "".join(masked)
    comment_view = _mask_inline_code(without_code)
    result = list(without_code)
    for comment in re.finditer(r"<!--[\s\S]*?(?:-->|$)", comment_view):
        result[comment.start() : comment.end()] = _blank(without_code[comment.start() : comment.end()])
    html_view = _mask_inline_code("".join(result))
    for block in re.finditer(
        r"<(pre|code|script|style|textarea)(?:\s[^>]*)?>[\s\S]*?(?:</\1\s*>|$)",
        html_view,
        re.IGNORECASE,
    ):
        result[block.start() : block.end()] = _blank(without_code[block.start() : block.end()])
    return "".join(result)


def _escaped(text: str, index: int) -> bool:
    slashes = 0
    index -= 1
    while index >= 0 and text[index] == "\\":
        slashes += 1
        index -= 1
    return bool(slashes % 2)


def _matching_ticks(text: str, start: int) -> tuple[int, int] | None:
    end = start
    while end < len(text) and text[end] == "`":
        end += 1
    width = end - start
    cursor = end
    while cursor < len(text):
        cursor = text.find("`", cursor)
        if cursor < 0:
            return None
        after = cursor
        while after < len(text) and text[after] == "`":
            after += 1
        if after - cursor == width:
            return end, after
        cursor = after
    return None


def _mask_inline_code(text: str) -> str:
    result = list(text)
    cursor = 0
    while cursor < len(text):
        if text[cursor] != "`" or _escaped(text, cursor):
            cursor += 1
            continue
        match = _matching_ticks(text, cursor)
        if match is None:
            cursor += 1
            continue
        _, end = match
        result[cursor:end] = _blank(text[cursor:end])
        cursor = end
    return "".join(result)


def _unescape_markdown(value: str) -> str:
    value = re.sub(r"""\\([!"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~])""", r"\1", value)
    return html.unescape(value)


def _label(value: str) -> str:
    return " ".join(_unescape_markdown(value).split()).casefold()


def _bracket_end(text: str, start: int) -> int | None:
    depth = 1
    for index in range(start + 1, len(text)):
        if _escaped(text, index):
            continue
        if text[index] == "[":
            depth += 1
        elif text[index] == "]":
            depth -= 1
            if not depth:
                return index
    return None


def _inline_destination(text: str, start: int) -> tuple[str, int] | None:
    """Parse an inline destination, including balanced parentheses and titles."""
    index = start + 1
    while index < len(text) and text[index].isspace():
        index += 1
    if index == len(text):
        return None
    if text[index] == "<":
        begin = index + 1
        index = begin
        while index < len(text) and (text[index] != ">" or _escaped(text, index)):
            if text[index] in "\r\n":
                return None
            index += 1
        if index == len(text):
            return None
        destination = text[begin:index]
        index += 1
    else:
        begin = index
        depth = 0
        while index < len(text):
            char = text[index]
            if char == "\\" and index + 1 < len(text):
                index += 2
                continue
            if char == "(":
                depth += 1
            elif char == ")":
                if not depth:
                    return text[begin:index], index + 1
                depth -= 1
            elif char.isspace() and not depth:
                break
            index += 1
        if depth:
            return None
        destination = text[begin:index]

    while index < len(text) and text[index].isspace():
        index += 1
    if index < len(text) and text[index] != ")":
        opener = text[index]
        if opener not in "\"'(":
            return None
        closer = ")" if opener == "(" else opener
        index += 1
        while index < len(text) and (text[index] != closer or _escaped(text, index)):
            index += 1
        if index == len(text):
            return None
        index += 1
        while index < len(text) and text[index].isspace():
            index += 1
    if index == len(text) or text[index] != ")":
        return None
    return destination, index + 1


def _definition_destination(value: str) -> str | None:
    value = value.lstrip()
    if value.startswith("<"):
        for index in range(1, len(value)):
            if value[index] == ">" and not _escaped(value, index):
                return value[1:index]
        return None
    match = re.match(r"(?:\\.|[^\s])+", value)
    return match.group() if match else None


def _definitions(text: str) -> tuple[str, dict[str, tuple[str, int]]]:
    lines = text.splitlines(keepends=True)
    visible_lines = _mask_inline_code(text).splitlines(keepends=True)
    output = list(lines)
    definitions: dict[str, tuple[str, int]] = {}
    offset = 0
    index = 0
    pattern = re.compile(r"^ {0,3}\[((?:\\.|[^\\\]])+)\]:[ \t]*(.*)$")
    while index < len(lines):
        match = pattern.match(visible_lines[index].rstrip("\r\n"))
        if match:
            label = lines[index][match.start(1) : match.end(1)]
            rest = lines[index][match.start(2) : match.end(2)]
            destination = _definition_destination(rest)
            consumed = 1
            if destination is None and not rest.strip() and index + 1 < len(lines) and visible_lines[index + 1].strip():
                destination = _definition_destination(lines[index + 1])
                if destination is not None:
                    consumed = 2
            if destination is not None:
                definitions.setdefault(_label(label), (destination, offset))
                for line_index in range(index, index + consumed):
                    output[line_index] = _blank(lines[line_index])
                offset += sum(len(line) for line in lines[index : index + consumed])
                index += consumed
                continue
        offset += len(lines[index])
        index += 1
    return "".join(output), definitions


def _markdown_links(text: str) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    without_definitions, definitions = _definitions(_mask_blocks(text))
    visible = _mask_inline_code(without_definitions)
    links = list(definitions.values())
    unresolved: list[tuple[str, int]] = []

    def scan(start: int, stop: int) -> None:
        index = start
        while index < stop:
            if visible[index] == "<" and not _escaped(visible, index):
                tag = re.match(r"</?[A-Za-z][A-Za-z0-9:-]*(?:\s+[^>]*?)?/?>", visible[index:stop])
                if tag:
                    index += tag.end()
                    continue
            if visible[index] != "[" or _escaped(visible, index):
                index += 1
                continue
            close = _bracket_end(visible, index)
            if close is None or close >= stop:
                index += 1
                continue
            scan(index + 1, close)
            after = close + 1
            if after < stop and visible[after] == "(":
                parsed = _inline_destination(visible, after)
                if parsed is None or parsed[1] > stop:
                    unresolved.append(("malformed inline link", index))
                    index = after
                    continue
                links.append((parsed[0], index))
                index = parsed[1]
                continue
            ref_start = after
            if ref_start < stop and visible[ref_start] == "[":
                ref_end = _bracket_end(visible, ref_start)
                if ref_end is not None and ref_end < stop:
                    name = visible[ref_start + 1 : ref_end] or visible[index + 1 : close]
                    if _label(name) not in definitions:
                        unresolved.append((f"undefined reference [{name}]", index))
                    index = ref_end + 1
                    continue
            index = after

    scan(0, len(visible))
    return links, unresolved


def _render_heading(value: str, definitions: dict[str, tuple[str, int]]) -> str:
    result: list[str] = []
    index = 0
    while index < len(value):
        if value[index] == "`" and not _escaped(value, index):
            ticks = _matching_ticks(value, index)
            if ticks:
                content_start, end = ticks
                width = content_start - index
                result.append(value[content_start : end - width])
                index = end
                continue
        if value[index] == "[" and not _escaped(value, index):
            close = _bracket_end(value, index)
            if close is not None:
                after = close + 1
                end = None
                if after < len(value) and value[after] == "(":
                    parsed = _inline_destination(value, after)
                    end = parsed[1] if parsed else None
                elif after < len(value) and value[after] == "[":
                    ref_end = _bracket_end(value, after)
                    if ref_end is not None:
                        ref = value[after + 1 : ref_end] or value[index + 1 : close]
                        if _label(ref) in definitions:
                            end = ref_end + 1
                if end is not None:
                    result.append(_render_heading(value[index + 1 : close], definitions))
                    index = end
                    continue
        result.append(value[index])
        index += 1
    return _unescape_markdown(re.sub(r"<[^>]*>", "", "".join(result)))


def _heading_slug(value: str) -> str:
    result = []
    for char in value.lower():
        if char in "-_" or unicodedata.category(char)[0] in "LNM":
            result.append(char)
        elif char.isspace():
            result.append("-")
    return "".join(result)


def _markdown_anchors(text: str) -> set[str]:
    visible, definitions = _definitions(_mask_blocks(text))
    anchors: set[str] = set()
    used: set[str] = set()
    counts: dict[str, int] = {}
    previous = ""
    previous_item_indent: int | None = None
    for original_line in visible.splitlines():
        content = _unquote_container(original_line)
        indent = len(content) - len(content.lstrip(" "))
        item = re.match(r"^ *(?:[-+*]|\d{1,9}[.)])[ \t]+", content)
        line = content[item.end() :] if item else content.lstrip(" ")
        heading = re.match(r"^ {0,3}#{1,6}(?:[ \t]+|$)(.*)$", line)
        if heading:
            title = re.sub(r"[ \t]+#+[ \t]*$", "", heading.group(1))
        elif (
            re.fullmatch(r" {0,3}(?:=+|-+)[ \t]*", line)
            and previous.strip()
            and (previous_item_indent is None or indent >= previous_item_indent)
        ):
            title = previous.strip()
        else:
            previous = line
            previous_item_indent = item.end() if item else None
            continue
        base = _heading_slug(_render_heading(title.strip(), definitions))
        slug = base
        while slug in used:
            counts[base] = counts.get(base, 0) + 1
            slug = f"{base}-{counts[base]}"
        used.add(slug)
        anchors.add(slug)
        previous = ""
        previous_item_indent = None
    for tag in re.findall(r"<[A-Za-z][^>]*>", _mask_inline_code(visible)):
        tag_name = re.match(r"<([A-Za-z][A-Za-z0-9:-]*)", tag).group(1).lower()
        for match in re.finditer(r"""(?:^|\s)(id|name)\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))""", tag, re.I):
            if match.group(1).lower() == "name" and tag_name != "a":
                continue
            anchors.add(html.unescape(next(group for group in match.groups()[1:] if group is not None)))
    return anchors


def _check_destination(tree: FileTree, source: Path, destination: str) -> None:
    destination = _unescape_markdown(destination)
    if re.match(r"^[A-Za-z]:", destination) or destination.lower().startswith("file:"):
        raise ConsistencyError(f"absolute local file link is not supported: {destination!r}")
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", destination) or destination.startswith("//"):
        return
    try:
        parsed = urlsplit(destination)
        target_path = unquote(parsed.path, errors="strict")
        fragment = unquote(parsed.fragment, errors="strict")
    except (ValueError, UnicodeError) as error:
        raise ConsistencyError(f"invalid link {destination!r}: {error}") from error
    if "\\" in target_path or "\x00" in target_path:
        raise ConsistencyError(f"invalid local link {destination!r}")
    if not target_path:
        target = source
    elif target_path.startswith("/"):
        target = tree.root / target_path.lstrip("/")
    else:
        target = source.parent / target_path
    requested = Path(os.path.normpath(str(target)))
    target = tree.resolve(requested)
    try:
        target.relative_to(tree.root)
    except ValueError as error:
        raise ConsistencyError(f"local link escapes repository: {destination!r}") from error
    if str(requested).casefold() == str(target).casefold() and str(requested) != str(target):
        raise ConsistencyError(f"local link target has incorrect case: {destination!r}")
    if tree.is_dir(target):
        if not fragment:
            return
        target = target / "README.md"
    if not tree.is_file(target):
        raise ConsistencyError(f"missing local link target: {destination!r}")
    if fragment:
        if target.suffix.lower() not in (".md", ".markdown", ".html", ".htm"):
            raise ConsistencyError(f"cannot verify fragment in non-Markdown/HTML target: {destination!r}")
        if fragment not in _markdown_anchors(tree.read(target)):
            raise ConsistencyError(f"missing fragment #{fragment} in {target}")


def check_markdown(tree: FileTree, paths: list[Path]) -> None:
    errors = []
    for path in paths:
        text = tree.read(path)
        links, unresolved = _markdown_links(text)
        for message, offset in unresolved:
            errors.append(f"{path}:{text.count(chr(10), 0, offset) + 1}: {message}")
        for destination, offset in links:
            try:
                _check_destination(tree, path, destination)
            except ConsistencyError as error:
                errors.append(f"{path}:{text.count(chr(10), 0, offset) + 1}: {error}")
    if errors:
        raise ConsistencyError("\n".join(errors))


def check_shipped_markdown(tree: FileTree, manifest: dict) -> None:
    build = manifest.get("build")
    paths = build.get("paths") if isinstance(build, dict) else None
    if not isinstance(paths, list) or not paths or not all(
        isinstance(path, str)
        and "\\" not in path
        and ":" not in path
        and all(part not in ("", ".", "..") for part in path.split("/"))
        for path in paths
    ):
        raise ConsistencyError("blender_manifest.toml: invalid build.paths")
    shipped = ShippedFileTree(tree, ["blender_manifest.toml", *paths])
    try:
        check_markdown(shipped, shipped.markdown_files())
    except ConsistencyError as error:
        raise ConsistencyError(f"shipped documentation links: {error}") from error


def _json_object(text: str, context: str) -> dict:
    def unique_pairs(pairs: list[tuple[str, object]]) -> dict:
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key {key!r}")
            result[key] = value
        return result

    def invalid_constant(value: str) -> None:
        raise ValueError(f"invalid JSON constant {value}")

    try:
        value = json.loads(text, object_pairs_hook=unique_pairs, parse_constant=invalid_constant)
    except (ValueError, RecursionError) as error:
        raise ConsistencyError(f"invalid {context}: {error}") from error
    if not isinstance(value, dict):
        raise ConsistencyError(f"{context} must be a JSON object")
    return value


def parse_marker(text: str, context: str) -> dict:
    starts = list(re.finditer(rf"<!--\s*{re.escape(MARKER_NAME)}(?=\s|-->)", text))
    if len(starts) != 1:
        raise ConsistencyError(f"{context}: expected exactly one {MARKER_NAME} marker")
    start = starts[0].end()
    end = text.find("-->", start)
    if end < 0:
        raise ConsistencyError(f"{context}: unclosed {MARKER_NAME} marker")
    marker = _json_object(text[start:end], f"{context} baseline marker")
    fixed = {
        "marker_version": 1,
        "blender_minimum": "5.2.0",
        "read_only": True,
        "import_operator_count": len(IMPORT_OPERATORS),
        "import_operators": list(IMPORT_OPERATORS),
        "package_members": "in-memory",
        "redistributable_fixtures": "synthetic",
        "exporter": False,
        "native_writer": False,
        "recomp_receipt_consumer": False,
        "receipt_schema_version": 1,
        "visual_gates_passed": False,
        "runtime_gates_passed": False,
    }
    keys = set(fixed) | {"addon_version", "receipt_schema_sha256"}
    if set(marker) != keys:
        raise ConsistencyError(
            f"{context}: baseline marker keys differ; "
            f"missing={sorted(keys - set(marker))}, unexpected={sorted(set(marker) - keys)}"
        )
    for key, expected in fixed.items():
        value = marker[key]
        if type(value) is not type(expected) or value != expected:
            raise ConsistencyError(f"{context}: baseline marker {key} must be {expected!r}")
    version = marker["addon_version"]
    if not isinstance(version, str) or not _SEMVER.fullmatch(version):
        raise ConsistencyError(f"{context}: baseline addon_version must be major.minor.patch")
    digest = marker["receipt_schema_sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ConsistencyError(f"{context}: invalid receipt_schema_sha256")
    return marker


def check_schema(tree: FileTree, marker: dict) -> None:
    path = tree.root / SCHEMA_PATH
    schema = _json_object(tree.read(path), str(path))
    properties = schema.get("properties")
    required = schema.get("required")
    version = properties.get("schemaVersion") if isinstance(properties, dict) else None
    if (
        schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema"
        or schema.get("type") != "object"
        or schema.get("additionalProperties") is not False
        or not isinstance(required, list)
        or not all(isinstance(item, str) for item in required)
        or set(required) != {"schemaVersion", "modId", "target", "producer", "exports"}
        or len(required) != 5
        or not isinstance(properties, dict)
        or set(properties) != set(required)
        or not isinstance(version, dict)
        or type(version.get("const")) is not int
        or version["const"] != marker["receipt_schema_version"]
    ):
        raise ConsistencyError(f"{path}: receipt schema must require schemaVersion 1 and the v1 envelope")
    try:
        canonical = json.dumps(
            schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
    except (TypeError, UnicodeError, ValueError) as error:
        raise ConsistencyError(f"{path}: cannot canonicalize schema: {error}") from error
    digest = hashlib.sha256(canonical).hexdigest()
    if digest != marker["receipt_schema_sha256"]:
        raise ConsistencyError(
            f"{path}: receipt schema fingerprint mismatch "
            f"(marker {marker['receipt_schema_sha256']}, actual {digest})"
        )


def _section(text: str, title: str, context: str) -> str:
    match = re.search(rf"(?m)^##[ \t]+{re.escape(title)}[ \t]*$", text)
    if not match:
        raise ConsistencyError(f"{context}: missing section {title!r}")
    following = re.search(r"(?m)^##[ \t]+", text[match.end() :])
    return text[match.end() : match.end() + following.start()] if following else text[match.end() :]


def check_operator_table(text: str, context: str) -> None:
    lines = text.splitlines()
    header = [
        index
        for index, line in enumerate(lines)
        if re.fullmatch(r"\|\s*Read-only import\s*\|\s*Operator\s*\|\s*", line)
    ]
    if len(header) != 1:
        raise ConsistencyError(f"{context}: expected one read-only operator table")
    index = header[0] + 1
    if index >= len(lines) or not re.fullmatch(r"\|\s*:?-+:?\s*\|\s*:?-+:?\s*\|\s*", lines[index]):
        raise ConsistencyError(f"{context}: malformed operator table header")
    ids = []
    index += 1
    while index < len(lines) and lines[index].lstrip().startswith("|"):
        cells = lines[index].strip().split("|")
        if len(cells) != 4 or not cells[1].strip():
            raise ConsistencyError(f"{context}: malformed operator table row")
        operator = re.fullmatch(r"`([^`]+)`", cells[2].strip())
        if not operator:
            raise ConsistencyError(f"{context}: operator table IDs must be backtick-quoted")
        ids.append(operator.group(1))
        index += 1
    if Counter(ids) != Counter(IMPORT_OPERATORS):
        raise ConsistencyError(f"{context}: operator table must list the nine import IDs exactly once")


def _require(pattern: str, value: str, message: str) -> None:
    if not re.search(pattern, " ".join(value.split()), re.IGNORECASE):
        raise ConsistencyError(message)


def _reject_conflicting_claims(text: str, context: str) -> None:
    prose = " ".join(_mask_blocks(text).split())
    patterns = (
        r"(?<!no )\b(?:native (?:N3 )?writer|exporter|export operator) "
        r"(?:is|has been) (?:implemented|enabled|registered|available)\b",
        r"\b(?:recomp )?stager (?:now |currently |already )?"
        r"(?:consumes|reads|validates|stages) (?:(?:a|an|the|optional|Blender) )*"
        r"`?(?:receipt|n3-blender-export\.json)`?",
        r"\b(?:optional |Blender )*receipt (?:is|has been) (?:now )?(?:consumed|read|validated|staged)\b",
    )
    if any(re.search(pattern, prose, re.IGNORECASE) for pattern in patterns):
        raise ConsistencyError(f"{context}: conflicting export, writer, or receipt-consumer claim")


def check_readme(text: str, marker: dict, manifest: dict) -> None:
    context = "README.md"
    baseline = _section(text, "Historical read-only baseline", context)
    _require(
        rf"\b{re.escape(marker['addon_version'])}\s+baseline\b",
        baseline,
        f"{context}: stale historical baseline version",
    )
    check_operator_table(baseline, context)
    _section(text, "Current read-only research status", context)
    boundary = _mask_blocks(_section(text, "Export boundary", context))
    _require(r"\bno export operator is registered\b", boundary, f"{context}: missing no-export claim")
    _require(r"\bno native N3 writer is implemented\b", boundary, f"{context}: missing no-native-writer claim")
    _require(
        r"\bcurrent recomp stager deliberately does not consume (?:the |that |an? |optional )*receipt\b",
        boundary,
        f"{context}: missing receipt non-consumption claim",
    )
    _reject_conflicting_claims(boundary, context)
    release = _section(text, "Install and release policy", context)
    versions = re.findall(
        r"\bVersion\s+`([^`]+)`\s+is\s+an\s+ungated\s+candidate\b",
        " ".join(release.split()),
        re.IGNORECASE,
    )
    current = manifest.get("version")
    if not isinstance(current, str) or not _SEMVER.fullmatch(current):
        raise ConsistencyError("blender_manifest.toml: version must be major.minor.patch")
    if versions != [current]:
        raise ConsistencyError(f"{context}: current candidate version must match manifest version {current}")
    if manifest.get("blender_version_min") != marker["blender_minimum"]:
        raise ConsistencyError("blender_manifest.toml: minimum Blender version differs from the baseline")
    if tuple(map(int, marker["addon_version"].split("."))) > tuple(map(int, current.split("."))):
        raise ConsistencyError(f"{context}: historical baseline cannot be newer than the current manifest")


def _dotted(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _dotted(node.value)
        return f"{parent}.{node.attr}" if parent else None
    return None


def _dynamic_registration_call(node: ast.Call, module: ast.Module) -> bool:
    name = _dotted(node.func)
    if name in {"eval", "exec", "globals", "locals", "__import__"}:
        return True
    if name not in {"getattr", "setattr", "delattr"} or not node.args:
        return False
    if (
        len(node.args) > 1
        and isinstance(node.args[1], ast.Constant)
        and node.args[1].value in {
            "register_class", "unregister_class", "register_classes_factory",
            "TOPBAR_MT_file_import", "TOPBAR_MT_file_export", "_CLASSES", "bl_idname",
        }
    ):
        return True
    aliases = {"bpy"}
    for imported in ast.walk(module):
        if isinstance(imported, ast.Import):
            aliases.update(
                alias.asname or alias.name.split(".", 1)[0]
                for alias in imported.names
                if alias.name == "bpy" or alias.name.startswith("bpy.")
            )
        elif isinstance(imported, ast.ImportFrom) and imported.module and (
            imported.module == "bpy" or imported.module.startswith("bpy.")
        ):
            aliases.update(alias.asname or alias.name for alias in imported.names)
    target = _dotted(node.args[0]) or ""
    return any(target == alias or target.startswith(alias + ".") for alias in aliases)


def _function(module: ast.Module, name: str, context: str) -> ast.FunctionDef:
    matches = [
        node for node in module.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    ]
    if len(matches) != 1 or not isinstance(matches[0], ast.FunctionDef) or matches[0].decorator_list:
        raise ConsistencyError(f"{context}: unsupported dynamic registration: expected one plain {name} function")
    if matches[0].returns is not None:
        try:
            ast.literal_eval(matches[0].returns)
        except (ValueError, TypeError):
            raise ConsistencyError(f"{context}: unsupported dynamic {name} return annotation") from None
    return matches[0]


def _body(function: ast.FunctionDef) -> list[ast.stmt]:
    result = list(function.body)
    if (
        result
        and isinstance(result[0], ast.Expr)
        and isinstance(result[0].value, ast.Constant)
        and isinstance(result[0].value.value, str)
    ):
        result.pop(0)
    return result


def _call(statement: ast.stmt, name: str, argument: str) -> ast.Call | None:
    if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
        return None
    call = statement.value
    if (
        _dotted(call.func) == name
        and len(call.args) == 1
        and isinstance(call.args[0], ast.Name)
        and call.args[0].id == argument
        and not call.keywords
    ):
        return call
    return None


def _parse_python(tree: FileTree, path: Path) -> ast.Module:
    try:
        return ast.parse(tree.read(path), filename=str(path))
    except SyntaxError as error:
        raise ConsistencyError(f"{path}: invalid Python: {error}") from error


def check_entrypoint(tree: FileTree) -> None:
    path = tree.root / "__init__.py"
    module = _parse_python(tree, path)
    for node in module.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        if not isinstance(node, ast.FunctionDef) or node.name not in {"register", "unregister"}:
            raise ConsistencyError(f"{path}: unsupported dynamic registration in extension entry point")
    for name in ("register", "unregister"):
        function = _function(module, name, str(path))
        if (
            function.args.posonlyargs or function.args.args or function.args.kwonlyargs
            or function.args.vararg or function.args.kwarg or function.args.defaults
        ):
            raise ConsistencyError(f"{path}: unsupported dynamic registration signature in {name}")
        body = _body(function)
        if len(body) != 2 or not isinstance(body[0], ast.ImportFrom):
            raise ConsistencyError(f"{path}: unsupported dynamic registration in {name}")
        imported = body[0]
        if (
            imported.level != 1
            or imported.module != "n3_blender.registration"
            or len(imported.names) != 1
            or imported.names[0].name != name
        ):
            raise ConsistencyError(f"{path}: unsupported dynamic registration in {name}")
        alias = imported.names[0].asname or name
        call = body[1].value if isinstance(body[1], ast.Expr) else None
        if not isinstance(call, ast.Call) or _dotted(call.func) != alias or call.args or call.keywords:
            raise ConsistencyError(f"{path}: unsupported dynamic registration in {name}")


def _operator_ids(module: ast.Module, context: str) -> tuple[dict[str, str], ast.Name]:
    assignments = [
        node for node in module.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "_CLASSES" for target in node.targets)
    ]
    if len(assignments) != 1:
        raise ConsistencyError(f"{context}: unsupported dynamic registration: expected one _CLASSES assignment")
    assignment = assignments[0]
    if (
        len(assignment.targets) != 1
        or not isinstance(assignment.targets[0], ast.Name)
        or not isinstance(assignment.value, (ast.Tuple, ast.List))
        or any(not isinstance(item, ast.Name) for item in assignment.value.elts)
    ):
        raise ConsistencyError(f"{context}: unsupported dynamic registration: _CLASSES must be a literal class list")
    names = [item.id for item in assignment.value.elts]
    if len(set(names)) != len(names):
        raise ConsistencyError(f"{context}: duplicate registered class")
    classes: dict[str, ast.ClassDef] = {}
    for node in module.body:
        if isinstance(node, ast.ClassDef):
            if node.name in classes or node.decorator_list:
                raise ConsistencyError(f"{context}: unsupported dynamic registration: duplicate or decorated class")
            classes[node.name] = node
    operators = {}
    for name in names:
        cls = classes.get(name)
        if cls is None or sum(_dotted(base) == "bpy.types.Operator" for base in cls.bases) != 1:
            raise ConsistencyError(f"{context}: unsupported dynamic registration: {name} is not a local Operator class")
        if cls.keywords or any(not isinstance(base, (ast.Name, ast.Attribute)) for base in cls.bases):
            raise ConsistencyError(f"{context}: unsupported dynamic operator base: {name}")
        if any(isinstance(node, (ast.If, ast.For, ast.While, ast.Try, ast.With)) for node in cls.body):
            raise ConsistencyError(f"{context}: unsupported dynamic operator class body: {name}")
        ids = []
        targets = []
        for node in cls.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "bl_idname" for target in node.targets
            ):
                if len(node.targets) != 1:
                    raise ConsistencyError(f"{context}: unsupported dynamic bl_idname for {name}")
                ids.append(node.value)
                targets.append(node.targets[0])
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == "bl_idname"
            ):
                ids.append(node.value)
                targets.append(node.target)
        if len(ids) != 1 or not isinstance(ids[0], ast.Constant) or not isinstance(ids[0].value, str):
            raise ConsistencyError(f"{context}: unsupported dynamic bl_idname for {name}")
        for statement in cls.body:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            for item in ast.walk(statement):
                if (
                    isinstance(item, ast.Name)
                    and item.id == "bl_idname"
                    and isinstance(item.ctx, (ast.Store, ast.Del))
                    and id(item) != id(targets[0])
                ):
                    raise ConsistencyError(f"{context}: unsupported dynamic bl_idname mutation for {name}")
        operators[name] = ids[0].value
    if any(value.split(".", 1)[0].lower().startswith("export") for value in operators.values()):
        raise ConsistencyError(f"{context}: registered export operators are forbidden")
    if Counter(operators.values()) != Counter(IMPORT_OPERATORS):
        raise ConsistencyError(f"{context}: registered operator IDs must be the exact nine imports")
    return operators, assignment.targets[0]


def _registration_loop(
    statement: ast.stmt, context: str, *, unregister: bool
) -> tuple[ast.Name, ast.Call]:
    if not isinstance(statement, ast.For) or not isinstance(statement.target, ast.Name) or statement.orelse:
        raise ConsistencyError(f"{context}: unsupported dynamic registration loop")
    iterator = statement.iter
    if unregister:
        if (
            not isinstance(iterator, ast.Call)
            or _dotted(iterator.func) != "reversed"
            or len(iterator.args) != 1
            or iterator.keywords
        ):
            raise ConsistencyError(f"{context}: unsupported dynamic unregister loop")
        iterator = iterator.args[0]
    if not isinstance(iterator, ast.Name) or iterator.id != "_CLASSES" or len(statement.body) != 1:
        raise ConsistencyError(f"{context}: unsupported dynamic registration loop")
    action = "unregister_class" if unregister else "register_class"
    call = _call(statement.body[0], f"bpy.utils.{action}", statement.target.id)
    if call is None:
        raise ConsistencyError(f"{context}: unsupported dynamic {action} call")
    return iterator, call


def check_registration(tree: FileTree) -> None:
    # Fail closed unless registration follows the statically understood shape.
    check_entrypoint(tree)
    path = tree.root / "n3_blender" / "registration.py"
    module = _parse_python(tree, path)
    context = str(path)
    for node in module.body:
        if isinstance(node, ast.FunctionDef):
            if node.decorator_list:
                raise ConsistencyError(f"{context}: unsupported dynamic function decorator")
            for default in (*node.args.defaults, *node.args.kw_defaults):
                if default is not None:
                    try:
                        ast.literal_eval(default)
                    except (ValueError, TypeError):
                        raise ConsistencyError(f"{context}: unsupported dynamic function default") from None
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.ClassDef)):
            continue
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "_CLASSES"
        ):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        raise ConsistencyError(f"{context}: unsupported dynamic registration at module scope")
    operators, class_target = _operator_ids(module, context)
    register = _function(module, "register", context)
    unregister = _function(module, "unregister", context)
    for function in (register, unregister):
        if (
            function.args.posonlyargs or function.args.args or function.args.kwonlyargs
            or function.args.vararg or function.args.kwarg or function.args.defaults
        ):
            raise ConsistencyError(f"{context}: unsupported dynamic {function.name} signature")
    for node in ast.walk(register):
        if isinstance(node, ast.Attribute) and node.attr == "TOPBAR_MT_file_export":
            raise ConsistencyError(f"{context}: export menu registration is forbidden")
        if (
            isinstance(node, ast.Call)
            and _dotted(node.func) == "bpy.utils.register_class"
            and len(node.args) == 1
            and isinstance(node.args[0], ast.Name)
        ):
            name = node.args[0].id
            cls = next((item for item in module.body if isinstance(item, ast.ClassDef) and item.name == name), None)
            if cls:
                for item in cls.body:
                    if (
                        isinstance(item, ast.Assign)
                        and any(isinstance(t, ast.Name) and t.id == "bl_idname" for t in item.targets)
                        and isinstance(item.value, ast.Constant)
                        and isinstance(item.value.value, str)
                        and item.value.value.split(".", 1)[0].startswith("export")
                    ):
                        raise ConsistencyError(f"{context}: registered export operators are forbidden")
    register_body = _body(register)
    unregister_body = _body(unregister)
    if len(register_body) != 2 or len(unregister_body) != 2:
        raise ConsistencyError(f"{context}: unsupported dynamic registration statements")
    reg_iter, reg_call = _registration_loop(register_body[0], context, unregister=False)
    unreg_iter, unreg_call = _registration_loop(unregister_body[1], context, unregister=True)
    append = _call(register_body[1], "bpy.types.TOPBAR_MT_file_import.append", "_import_menu")
    remove = _call(unregister_body[0], "bpy.types.TOPBAR_MT_file_import.remove", "_import_menu")
    if append is None or remove is None:
        raise ConsistencyError(f"{context}: unsupported dynamic import menu registration")

    allowed_classes = {id(class_target), id(reg_iter), id(unreg_iter)}
    allowed_calls = {id(reg_call.func), id(unreg_call.func)}
    allowed_menus = {id(append.func.value), id(remove.func.value)}
    for node in ast.walk(module):
        if isinstance(node, ast.Name) and node.id == "_CLASSES" and id(node) not in allowed_classes:
            raise ConsistencyError(f"{context}: unsupported dynamic registration: _CLASSES has another use")
        if isinstance(node, ast.Attribute):
            if (
                node.attr in {"register_class", "unregister_class", "register_classes_factory"}
                and id(node) not in allowed_calls
            ):
                raise ConsistencyError(f"{context}: unsupported dynamic registration API use")
            if node.attr == "TOPBAR_MT_file_export":
                raise ConsistencyError(f"{context}: export menu registration is forbidden")
            if node.attr == "TOPBAR_MT_file_import" and id(node) not in allowed_menus:
                raise ConsistencyError(f"{context}: unsupported dynamic import menu registration")
            if node.attr == "bl_idname" and isinstance(node.ctx, (ast.Store, ast.Del)):
                raise ConsistencyError(f"{context}: unsupported dynamic bl_idname mutation")
        if isinstance(node, ast.alias) and node.name in {
            "register_class", "unregister_class", "register_classes_factory"
        }:
            raise ConsistencyError(f"{context}: unsupported dynamic registration API alias")
        if isinstance(node, ast.Call) and _dynamic_registration_call(node, module):
            raise ConsistencyError(f"{context}: unsupported dynamic registration introspection")

    menu = _function(module, "_import_menu", context)
    if (
        len(menu.args.args) != 2 or menu.args.posonlyargs or menu.args.kwonlyargs
        or menu.args.vararg or menu.args.kwarg or menu.args.defaults
    ):
        raise ConsistencyError(f"{context}: unsupported dynamic import menu")
    menu_self = menu.args.args[0].arg
    menu_ids = []
    for statement in _body(menu):
        call = statement.value if isinstance(statement, ast.Expr) else None
        if (
            not isinstance(call, ast.Call)
            or _dotted(call.func) != f"{menu_self}.layout.operator"
            or len(call.args) != 1
            or any(keyword.arg is None or not isinstance(keyword.value, ast.Constant) for keyword in call.keywords)
        ):
            raise ConsistencyError(f"{context}: unsupported dynamic import menu")
        argument = call.args[0]
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
            menu_ids.append(argument.value)
        elif (
            isinstance(argument, ast.Attribute)
            and argument.attr == "bl_idname"
            and isinstance(argument.value, ast.Name)
            and argument.value.id in operators
        ):
            menu_ids.append(operators[argument.value.id])
        else:
            raise ConsistencyError(f"{context}: unsupported dynamic import menu operator")
    if Counter(menu_ids) != Counter(operators.values()):
        raise ConsistencyError(f"{context}: import menu must register each import operator exactly once")

    for other in tree.python_files():
        if other.resolve() == path.resolve():
            continue
        other_module = _parse_python(tree, other)
        for node in ast.walk(other_module):
            if (
                isinstance(node, ast.Attribute)
                and node.attr in {
                    "register_class", "unregister_class", "register_classes_factory",
                    "TOPBAR_MT_file_import", "TOPBAR_MT_file_export", "_CLASSES",
                }
            ) or (
                isinstance(node, ast.alias)
                and node.name in {"register_class", "unregister_class", "register_classes_factory"}
            ) or (
                isinstance(node, ast.Call)
                and _dynamic_registration_call(node, other_module)
            ):
                raise ConsistencyError(f"{other}: unsupported registration outside the registration module")


def check_repository(tree: FileTree, recomp: FileTree | None = None) -> None:
    readme = tree.read(tree.root / "README.md")
    marker = parse_marker(readme, "README.md")
    try:
        manifest = tomllib.loads(tree.read(tree.root / "blender_manifest.toml"))
    except tomllib.TOMLDecodeError as error:
        raise ConsistencyError(f"blender_manifest.toml: invalid TOML: {error}") from error
    check_readme(readme, marker, manifest)
    release = _mask_blocks(tree.read(tree.root / "docs" / "RELEASE.md"))
    release_versions = re.findall(
        r"\bthe\s+source\s+version\s+`([^`]+)`\s+is\s+an\s+ungated\s+candidate\b",
        " ".join(release.split()),
        re.IGNORECASE,
    )
    if release_versions != [manifest["version"]]:
        raise ConsistencyError(
            f"docs/RELEASE.md: current candidate version must match manifest version {manifest['version']}"
        )
    check_markdown(tree, tree.markdown_files())
    check_shipped_markdown(tree, manifest)
    check_registration(tree)
    if recomp is not None:
        path = recomp.root / "docs" / "BLENDER-MODDING.md"
        authoritative = recomp.read(path)
        other_marker = parse_marker(authoritative, str(path))
        if marker != other_marker:
            differing = sorted(key for key in marker if marker[key] != other_marker[key])
            raise ConsistencyError(f"cross-repository baseline marker mismatch: {', '.join(differing)}")
        check_operator_table(_section(authoritative, "Status and selected scope", str(path)), str(path))
        check_schema(recomp, marker)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=PROJECT_ROOT, help="add-on checkout (default: script's checkout)")
    parser.add_argument("--recomp-root", type=Path, help="also require matching recomp baseline and receipt schema")
    args = parser.parse_args(argv)
    try:
        check_repository(FileTree(args.root), FileTree(args.recomp_root) if args.recomp_root else None)
    except ConsistencyError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print("OK: add-on links, version, read-only claims, and nine import registrations")
    if args.recomp_root:
        print("OK: recomp baseline parity and authoritative receipt schema")
    else:
        print("Cross-repository parity and receipt schema: not checked (supply --recomp-root)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
