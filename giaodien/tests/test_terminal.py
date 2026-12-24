import tkinter as tk
import unittest

from giaodien.gui.main_window import TeachPendant


class TerminalTests(unittest.TestCase):
    def setUp(self):
        try:
            self.app = TeachPendant()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        self.app.withdraw()
        self.app.update_idletasks()

    def tearDown(self):
        self.app.destroy()

    def test_pause_keeps_messages_and_clear_only_removes_display(self):
        app = self.app
        for i in range(20):
            app._log(f"Trước {i}")
        app.log_text.yview_moveto(0)
        app.update_idletasks()
        top = app.log_text.index("@0,0")
        initial_icon = app.log_scroll_button.cget("text")

        app.log_scroll_button.invoke()
        app._log("Trong khi dừng cuộn")
        app.update_idletasks()
        self.assertIn("Trong khi dừng cuộn", app.log_text.get("1.0", "end"))
        self.assertEqual(app.log_text.index("@0,0"), top)
        self.assertNotEqual(app.log_scroll_button.cget("text"), initial_icon)
        self.assertEqual(app.log_hint.cget("text"), "Tiếp tục cuộn")
        self.assertEqual(app.log_scroll_button.pack_info()["side"], "right")
        self.assertEqual(app.log_clear_button.pack_info()["side"], "right")

        app.log_clear_button.invoke()
        self.assertEqual(app.log_text.get("1.0", "end-1c"), "")
        app._log("Sau khi xóa")
        self.assertIn("Sau khi xóa", app.log_text.get("1.0", "end"))
        self.assertEqual(app.log_text.cget("state"), "disabled")
        app.log_scroll_button.invoke()
        self.assertEqual(app.log_scroll_button.cget("text"), initial_icon)


if __name__ == "__main__":
    unittest.main()
