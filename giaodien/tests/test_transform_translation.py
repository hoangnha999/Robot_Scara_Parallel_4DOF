import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from giaodien.gui.main_window import TeachPendant, TransformSheet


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
        sheet.mode.set("live")
        sheet._mode_changed()
        sheet.set_camera_point((1, 2, 3))
        self.assertEqual([v.get() for v in sheet.result], ["10.25", "-31.00", "652.12", "1.00"])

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


class SavedTranslationSafetyTests(unittest.TestCase):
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
