import json
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from giaodien.gui.main_window import (
    DEFAULT_CAMERA_Z_MM, TeachPendant,
    _load_camera_z_config, _write_camera_z_config,
)
from giaodien.plc.s7_controller import DEFAULT_VISION_DB_CONFIG


class CameraZConfigTests(unittest.TestCase):
    def test_default_and_saved_value_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "camera_z_config.json"
            with patch("giaodien.gui.main_window.CAMERA_Z_CONFIG_FILE", path):
                self.assertEqual(_load_camera_z_config(), DEFAULT_CAMERA_Z_MM)
                _write_camera_z_config(712.5)
                self.assertEqual(_load_camera_z_config(), 712.5)

    def test_invalid_saved_depth_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "camera_z_config.json"
            path.write_text(json.dumps({"z_mm": 0}), encoding="utf-8")
            with patch("giaodien.gui.main_window.CAMERA_Z_CONFIG_FILE", path):
                with self.assertRaisesRegex(ValueError, "lớn hơn 0"):
                    _load_camera_z_config()

    def test_hardware_entry_saves_and_applies_depth(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "camera_z_config.json"
            with (
                patch("giaodien.gui.main_window.CAMERA_Z_CONFIG_FILE", path),
                patch("giaodien.gui.main_window._load_vision_db_config",
                      return_value=DEFAULT_VISION_DB_CONFIG),
                patch("giaodien.gui.main_window._load_saved_translation", return_value=None),
            ):
                try:
                    app = TeachPendant()
                except tk.TclError as exc:
                    self.skipTest(f"Tk display unavailable: {exc}")
                try:
                    app.withdraw()
                    app._open_sheet("hardware")
                    app._sheets["hardware"].withdraw()
                    widgets = []

                    def collect(parent):
                        for child in parent.winfo_children():
                            widgets.append(child)
                            collect(child)

                    collect(app._sheets["hardware"])
                    z_entry = next(
                        (widget for widget in widgets
                         if widget.winfo_class() == "TEntry"
                         and widget.cget("textvariable") == str(app.camera_z_input)),
                        None,
                    )
                    self.assertIsNotNone(z_entry)
                    self.assertTrue(any(
                        widget.winfo_class() == "TButton" and widget.cget("text") == "Lưu Z"
                        for widget in widgets
                    ))

                    app.camera_z_input.set("712.5")
                    app._save_camera_z_config()

                    self.assertEqual(app.camera_z_mm, 712.5)
                    self.assertEqual(_load_camera_z_config(), 712.5)
                    self.assertEqual(app.camera_z_config_status.get(), "Đã lưu")
                    self.assertIn("712.5", app.camera_coordinate_box.cget("text"))
                finally:
                    app.destroy()


if __name__ == "__main__":
    unittest.main()
