from __future__ import annotations

import unittest

from n3_blender.identity import (
    game_relative_path,
    redact_paths,
    shareable_path,
)


class IdentityTests(unittest.TestCase):
    def test_normalizes_game_relative_path(self) -> None:
        self.assertEqual(
            game_relative_path(
                r"D:\Games\N3\private\game\data\Prop\Example.BM"
            ),
            "data/Prop/Example.BM",
        )

    def test_uses_innermost_data_directory(self) -> None:
        path = r"D:\Data\Private Person\N3\game\data\Prop\Example.BM"
        self.assertEqual(game_relative_path(path), "data/Prop/Example.BM")
        self.assertEqual(shareable_path(path), "data/Prop/Example.BM")

    def test_shareable_path_falls_back_to_file_name(self) -> None:
        self.assertEqual(
            shareable_path(r"C:\Users\private\a_res.pak"), "a_res.pak"
        )

    def test_redacts_plain_and_escaped_paths(self) -> None:
        path = r"C:\Users\private\a_res.pak"
        message = f"{path}:Hero.BM: bad header; cannot open {path!r}"
        self.assertEqual(
            redact_paths(message, path),
            "a_res.pak:Hero.BM: bad header; cannot open 'a_res.pak'",
        )

    def test_rejects_path_without_data_root(self) -> None:
        self.assertIsNone(game_relative_path(r"D:\Assets\Example.BM"))

    def test_rejects_parent_component(self) -> None:
        self.assertIsNone(
            game_relative_path(r"D:\Assets\data\Prop\..\Example.BM")
        )


if __name__ == "__main__":
    unittest.main()
