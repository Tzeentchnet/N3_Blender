from __future__ import annotations

from pathlib import Path, PureWindowsPath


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
    # Use the innermost data directory so private parent folders never leak.
    for index in reversed(range(len(parts))):
        if parts[index].casefold() != "data":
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


def shareable_path(path: str | Path) -> str:
    """Return a path label that is safe to store in a shared .blend file."""
    return game_relative_path(path) or PureWindowsPath(path).name


def redact_paths(message: str, *paths: str | Path) -> str:
    """Replace absolute package paths embedded in a parser message."""
    for path in paths:
        full = str(path)
        label = shareable_path(path)
        for form in (full, full.replace("\\", "\\\\"), Path(path).as_posix()):
            message = message.replace(form, label)
    return message
