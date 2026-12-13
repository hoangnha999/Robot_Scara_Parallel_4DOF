from types import SimpleNamespace
import unittest

import numpy as np

from src.vision.astra_camera import _depth_frame_to_mm, depth_at
from src.gui.main_window import (
    BOX_KEYS, FRAME_H, FRAME_W, TeachPendant, TransformSheet, _calculate_translation, _depth_text_at, _draw_axes,
    _orient_depth, _transform_point, _zone_rect,
)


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

    def test_calibrated_angle_tracks_live_box_angle_and_clears(self):
        class Value:
            value = None

            def set(self, value):
                self.value = value

        app = SimpleNamespace(
            last_depth=None,
            center_depth=Value(),
            object_height=Value(),
            box_px={key: Value() for key in BOX_KEYS},
            box_mm={key: Value() for key in BOX_KEYS},
        )
        box = SimpleNamespace(cx=240, cy=180, angle=0, corners=np.array(
            [[220, 170], [260, 170], [260, 190], [220, 190]]
        ))
        for angle, expected in ((30, "+150.0°"), (-30, "-150.0°"), (0, "+180.0°")):
            box.angle = angle
            TeachPendant._update_box_panel(app, [box])
            self.assertEqual(app.box_mm["angle"].value, f"{angle:+.1f}°")
            self.assertEqual(app.box_mm["angle_calib"].value, expected)
        TeachPendant._update_box_panel(app, [])
        self.assertEqual(app.box_mm["angle_calib"].value, "-")

    def test_box_center_is_used_and_missing_box_clears_value(self):
        class Value:
            def __init__(self):
                self.value = None

            def set(self, value):
                self.value = value

        app = SimpleNamespace(
            last_depth=np.full((FRAME_H, FRAME_W), 1000, dtype=np.uint16),
            center_depth=Value(),
            object_height=Value(),
            box_px={key: Value() for key in BOX_KEYS},
            box_mm={key: Value() for key in BOX_KEYS},
        )
        app.last_depth[95:106, 115:126] = 1500
        box = SimpleNamespace(cx=200, cy=100, angle=0, corners=np.array(
            [[180, 90], [220, 90], [220, 110], [180, 110]]
        ))

        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.center_depth.value, "1500 mm")
        self.assertEqual(app.box_mm["Z"].value, "655")
        self.assertEqual(app.box_mm["X"].value, "-201.3")
        self.assertEqual(app.box_mm["Y"].value, "-134.2")
        self.assertEqual(app.camera_point[2], 655)
        self.assertIn("-845.0 mm", app.object_height.value)
        app.last_depth[95:106, 115:126] = 630
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.center_depth.value, "630 mm")
        self.assertEqual(app.object_height.value, "25.0 mm")
        app.last_depth[95:106, 115:126] = 655
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.object_height.value, "0.0 mm")
        app.last_depth[95:106, 115:126] = 0
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.center_depth.value, "tâm không có tín hiệu depth")
        self.assertEqual(app.box_mm["Z"].value, "655")
        self.assertEqual(app.camera_point[2], 655)
        self.assertEqual(app.box_mm["W"].value, "-")
        self.assertEqual(app.object_height.value, "-")
        app.last_depth[95:106, 115:126] = 550
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertIn("550 mm (dưới 600 mm, không đảm bảo)", app.center_depth.value)
        self.assertIn("105.0 mm (depth dưới 600 mm, không đảm bảo)", app.object_height.value)
        self.assertEqual(app.box_mm["Z"].value, "655")
        self.assertEqual(app.box_mm["X"].value, "-201.3")
        self.assertEqual(app.box_mm["Y"].value, "-134.2")
        app.last_depth[95:106, 115:126] = 500
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.box_mm["Z"].value, "655")
        self.assertIn("không đảm bảo", app.center_depth.value)
        app.last_depth[95:106, 115:126] = 499
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.box_mm["Z"].value, "655")
        self.assertIn("499 mm", app.center_depth.value)
        app.last_depth = None
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.center_depth.value, "không có luồng depth")
        self.assertEqual(app.box_mm["Z"].value, "655")
        TeachPendant._update_box_panel(app, [], off_x=80, work_w=640)
        self.assertEqual(app.center_depth.value, "không thấy hộp")
        self.assertEqual(app.box_mm["Z"].value, "-")
        self.assertIsNone(app.camera_point)
        self.assertEqual(app.object_height.value, "-")

    def test_snapshot_uses_fixed_z_and_real_depth_for_box_size(self):
        box = SimpleNamespace(cx=200, cy=100, angle=0, conf=None, corners=np.array(
            [[180, 90], [220, 90], [220, 110], [180, 110]]
        ))
        app = SimpleNamespace(last_depth=np.full((FRAME_H, FRAME_W), 630, dtype=np.uint16))
        measured = TeachPendant._measure_box(app, box, off_x=80, work_w=640)
        self.assertEqual(measured["z_mm"], 655)
        self.assertAlmostEqual(measured["x_mm"], -201.3060906)
        self.assertIsNotNone(measured["w_mm"])
        app.last_depth = None
        no_depth = TeachPendant._measure_box(app, box, off_x=80, work_w=640)
        self.assertEqual(no_depth["z_mm"], 655)
        self.assertEqual(no_depth["x_mm"], measured["x_mm"])
        self.assertIsNone(no_depth["w_mm"])

    def test_transform_realtime_receives_fixed_z_only_from_running_camera(self):
        class Sheet:
            point = None

            def winfo_exists(self):
                return True

            def set_camera_point(self, point):
                self.point = point

        sheet = Sheet()
        app = SimpleNamespace(_sheets={"transform": sheet}, camera_point=(1, 2, 655), camera_opened=True)
        TeachPendant._update_transform_sheet(app)
        self.assertEqual(sheet.point, (1, 2, 655))
        app.camera_opened = False
        TeachPendant._update_transform_sheet(app)
        self.assertIsNone(sheet.point)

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
            object_height=Value(),
            box_px={key: Value() for key in BOX_KEYS},
            box_mm={key: Value() for key in BOX_KEYS},
        )
        box = SimpleNamespace(cx=20, cy=100, angle=0, corners=np.array(
            [[10, 90], [30, 90], [30, 110], [10, 110]]
        ))
        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)
        self.assertEqual(app.center_depth.value, "tâm hộp ngoài vùng depth")
        self.assertEqual(app.box_mm["Z"].value, "655")
        self.assertEqual(app.object_height.value, "-")


class ZoneTests(unittest.TestCase):
    def test_zone_is_centered_and_constrained_to_frame(self):
        self.assertEqual(_zone_rect(480, 60), (132, 72, 216))
        self.assertEqual(_zone_rect(480, 60, (500, -500)), (264, 0, 216))
        self.assertEqual(_zone_rect(640, 60, (20, 10)), (232, 82, 216))

    def test_drag_moves_detection_region_and_handles_rgb_scale(self):
        import tkinter as tk

        try:
            app = TeachPendant()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        try:
            app.static_frame = np.zeros((720, 1280, 3), dtype=np.uint8)
            app.static_frame[:, :, 0] = np.arange(1280, dtype=np.uint16) % 256
            crops = []
            app._detect_boxes = lambda work: crops.append(work.copy()) or []
            app._render_frame(app.static_frame, None)
            app.update()

            def event_at(x, y):
                image_x = (app.camera_label.winfo_width() - app.camera_photo.width()) / 2
                image_y = (app.camera_label.winfo_height() - app.camera_photo.height()) / 2
                scale = app.last_render["scale"]
                return SimpleNamespace(x=image_x + x * scale, y=image_y + y * scale)

            app._start_zone_drag(event_at(150, 90))
            app._move_zone_drag(event_at(230, 130))
            app._end_zone_drag(None)
            self.assertEqual(app.last_render["zone"], (212, 112, 216))
            np.testing.assert_array_equal(crops[-1], app.last_color[112:328, 212:428])

            app._start_zone_drag(event_at(0, 0))
            app._move_zone_drag(event_at(100, 100))
            self.assertEqual(app.last_render["zone"], (212, 112, 216))

            app.view_mode.set("rgb")
            app._apply_view()
            app.update()
            self.assertEqual(app.last_render["scale"], 2)
            self.assertEqual(app.last_render["zone"], (292, 112, 216))
            app._start_zone_drag(event_at(310, 130))
            app._move_zone_drag(event_at(1000, 1000))
            app._end_zone_drag(None)
            self.assertEqual(app.last_render["zone"], (424, 144, 216))
            np.testing.assert_array_equal(crops[-1], app.last_color[144:360, 424:640])
            app.use_zone.set(False)
            app._on_zone_changed()
            app._start_zone_drag(event_at(450, 160))
            self.assertIsNone(app._zone_drag)

            frame = app.static_frame
            app.static_frame = None
            app.camera_opened = True
            app.use_zone.set(True)
            app._render_frame(frame, None)
            app._start_zone_drag(event_at(450, 160))
            app._move_zone_drag(event_at(400, 160))
            app._render_frame(frame, None)
            app._end_zone_drag(None)
            self.assertEqual(app.last_render["zone"], (374, 144, 216))
            np.testing.assert_array_equal(crops[-1], app.last_color[144:360, 374:590])
        finally:
            app.camera_opened = False
            app.destroy()


class TransformTests(unittest.TestCase):
    def test_camera_to_robot_with_translation(self):
        matrix = [[0, -1, 0, 100], [-1, 0, 0, 200], [0, 0, -1, 300], [0, 0, 0, 1]]
        np.testing.assert_array_equal(_transform_point(matrix, [10, 20, 30]), [80, 190, 270, 1])

    def test_inverse_recovers_camera_point_and_rejects_singular_matrix(self):
        matrix = [[2, 1, 0, 60], [0, 3, 0, 380], [0, 0, -1, 560], [0, 0, 0, 1]]
        robot = _transform_point(matrix, [100, 250, 650])
        np.testing.assert_allclose(_transform_point(matrix, robot[:3], inverse=True), [100, 250, 650, 1])
        matrix[1] = [0, 0, 0, 380]
        with self.assertRaisesRegex(ValueError, "suy biến"):
            _transform_point(matrix, robot[:3], inverse=True)

    def test_translation_uses_full_rotation_and_validates_inputs(self):
        matrix = [[0, -1, 0, 0], [-1, 0, 0, 0], [0, 0, -1, 0], [0, 0, 0, 1]]
        np.testing.assert_array_equal(
            _calculate_translation(matrix, [100, 250, 650], [-190, 280, -90]), [60, 380, 560])
        matrix[0][:3] = [1, 2, 3]
        np.testing.assert_array_equal(
            _calculate_translation(matrix, [1, 2, 3], [20, 30, 40]), [6, 31, 43])
        with self.assertRaises(ValueError):
            _calculate_translation(matrix, [1, float("inf"), 3], [20, 30, 40])

    def test_rejects_nonfinite_and_nonhomogeneous_values(self):
        matrix = [[0, -1, 0, 100], [-1, 0, 0, 200], [0, 0, -1, 300], [0, 0, 0, 1]]
        with self.assertRaises(ValueError):
            _transform_point(matrix, [10, float("nan"), 30])
        matrix[3][3] = 0
        with self.assertRaises(ValueError):
            _transform_point(matrix, [10, 20, 30])

    def test_sheet_manual_and_live_modes_and_stale_data(self):
        import tkinter as tk

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        root.withdraw()
        root.camera_point = None
        root.camera_opened = False
        try:
            sheet = TransformSheet(root)
            for row, value in enumerate(("100", "200", "300")):
                sheet.matrix[row][3].set(value)
            for variable, value in zip(sheet.manual_point, ("10", "20", "30")):
                variable.set(value)
            self.assertEqual([v.get() for v in sheet.result], ["80.00", "190.00", "270.00", "1.00"])
            sheet.mode.set("live")
            sheet._mode_changed()
            self.assertEqual([sheet.matrix[row][3].get() for row in range(3)], ["60", "380", "560"])
            self.assertEqual(sheet.result[0].get(), "-")
            sheet.set_camera_point((1.1234, 2, 3))
            self.assertEqual([v.get() for v in sheet.result], ["58.00", "378.88", "557.00", "1.00"])
            sheet.matrix[0][3].set("70")
            self.assertEqual(sheet.result[0].get(), "68.00")
            sheet.set_camera_point(None)
            self.assertEqual(sheet.result[0].get(), "-")
            self.assertIn("Chưa có", sheet.status.get())
            sheet.mode.set("manual")
            sheet._mode_changed()
            self.assertEqual([sheet.matrix[row][3].get() for row in range(3)], ["100", "200", "300"])
            self.assertEqual(sheet.result[0].get(), "80.00")
            sheet.mode.set("live")
            sheet._mode_changed()
            self.assertEqual(sheet.matrix[0][3].get(), "70")
            sheet.mode.set("manual")
            sheet._mode_changed()
            sheet.matrix[0][3].set("bad")
            self.assertEqual(sheet.result[0].get(), "-")
            self.assertIn("Không tính được", sheet.status.get())
            sheet.mode.set("live")
            sheet._mode_changed()
            sheet.matrix[0][3].set("60")
            sheet.direction.set("inverse")
            sheet._mode_changed()
            for variable, value in zip(sheet.robot_input, ("-190", "280", "-90")):
                variable.set(value)
            self.assertEqual([v.get() for v in sheet.inverse_result], ["100.00", "250.00", "650.00"])
            self.assertEqual(sheet.result[3].get(), "1")
            sheet.set_camera_point((1, 2, 3))
            self.assertEqual([v.get() for v in sheet.inverse_result], ["100.00", "250.00", "650.00"])
            sheet.matrix[0][1].set("0")
            self.assertEqual(sheet.inverse_result[0].get(), "-")
            self.assertIn("suy biến", sheet.status.get())
            sheet.matrix[0][1].set("-1")
            sheet.direction.set("forward")
            sheet._mode_changed()
            self.assertEqual([v.get() for v in sheet.result], ["58.00", "379.00", "557.00", "1.00"])
            sheet.direction.set("translation")
            sheet._mode_changed()
            sheet.set_camera_point((100, 250, 650))
            self.assertEqual([v.get() for v in sheet.translation_result], ["60.00", "380.00", "560.00"])
            self.assertEqual(str(sheet.apply_translation.cget("state")), "normal")
            sheet.set_camera_point(None)
            self.assertEqual(str(sheet.apply_translation.cget("state")), "disabled")
            self.assertEqual(sheet.translation_result[0].get(), "-")
            sheet.set_camera_point((100.125, 250.25, 650.5))
            sheet._apply_translation()
            self.assertEqual(sheet.direction.get(), "forward")
            self.assertEqual([v.get() for v in sheet.live_translation], ["60.25", "380.125", "560.5"])
            self.assertEqual([v.get() for v in sheet.result], ["-190.00", "280.00", "-90.00", "1.00"])
            sheet.mode.set("manual")
            sheet._mode_changed()
            self.assertEqual([v.get() for v in sheet.manual_translation], ["bad", "200", "300"])
            sheet.direction.set("translation")
            sheet._mode_changed()
            self.assertEqual([v.get() for v in sheet.translation_result], ["-170.00", "290.00", "-60.00"])
            sheet._apply_translation()
            self.assertEqual([float(v.get()) for v in sheet.manual_translation], [-170, 290, -60])
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
