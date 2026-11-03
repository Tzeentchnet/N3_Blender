from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest

from n3_blender.camera import (
    CAMERA_FORMAT_PROFILE,
    CAMERA_STATE_SIZE,
    load_packaged_cameras,
    parse_camera,
)
from n3_blender.errors import N3FormatError
from tests.fixtures import (
    make_camera,
    make_camera_state,
    make_pak,
)


class CameraTests(unittest.TestCase):
    def test_parses_bounded_states_and_preserves_gaps(self) -> None:
        first = make_camera_state()
        second = make_camera_state(
            eye=(1000.0, 2000.0, 3000.0),
            target=(1100.0, 2200.0, 3300.0),
            field_of_view=0.665,
            control_values=(1, 2, 0),
            unassigned_scalars=(330.0, 1_000_000.0),
        )
        data = make_camera(
            states=(first, second),
            category_counts=(2, 3, 0, 0, 0, 1),
            prefix=b"prefix",
            separator=b"\0\0\0\4",
            tail=b"tail",
        )

        camera = parse_camera(data)

        self.assertEqual(camera.format_profile, CAMERA_FORMAT_PROFILE)
        self.assertEqual(camera.header_padding, b"\0\0")
        self.assertFalse(camera.empty)
        self.assertEqual(camera.category_counts, (2, 3, 0, 0, 0, 1))
        self.assertEqual(camera.state_count, 2)
        self.assertEqual(camera.run_count, 2)
        self.assertEqual(camera.states[0].offset, 54)
        self.assertEqual(
            camera.states[1].offset,
            54 + CAMERA_STATE_SIZE + 4,
        )
        self.assertEqual(camera.states[0].eye_position, (100.0, 200.0, 300.0))
        self.assertEqual(
            camera.states[1].target_position,
            (1100.0, 2200.0, 3300.0),
        )
        self.assertAlmostEqual(camera.states[1].field_of_view, 0.665)
        self.assertEqual(camera.states[1].control_values, (1, 2, 0))
        self.assertEqual(
            camera.states[1].unassigned_scalars,
            (330.0, 1_000_000.0),
        )
        self.assertEqual(camera.states[0].raw_bytes, first)
        self.assertEqual(camera.states[0].opaque_tail, first[48:])
        self.assertEqual(len(camera.states[0].sha256), 64)
        self.assertEqual(len(camera.states[0].opaque_tail_sha256), 64)
        self.assertEqual(
            tuple(item.data for item in camera.opaque_ranges),
            (b"prefix", b"\0\0\0\4", b"tail"),
        )
        self.assertEqual(
            camera.opaque_ranges[0].sha256,
            "e7a2e8b216e5aec3facf743962d3997f"
            "2e7d70088ef257de472d6a258049832e",
        )
        self.assertEqual(camera.opaque_bytes, 14)
        self.assertEqual(
            camera.recognized_state_bytes,
            2 * CAMERA_STATE_SIZE,
        )
        self.assertAlmostEqual(
            camera.recognized_state_ratio,
            (2 * CAMERA_STATE_SIZE) / (len(data) - 48),
        )
        self.assertIs(camera.source_bytes, data)

    def test_groups_contiguous_states_into_one_run(self) -> None:
        camera = parse_camera(
            make_camera(
                states=(make_camera_state(), make_camera_state()),
                separator=b"",
            )
        )

        self.assertEqual(camera.run_count, 1)
        self.assertEqual(
            tuple(state.index_in_run for state in camera.states),
            (0, 1),
        )

    def test_parses_exact_empty_profile(self) -> None:
        data = make_camera(empty=True)

        camera = parse_camera(data)

        self.assertTrue(camera.empty)
        self.assertEqual(camera.state_count, 0)
        self.assertEqual(camera.category_counts, (0, 0, 0, 0, 0, 0))
        self.assertEqual(camera.recognized_state_ratio, 1.0)
        self.assertIs(camera.source_bytes, data)

    def test_preserves_nonzero_header_padding(self) -> None:
        data = bytearray(make_camera())
        data[18:20] = b"\xf8\x80"

        camera = parse_camera(bytes(data))

        self.assertEqual(camera.header_padding, b"\xf8\x80")
        self.assertEqual(camera.state_count, 1)

    def test_rejects_header_and_state_profile_damage(self) -> None:
        damaged = bytearray(make_camera())
        damaged[:4] = b"Nope"
        with self.assertRaisesRegex(N3FormatError, "unsupported CAM magic"):
            parse_camera(bytes(damaged))

        damaged = bytearray(make_camera())
        struct.pack_into(">I", damaged, 20, 101)
        with self.assertRaisesRegex(N3FormatError, "unsupported CAM version"):
            parse_camera(bytes(damaged))

        with self.assertRaisesRegex(N3FormatError, "empty CAM profile"):
            parse_camera(make_camera(empty=True) + b"\0")

        damaged_state = make_camera_state(field_of_view=0.503)
        with self.assertRaisesRegex(N3FormatError, "no bounded"):
            parse_camera(make_camera(states=(damaged_state,)))

        damaged = bytearray(make_camera())
        struct.pack_into(">I", damaged, 24, 1_000_001)
        with self.assertRaisesRegex(
            N3FormatError,
            "category entries exceed",
        ):
            parse_camera(bytes(damaged))

    def test_loads_all_camera_members_from_package(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "map_res.pak"
            path.write_bytes(
                make_pak(
                    (
                        ("DEFAULT.CAM", make_camera()),
                        ("DEFAULT_.CAM", make_camera(empty=True)),
                        ("USER_MAP.CAM", make_camera()),
                    )
                )
            )

            packaged = load_packaged_cameras(path)

        self.assertEqual(len(packaged.cameras), 3)
        self.assertEqual(len(packaged.user_cameras), 1)
        self.assertEqual(
            packaged.user_cameras[0].entry.name,
            "USER_MAP.CAM",
        )

    def test_rejects_package_without_camera_members(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "map_res.pak"
            path.write_bytes(make_pak())

            with self.assertRaisesRegex(N3FormatError, "no .CAM members"):
                load_packaged_cameras(path)


if __name__ == "__main__":
    unittest.main()
