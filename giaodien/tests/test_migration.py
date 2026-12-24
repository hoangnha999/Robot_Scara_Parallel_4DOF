import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import run
from giaodien.migration import migrate_runtime_data


class MigrationTests(unittest.TestCase):
    def test_existing_runtime_data_is_moved_without_losing_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calibration = root / "config" / "camera_robot_translation.json"
            snapshot = root / "Anh_chup" / "snapshots.db"
            sdk = root / "src" / "vision" / "OpenNI2" / "Redist" / "runtime.dll"
            for path, content in ((calibration, b"calibration"), (snapshot, b"database"), (sdk, b"runtime")):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)

            migrate_runtime_data(root)
            migrate_runtime_data(root)

            self.assertEqual((root / "giaodien" / "config" / calibration.name).read_bytes(), b"calibration")
            self.assertEqual((root / "giaodien" / "Anh_chup" / snapshot.name).read_bytes(), b"database")
            self.assertEqual((root / "vision" / "OpenNI2" / "Redist" / sdk.name).read_bytes(), b"runtime")
            self.assertFalse(calibration.exists())
            self.assertFalse(snapshot.exists())
            self.assertFalse(sdk.exists())

    def test_conflict_stops_all_moves_without_overwriting_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_config = root / "config" / "camera_robot_translation.json"
            new_config = root / "giaodien" / "config" / old_config.name
            old_snapshot = root / "Anh_chup" / "snapshots.db"
            for path, content in ((old_config, b"old"), (new_config, b"new"), (old_snapshot, b"database")):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)

            with self.assertRaisesRegex(RuntimeError, "Cả hai vị trí"):
                migrate_runtime_data(root)

            self.assertEqual(old_config.read_bytes(), b"old")
            self.assertEqual(new_config.read_bytes(), b"new")
            self.assertEqual(old_snapshot.read_bytes(), b"database")
            self.assertFalse((root / "giaodien" / "Anh_chup").exists())

    def test_launcher_migrates_before_starting_gui(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "config" / "camera_robot_translation.json"
            target = root / "giaodien" / "config" / source.name
            source.parent.mkdir()
            source.write_bytes(b"calibration")
            app = Mock()

            def create_app():
                self.assertEqual(target.read_bytes(), b"calibration")
                return app

            with patch.object(run, "PROJECT_ROOT", root), \
                    patch.object(run.faulthandler, "enable"), \
                    patch.object(run.faulthandler, "disable"), \
                    patch("giaodien.gui.main_window.TeachPendant", side_effect=create_app):
                run.main()

            app.mainloop.assert_called_once()

    def test_launcher_reports_conflict_without_starting_gui(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "config" / "camera_robot_translation.json"
            target = root / "giaodien" / "config" / source.name
            for path, content in ((source, b"old"), (target, b"new")):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            with patch.object(run, "PROJECT_ROOT", root), \
                    patch.object(run.faulthandler, "enable"), \
                    patch.object(run.faulthandler, "disable"), \
                    patch("tkinter.Tk"), patch("tkinter.messagebox.showerror") as showerror, \
                    patch("giaodien.gui.main_window.TeachPendant") as gui:
                with self.assertRaisesRegex(RuntimeError, "Cả hai vị trí"):
                    run.main()
            showerror.assert_called_once()
            gui.assert_not_called()
            self.assertEqual(source.read_bytes(), b"old")
            self.assertEqual(target.read_bytes(), b"new")


if __name__ == "__main__":
    unittest.main()
