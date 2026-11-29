from types import SimpleNamespace
import unittest

import numpy as np

from src.vision.astra_camera import _depth_frame_to_mm, depth_at
from src.gui.main_window import BOX_KEYS, FRAME_H, FRAME_W, TeachPendant, _depth_text_at, _draw_axes, _orient_depth


class DepthFrameConversionTests(unittest.TestCase):
    def test_depth_frame_is_normalized_to_millimeters(self):
        openni2 = SimpleNamespace(PIXEL_FORMAT_DEPTH_1_MM=1, PIXEL_FORMAT_DEPTH_100_UM=2)
        cases = [
            (1, [0, 600, 8000], np.array([[0, 600, 8000]], dtype=np.uint16)),
            (2, [0, 6000, 50000], np.array([[0, 600, 5000]], dtype=np.float32)),
        ]

        for pixel_format, raw, expected in cases:
            with self.subTest(pixel_format=pixel_format):
                frame = SimpleNamespace(
                    width=3,
                    height=1,
                    videoMode=SimpleNamespace(pixelFormat=pixel_format),
                    get_buffer_as_uint16=lambda raw=raw: raw,
                )
                result = _depth_frame_to_mm(frame, openni2)
                np.testing.assert_array_equal(result, expected)

    def test_unsupported_depth_pixel_format_reports_error(self):
        frame = SimpleNamespace(
            width=1,
            height=1,
            videoMode=SimpleNamespace(pixelFormat=3),
            get_buffer_as_uint16=lambda: [1],
        )
        openni2 = SimpleNamespace(PIXEL_FORMAT_DEPTH_1_MM=1, PIXEL_FORMAT_DEPTH_100_UM=2)

        with self.assertRaisesRegex(RuntimeError, "pixel format"):
            _depth_frame_to_mm(frame, openni2)


class CenterDepthTests(unittest.TestCase):
    def test_axes_are_drawn_at_top_left(self):
        image = np.zeros((FRAME_H, FRAME_W, 3), dtype=np.uint8)
        _draw_axes(image)
        self.assertGreater(np.count_nonzero(image[:100, :100]), 0)
        self.assertEqual(np.count_nonzero(image[-100:, :100]), 0)

    def test_inclusive_range_and_zero(self):
        self.assertEqual(depth_at(np.full((3, 3), 600), 1, 1), 600)
        self.assertEqual(depth_at(np.full((3, 3), 8000), 1, 1), 8000)
        self.assertIsNone(depth_at(np.zeros((3, 3)), 1, 1, min_mm=0))

    def test_status_distinguishes_empty_and_out_of_range(self):
        self.assertEqual(_depth_text_at(np.zeros((3, 3)), 1, 1, None), "tâm không có tín hiệu depth")
        self.assertIn("499 mm", _depth_text_at(np.full((3, 3), 499), 1, 1, None))
        self.assertEqual(_depth_text_at(np.full((3, 3), 1200), 1, 1, 1200), "1200 mm")

    def test_box_center_is_used_and_missing_box_clears_value(self):
        class Value:
            def __init__(self):
                self.value = None

            def set(self, value):
                self.value = value

        app = SimpleNamespace(
            last_depth=np.full((FRAME_H, FRAME_W), 1000, dtype=np.uint16),
            center_depth=Value(),
            box_px={key: Value() for key in BOX_KEYS},
            box_mm={key: Value() for key in BOX_KEYS},
        )
        app.last_depth[95:106, 115:126] = 1500
        box = SimpleNamespace(cx=200, cy=100, angle=0, corners=np.array(
            [[180, 90], [220, 90], [220, 110], [180, 110]]
        ))

        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.center_depth.value, "1500 mm")
        self.assertEqual(app.box_mm["Z"].value, "1500")
        self.assertEqual(app.box_mm["X"].value, "-461.0")
        self.assertEqual(app.box_mm["Y"].value, "-307.3")
        app.last_depth[95:106, 115:126] = 0
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.center_depth.value, "tâm không có tín hiệu depth")
        self.assertEqual(app.box_mm["Z"].value, "-")
        app.last_depth[95:106, 115:126] = 550
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertIn("550 mm (dưới 600 mm, không đảm bảo)", app.center_depth.value)
        self.assertEqual(app.box_mm["Z"].value, "550")
        self.assertEqual(app.box_mm["X"].value, "-169.0")
        self.assertEqual(app.box_mm["Y"].value, "-112.7")
        app.last_depth[95:106, 115:126] = 500
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.box_mm["Z"].value, "500")
        self.assertIn("không đảm bảo", app.center_depth.value)
        app.last_depth[95:106, 115:126] = 499
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.box_mm["Z"].value, "-")
        self.assertIn("499 mm", app.center_depth.value)
        app.last_depth = None
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.center_depth.value, "không có luồng depth")
        TeachPendant._update_box_panel(app, [], off_x=80, work_w=640)
        self.assertEqual(app.center_depth.value, "không thấy hộp")
        self.assertEqual(app.box_mm["Z"].value, "-")

    def test_depth_flip_aligns_mirrored_frame(self):
        depth = np.array([[0, 1000, 2000]], dtype=np.uint16)
        np.testing.assert_array_equal(_orient_depth(depth, False), [[0, 1000, 2000]])
        np.testing.assert_array_equal(_orient_depth(depth, True), [[2000, 1000, 0]])

    def test_outside_depth_area_does_not_use_edge_pixels(self):
        class Value:
            value = None

            def set(self, value):
                self.value = value

        app = SimpleNamespace(
            last_depth=np.full((FRAME_H, FRAME_W), 1000, dtype=np.uint16),
            center_depth=Value(),
            box_px={key: Value() for key in BOX_KEYS},
            box_mm={key: Value() for key in BOX_KEYS},
        )
        box = SimpleNamespace(cx=20, cy=100, angle=0, corners=np.array(
            [[10, 90], [30, 90], [30, 110], [10, 110]]
        ))
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.center_depth.value, "tâm hộp ngoài vùng depth")
        self.assertEqual(app.box_mm["Z"].value, "-")


if __name__ == "__main__":
    unittest.main()
