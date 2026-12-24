import struct
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from giaodien.gui.main_window import TeachPendant
from giaodien.plc.s7_controller import S7Robot
from giaodien.plc.vision_gate import VisionGate


class FakeClient:
    def __init__(self):
        self.memory = bytearray(32)
        self.writes = []

    def get_connected(self):
        return True

    def db_read(self, db, offset, size):
        if db != 19:
            raise RuntimeError("Unexpected DB")
        return self.memory[offset:offset + size]

    def db_write(self, db, offset, data):
        if db != 19:
            raise RuntimeError("Unexpected DB")
        self.writes.append((offset, bytes(data)))
        self.memory[offset:offset + len(data)] = data


class VisionGateTests(unittest.TestCase):
    def test_waits_for_stability_then_requires_empty_before_next_object(self):
        gate = VisionGate()
        gate.arm()
        sample = (100.0, 200.0, 150.0)
        for i in range(25):
            self.assertFalse(gate.observe(i * 0.5, True, sample))
        for t in (12.5, 13.0, 13.5):
            self.assertFalse(gate.observe(t, False, None))
        for i in range(20):
            self.assertFalse(gate.observe(14 + i * 0.5, True, sample))
        self.assertTrue(gate.observe(24, True, sample))
        gate.mark_attempt()
        self.assertEqual(gate.count, 1)
        for i in range(25):
            self.assertFalse(gate.observe(24.5 + i * 0.5, True, sample))
        self.assertEqual(gate.count, 1)
        for t in (37, 37.5, 38):
            gate.observe(t, False, None)
        self.assertEqual(gate.state, "wait_object")

    def test_motion_angle_and_frame_gap_restart_stability(self):
        gate = VisionGate()
        gate.arm()
        for t in (0, 0.5, 1):
            gate.observe(t, False, None)
        for i in range(20):
            self.assertFalse(gate.observe(1.5 + i * 0.5, True, (0, 0, 0)))
        self.assertFalse(gate.observe(11.5, True, (20.1, 0, 0)))
        self.assertFalse(gate.observe(12, True, (20.1, 0, 10.1)))
        self.assertFalse(gate.observe(13.5, True, (20.1, 0, 10.1)))
        for i in range(1, 20):
            self.assertFalse(gate.observe(13.5 + i * 0.5, True, (20.1, 0, 10.1)))
        self.assertTrue(gate.observe(23.5, True, (20.1, 0, 10.1)))

    def test_count_requires_manual_reset_at_twenty(self):
        gate = VisionGate()
        gate.count = 19
        gate.arm()
        for t in (0, 0.5, 1):
            gate.observe(t, False, None)
        for i in range(21):
            ready = gate.observe(1.5 + i * 0.5, True, (1, 2, 3))
        self.assertTrue(ready)
        gate.mark_attempt()
        self.assertEqual(gate.count, 20)
        self.assertFalse(gate.armed)
        with self.assertRaises(ValueError):
            gate.arm()
        gate.reset_count()
        gate.arm()
        self.assertEqual(gate.count, 0)


class VisionPlcTests(unittest.TestCase):
    @staticmethod
    def ready_gate():
        gate = VisionGate()
        gate.arm()
        for t in (0, 0.5, 1):
            gate.observe(t, False, None)
        for i in range(21):
            gate.observe(1.5 + i * 0.5, True, (1, 2, 3))
        return gate

    def test_real_encoding_and_trigger_byte(self):
        client = FakeClient()
        client.memory[12] = 0x80
        plc = S7Robot()
        plc._client = client
        plc.write_vision_pose(-190, 280, 150)
        self.assertEqual(client.writes[0], (0, struct.pack(">fff", -190, 280, 150)))
        self.assertFalse(plc.read_vision_trigger())
        plc.set_vision_trigger(True)
        self.assertEqual(client.memory[12], 0x81)
        self.assertTrue(plc.read_vision_trigger())
        plc.set_vision_trigger(False)
        self.assertEqual(client.memory[12], 0x80)
        with self.assertRaises(ValueError):
            plc.write_vision_pose(float("nan"), 0, 0)
        with self.assertRaises(ValueError):
            plc.write_vision_pose(0, 0, 181)

    def test_existing_high_trigger_is_not_cleared_or_sent(self):
        client = FakeClient()
        client.memory[12] = 1
        plc = S7Robot()
        plc._client = client
        gate = self.ready_gate()
        errors = []

        def report(message):
            gate.stop(message)
            errors.append(message)

        app = SimpleNamespace(vision_gate=gate, plc=plc, _vision_error=report)
        TeachPendant._send_vision(app, (1, 2, 3))
        self.assertEqual(client.writes, [])
        self.assertEqual(client.memory[12], 1)
        self.assertFalse(gate.armed)
        self.assertEqual(gate.count, 1)
        self.assertTrue(errors)

    def test_uncertain_trigger_failure_clears_and_disarms_without_retry(self):
        class FailingClient(FakeClient):
            def db_write(self, db, offset, data):
                super().db_write(db, offset, data)
                if offset == 12 and data[0] & 1:
                    raise RuntimeError("Connection lost after write")

        client = FailingClient()
        plc = S7Robot()
        plc._client = client
        gate = self.ready_gate()
        errors = []

        def report(message):
            gate.stop(message)
            errors.append(message)

        app = SimpleNamespace(vision_gate=gate, plc=plc, _vision_error=report)
        TeachPendant._send_vision(app, (1, 2, 3))
        self.assertEqual([offset for offset, _ in client.writes], [0, 12, 12])
        self.assertEqual(client.memory[12], 0)
        self.assertFalse(gate.armed)
        self.assertEqual(gate.count, 1)
        self.assertTrue(errors)

    def test_stop_cancels_pending_pulse_and_clears_trigger(self):
        client = FakeClient()
        client.memory[12] = 1
        plc = S7Robot()
        plc._client = client
        gate = self.ready_gate()
        cancelled = []
        app = SimpleNamespace(
            vision_gate=gate, plc=plc, _vision_config=(), _vision_pulse_job="job",
            after_cancel=cancelled.append, _show_vision_status=lambda: None, _log=lambda _message: None,
        )
        TeachPendant._stop_vision(app)
        self.assertEqual(cancelled, ["job"])
        self.assertEqual(client.memory[12], 0)
        self.assertFalse(gate.armed)
        self.assertIsNone(app._vision_pulse_job)

    @patch("giaodien.gui.main_window._load_saved_translation", return_value=None)
    def test_changing_yolo_lighting_mode_stops_active_sending(self, _load_translation):
        import tkinter as tk

        try:
            app = TeachPendant()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        client = FakeClient()
        app.plc = S7Robot()
        app.plc._client = client
        try:
            app.withdraw()
            app.camera_opened = True
            app._open_sheet("transform")
            sheet = app._sheets["transform"]
            sheet.mode.set("live")
            sheet._mode_changed()
            zone = (0, 0, 216)
            app.last_render = {"zone": zone, "work_w": 480, "mode": "standard",
                               "src_size": (1280, 720), "detector": "yolo"}
            self.assertFalse(app.enhance_lighting.get())
            app._vision_config = app._vision_configuration()
            app.vision_gate.arm()

            app.enhance_lighting.set(True)
            app._process_vision_frame([], zone)

            self.assertFalse(app.vision_gate.armed)
            self.assertEqual(client.writes, [])
        finally:
            app.camera_opened = False
            app.destroy()

    def test_detected_box_touching_zone_cannot_clear_or_trigger_gate(self):
        zone = (100, 100, 100)
        box = SimpleNamespace(corners=np.array([[60, 140], [100, 140], [100, 160], [60, 160]]))
        gate = VisionGate()
        gate.arm()
        app = SimpleNamespace(
            use_yolo=SimpleNamespace(get=lambda: True), detector_used="yolo",
            _detect_boxes=lambda work: [box], vision_gate=gate,
            plc=SimpleNamespace(connected=True), _vision_config=(),
            _vision_configuration=lambda: (), _show_vision_status=lambda: None,
            _send_vision=lambda sample: self.fail("A box on the boundary must not be sent"),
        )
        boxes = TeachPendant._detect_in_zone(app, np.zeros((300, 300, 3), dtype=np.uint8), zone)
        with patch("giaodien.gui.main_window.time.monotonic", side_effect=[i * 0.5 for i in range(53)]):
            for _ in range(25):
                TeachPendant._process_vision_frame(app, boxes, zone)
            self.assertEqual(gate.state, "wait_empty")
            for _ in range(3):
                TeachPendant._process_vision_frame(app, [], zone)
            self.assertEqual(gate.state, "wait_object")
            for _ in range(25):
                TeachPendant._process_vision_frame(app, boxes, zone)
        self.assertEqual(gate.state, "wait_object")
        self.assertEqual(gate.count, 0)

    @patch("giaodien.gui.main_window._load_saved_translation", return_value=None)
    def test_live_pipeline_writes_once_after_delay(self, _load_translation):
        import tkinter as tk

        try:
            app = TeachPendant()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        client = FakeClient()
        plc = S7Robot()
        plc._client = client
        app.plc = plc
        try:
            app.withdraw()
            app.camera_opened = True
            app._open_sheet("transform")
            sheet = app._sheets["transform"]
            sheet.mode.set("live")
            sheet._mode_changed()
            zone = (0, 0, 216)
            app.last_render = {"zone": zone, "work_w": 480, "mode": "both",
                               "src_size": (1280, 720), "detector": "classic"}
            app.camera_point = (100, 250, 655)
            app._vision_config = app._vision_configuration()
            app.vision_gate.arm()
            box = SimpleNamespace(angle=30, corners=np.array([[80, 80], [120, 80], [120, 120], [80, 120]]))
            times = iter([0, 0.5, 1] + [1.5 + i * 0.5 for i in range(21)] + [12, 12.5, 13])
            with patch("giaodien.gui.main_window.time.monotonic", side_effect=lambda: next(times)):
                for _ in range(3):
                    app._process_vision_frame([], zone)
                for _ in range(24):
                    app._process_vision_frame([box], zone)
            self.assertEqual(len(client.writes), 2)
            self.assertEqual(client.writes[0], (0, struct.pack(">fff", -190, 280, 150)))
            self.assertEqual(client.writes[1], (12, b"\x01"))
            self.assertEqual(app.vision_gate.count, 1)
            app.after_cancel(app._vision_pulse_job)
            app._clear_vision_trigger()
            self.assertEqual(client.writes[-1], (12, b"\x00"))
            sheet.matrix[0][1].set("-0.5")
            app._process_vision_frame([box], zone)
            self.assertFalse(app.vision_gate.armed)
            self.assertEqual(len(client.writes), 3)
        finally:
            app.camera_opened = False
            app.destroy()


if __name__ == "__main__":
    unittest.main()
