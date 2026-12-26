from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .identity import data_root


@dataclass(frozen=True)
class DependencyResolution:
    status: str
    candidates: tuple[Path, ...]


def _safe_parts(reference: str) -> tuple[str, ...]:
    normalized = reference.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        path.is_absolute()
        or not path.parts
        or ":" in normalized
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        return ()
    return path.parts


def list_dependency_files(source_path: str | Path) -> tuple[Path, ...]:
    """List the files searched for one source's dependencies, in stable order."""
    source = Path(source_path)
    search_root = data_root(source) or source.parent
    return tuple(
        sorted(
            (path for path in search_root.rglob("*") if path.is_file()),
            key=lambda path: (
                path.as_posix().casefold(),
                path.as_posix(),
            ),
        )
    )


def resolve_dependency(
    source_path: str | Path,
    reference: str,
    *,
    replacement_suffix: str | None = None,
    files: tuple[Path, ...] | None = None,
) -> DependencyResolution:
    """Resolve one reference, reusing ``files`` when resolving several."""
    source = Path(source_path)
    parts = _safe_parts(reference)
    if not parts:
        return DependencyResolution("unsafe", ())

    target_parts = list(parts)
    if replacement_suffix is not None:
        target_parts[-1] = (
            Path(target_parts[-1]).stem + replacement_suffix
        )
    target_relative = "/".join(target_parts).casefold()
    target_name = target_parts[-1].casefold()

    search_root = data_root(source) or source.parent
    if files is None:
        files = list_dependency_files(source)

    exact_keys = {
        "/".join(
            (
                *(
                    source.parent.relative_to(search_root).parts
                    if source.parent != search_root
                    else ()
                ),
                *target_parts,
            )
        ).casefold(),
        target_relative,
    }
    exact = tuple(
        path
        for path in files
        if path.relative_to(search_root).as_posix().casefold()
        in exact_keys
    )
    if len(exact) == 1:
        return DependencyResolution("resolved", exact)
    if len(exact) > 1:
        return DependencyResolution("ambiguous", exact)

    basename = tuple(
        path for path in files if path.name.casefold() == target_name
    )
    if len(basename) == 1:
        return DependencyResolution("resolved", basename)
    if len(basename) > 1:
        return DependencyResolution("ambiguous", basename)
    return DependencyResolution("unresolved", ())
