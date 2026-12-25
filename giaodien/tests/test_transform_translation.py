import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from giaodien.gui.main_window import FRAME_H, FRAME_W, TeachPendant, TransformSheet
from giaodien.plc.s7_controller import DEFAULT_VISION_DB_CONFIG
from vision.box_detector import Box


class SavedTranslationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "config" / "translation.json"
        self.path_patch = patch("giaodien.gui.main_window.TRANSLATION_FILE", self.path)
        self.path_patch.start()
        self.addCleanup(self.path_patch.stop)
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        self.root.camera_point = None
        self.root.camera_opened = False
        self.root._stop_vision = Mock()
        self.root._log = Mock()
        self.sheet = TransformSheet(self.root)

    def test_save_applies_to_both_modes_and_survives_restart(self):
        sheet = self.sheet
        for variable, value in zip(sheet.saved_translation_input, ("12.25", "-30", "655.125")):
            variable.set(value)
        self.assertEqual([v.get() for v in sheet.manual_translation], ["", "", ""])
        self.assertEqual([v.get() for v in sheet.live_translation], ["60", "380", "560"])

        sheet._save_translation()
        expected = ["12.25", "-30.0", "655.125"]
        self.assertEqual([v.get() for v in sheet.manual_translation], expected)
        self.assertEqual([v.get() for v in sheet.live_translation], expected)
        self.root._stop_vision.assert_called_once()
        for variable, value in zip(sheet.manual_point, ("1", "2", "3")):
            variable.set(value)
        self.assertEqual([v.get() for v in sheet.result], ["10.25", "-31.00", "652.12", "1.00"])
        self.assertEqual(sheet.xy_result.get(), "X = 10.25  Y = -31.00")
        sheet.mode.set("live")
        sheet._mode_changed()
        sheet.set_camera_point((1, 2, 3))
        self.assertEqual([v.get() for v in sheet.result], ["10.25", "-31.00", "652.12", "1.00"])
        self.assertEqual(sheet.xy_result.get(), "X = 10.25  Y = -31.00")

        sheet.manual_translation[0].set("999")
        self.assertEqual(sheet.live_translation[0].get(), "12.25")
        restored = TransformSheet(self.root)
        self.assertEqual([v.get() for v in restored.manual_translation], expected)
        self.assertEqual([v.get() for v in restored.live_translation], expected)
        self.assertEqual([v.get() for v in restored.saved_translation_input], expected)

    def test_invalid_input_does_not_change_saved_or_active_values(self):
        sheet = self.sheet
        for variable, value in zip(sheet.saved_translation_input, ("1", "2", "3")):
            variable.set(value)
        sheet._save_translation()
        contents = self.path.read_text(encoding="utf-8")
        self.root._stop_vision.reset_mock()
        sheet.saved_translation_input[1].set("nan")

        sheet._save_translation()

        self.assertEqual(self.path.read_text(encoding="utf-8"), contents)
        self.assertEqual([v.get() for v in sheet.live_translation], ["1.0", "2.0", "3.0"])
        self.root._stop_vision.assert_not_called()
        self.assertIn("số hữu hạn", sheet.saved_translation_status.get())

    def test_write_error_preserves_saved_and_active_values(self):
        sheet = self.sheet
        for variable, value in zip(sheet.saved_translation_input, ("1", "2", "3")):
            variable.set(value)
        sheet._save_translation()
        contents = self.path.read_text(encoding="utf-8")
        sheet.saved_translation_input[0].set("4")
        with patch("giaodien.gui.main_window.os.replace", side_effect=OSError("disk error")):
            sheet._save_translation()

        self.assertEqual(self.path.read_text(encoding="utf-8"), contents)
        self.assertEqual([v.get() for v in sheet.live_translation], ["1.0", "2.0", "3.0"])
        self.assertEqual(list(self.path.parent.glob(".translation-*.tmp")), [])
        self.assertIn("disk error", sheet.saved_translation_status.get())


class RobotPanelTests(unittest.TestCase):
    @patch("giaodien.gui.main_window._load_camera_z_config", return_value=655.0)
    def test_main_window_shows_camera_point_in_robot_coordinates(self, _load_camera_z_config):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "translation.json"
            path.write_text('{"translation_mm": [100, 200, 300]}', encoding="utf-8")
            with patch("giaodien.gui.main_window.TRANSLATION_FILE", path):
                try:
                    app = TeachPendant()
                except tk.TclError as exc:
                    self.skipTest(f"Tk display unavailable: {exc}")
                try:
                    app.withdraw()
                    shown = lambda: [variable.get() for variable in app.robot_xy.values()]
                    app.camera_point = (10, 20, 655)
                    app._update_robot_panel()
                    self.assertEqual(shown(), ["80.0", "190.0"])

                    app._open_sheet("transform")
                    app._sheets["transform"].live_translation[0].set("150")
                    self.assertEqual(shown(), ["130.0", "190.0"])

                    app._reset_display()
                    self.assertEqual(shown(), ["-", "-"])
                finally:
                    app.destroy()


class SnapshotTableTests(unittest.TestCase):
    @patch("giaodien.gui.main_window._load_camera_z_config", return_value=655.0)
    def test_captured_box_is_listed_with_robot_coordinates_and_opens_image(self, _load_camera_z_config):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            translation = root / "translation.json"
            translation.write_text('{"translation_mm": [100, 200, 300]}', encoding="utf-8")
            with patch.multiple("giaodien.gui.main_window", TRANSLATION_FILE=translation,
                                SNAPSHOT_DIR=root, SNAPSHOT_DB=root / "snapshots.db"):
                try:
                    app = TeachPendant()
                except tk.TclError as exc:
                    self.skipTest(f"Tk display unavailable: {exc}")
                try:
                    app.withdraw()
                    frame = np.zeros((FRAME_H, FRAME_W, 3), dtype=np.uint8)
                    corners = np.array([[220, 170], [260, 170], [260, 190], [220, 190]])
                    box = Box(FRAME_W / 2, FRAME_H / 2, 40, 20, 0.0, corners, conf=0.94)
                    app.last_color = frame
                    app.last_render = {
                        "boxes": [box], "off_x": 0, "work_w": FRAME_W, "src_size": (FRAME_W, FRAME_H),
                        "detector": "classic", "mode": "rgb", "annotated": frame,
                    }
                    snapshot_id, _ = app.capture_snapshot()

                    app._open_sheet("snapshot")
                    sheet = app._sheets["snapshot"]
                    item, = sheet.table.get_children()
                    self.assertEqual(sheet.table.set(item, "rx_mm"), "100.0")
                    self.assertEqual(sheet.table.set(item, "ry_mm"), "200.0")
                    self.assertEqual(sheet.table.set(item, "angle_calib"), "+180.0")
                    self.assertEqual(sheet.table.set(item, "conf"), "0.94")
                    self.assertEqual(sheet.table.item(item, "tags"), ("newest",))

                    sheet.table.selection_set(item)
                    sheet._view()
                    self.assertTrue(sheet.viewer.title().startswith(f"Ảnh #{snapshot_id:04d}"))
                    self.assertIsNotNone(sheet.viewer.photo)
                finally:
                    app.destroy()


class SavedTranslationSafetyTests(unittest.TestCase):
    def setUp(self):
        self.camera_z_config_patch = patch(
            "giaodien.gui.main_window._load_camera_z_config", return_value=655.0,
        )
        self.camera_z_config_patch.start()
        self.addCleanup(self.camera_z_config_patch.stop)
        self.vision_config_patch = patch(
            "giaodien.gui.main_window._load_vision_db_config",
            return_value=DEFAULT_VISION_DB_CONFIG,
        )
        self.vision_config_patch.start()
        self.addCleanup(self.vision_config_patch.stop)

    def test_invalid_saved_values_block_db19_until_repaired(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "translation.json"
            path.write_text('{"translation_mm": [1, "bad", 3]}', encoding="utf-8")
            with patch("giaodien.gui.main_window.TRANSLATION_FILE", path):
                try:
                    app = TeachPendant()
                except tk.TclError as exc:
                    self.skipTest(f"Tk display unavailable: {exc}")
                try:
                    app.withdraw()
                    app.camera_opened = True
                    app._open_sheet("transform")
                    sheet = app._sheets["transform"]
                    sheet.mode.set("live")
                    sheet._mode_changed()
                    app.last_render = {"zone": (0, 0, 216), "work_w": 480, "mode": "standard",
                                       "src_size": (1280, 720), "detector": "classic"}
                    with self.assertRaisesRegex(ValueError, "a, b, c đã lưu"):
                        app._vision_configuration()
                    for variable, value in zip(sheet.saved_translation_input, ("1", "2", "3")):
                        variable.set(value)
                    sheet._save_translation()
                    self.assertIsNone(sheet.translation_load_error)
                    self.assertEqual(app._vision_configuration()[0][0][3], "1.0")
                finally:
                    app.camera_opened = False
                    app.destroy()

    def test_saving_disarms_db19(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "translation.json"
            with patch("giaodien.gui.main_window.TRANSLATION_FILE", path):
                try:
                    app = TeachPendant()
                except tk.TclError as exc:
                    self.skipTest(f"Tk display unavailable: {exc}")
                try:
                    app.withdraw()
                    app._open_sheet("transform")
                    sheet = app._sheets["transform"]
                    app.vision_gate.arm()
                    for variable, value in zip(sheet.saved_translation_input, ("1", "2", "3")):
                        variable.set(value)
                    sheet._save_translation()
                    self.assertFalse(app.vision_gate.armed)
                    self.assertIsNone(app._vision_config)
                finally:
                    app.destroy()


if __name__ == "__main__":
    unittest.main()
