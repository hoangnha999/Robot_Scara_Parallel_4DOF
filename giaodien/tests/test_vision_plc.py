import json
import struct
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from giaodien.gui.main_window import (
    HardwareSheet, TeachPendant, _load_vision_db_config, _parse_db_integer, _write_vision_db_config,
)
from giaodien.plc.s7_controller import DEFAULT_VISION_DB_CONFIG, S7Robot, VisionDbConfig
from giaodien.plc.vision_gate import VisionGate


_camera_z_config_patch = patch(
    "giaodien.gui.main_window._load_camera_z_config", return_value=655.0,
)


def setUpModule():
    _camera_z_config_patch.start()


def tearDownModule():
    _camera_z_config_patch.stop()


class FakeClient:
    def __init__(self, db=19):
        self.db = db
        self.memory = bytearray(64)
        self.writes = []

    def get_connected(self):
        return True

    def db_read(self, db, offset, size):
        if db != self.db:
            raise RuntimeError("Unexpected DB")
        return self.memory[offset:offset + size]

    def db_write(self, db, offset, data):
        if db != self.db:
            raise RuntimeError("Unexpected DB")
        self.writes.append((offset, bytes(data)))
        self.memory[offset:offset + len(data)] = data


class VisionGateTests(unittest.TestCase):
    def test_averages_five_stable_samples_then_requires_empty(self):
        gate = VisionGate()
        gate.arm()
        for t in (0, 0.5, 1):
            self.assertFalse(gate.observe(t, False, None))
        gate.begin_capture(1.5)
        samples = (
            (100.0, 200.0, 179.0), (102.0, 201.0, -179.0), (101.0, 199.0, 178.0),
            (99.0, 202.0, -178.0), (100.0, 198.0, 180.0),
        )
        for i, sample in enumerate(samples):
            self.assertEqual(
                gate.observe(1.5 + i * 0.1, True, sample),
                i == len(samples) - 1,
            )
        average = gate.stable_average()
        self.assertAlmostEqual(average[0], 100.4)
        self.assertAlmostEqual(average[1], 200.0)
        self.assertAlmostEqual(abs(average[2]), 180.0)
        gate.mark_processed()
        self.assertEqual(gate.count, 1)
        self.assertEqual(gate.state, "capturing")
        gate.mark_sent()
        self.assertEqual(gate.state, "wait_leave")
        for i in range(4):
            self.assertFalse(gate.observe(2.5 + i * 0.5, True, samples[-1]))
        self.assertEqual(gate.count, 1)
        for t in (4.5, 5.0, 5.5):
            gate.observe(t, False, None)
        self.assertEqual(gate.state, "wait_object")

    def test_unstable_samples_restart_five_sample_window(self):
        gate = VisionGate()
        gate.arm()
        for t in (0, 0.5, 1):
            gate.observe(t, False, None)
        gate.begin_capture(1.5)
        for t, sample in (
            (1.5, (0, 0, 0)), (1.6, (20.1, 0, 0)),
            (1.7, (20.2, 0, 0)), (1.8, (20.3, 0, 0)),
            (1.9, (20.4, 0, 0)), (2.0, (20.5, 0, 0)),
        ):
            ready = gate.observe(t, True, sample)
        self.assertTrue(ready)
        self.assertEqual(gate.stable_average(), (20.3, 0.0, 0.0))

    def test_count_requires_manual_reset_at_twenty(self):
        gate = VisionGate()
        gate.count = 19
        gate.arm()
        for t in (0, 0.5, 1):
            gate.observe(t, False, None)
        gate.begin_capture(1.5)
        for i in range(5):
            ready = gate.observe(1.5 + i * 0.1, True, (1, 2, 3))
        self.assertTrue(ready)
        gate.mark_processed()
        self.assertEqual(gate.count, 20)
        self.assertTrue(gate.armed)
        gate.mark_sent()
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
        gate.begin_capture(1.5)
        for i in range(5):
            gate.observe(1.5 + i * 0.1, True, (1, 2, 3))
        gate.mark_processed()
        return gate

    @staticmethod
    def attach_send_lights(app):
        off = {"x": False, "y": False, "angle": False, "trigger": False}
        app._vision_send_light_values = dict(off)
        app._vision_send_lights_job = None
        app._vision_capture_job = None
        app._vision_capture_config = None
        app._vision_pulse_config = None
        app._vision_pulse_job = None
        app._vision_active_session = None
        app._vision_capture_started = None
        app._vision_last_process_time = None
        app._set_vision_send_lights = lambda values: setattr(app, "_vision_send_light_values", dict(values))
        app._clear_vision_send_lights = lambda: (
            setattr(app, "_vision_send_lights_job", None),
            app._set_vision_send_lights(off),
        )
        app._log_vision_event = lambda message, _now=None: app._log(message)
        app._finish_vision_session = lambda _outcome, _now=None: None

        def reset():
            if app._vision_send_lights_job is not None:
                app.after_cancel(app._vision_send_lights_job)
                app._vision_send_lights_job = None
            app._clear_vision_send_lights()

        app._reset_vision_send_lights = reset

    def test_real_encoding_and_trigger_byte(self):
        client = FakeClient()
        client.memory[12] = 0x80
        plc = S7Robot()
        plc._client = client
        plc.write_vision_pose(-190, 280, 150)
        self.assertEqual(
            client.writes[:3],
            [(0, struct.pack(">f", -190)), (4, struct.pack(">f", 280)), (8, struct.pack(">f", 150))],
        )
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

    def test_custom_db_offsets_and_trigger_bit(self):
        config = VisionDbConfig(
            db=27, x_offset=1, y_offset=5, angle_offset=9,
            trigger_byte=17, trigger_bit=3,
        )
        client = FakeClient(db=27)
        client.memory[17] = 0x80
        plc = S7Robot()
        plc._client = client
        plc.write_vision_pose(10, 20, 30, config)
        self.assertEqual([offset for offset, _ in client.writes], [1, 5, 9])
        self.assertEqual([struct.unpack(">f", payload)[0] for _, payload in client.writes], [10, 20, 30])
        plc.set_vision_trigger(True, config)
        self.assertEqual(client.memory[17], 0x88)
        self.assertTrue(plc.read_vision_trigger(config))
        plc.set_vision_trigger(False, config)
        self.assertEqual(client.memory[17], 0x80)

    def test_conveyor_off_bit_preserves_other_bits(self):
        config = VisionDbConfig(conveyor_off_byte=13, conveyor_off_bit=2)
        client = FakeClient()
        client.memory[13] = 0x80
        plc = S7Robot()
        plc._client = client
        self.assertFalse(plc.read_conveyor_off(config))
        plc.set_conveyor_off(True, config)
        self.assertEqual(client.memory[13], 0x84)
        self.assertTrue(plc.read_conveyor_off(config))
        plc.set_conveyor_off(False, config)
        self.assertEqual(client.memory[13], 0x80)

    def test_conveyor_off_stays_high_until_values_and_trigger_are_sent(self):
        config = VisionDbConfig(conveyor_off_byte=13, conveyor_off_bit=2)
        client = FakeClient()
        plc = S7Robot()
        plc._client = client
        gate = self.ready_gate()
        app = SimpleNamespace(
            vision_gate=gate, plc=plc, vision_db_config=config, _vision_pulse_config=None,
            _vision_pulse_job=None,
            _show_vision_status=lambda: None, _log=lambda _message: None,
            _vision_error=lambda message: gate.stop(message),
        )
        plc.set_conveyor_off(True, config)
        jobs = []

        def schedule(delay, callback):
            jobs.append((delay, callback))
            return f"job-{len(jobs)}"

        app.after = schedule
        self.attach_send_lights(app)
        app._vision_capture_config = config
        app._clear_vision_outputs = lambda config: TeachPendant._clear_vision_outputs(app, config)
        app._clear_vision_trigger = lambda: TeachPendant._clear_vision_trigger(app)

        TeachPendant._send_vision(app, (10, 20, 30), config)
        self.assertFalse(plc.read_conveyor_off(config))
        self.assertTrue(plc.read_vision_trigger(config))
        self.assertIsNone(app._vision_capture_config)
        self.assertIsNone(app._vision_capture_job)
        self.assertEqual(app._vision_send_light_values, {
            "x": True, "y": True, "angle": True, "trigger": True,
        })
        self.assertEqual([delay for delay, _ in jobs], [500, 1000])
        jobs[0][1]()
        jobs[1][1]()
        self.assertFalse(plc.read_vision_trigger(config))
        self.assertEqual(app._vision_send_light_values, {
            "x": False, "y": False, "angle": False, "trigger": False,
        })
        self.assertFalse(plc.read_conveyor_off(config))
        self.assertEqual([offset for offset, _ in client.writes], [13, 0, 4, 8, 12, 13, 12])

    def test_capture_timeout_clears_conveyor_and_ends_session(self):
        config = VisionDbConfig(conveyor_off_byte=13, conveyor_off_bit=2)
        client = FakeClient()
        plc = S7Robot()
        plc._client = client
        plc.set_conveyor_off(True, config)
        gate = VisionGate()
        gate.arm()
        gate.observe(0, False, None)
        gate.observe(1, False, None)
        gate.begin_capture(1.1)
        errors = []
        app = SimpleNamespace(
            _vision_capture_job="timeout", _vision_capture_config=config,
            vision_gate=gate, plc=plc, _log=lambda _message: None,
            _log_vision_event=lambda _message, _now=None: None,
            _vision_error=lambda message: (errors.append(message), gate.stop(message)),
        )

        TeachPendant._vision_capture_timeout(app)

        self.assertFalse(plc.read_conveyor_off(config))
        self.assertFalse(gate.armed)
        self.assertIsNone(app._vision_capture_config)
        self.assertTrue(errors)

    def test_config_rejects_overlapping_fields(self):
        with self.assertRaisesRegex(ValueError, "chồng lấn"):
            VisionDbConfig(y_offset=2)
        with self.assertRaisesRegex(ValueError, "chồng lấn"):
            VisionDbConfig(trigger_byte=3)
        with self.assertRaisesRegex(ValueError, "byte và bit"):
            VisionDbConfig(conveyor_off_byte=13)
        with self.assertRaisesRegex(ValueError, "khác bit trigger"):
            VisionDbConfig(conveyor_off_byte=12, conveyor_off_bit=0)

    def test_address_inputs_accept_integral_decimal_but_reject_fraction(self):
        self.assertEqual(_parse_db_integer("2.0", "Offset X"), 2)
        with self.assertRaisesRegex(ValueError, "số nguyên"):
            _parse_db_integer("2.5", "Offset X")
        with self.assertRaisesRegex(ValueError, "số nguyên"):
            _parse_db_integer("không phải số", "Offset X")

    def test_example_vision_config_is_loadable(self):
        path = Path(__file__).resolve().parents[1] / "config" / "vision_db_config.example.json"
        with patch("giaodien.gui.main_window.VISION_DB_CONFIG_FILE", path):
            self.assertEqual(_load_vision_db_config(), DEFAULT_VISION_DB_CONFIG)

    def test_address_display_shows_full_db_addresses(self):
        interpreter = tk.Tcl()
        keys = (
            "db", "x_offset", "y_offset", "angle_offset", "trigger_byte", "trigger_bit",
            "conveyor_off_byte", "conveyor_off_bit",
        )
        fields = {
            key: tk.StringVar(
                master=interpreter,
                value="" if getattr(DEFAULT_VISION_DB_CONFIG, key) is None
                else str(getattr(DEFAULT_VISION_DB_CONFIG, key)),
            )
            for key in keys
        }
        address_keys = ("x_offset", "y_offset", "angle_offset", "trigger", "conveyor_off")
        labels = {key: tk.StringVar(master=interpreter) for key in address_keys}
        sheet = SimpleNamespace(
            app=SimpleNamespace(vision_db_fields=fields),
            _vision_address_labels=labels,
        )

        HardwareSheet._update_vision_addresses(sheet)
        self.assertEqual(
            {key: label.get() for key, label in labels.items()},
            {
                "x_offset": "DB19.DBD0", "y_offset": "DB19.DBD4",
                "angle_offset": "DB19.DBD8",
                "trigger": "DB19.DBX12.0", "conveyor_off": "Chưa cấu hình",
            },
        )
        fields["db"].set("25")
        fields["angle_offset"].set("20")
        fields["conveyor_off_byte"].set("13")
        fields["conveyor_off_bit"].set("2")
        HardwareSheet._update_vision_addresses(sheet)
        self.assertEqual(labels["angle_offset"].get(), "DB25.DBD20")
        self.assertEqual(labels["conveyor_off"].get(), "DB25.DBX13.2")

    def test_vision_send_lights_reflect_success(self):
        class FakeLamp:
            def __init__(self):
                self.fill = None

            def itemconfigure(self, _item, *, fill):
                self.fill = fill

        keys = ("x", "y", "angle", "trigger")
        lamps = {key: FakeLamp() for key in keys}
        sheet = SimpleNamespace(
            _vision_send_leds={key: (lamps[key], key) for key in keys},
        )
        HardwareSheet.update_vision_send_lights(
            sheet, {"x": True, "y": True, "angle": True, "trigger": True},
        )
        self.assertEqual(
            {key: lamp.fill for key, lamp in lamps.items()},
            {"x": "#43a047", "y": "#43a047", "angle": "#43a047", "trigger": "#43a047"},
        )
        HardwareSheet.update_vision_send_lights(
            sheet, {"x": False, "y": False, "angle": False, "trigger": False},
        )
        self.assertEqual({key: lamp.fill for key, lamp in lamps.items()}, {
            key: "#607d8b" for key in keys
        })

    def test_vision_db_config_round_trip(self):
        config = VisionDbConfig(db=22, x_offset=0, y_offset=4, angle_offset=8,
                                trigger_byte=12, trigger_bit=2,
                                conveyor_off_byte=20, conveyor_off_bit=4)
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "vision_db_config.json"
            with patch("giaodien.gui.main_window.VISION_DB_CONFIG_FILE", path):
                _write_vision_db_config(config)
                self.assertEqual(_load_vision_db_config(), config)

    def test_old_vision_config_ignores_removed_c_offset(self):
        old_config = {
            "db": 19, "x_offset": 0, "y_offset": 4, "c_offset": 16,
            "angle_offset": 8, "trigger_byte": 12, "trigger_bit": 0,
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "vision_db_config.json"
            path.write_text(json.dumps(old_config), encoding="utf-8")
            with patch("giaodien.gui.main_window.VISION_DB_CONFIG_FILE", path):
                self.assertEqual(_load_vision_db_config(), DEFAULT_VISION_DB_CONFIG)
    def test_existing_high_trigger_is_not_cleared_or_sent(self):
        client = FakeClient()
        client.memory[12] = 1
        plc = S7Robot()
        plc._client = client
        config = VisionDbConfig(conveyor_off_byte=13, conveyor_off_bit=2)
        plc.set_conveyor_off(True, config)
        gate = self.ready_gate()
        errors = []

        def report(message):
            gate.stop(message)
            errors.append(message)

        app = SimpleNamespace(
            vision_gate=gate, plc=plc, _vision_error=report, _log=lambda _message: None,
            _vision_capture_config=config,
        )
        self.attach_send_lights(app)
        app._vision_capture_config = config
        TeachPendant._send_vision(app, (1, 2, 3), config)
        self.assertEqual([offset for offset, _ in client.writes], [13, 13])
        self.assertEqual(client.memory[12], 1)
        self.assertFalse(plc.read_conveyor_off(config))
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
        config = VisionDbConfig(conveyor_off_byte=13, conveyor_off_bit=2)
        plc.set_conveyor_off(True, config)
        gate = self.ready_gate()
        errors = []

        def report(message):
            gate.stop(message)
            errors.append(message)

        app = SimpleNamespace(
            vision_gate=gate, plc=plc, _vision_error=report, _log=lambda _message: None,
            _vision_capture_config=config,
        )
        self.attach_send_lights(app)
        app._clear_vision_outputs = lambda config: TeachPendant._clear_vision_outputs(app, config)
        app._vision_capture_config = config
        TeachPendant._send_vision(app, (1, 2, 3), config)
        self.assertEqual([offset for offset, _ in client.writes], [13, 0, 4, 8, 12, 12, 13])
        self.assertEqual(client.memory[12], 0)
        self.assertFalse(plc.read_conveyor_off(config))
        self.assertFalse(gate.armed)
        self.assertEqual(gate.count, 1)
        self.assertTrue(errors)
        self.assertFalse(any(app._vision_send_light_values.values()))

    def test_stop_cancels_pending_pulse_and_clears_trigger(self):
        client = FakeClient()
        client.memory[12] = 1
        plc = S7Robot()
        plc._client = client
        gate = self.ready_gate()
        cancelled = []
        app = SimpleNamespace(
            vision_gate=gate, plc=plc, _vision_config=(), _vision_pulse_job="job",
            _vision_pulse_config=DEFAULT_VISION_DB_CONFIG,
            _vision_capture_job=None, _vision_capture_config=None,
            _finish_vision_session=lambda _outcome, _now=None: None,
            after_cancel=cancelled.append, _show_vision_status=lambda: None, _log=lambda _message: None,
        )
        app._clear_vision_outputs = lambda config: TeachPendant._clear_vision_outputs(app, config)
        TeachPendant._stop_vision(app)
        self.assertEqual(cancelled, ["job"])
        self.assertEqual(client.memory[12], 0)
        self.assertFalse(gate.armed)
        self.assertIsNone(app._vision_pulse_job)

    @patch("giaodien.gui.main_window._load_saved_translation", return_value=None)
    @patch("giaodien.gui.main_window._load_vision_db_config", return_value=DEFAULT_VISION_DB_CONFIG)
    def test_changing_yolo_lighting_mode_stops_active_sending(self, _load_vision_config, _load_translation):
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
        box = SimpleNamespace(
            cx=80, cy=150, w=40, h=20, angle=0,
            corners=np.array([[60, 140], [100, 140], [100, 160], [60, 160]]),
        )
        gate = VisionGate()
        gate.arm()
        app = SimpleNamespace(
            use_yolo=SimpleNamespace(get=lambda: True), detector_used="yolo",
            _detect_boxes=lambda work: [box], vision_gate=gate,
            plc=SimpleNamespace(connected=True), _vision_config=(),
            _vision_configuration=lambda: (), _show_vision_status=lambda: None,
            _log=lambda _message: None, _log_vision_event=lambda _message, _now=None: None,
            _log_vision_zone_detection=lambda _boxes, _zone: None,
            _vision_zone_candidate_logged=False,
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
    @patch("giaodien.gui.main_window._load_vision_db_config", return_value=DEFAULT_VISION_DB_CONFIG)
    def test_live_pipeline_writes_once_after_delay(self, _load_vision_config, _load_translation):
        import tkinter as tk

        try:
            app = TeachPendant()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        vision_config = VisionDbConfig(conveyor_off_byte=13, conveyor_off_bit=2)
        client = FakeClient(db=vision_config.db)
        plc = S7Robot()
        plc._client = client
        app.plc = plc
        try:
            app.withdraw()
            labels = []

            def collect_labels(widget):
                for child in widget.winfo_children():
                    if child.winfo_class() == "TLabel":
                        labels.append(child)
                    collect_labels(child)

            collect_labels(app)
            count_label = next(
                (label for label in labels
                 if label.cget("text") == "Fomex:"),
                None,
            )
            self.assertIsNotNone(count_label)
            count_value_label = next(
                (label for label in labels
                 if label.grid_info().get("row") == count_label.grid_info().get("row")
                 and label.cget("textvariable") == str(app.vision_success_count)),
                None,
            )
            self.assertIsNotNone(count_value_label)
            app.camera_opened = True
            app.use_yolo.set(True)
            app._open_sheet("transform")
            sheet = app._sheets["transform"]
            sheet.mode.set("live")
            sheet._mode_changed()
            zone = (0, 0, 216)
            app.vision_db_config = vision_config
            app.last_render = {"zone": zone, "work_w": 480, "mode": "both",
                               "src_size": (1280, 720), "detector": "yolo"}
            app.camera_point = (100, 250, 655)
            app._vision_config = app._vision_configuration()
            with patch("giaodien.gui.main_window.messagebox.askyesno", return_value=True):
                app._arm_vision()
            box = SimpleNamespace(
                cx=100, cy=100, w=40, h=40, angle=30,
                corners=np.array([[80, 80], [120, 80], [120, 120], [80, 120]]),
            )
            times = iter([0, 0.5, 1] + [1.5 + i * 0.1 for i in range(5)] + [2.1])
            with patch("giaodien.gui.main_window.time.monotonic", side_effect=lambda: next(times)):
                for _ in range(3):
                    app._process_vision_frame([], zone)
                for _ in range(5):
                    app._process_vision_frame([box], zone)
            self.assertEqual(
                len(client.writes), 6,
                f"gate state={app.vision_gate.state}, status={app.vision_gate.status}, "
                f"count={app.vision_gate.count}",
            )
            self.assertEqual(
                client.writes[:4],
                [(13, b"\x04"), (0, struct.pack(">f", -190)), (4, struct.pack(">f", 280)),
                 (8, struct.pack(">f", 150))],
            )
            self.assertEqual(client.writes[4], (12, b"\x01"))
            self.assertEqual(app.vision_gate.count, 1)
            self.assertEqual(app.vision_success_count.get(), "1/20")
            self.assertFalse(plc.read_conveyor_off(app.vision_db_config))
            app.after_cancel(app._vision_pulse_job)
            with patch("giaodien.gui.main_window.time.monotonic", return_value=2.1):
                app._clear_vision_trigger()
            self.assertEqual(client.writes[-1], (12, b"\x00"))
            self.assertFalse(plc.read_conveyor_off(app.vision_db_config))
            terminal = app.log_text.get("1.0", "end")
            for event in (
                "chưa có Fomex", "ZONE READY: trống", "YOLO đã bắt được Fomex",
                "deadline=5.0s", "Mẫu ổn định 5/5",
                "ĐỌC THÀNH CÔNG: Fomex #1/20; băng tải đã dừng",
                "ĐỦ MẪU: trung bình 5/5",
                "PLC WRITE OK", "Trigger=1, bắt đầu xung", "Trigger đã về 0; xung kết thúc",
                "SESSION RESULT", "KẾT THÚC phiên: HOÀN TẤT", "gửi thành công",
            ):
                self.assertIn(event, terminal)
            self.assertLess(terminal.index("ĐỌC THÀNH CÔNG"), terminal.index("PLC WRITE:"))
            sheet.matrix[0][1].set("-0.5")
            app._process_vision_frame([box], zone)
            self.assertFalse(app.vision_gate.armed)
            self.assertEqual(len(client.writes), 7)
        finally:
            app.camera_opened = False
            app._reset_vision_send_lights()
            app.destroy()


if __name__ == "__main__":
    unittest.main()
