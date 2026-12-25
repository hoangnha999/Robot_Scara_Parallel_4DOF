import builtins
import ctypes
import logging
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

import run
from vision.astra_camera import (
    AstraCamera, _copy_depth_frame, _DepthFrame, _DepthProcess, _depth_frame_to_mm, _depth_worker, depth_at,
)
from vision.box_detector import pixel_to_mm
from giaodien.gui.main_window import (
    BOX_KEYS, FRAME_H, FRAME_W, TeachPendant, TransformSheet, _calculate_translation, _depth_text_at, _draw_axes,
    _orient_depth, _transform_point, _zone_rect,
)


_camera_z_config_patch = patch(
    "giaodien.gui.main_window._load_camera_z_config", return_value=655.0,
)


def setUpModule():
    _camera_z_config_patch.start()


def tearDownModule():
    _camera_z_config_patch.stop()


def _fake_depth_worker(connection):
    connection.send(("ready", None))
    while True:
        command = connection.recv()
        if command == "close":
            connection.send(("closed", None))
            connection.close()
            return
        if command == "read":
            connection.send(("frame", _DepthFrame(1, 1, 2, 1, (650).to_bytes(2, "little"))))


def _crashing_depth_worker(connection):
    os._exit(7)


def _depth_worker_crashes_on_read(connection):
    connection.send(("ready", None))
    connection.recv()
    os._exit(7)


def _unresponsive_depth_worker(connection):
    connection.send(("ready", None))
    connection.recv()
    time.sleep(30)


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
                    stride=6,
                    dataSize=6,
                    videoMode=SimpleNamespace(pixelFormat=pixel_format),
                    get_buffer_as_uint16=lambda raw=raw: np.array(raw, dtype=np.uint16),
                )
                result = _depth_frame_to_mm(_copy_depth_frame(frame, openni2))
                np.testing.assert_array_equal(result, expected)

    def test_unsupported_depth_pixel_format_reports_error(self):
        frame = SimpleNamespace(
            width=1,
            height=1,
            stride=2,
            dataSize=2,
            videoMode=SimpleNamespace(pixelFormat=3),
            get_buffer_as_uint16=lambda: [1],
        )
        openni2 = SimpleNamespace(PIXEL_FORMAT_DEPTH_1_MM=1, PIXEL_FORMAT_DEPTH_100_UM=2)

        with self.assertRaisesRegex(RuntimeError, "pixel format"):
            _copy_depth_frame(frame, openni2)

    def test_depth_rows_with_padding_are_copied_correctly(self):
        openni2 = SimpleNamespace(PIXEL_FORMAT_DEPTH_1_MM=1, PIXEL_FORMAT_DEPTH_100_UM=2)
        buffer = (ctypes.c_uint16 * 6)(600, 700, 999, 800, 900, 999)
        frame = SimpleNamespace(width=2, height=2, stride=6, dataSize=12,
                                videoMode=SimpleNamespace(pixelFormat=1),
                                get_buffer_as_uint16=lambda: buffer)
        copied = _copy_depth_frame(frame, openni2)
        buffer[0] = 0
        result = _depth_frame_to_mm(copied)
        np.testing.assert_array_equal(result, [[600, 700], [800, 900]])

    def test_invalid_depth_metadata_is_rejected_before_accessing_buffer(self):
        openni2 = SimpleNamespace(PIXEL_FORMAT_DEPTH_1_MM=1, PIXEL_FORMAT_DEPTH_100_UM=2)
        get_buffer = Mock()
        frame = SimpleNamespace(width=2, height=2, stride=2, dataSize=4,
                                videoMode=SimpleNamespace(pixelFormat=1),
                                get_buffer_as_uint16=get_buffer)
        with self.assertRaisesRegex(RuntimeError, "stride"):
            _copy_depth_frame(frame, openni2)
        get_buffer.assert_not_called()

    def test_invalid_worker_payload_is_rejected(self):
        frame = _DepthFrame(2, 2, 4, 1, b"\x00\x00")
        with self.assertRaisesRegex(RuntimeError, "không hợp lệ"):
            _depth_frame_to_mm(frame)


class CameraLifecycleTests(unittest.TestCase):
    def test_depth_worker_copies_frame_before_releasing_it(self):
        class Frame:
            width, height, stride, dataSize = 2, 1, 4, 4
            videoMode = SimpleNamespace(pixelFormat=1)

            def __init__(self):
                self.buffer = np.array([650, 700], dtype=np.uint16)

            def get_buffer_as_uint16(self):
                return self.buffer

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                self.buffer[:] = 0

        frame = Frame()
        depth = SimpleNamespace(start=Mock(), read_frame=Mock(return_value=frame), stop=Mock())
        device = SimpleNamespace(create_depth_stream=Mock(return_value=depth))
        binding = SimpleNamespace(
            initialize=Mock(), unload=Mock(), Device=SimpleNamespace(open_any=Mock(return_value=device)),
            PIXEL_FORMAT_DEPTH_1_MM=1, PIXEL_FORMAT_DEPTH_100_UM=2,
        )
        connection = SimpleNamespace(recv=Mock(side_effect=["read", "close"]), send=Mock(), close=Mock())
        original_import = builtins.__import__

        def guarded_import(name, *args, **kwargs):
            if name == "numpy" or name.startswith("numpy."):
                raise AssertionError("The OpenNI worker must not import NumPy")
            return original_import(name, *args, **kwargs)

        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "depth.log"
            with patch.dict("sys.modules", {"openni": SimpleNamespace(openni2=binding)}), \
                    patch("vision.astra_camera.DEPTH_LOG", log), \
                    patch("vision.astra_camera.os.path.isdir", return_value=False), \
                    patch("vision.astra_camera.faulthandler.enable"), \
                    patch("vision.astra_camera.faulthandler.disable"), \
                    patch("builtins.__import__", side_effect=guarded_import):
                _depth_worker(connection)
            output = log.read_text(encoding="utf-8")
        messages = [call.args[0] for call in connection.send.call_args_list]
        self.assertEqual(messages[0], ("ready", None))
        self.assertEqual(messages[1][0], "frame")
        np.testing.assert_array_equal(_depth_frame_to_mm(messages[1][1]), [[650, 700]])
        self.assertEqual(messages[2], ("closed", None))
        self.assertIn("giải phóng khung depth đầu tiên", output)
        depth.stop.assert_called_once()
        binding.unload.assert_called_once()

    def test_depth_process_transfers_frames_and_stops(self):
        worker = _DepthProcess()
        with patch("vision.astra_camera._depth_worker", _fake_depth_worker):
            worker.start()
            process = worker._process
            try:
                np.testing.assert_array_equal(worker.read(), np.array([[650]], dtype=np.uint16))
            finally:
                worker.close()
        self.assertIsNone(worker._process)
        with self.assertRaises(ValueError):
            process.is_alive()

    def test_crashed_depth_process_reports_failure_and_is_cleaned(self):
        worker = _DepthProcess()
        with patch("vision.astra_camera._depth_worker", _crashing_depth_worker):
            with self.assertRaisesRegex(RuntimeError, "Tiến trình OpenNI đã dừng"):
                worker.start()
        self.assertIsNone(worker._process)

    def test_depth_process_crash_during_read_is_reported(self):
        worker = _DepthProcess()
        with patch("vision.astra_camera._depth_worker", _depth_worker_crashes_on_read):
            worker.start()
            try:
                with self.assertRaisesRegex(RuntimeError, "Tiến trình OpenNI đã dừng"):
                    worker.read()
            finally:
                worker.close()
        self.assertIsNone(worker._process)

    def test_unresponsive_depth_process_is_terminated(self):
        worker = _DepthProcess()
        with patch("vision.astra_camera._depth_worker", _unresponsive_depth_worker), \
                patch("vision.astra_camera.DEPTH_READ_TIMEOUT", 0.1), \
                patch("vision.astra_camera.DEPTH_CLOSE_TIMEOUT", 0.1):
            worker.start()
            with self.assertRaisesRegex(RuntimeError, "không phản hồi"):
                worker.read()
            with self.assertRaisesRegex(RuntimeError, "Lỗi đóng OpenNI"):
                worker.close()
        self.assertIsNone(worker._process)

    def test_rgb_and_depth_frames_are_combined(self):
        rgb_frame = np.zeros((2, 2, 3), dtype=np.uint8)
        depth_frame = np.full((2, 2), 650, dtype=np.uint16)
        depth = SimpleNamespace(start=Mock(), read=Mock(return_value=depth_frame), close=Mock())
        rgb = SimpleNamespace(isOpened=lambda: True, read=Mock(return_value=(True, rgb_frame)), release=Mock())
        camera = AstraCamera()

        with patch("vision.astra_camera._DepthProcess", return_value=depth), \
                patch("vision.astra_camera._open_rgb", return_value=rgb):
            self.assertIn("Astra/OpenNI2", camera.open())
            actual_rgb, actual_depth = camera.read()
            camera.close()

        self.assertIs(actual_rgb, rgb_frame)
        self.assertIs(actual_depth, depth_frame)
        depth.close.assert_called_once()
        rgb.release.assert_called_once()

    def test_camera_diagnostics_persists_milestones(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(run, "PROJECT_ROOT", Path(directory)), \
                    patch.object(run.faulthandler, "enable") as enable, \
                    patch.object(run.faulthandler, "disable") as disable:
                with run.camera_diagnostics() as warning:
                    self.assertIsNone(warning)
                    logging.getLogger("scara.camera").info("Camera milestone")
                output = (Path(directory) / "giaodien" / "Log" / "camera_diagnostic.log").read_text(encoding="utf-8")
        self.assertIn("Camera milestone", output)
        enable.assert_called_once()
        disable.assert_called_once()

    def test_first_frame_stages_are_recorded(self):
        app = SimpleNamespace(
            _camera_job=None, camera_opened=True, _camera_first_frame=True,
            camera=SimpleNamespace(read=Mock(return_value=("frame", None))),
            _render_with_loading=Mock(), _update_camera=Mock(), after=Mock(return_value="next-job"),
        )
        with self.assertLogs("scara.camera", level="INFO") as logs:
            TeachPendant._update_camera(app)
        self.assertIn("Đã đọc khung hình đầu tiên", logs.output[0])
        self.assertIn("Đã hiển thị khung hình đầu tiên", logs.output[1])
        self.assertFalse(app._camera_first_frame)
        self.assertEqual(app._camera_job, "next-job")

    def test_partial_depth_open_is_cleaned_before_rgb_fallback(self):
        events = []
        depth = SimpleNamespace(
            start=Mock(side_effect=RuntimeError("depth failed")),
            close=Mock(side_effect=lambda: events.append("depth stopped")),
        )
        rgb = SimpleNamespace(isOpened=lambda: True, release=Mock())
        camera = AstraCamera()

        def open_rgb(*args):
            events.append("RGB opened")
            return rgb

        with patch("vision.astra_camera._DepthProcess", return_value=depth), \
                patch("vision.astra_camera._open_rgb", side_effect=open_rgb):
            status = camera.open()

        self.assertIn("fallback", status)
        self.assertEqual(events, ["depth stopped", "RGB opened"])
        self.assertIsNone(camera._depth)
        camera.close()
        rgb.release.assert_called_once()

    def test_close_releases_other_resources_and_reports_errors(self):
        camera = AstraCamera()
        camera._depth = SimpleNamespace(close=Mock(side_effect=RuntimeError("stop failed")))
        camera._opencv = SimpleNamespace(release=Mock())
        rgb = camera._opencv

        with self.assertRaisesRegex(RuntimeError, "stop failed"):
            camera.close()
        rgb.release.assert_called_once()
        self.assertIsNone(camera._opencv)

    def test_closing_camera_cancels_the_scheduled_update(self):
        app = SimpleNamespace(
            _camera_job="old-job", _static_job=None, camera_opened=True, camera=SimpleNamespace(close=Mock()),
            _stop_vision=Mock(), after_cancel=Mock(), camera_status=SimpleNamespace(set=Mock()),
            _reset_display=Mock(), _log=Mock(),
        )
        TeachPendant._close_camera(app)
        app.after_cancel.assert_called_once_with("old-job")
        app.camera.close.assert_called_once()
        self.assertIsNone(app._camera_job)
        self.assertFalse(app.camera_opened)

    def test_render_error_closes_camera_and_stops_vision(self):
        app = SimpleNamespace(
            _camera_job="running-job", camera_opened=True, _camera_first_frame=True,
            camera=SimpleNamespace(read=Mock(return_value=("frame", None)), close=Mock()),
            _render_with_loading=Mock(side_effect=RuntimeError("render failed")),
            _stop_vision=Mock(), _reset_display=Mock(), camera_status=SimpleNamespace(set=Mock()),
            _log=Mock(), after=Mock(),
        )
        with patch("giaodien.gui.main_window.messagebox.showerror") as showerror:
            TeachPendant._update_camera(app)
        app.camera.close.assert_called_once()
        app._stop_vision.assert_called_once()
        app._reset_display.assert_called_once()
        app.after.assert_not_called()
        showerror.assert_called_once()
        self.assertFalse(app.camera_opened)
        self.assertIsNone(app._camera_job)


class CenterDepthTests(unittest.TestCase):
    def test_configured_camera_z_controls_projection_and_height(self):
        class Value:
            def __init__(self):
                self.value = None

            def set(self, value):
                self.value = value

        app = SimpleNamespace(
            camera_z_mm=700,
            last_depth=np.full((FRAME_H, FRAME_W), 630, dtype=np.uint16),
            center_depth=Value(),
            object_height=Value(),
            box_px={key: Value() for key in BOX_KEYS},
            box_mm={key: Value() for key in BOX_KEYS},
        )
        box = SimpleNamespace(cx=200, cy=100, angle=0, corners=np.array(
            [[180, 90], [220, 90], [220, 110], [180, 110]]
        ))

        TeachPendant._update_box_panel(app, [box], off_x=80, work_w=640)

        expected_x, expected_y = pixel_to_mm(200, 100, 700, 640, FRAME_H)
        self.assertEqual(app.camera_point, (expected_x, expected_y, 700))
        self.assertEqual(app.box_mm["Z"].value, "700")
        self.assertEqual(app.object_height.value, "70.0 mm")
    def test_full_frame_and_center_crop_produce_same_camera_coordinates(self):
        # Source pixel (900, 300) in a 1280×720 frame, at the same assumed depth.
        full = pixel_to_mm(450, 150, 655, 640, 360)
        cropped = pixel_to_mm(370, 150, 655, 480, 360)
        np.testing.assert_allclose(full, cropped)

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
            camera_z_mm=655,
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
            camera_z_mm=655,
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
        self.assertEqual((app.box_mm["W"].value, app.box_mm["H"].value), ("67.1", "33.6"))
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

    def test_snapshot_uses_configured_z_for_box_size(self):
        box = SimpleNamespace(cx=200, cy=100, angle=0, conf=None, corners=np.array(
            [[180, 90], [220, 90], [220, 110], [180, 110]]
        ))
        app = SimpleNamespace(camera_z_mm=700)
        measured = TeachPendant._measure_box(app, box, work_w=640)
        self.assertEqual(measured["z_mm"], 700)
        self.assertEqual(measured["x_mm"], pixel_to_mm(200, 100, 700, 640, FRAME_H)[0])
        np.testing.assert_allclose((measured["w_mm"], measured["h_mm"]), (71.71, 35.85), atol=0.01)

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
            camera_z_mm=655,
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
    def test_preview_remains_available_during_yolo_warmup_and_stops_db19(self):
        import tkinter as tk

        try:
            app = TeachPendant()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        started, release = threading.Event(), threading.Event()

        def detect(_image, enhance_lighting=False):
            started.set()
            if not release.wait(5):
                raise TimeoutError("test warmup did not finish")
            return []

        try:
            app.withdraw()
            app.camera_opened = True
            app.use_yolo.set(True)
            app.yolo = SimpleNamespace(_model=object(), detect=Mock(side_effect=detect))
            app.vision_gate.arm()
            frame = np.full((360, 640, 3), 123, dtype=np.uint8)

            app._render_with_loading(frame, None)

            self.assertTrue(started.wait(1))
            self.assertFalse(app._yolo_warmup.done())
            self.assertEqual(app.camera_photo.width(), 640)
            self.assertEqual(app.center_depth.get(), "đang khởi động YOLO")
            self.assertIsNone(app.last_render)
            self.assertFalse(app.vision_gate.armed)
            with self.assertRaisesRegex(ValueError, "chờ khung hình"):
                app._vision_configuration()

            app._render_with_loading(frame, None)
            self.assertEqual(app.yolo.detect.call_count, 1)
            release.set()
            app._yolo_warmup.result(timeout=5)
            app._render_with_loading(frame, None)
            self.assertEqual(app.last_render["detector"], "yolo")
            self.assertEqual(app.yolo.detect.call_count, 2)
        finally:
            release.set()
            if app._yolo_warmup is not None:
                try:
                    app._yolo_warmup.result(timeout=5)
                except Exception:
                    pass
            app.camera_opened = False
            app.destroy()

    def test_preloaded_yolo_detects_on_first_camera_frame(self):
        import tkinter as tk

        try:
            app = TeachPendant()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        try:
            app.withdraw()
            app.use_yolo.set(True)
            app.yolo = SimpleNamespace(_model=object(), detect=Mock(return_value=[]))

            app.preload_yolo()
            app._yolo_warmup.result(timeout=5)
            app.camera_opened = True
            app._render_with_loading(np.zeros((720, 1280, 3), dtype=np.uint8), None)

            self.assertEqual(app.last_render["detector"], "yolo")
            self.assertEqual(app.yolo.detect.call_count, 2)
        finally:
            app.camera_opened = False
            app.destroy()

    def test_yolo_warmup_failure_is_reported_before_classic_fallback(self):
        import tkinter as tk

        try:
            app = TeachPendant()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        try:
            app.withdraw()
            app.camera_opened = True
            app.use_yolo.set(True)
            app.yolo = SimpleNamespace(detect=Mock(side_effect=RuntimeError("model failed")))
            frame = np.zeros((360, 480, 3), dtype=np.uint8)
            app._render_with_loading(frame, None)
            with self.assertRaisesRegex(RuntimeError, "model failed"):
                app._yolo_warmup.result(timeout=5)
            with patch("giaodien.gui.main_window.detect_boxes", return_value=[]), \
                    self.assertLogs("scara.camera", level="ERROR"):
                app._render_with_loading(frame, None)
            self.assertFalse(app.use_yolo.get())
            self.assertEqual(app.last_render["detector"], "classic")
            self.assertIn("model failed", app.log_text.get("1.0", "end"))
        finally:
            app.camera_opened = False
            app.destroy()

    def test_static_preview_retries_and_cancels_when_closed(self):
        import tkinter as tk

        try:
            app = TeachPendant()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        started, release = threading.Event(), threading.Event()

        def detect(_image, enhance_lighting=False):
            started.set()
            if not release.wait(5):
                raise TimeoutError("test warmup did not finish")
            return []

        try:
            app.withdraw()
            app.use_yolo.set(True)
            app.yolo = SimpleNamespace(_model=object(), detect=Mock(side_effect=detect))
            app.static_frame = np.zeros((360, 480, 3), dtype=np.uint8)
            app._rerender_static()
            self.assertTrue(started.wait(1))
            self.assertIsNotNone(app._static_job)
            app._close_camera()
            self.assertIsNone(app._static_job)
            self.assertIsNone(app.static_frame)
            release.set()
            app._yolo_warmup.result(timeout=5)
        finally:
            release.set()
            app.destroy()

    def test_default_color_view_preserves_camera_aspect_and_edges(self):
        import tkinter as tk

        try:
            app = TeachPendant()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        try:
            app.withdraw()
            app.use_zone.set(False)
            app._detect_boxes = lambda work: []
            self.assertEqual(app.view_mode.get(), "rgb")
            self.assertEqual((app.blank_color_photo.width(), app.blank_color_photo.height()), (640, 360))
            self.assertEqual(app.color_res.get(), "-")
            self.assertEqual(app.rgb_source_size.get(), "-")
            self.assertEqual(app.rgb_work_size.get(), "-")

            for height, width in ((720, 1280), (480, 640)):
                with self.subTest(width=width, height=height):
                    frame = np.zeros((height, width, 3), dtype=np.uint8)
                    frame[:, :width // 8] = 40
                    frame[:, -width // 8:] = 200
                    app._render_frame(frame, None)
                    preview_size = (640, 360) if (width, height) == (1280, 720) else (480, 360)
                    self.assertEqual((app.camera_photo.width(), app.camera_photo.height()), preview_size)
                    self.assertEqual(app.last_color.shape[:2], (360, 360 * width // height))
                    self.assertEqual(app.last_render["annotated"].shape[:2], (height, width))
                    self.assertEqual(int(app.last_color[180, 0, 0]), 40)
                    self.assertEqual(int(app.last_color[180, -1, 0]), 200)
                    self.assertEqual(app.color_res.get(), f"{width}×{height} → {preview_size[0]}×{preview_size[1]}")
                    self.assertEqual(app.rgb_source_size.get(), f"{width}×{height}")
                    self.assertEqual(app.rgb_work_size.get(), f"{360 * width // height}×360")

            app.view_mode.set("standard")
            app._render_frame(np.zeros((720, 1280, 3), dtype=np.uint8), None)
            self.assertEqual(app.rgb_source_size.get(), "1280×720")
            self.assertEqual(app.rgb_work_size.get(), "480×360")
            app.view_mode.set("rgb")
            app._reset_display()
            self.assertEqual(app.color_res.get(), "-")
            self.assertEqual(app.rgb_source_size.get(), "-")
            self.assertEqual(app.rgb_work_size.get(), "-")
            self.assertEqual(str(app.camera_label.cget("image")), str(app.blank_color_photo))
        finally:
            app.destroy()

    def test_depth_display_is_not_side_by_side_and_measurements_remain_available(self):
        import tkinter as tk

        from giaodien.gui.main_window import _colorize_depth

        try:
            app = TeachPendant()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        try:
            app.withdraw()
            app.use_zone.set(False)
            box = SimpleNamespace(
                cx=240, cy=180, w=60, h=30, angle=0, conf=None,
                corners=np.array([[210, 165], [270, 165], [270, 195], [210, 195]]),
            )
            app._detect_boxes = lambda work: [box]
            frame = np.zeros((360, 480, 3), dtype=np.uint8)
            depth = np.full((480, 640), 1000, dtype=np.uint16)

            with patch("giaodien.gui.main_window._colorize_depth", wraps=_colorize_depth) as colorize:
                app._render_frame(frame, depth)
                self.assertEqual(app.color_panel.winfo_manager(), "pack")
                self.assertEqual(app.depth_panel.winfo_manager(), "")
                self.assertEqual(app.center_depth.get(), "1000 mm")
                self.assertNotEqual(app.box_mm["W"].get(), "-")
                colorize.assert_not_called()

                app._toggle_view()
                app._render_frame(frame, depth)
                self.assertEqual(app.color_panel.winfo_manager(), "")
                self.assertEqual(app.depth_panel.winfo_manager(), "pack")
                self.assertEqual((app.depth_photo.width(), app.depth_photo.height()), (480, 360))
                self.assertEqual(app.depth_res.get(), "640×480 → 480×360")
                colorize.assert_called_once()

                app._toggle_view()
                self.assertEqual(app.view_mode.get(), "rgb")
                self.assertEqual(app.color_panel.winfo_manager(), "pack")
                self.assertEqual(app.depth_panel.winfo_manager(), "")
        finally:
            app.destroy()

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
            app.view_mode.set("standard")
            app._apply_view()
            app.use_yolo.set(False)
            app.static_frame = np.zeros((720, 1280, 3), dtype=np.uint8)
            app.static_frame[:, :, 0] = np.arange(1280, dtype=np.uint16) % 256
            crops = []
            app._detect_boxes = lambda work: crops.append(work.copy()) or []
            app._render_frame(app.static_frame, None)
            app.update()

            def event_at(x, y):
                image_x = (app.camera_label.winfo_width() - app.camera_photo.width()) / 2
                image_y = (app.camera_label.winfo_height() - app.camera_photo.height()) / 2
                display_scale = app.camera_photo.width() / app.last_render["annotated"].shape[1]
                scale = app.last_render["scale"] * display_scale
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

    @patch("giaodien.gui.main_window._load_saved_translation", return_value=None)
    def test_sheet_manual_and_live_modes_and_stale_data(self, _load_translation):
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
