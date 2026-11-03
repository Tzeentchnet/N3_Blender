from __future__ import annotations

import pickle
import unittest

from n3_blender.errors import N3FormatError


class FormatErrorTests(unittest.TestCase):
    def test_existing_value_error_arguments_and_messages_are_unchanged(
        self,
    ) -> None:
        for args in ((), ("bad asset",), (123,), ("bad asset", 7)):
            with self.subTest(args=args):
                error = N3FormatError(*args)

                self.assertIsInstance(error, ValueError)
                self.assertEqual(error.args, args)
                self.assertEqual(str(error), str(ValueError(*args)))
                self.assertIsNone(error.code)

    def test_optional_code_preserves_message_and_pickle_round_trip(
        self,
    ) -> None:
        error = N3FormatError("bad asset", 7, code="example-code")
        restored = pickle.loads(pickle.dumps(error))

        self.assertEqual(error.args, ("bad asset", 7))
        self.assertEqual(str(error), str(ValueError("bad asset", 7)))
        self.assertEqual(error.code, "example-code")
        self.assertIsInstance(restored, N3FormatError)
        self.assertEqual(restored.args, error.args)
        self.assertEqual(restored.code, error.code)


if __name__ == "__main__":
    unittest.main()
