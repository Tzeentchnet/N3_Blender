from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import NoReturn

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from n3_blender.corpus_report import (
    SCHEMA_VERSION,
    build_report,
    compare_report,
    make_snapshot,
    read_snapshot,
)


class _InvalidArguments(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, _message: str) -> NoReturn:
        raise _InvalidArguments


def _parser() -> _Parser:
    parser = _Parser(
        prog="character_corpus_report",
        description="Produce an aggregate-only character corpus report.",
        add_help=False,
    )
    parser.add_argument("root", nargs="?", help="Directory to scan read-only")
    parser.add_argument(
        "--attachment-pair",
        nargs=2,
        action="append",
        default=[],
        metavar=("RESOURCE", "TEXTURE"),
    )
    parser.add_argument(
        "--compare",
        "--check",
        dest="compare",
        metavar="SNAPSHOT",
        help="Compare the complete report with a snapshot",
    )
    parser.add_argument(
        "--snapshot", action="store_true", help="Emit a snapshot envelope to stdout"
    )
    parser.add_argument("-h", "--help", action="store_true")
    return parser


def _emit(value: object) -> None:
    text = (
        json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False)
        + "\n"
    )
    if hasattr(sys.stdout, "buffer"):
        sys.stdout.buffer.write(text.encode("ascii"))
    else:
        sys.stdout.write(text)


def _invalid() -> int:
    print("Invalid or incomplete corpus report request.", file=sys.stderr)
    _emit(
        {
            "schema": "n3.character-corpus-command",
            "version": SCHEMA_VERSION,
            "status": "invalid",
        }
    )
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    try:
        options = parser.parse_args(argv)
    except _InvalidArguments:
        return _invalid()
    if options.help:
        print(parser.format_help(), file=sys.stderr, end="")
        _emit(
            {
                "schema": "n3.character-corpus-command",
                "version": SCHEMA_VERSION,
                "status": "help",
            }
        )
        return 0
    if not options.root or (options.snapshot and options.compare):
        return _invalid()
    try:
        report = build_report(options.root, attachment_pairs=options.attachment_pair)
        if not report["complete"]:
            print("Corpus discovery or classification is incomplete.", file=sys.stderr)
            _emit(report)
            return 2
        if options.compare:
            comparison = compare_report(report, read_snapshot(options.compare))
            _emit(comparison)
            if comparison["status"] == "drift":
                print("Corpus report differs from the snapshot.", file=sys.stderr)
                return 1
            return 0
        _emit(make_snapshot(report) if options.snapshot else report)
        return 0
    except Exception:  # noqa: BLE001
        return _invalid()


if __name__ == "__main__":
    raise SystemExit(main())
