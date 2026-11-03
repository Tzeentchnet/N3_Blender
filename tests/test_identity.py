from __future__ import annotations

import unittest

from n3_blender.identity import game_relative_path


class IdentityTests(unittest.TestCase):
    def test_normalizes_game_relative_path(self) -> None:
        self.assertEqual(
            game_relative_path(
                r"D:\Games\N3\private\game\data\Prop\Example.BM"
            ),
            "data/Prop/Example.BM",
        )

    def test_rejects_path_without_data_root(self) -> None:
        self.assertIsNone(game_relative_path(r"D:\Assets\Example.BM"))

    def test_rejects_parent_component(self) -> None:
        self.assertIsNone(
            game_relative_path(r"D:\Assets\data\Prop\..\Example.BM")
        )


if __name__ == "__main__":
    unittest.main()
