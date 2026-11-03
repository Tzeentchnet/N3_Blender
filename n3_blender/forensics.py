from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import re
import struct

from .errors import N3FormatError


FORENSIC_FORMAT_PROFILE = "n3.binary.forensic-v1"

_PRINTABLE_RUN = re.compile(rb"[\x20-\x7e]{4,}")
_MAX_FILE_SIZE = 512 * 1024 * 1024
_MAX_RECORDED_RUNS = 128


@dataclass(frozen=True)
class PrintableRun:
    offset: int
    size: int


@dataclass(frozen=True)
class BinaryInspection:
    kind: str
    header_words_be: tuple[int, ...]
    header_words_le: tuple[int, ...]
    header_sha256: str
    alignment: tuple[int, ...]
    printable_run_count: int
    max_printable_run: int
    printable_runs: tuple[PrintableRun, ...]
    source_label: str
    source_size: int
    source_sha256: str
    format_profile: str
    source_bytes: bytes = field(repr=False, compare=False)


@dataclass(frozen=True)
class PackagePairInspection:
    status: str
    role: str | None
    counterpart_name: str | None
    source_size: int
    counterpart_size: int | None
    both_2048_aligned: bool
    shared_words_1_through_3: bool | None
    source_word_0_be: int | None
    counterpart_word_0_be: int | None


def inspect_binary(
    data: bytes,
    *,
    kind: str,
    label: str = "N3 binary asset",
) -> BinaryInspection:
    if not data:
        raise N3FormatError(f"{label}: file is empty")
    if len(data) > _MAX_FILE_SIZE:
        raise N3FormatError(
            f"{label}: file exceeds {_MAX_FILE_SIZE} bytes"
        )
    word_count = min(len(data) // 4, 4)
    header_words_be = struct.unpack_from(
        ">" + "I" * word_count, data
    )
    header_words_le = struct.unpack_from(
        "<" + "I" * word_count, data
    )
    printable_runs = []
    printable_run_count = 0
    max_printable_run = 0
    for match in _PRINTABLE_RUN.finditer(data):
        size = match.end() - match.start()
        printable_run_count += 1
        max_printable_run = max(max_printable_run, size)
        if len(printable_runs) < _MAX_RECORDED_RUNS:
            printable_runs.append(PrintableRun(match.start(), size))
    return BinaryInspection(
        kind=kind,
        header_words_be=header_words_be,
        header_words_le=header_words_le,
        header_sha256=hashlib.sha256(data[:16]).hexdigest(),
        alignment=tuple(
            boundary
            for boundary in (512, 2048, 4096)
            if len(data) % boundary == 0
        ),
        printable_run_count=printable_run_count,
        max_printable_run=max_printable_run,
        printable_runs=tuple(printable_runs),
        source_label=label,
        source_size=len(data),
        source_sha256=hashlib.sha256(data).hexdigest(),
        format_profile=FORENSIC_FORMAT_PROFILE,
        source_bytes=data,
    )


def load_binary_inspection(
    path: str | Path,
    *,
    kind: str,
) -> BinaryInspection:
    source = Path(path)
    try:
        if source.stat().st_size > _MAX_FILE_SIZE:
            raise N3FormatError(
                f"{source}: file exceeds {_MAX_FILE_SIZE} bytes"
            )
        data = source.read_bytes()
    except OSError as error:
        raise OSError(f"Could not read N3 binary {source}: {error}") from error
    return inspect_binary(data, kind=kind, label=str(source))


def inspect_package_pair(path: str | Path) -> PackagePairInspection:
    source = Path(path)
    folded_name = source.name.casefold()
    if folded_name.endswith("_res.pak"):
        role = "resource"
        counterpart_name = source.name[:-8] + "_tex.pak"
    elif folded_name.endswith("_tex.pak"):
        role = "texture"
        counterpart_name = source.name[:-8] + "_res.pak"
    else:
        return PackagePairInspection(
            "not-pair-name",
            None,
            None,
            source.stat().st_size,
            None,
            False,
            None,
            None,
            None,
        )

    matches = tuple(
        sorted(
            (
                candidate
                for candidate in source.parent.iterdir()
                if candidate.is_file()
                and candidate.name.casefold()
                == counterpart_name.casefold()
            ),
            key=lambda candidate: candidate.name,
        )
    )
    if not matches:
        return PackagePairInspection(
            "missing",
            role,
            counterpart_name,
            source.stat().st_size,
            None,
            False,
            None,
            None,
            None,
        )
    if len(matches) > 1:
        return PackagePairInspection(
            "ambiguous",
            role,
            counterpart_name,
            source.stat().st_size,
            None,
            False,
            None,
            None,
            None,
        )

    counterpart = matches[0]
    source_size = source.stat().st_size
    counterpart_size = counterpart.stat().st_size
    with source.open("rb") as source_file:
        source_header = source_file.read(16)
    with counterpart.open("rb") as counterpart_file:
        counterpart_header = counterpart_file.read(16)
    if len(source_header) < 16 or len(counterpart_header) < 16:
        return PackagePairInspection(
            "truncated",
            role,
            counterpart.name,
            source_size,
            counterpart_size,
            source_size % 2048 == 0
            and counterpart_size % 2048 == 0,
            None,
            None,
            None,
        )

    source_words = struct.unpack(">4I", source_header)
    counterpart_words = struct.unpack(">4I", counterpart_header)
    return PackagePairInspection(
        "paired",
        role,
        counterpart.name,
        source_size,
        counterpart_size,
        source_size % 2048 == 0 and counterpart_size % 2048 == 0,
        source_words[1:] == counterpart_words[1:],
        source_words[0],
        counterpart_words[0],
    )
