from __future__ import annotations

from typing import Final

BA_TRAILING_DATA: Final = "ba-trailing-data"
BA_INVERSE_BIND_PROFILE: Final = "ba-inverse-bind-profile"
BM_UNSUPPORTED_HEADER: Final = "bm-unsupported-header"
BM_INVALID_MESH_RECORD: Final = "bm-invalid-mesh-record"
BM_WEIGHTS_WITHOUT_BONE_INDICES: Final = "bm-weights-without-bone-indices"
CHARACTER_NON_MARKER_2: Final = "character-non-marker-2"
SKIN_PARSE: Final = "skin-parse"


class N3FormatError(ValueError):
    """Raised for unsupported, malformed, or truncated N3 assets.

    ``code`` is an optional stable diagnostic identifier, not part of the
    exception's arguments or message.
    """

    def __init__(
        self,
        *args: object,
        code: str | None = None,
    ) -> None:
        super().__init__(*args)
        self.code = code
