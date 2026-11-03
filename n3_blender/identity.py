from __future__ import annotations

from pathlib import Path


def data_root(path: str | Path) -> Path | None:
    source = Path(path)
    for candidate in (source.parent, *source.parents):
        if candidate.name.casefold() == "data":
            return candidate
    return None


def game_relative_path(path: str | Path) -> str | None:
    parts = [
        part
        for part in str(path).replace("\\", "/").split("/")
        if part
    ]
    for index, part in enumerate(parts):
        if part.casefold() != "data":
            continue
        candidate = parts[index:]
        if (
            len(candidate) >= 2
            and all(part not in {".", ".."} for part in candidate)
            and all(
                "\0" not in part
                and not any(ord(character) < 0x20 for character in part)
                for part in candidate
            )
        ):
            return "/".join(candidate)
    return None
