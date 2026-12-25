"""Giao diện camera Astra Pro với chế độ xem màu hoặc depth."""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
import time
import tkinter as tk
from concurrent.futures import Future
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import cv2
import numpy as np
from PIL import Image, ImageOps, ImageTk

from ..db.snapshot_db import SnapshotDB
from ..plc.s7_controller import (
    BIT_START, BIT_STOP_BTN, DEFAULT_VISION_DB_CONFIG, S7Robot, VisionDbConfig,
)
from ..plc.vision_gate import VisionGate
from vision.astra_camera import (
    DEPTH_HEIGHT, DEPTH_MAX_MM, DEPTH_MIN_MM, DEPTH_WIDTH, RGB_HEIGHT, RGB_WIDTH, AstraCamera, depth_at,
    list_rgb_cameras,
)
from vision.box_detector import detect_boxes, pixel_to_mm, side_lengths_mm
from vision.yolo_detector import YoloBoxDetector

FRAME_W = 480
FRAME_H = 360
DEPTH_ESTIMATE_MIN_MM = 500
DEFAULT_CAMERA_Z_MM = 655.0
BOX_KEYS = ("X", "Y", "Z", "W", "H", "angle", "angle_calib")
BOX_LABELS = {"X": "X =", "Y": "Y =", "Z": "Z =", "W": "Dài =", "H": "Rộng =",
              "angle": "Góc lệch =", "angle_calib": "Góc sau calib ="}
VIEWER_COLOR_SIZE = (800, 450)
CAMERA_PREVIEW_SIZE = (640, 360)
# (khóa, tiêu đề, độ rộng px) của bảng ảnh chụp.
SNAPSHOT_TABLE_COLUMNS = (
    ("id", "Ảnh", 50), ("taken_at", "Thời gian chụp", 140), ("box", "Hộp", 40), ("conf", "Conf YOLO", 80),
    ("rx_mm", "X robot (mm)", 95), ("ry_mm", "Y robot (mm)", 95),
    ("x_mm", "X cam (mm)", 85), ("y_mm", "Y cam (mm)", 85), ("z_mm", "Z cam (mm)", 85),
    ("angle", "Góc lệch", 70), ("angle_calib", "Góc calib", 70),
    ("w_mm", "Dài (mm)", 75), ("h_mm", "Rộng (mm)", 75), ("source", "Nguồn", 60), ("note", "Ghi chú", 130),
)
SNAPSHOT_DIR = Path(__file__).resolve().parents[1] / "Anh_chup"
SNAPSHOT_DB = SNAPSHOT_DIR / "snapshots.db"
TRANSLATION_FILE = Path(__file__).resolve().parents[1] / "config" / "camera_robot_translation.json"
VISION_DB_CONFIG_FILE = Path(__file__).resolve().parents[1] / "config" / "vision_db_config.json"
CAMERA_Z_CONFIG_FILE = Path(__file__).resolve().parents[1] / "config" / "camera_z_config.json"
# Phần xoay và a, b, c (mm) mặc định của ma trận A camera → robot.
DEFAULT_ROTATION = (("0", "-1", "0"), ("-1", "0", "0"), ("0", "0", "-1"))
DEFAULT_LIVE_TRANSLATION = ("60", "380", "560")
POLL_MS = 100
PLC_POLL_MS = 200
CAMERA_LOG = logging.getLogger("scara.camera")
# Phần màn hình dành cho phần còn lại của cửa sổ (hộp tọa độ, thanh công cụ, terminal, viền cửa sổ).
VIEW_MARGIN_W = 220
VIEW_MARGIN_H = 380
VIEW_MODES = {"standard": "Khung màu 4:3", "rgb": "Khung màu đầy đủ", "depth": "Khung Depth"}

BG = "#ffffff"
PANEL = "#ffffff"
BORDER = "#90caf9"
TEXT = "#0d2b52"
MUTED = "#4a6fa5"
ACCENT = "#1565c0"
ACCENT_DARK = "#0d47a1"
ACCENT_LIGHT = "#e3f2fd"
FRAME_BG = "#e3f2fd"


def _write_png(path: Path, image: np.ndarray, written: list[Path]) -> None:
    # imencode + tofile để ghi được đường dẫn có dấu tiếng Việt
    ok, buf = cv2.imencode(".png", image)
    if not ok:
        raise RuntimeError(f"Không mã hóa được ảnh {path.name}")
    buf.tofile(str(path))
    written.append(path)


ZONE_IDLE = (255, 255, 0)   # BGR: lục lam, chưa có vật
ZONE_OK = (0, 220, 0)       # vật nằm gọn trong vùng
ZONE_EDGE = (0, 140, 255)   # vật chạm hoặc vượt biên vùng


def _zone_rect(work_w: int, pct: float, offset: tuple[float, float] = (0, 0)) -> tuple[int, int, int]:
    """Vùng vuông trong khung làm việc; offset tính từ tâm khung."""
    side = min(max(32, int(FRAME_H * pct / 100)), FRAME_H, work_w)
    x = round((work_w - side) // 2 + offset[0])
    y = round((FRAME_H - side) // 2 + offset[1])
    return max(0, min(work_w - side, x)), max(0, min(FRAME_H - side, y)), side


def _box_inside_zone(box, rect: tuple[int, int, int], margin: int = 2) -> bool:
    x0, y0, side = rect
    xs, ys = box.corners[:, 0], box.corners[:, 1]
    return bool(xs.min() >= x0 + margin and xs.max() <= x0 + side - margin
                and ys.min() >= y0 + margin and ys.max() <= y0 + side - margin)


def _box_intersects_zone(box, rect: tuple[int, int, int]) -> bool:
    x0, y0, side = rect
    corners = np.asarray(box.corners, dtype=np.float64).reshape(4, 2)
    zone = np.array([[x0, y0], [x0 + side, y0], [x0 + side, y0 + side], [x0, y0 + side]])
    edges = (corners[1] - corners[0], corners[2] - corners[1])
    axes = ((1, 0), (0, 1), *[(-edge[1], edge[0]) for edge in edges])
    for axis in axes:
        box_projection = corners @ axis
        zone_projection = zone @ axis
        if box_projection.max() < zone_projection.min() or zone_projection.max() < box_projection.min():
            return False
    return True


def _draw_zone(frame: np.ndarray, rect: tuple[int, int, int], scale: float, state: str) -> None:
    """Vẽ vùng canh chỉnh: khung vuông, dấu thập ở tâm và nhãn trạng thái (chữ không dấu vì OpenCV)."""
    x0, y0, side = rect
    color = {"ok": ZONE_OK, "edge": ZONE_EDGE}.get(state, ZONE_IDLE)
    text = {"ok": "ZONE: OK", "edge": "ZONE: object at edge"}.get(state, "ZONE")
    thick = max(2, round(2 * scale))
    p1 = (int(x0 * scale), int(y0 * scale))
    p2 = (int((x0 + side) * scale), int((y0 + side) * scale))
    cv2.rectangle(frame, p1, p2, color, thick, cv2.LINE_AA)
    cx, cy, arm = (p1[0] + p2[0]) // 2, (p1[1] + p2[1]) // 2, int(10 * scale)
    cv2.line(frame, (cx - arm, cy), (cx + arm, cy), color, max(1, round(scale)), cv2.LINE_AA)
    cv2.line(frame, (cx, cy - arm), (cx, cy + arm), color, max(1, round(scale)), cv2.LINE_AA)
    font, size, t = cv2.FONT_HERSHEY_SIMPLEX, 0.5 * scale, max(1, round(scale))
    (tw, th), base = cv2.getTextSize(text, font, size, t)
    ty = p2[1] + th + base + 2
    if ty > frame.shape[0] - 2:
        ty = p2[1] - base - 2
    cv2.rectangle(frame, (p1[0], ty - th - base), (p1[0] + tw + 6, ty + base), color, -1)
    cv2.putText(frame, text, (p1[0] + 3, ty), font, size, (0, 0, 0), t, cv2.LINE_AA)


def _draw_label(frame: np.ndarray, text: str, corners: np.ndarray, scale: float) -> None:
    """Nhãn chữ trắng trên nền xanh, đặt ở góc trên-trái của hộp (kẹp trong khung hình)."""
    font, size, thick = cv2.FONT_HERSHEY_SIMPLEX, 0.5 * scale, max(1, round(scale))
    (tw, th), base = cv2.getTextSize(text, font, size, thick)
    x = int(corners[:, 0].min() * scale)
    y = int(corners[:, 1].min() * scale)
    h, w = frame.shape[:2]
    x = max(0, min(x, w - tw - 4))
    y = max(th + base + 2, y)
    cv2.rectangle(frame, (x, y - th - base - 2), (x + tw + 4, y), (0, 150, 0), -1)
    cv2.putText(frame, text, (x + 2, y - base), font, size, (255, 255, 255), thick, cv2.LINE_AA)


def _draw_orientation(frame: np.ndarray, box, scale: float) -> None:
    """Vẽ trục x tham chiếu (đỏ, nằm ngang) và mũi tên hướng cạnh dài của hộp (xanh dương) từ tâm hộp, kèm cung góc."""
    cx, cy = box.cx * scale, box.cy * scale
    length = max(25.0, min(0.4 * max(box.w, box.h), 120.0)) * scale
    thick = max(1, round(scale))
    center = (int(cx), int(cy))
    ref_end = (int(cx + length), int(cy))
    cv2.line(frame, center, ref_end, (0, 0, 255), thick, cv2.LINE_AA)
    t = math.radians(box.angle)
    tip = (int(cx + length * math.cos(t)), int(cy + length * math.sin(t)))
    blue = (255, 90, 0)  # BGR: xanh dương
    # cung góc giữa trục x và hướng hộp; cv2.ellipse đo góc theo chiều kim đồng hồ trên ảnh, cùng quy ước với box.angle
    radius = int(length * 0.5)
    cv2.ellipse(frame, center, (radius, radius), 0, min(0.0, box.angle), max(0.0, box.angle), blue, thick, cv2.LINE_AA)
    cv2.arrowedLine(frame, center, tip, blue, thick + 1, cv2.LINE_AA, tipLength=0.25)


def _calibrated_angle(angle: float) -> float:
    return 180.0 - angle if angle >= 0 else -180.0 - angle


def _draw_axes(frame: np.ndarray, scale: float = 1.0) -> None:
    """Vẽ hệ trục ở góc trên trái: x hướng phải, y hướng xuống, cùng quy ước với tọa độ pixel."""
    ox, oy = int(25 * scale), int(25 * scale)
    length, thick, font = int(40 * scale), max(1, round(2 * scale)), 0.5 * scale
    cv2.arrowedLine(frame, (ox, oy), (ox + length, oy), (0, 0, 255), thick, tipLength=0.3)
    cv2.arrowedLine(frame, (ox, oy), (ox, oy + length), (0, 255, 0), thick, tipLength=0.3)
    cv2.putText(frame, "x", (ox + int(46 * scale), oy + int(5 * scale)), cv2.FONT_HERSHEY_SIMPLEX, font, (0, 0, 255), max(1, round(scale)))
    cv2.putText(frame, "y", (ox - int(4 * scale), oy + int(56 * scale)), cv2.FONT_HERSHEY_SIMPLEX, font, (0, 255, 0), max(1, round(scale)))


def _crop_4x3(frame: np.ndarray) -> np.ndarray:
    """Cắt giữa khung về tỉ lệ 4:3 (cùng tỉ lệ depth) để resize không làm méo hình."""
    h, w = frame.shape[:2]
    target_w = h * FRAME_W // FRAME_H
    if w <= target_w:
        return frame
    x0 = (w - target_w) // 2
    return frame[:, x0:x0 + target_w]


def _colorize_depth(depth: np.ndarray) -> np.ndarray:
    """Map depth (mm) to a BGR image; pixels with no depth stay black."""
    clipped = np.clip(depth, 0, DEPTH_MAX_MM).astype(np.float32)
    gray = (clipped / DEPTH_MAX_MM * 255).astype(np.uint8)
    colored = cv2.applyColorMap(gray, cv2.COLORMAP_JET)
    colored[depth == 0] = 0
    return colored


def _orient_depth(depth: np.ndarray, flip_horizontal: bool) -> np.ndarray:
    return cv2.flip(depth, 1) if flip_horizontal else depth


def _depth_text_at(depth: np.ndarray, x: int, y: int, z: float | None) -> str:
    if z is not None:
        if z < DEPTH_MIN_MM:
            return f"{z:.0f} mm (dưới {DEPTH_MIN_MM} mm, không đảm bảo)"
        return f"{z:.0f} mm"
    raw_mm = depth_at(depth, x, y, min_mm=0, max_mm=65534)
    if raw_mm is not None:
        return f"tâm ngoài phạm vi {DEPTH_ESTIMATE_MIN_MM}–{DEPTH_MAX_MM} mm ({raw_mm:.0f} mm)"
    return "tâm không có tín hiệu depth"


def _height_text(z: float, reference_z_mm: float = DEFAULT_CAMERA_Z_MM) -> str:
    height = reference_z_mm - z
    if height < 0:
        return f"{height:.1f} mm (âm, kiểm tra mốc)"
    if z < DEPTH_MIN_MM:
        return f"{height:.1f} mm (depth dưới {DEPTH_MIN_MM} mm, không đảm bảo)"
    return f"{height:.1f} mm"


def _camera_z_description(z_mm: float) -> str:
    return (
        f"Realtime dùng Z camera giả định {z_mm:g} mm, không phải depth thực. "
        "Z này dùng cho tọa độ camera và kích thước vật."
    )


def _box_depth_position(box, off_x: int) -> tuple[int, int] | None:
    x, y = int(box.cx) - off_x, int(box.cy)
    if 0 <= x < FRAME_W and 0 <= y < FRAME_H:
        return x, y
    return None


class TeachPendant(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Camera Astra Pro — khoảng cách tâm hộp")
        self.configure(bg=BG)

        self.camera = AstraCamera()
        self.camera_opened = False
        self._camera_job = None
        self._static_job = None
        self._camera_first_frame = False
        self.camera_photo = None
        self.depth_photo = None
        self.camera_status = tk.StringVar(value="Camera chưa mở")
        self.cam_source = tk.StringVar(value="Camera 0")
        self.use_astra_depth = tk.BooleanVar(value=True)
        self.use_zone = tk.BooleanVar(value=True)
        self.zone_pct = tk.DoubleVar(value=60.0)
        self.zone_offset = (0.0, 0.0)
        self._zone_drag = None
        self._active_cam_index = 0
        self.center_depth = tk.StringVar(value="-")
        self.object_height = tk.StringVar(value="-")
        self.color_res = tk.StringVar(value="-")
        self.rgb_source_size = tk.StringVar(value="-")
        self.rgb_work_size = tk.StringVar(value="-")
        self.depth_res = tk.StringVar(value=f"{DEPTH_WIDTH}×{DEPTH_HEIGHT} → {FRAME_W}×{FRAME_H}")
        try:
            self.camera_z_mm = _load_camera_z_config()
            self.camera_z_load_error = None
        except ValueError as exc:
            self.camera_z_mm = DEFAULT_CAMERA_Z_MM
            self.camera_z_load_error = str(exc)
        self.camera_z_input = tk.StringVar(value=f"{self.camera_z_mm:g}")
        self.camera_z_config_status = tk.StringVar(
            value="Lỗi cấu hình Z" if self.camera_z_load_error else "Đã tải" if CAMERA_Z_CONFIG_FILE.exists()
            else "Mặc định"
        )

        self.view_mode = tk.StringVar(value="rgb")
        self._last_color_view_mode = "rgb"
        self.flip_depth = tk.BooleanVar(value=False)
        self.yolo = YoloBoxDetector()
        self._yolo_warmup = None
        self._yolo_warmup_started = None
        self._yolo_ready = False
        self.use_yolo = tk.BooleanVar(value=self.yolo.available)
        self.enhance_lighting = tk.BooleanVar(value=False)
        self.plc = S7Robot()
        self.vision_gate = VisionGate()
        self.vision_status = tk.StringVar(value="DB vision: chưa bật gửi (0/20)")
        self.vision_success_count = tk.StringVar(value=f"0/{self.vision_gate.MAX_SENDS}")
        self._vision_config = None
        self._vision_pulse_job = None
        self._vision_pulse_config = None
        self._vision_capture_job = None
        self._vision_capture_config = None
        self._vision_zone_candidate_logged = False
        self._vision_missing_sample_logged = False
        self._vision_detection_present = False
        self._vision_session_sequence = 0
        self._vision_active_session = None
        self._vision_capture_started = None
        self._vision_last_process_time = None
        self._vision_send_lights_job = None
        self._vision_send_light_values = {
            "x": False, "y": False, "angle": False, "trigger": False,
        }
        try:
            self.vision_db_config = _load_vision_db_config()
            self.vision_db_config_load_error = None
        except ValueError as exc:
            self.vision_db_config = DEFAULT_VISION_DB_CONFIG
            self.vision_db_config_load_error = str(exc)
        self.vision_status.set(f"DB{self.vision_db_config.db}: chưa bật gửi (0/20)")
        self.vision_db_fields = {
            key: tk.StringVar(value=str(getattr(self.vision_db_config, key)))
            for key in ("db", "x_offset", "y_offset", "angle_offset", "trigger_byte", "trigger_bit")
        }
        for key in ("conveyor_off_byte", "conveyor_off_bit"):
            value = getattr(self.vision_db_config, key)
            self.vision_db_fields[key] = tk.StringVar(value="" if value is None else str(value))
        self.vision_db_config_status = tk.StringVar(
            value=self.vision_db_config_load_error or "Địa chỉ mặc định/chưa lưu."
        )
        self._plc_job = None
        self.plc_ip = tk.StringVar(value="192.168.0.1")
        self.plc_rack = tk.StringVar(value="0")
        self.plc_slot = tk.StringVar(value="1")
        self.plc_db = tk.StringVar(value="1")
        self.plc_status = tk.StringVar(value="PLC chưa kết nối")
        self.plc_ss_db = tk.StringVar(value="10")
        self.run_status = tk.StringVar(value="--")
        self._run_job = None
        self._run_state = None
        self.box_px = {key: tk.StringVar(value="-") for key in BOX_KEYS}
        self.box_mm = {key: tk.StringVar(value="-") for key in BOX_KEYS}
        self._plc_state = None
        self.log_text = None
        self.log_auto_scroll = True
        self.last_color = None
        self.static_frame = None
        self.static_path = None
        self.last_render = None
        self.last_depth = None
        self.camera_point = None
        self.robot_xy = {key: tk.StringVar(value="-") for key in ("X", "Y")}
        try:
            saved_translation = _load_saved_translation()
            self._startup_translation = DEFAULT_LIVE_TRANSLATION if saved_translation is None else saved_translation
        except ValueError:
            self._startup_translation = None
        self.detector_used = "classic"
        self._snapshot_db = None
        self._box_count = 0
        self._sheets: dict[str, tk.Toplevel] = {}
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._log("Sẵn sàng. Bấm 'Mở camera' hoặc 'Kết nối PLC'.")

    def _log(self, message: str) -> None:
        if self.log_text is None:
            return
        stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        top = None if self.log_auto_scroll else self.log_text.index("@0,0")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{stamp}] {message}\n")
        if self.log_auto_scroll:
            self.log_text.see("end")
        else:
            self.log_text.yview(top)
        self.log_text.configure(state="disabled")

    def _log_vision_event(self, message: str, now: float | None = None) -> None:
        session = getattr(self, "_vision_active_session", None)
        prefix = f"[VISION #{session:04d}]" if session is not None else "[VISION]"
        capture_started = getattr(self, "_vision_capture_started", None)
        if session is not None and capture_started is not None:
            event_time = now if now is not None else getattr(self, "_vision_last_process_time", None)
            if event_time is not None:
                elapsed = max(0.0, event_time - capture_started)
                prefix += f" +{elapsed:.3f}s"
        self._log(f"{prefix} {message}")

    def _finish_vision_session(self, outcome: str, now: float | None = None) -> None:
        if getattr(self, "_vision_active_session", None) is None:
            return
        event_time = now if now is not None else getattr(self, "_vision_last_process_time", None)
        elapsed = None
        capture_started = getattr(self, "_vision_capture_started", None)
        if event_time is not None and capture_started is not None:
            elapsed = max(0.0, event_time - capture_started)
        duration = "không rõ" if elapsed is None else f"{elapsed:.3f}s"
        self._log_vision_event(f"KẾT THÚC phiên: {outcome}; tổng thời gian {duration}.", event_time)
        self._vision_active_session = None
        self._vision_capture_started = None
        self._vision_last_process_time = None

    def _toggle_log_scroll(self) -> None:
        self.log_auto_scroll = not self.log_auto_scroll
        self.log_scroll_button.configure(text="⏸" if self.log_auto_scroll else "▶")
        self._show_log_scroll_hint()
        if self.log_auto_scroll:
            self.log_text.see("end")

    def _show_log_scroll_hint(self, _event=None) -> None:
        self.log_hint.configure(text="Dừng cuộn" if self.log_auto_scroll else "Tiếp tục cuộn")

    def _clear_log_hint(self, _event=None) -> None:
        self.log_hint.configure(text="")

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _copy_log(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.log_text.get("1.0", "end-1c"))
        self.update_idletasks()
        self.log_hint.configure(text="Đã sao chép terminal")

    def _open_sheet(self, key: str) -> None:
        sheet = self._sheets.get(key)
        if sheet is not None and sheet.winfo_exists():
            sheet.deiconify()
            sheet.lift()
            return
        cls = {"hardware": HardwareSheet, "snapshot": SnapshotSheet, "transform": TransformSheet}[key]
        self._sheets[key] = sheet = cls(self)
        if key == "transform":
            rotation = [variable for row in sheet.matrix[:3] for variable in row[:3]]
            for variable in rotation + sheet.matrix[3] + sheet.live_translation:
                variable.trace_add("write", self._update_robot_panel)
            self._update_robot_panel()

    def _camera_to_robot_matrix(self):
        """Ma trận A cho camera realtime: theo sheet nếu đã mở, không thì a, b, c lúc khởi động."""
        sheet = self._sheets.get("transform")
        if sheet is not None and sheet.winfo_exists():
            if sheet.translation_load_error:
                return None
            rows = [[variable.get() for variable in row[:3]] + [translation.get()]
                    for row, translation in zip(sheet.matrix, sheet.live_translation)]
            return rows + [[variable.get() for variable in sheet.matrix[3]]]
        if self._startup_translation is None:
            return None
        rows = [[*row, translation] for row, translation in zip(DEFAULT_ROTATION, self._startup_translation)]
        return rows + [[0, 0, 0, 1]]

    def _robot_xy(self, camera_point):
        """X, Y của C = A × B; (None, None) nếu chưa có điểm hoặc ma trận không hợp lệ."""
        matrix = self._camera_to_robot_matrix()
        if camera_point is None or matrix is None:
            return None, None
        try:
            point = _transform_point(matrix, camera_point)
        except ValueError:
            return None, None  # ô ma trận đang nhập dở; sheet ma trận đã báo lỗi
        return float(point[0]), float(point[1])

    def _update_robot_panel(self, *_args) -> None:
        """Hiển thị X, Y của C = A × B; B là tọa độ camera của hộp đang thấy."""
        for variable, value in zip(self.robot_xy.values(), self._robot_xy(self.camera_point)):
            variable.set("-" if value is None else f"{value:.1f}")

    def _build(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Depth.TLabel", background=BG, foreground=ACCENT, font=("Consolas", 14, "bold"))
        style.configure("TButton", font=("Segoe UI", 10), padding=6, background=ACCENT, foreground="#ffffff",
                        bordercolor=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT)
        style.map("TButton", background=[("active", ACCENT_DARK), ("pressed", ACCENT_DARK)],
                  foreground=[("disabled", "#bbdefb")])
        style.configure("Terminal.TButton", font=("Segoe UI Symbol", 11), padding=(4, 1))
        style.configure("TCheckbutton", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.map("TCheckbutton", background=[("active", ACCENT_LIGHT)])
        style.configure("TEntry", fieldbackground=PANEL, foreground=TEXT, bordercolor=BORDER, lightcolor=BORDER)
        style.configure("TScrollbar", background=BORDER, troughcolor=ACCENT_LIGHT, bordercolor=BORDER,
                        arrowcolor=ACCENT_DARK)
        style.configure("Top.TFrame", background=ACCENT)
        style.configure("Title.TLabel", background=ACCENT, foreground="#ffffff", font=("Segoe UI", 12, "bold"))
        style.configure("Pose.TLabelframe", background=BG, bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER)
        style.configure("Pose.TLabelframe.Label", background=BG, foreground=ACCENT, font=("Segoe UI", 9, "bold"))

        top_bar = ttk.Frame(self, style="Top.TFrame", padding=(8, 8, 8, 8))
        top_bar.pack(fill="x")
        menu_btn = tk.Menubutton(
            top_bar, text="\u2630", font=("Segoe UI", 14), bg=PANEL, fg=ACCENT,
            activebackground=ACCENT_LIGHT, relief="flat", bd=0, padx=8, cursor="hand2",
        )
        menu_btn.pack(side="left")
        ttk.Label(top_bar, text="ROBOT SCARA PARALLEL 4DOF", style="Title.TLabel").pack(side="left", padx=12)
        menu = tk.Menu(menu_btn, tearoff=0, bg=PANEL, fg=TEXT, activebackground=ACCENT,
                       activeforeground=PANEL, font=("Segoe UI", 10))
        menu.add_command(label="Kết nối phần cứng (PLC + camera)", command=lambda: self._open_sheet("hardware"))
        menu.add_command(label="Ảnh chụp (lưu và xem)", command=lambda: self._open_sheet("snapshot"))
        menu.add_command(label="Ma trận camera → robot", command=lambda: self._open_sheet("transform"))
        menu.add_separator()
        for value, label in VIEW_MODES.items():
            menu.add_radiobutton(label=label, value=value, variable=self.view_mode, command=self._apply_view)
        menu_btn.configure(menu=menu)

        plc_outer = ttk.Frame(self, padding=(12, 4, 12, 12))
        plc_outer.pack(side="bottom", fill="x")
        plc_bar = ttk.LabelFrame(plc_outer, text=" Control ", style="Pose.TLabelframe", padding=(10, 6, 10, 8))
        plc_bar.pack(fill="x")
        ttk.Button(plc_bar, text="Kết nối PLC", command=self._connect_plc).pack(side="left")
        ttk.Button(plc_bar, text="Ngắt PLC", command=self._disconnect_plc).pack(side="left", padx=6)
        ttk.Label(plc_bar, textvariable=self.plc_status, style="Muted.TLabel").pack(side="left", padx=8)

        ttk.Label(plc_bar, text="DB Start/Stop:").pack(side="left", padx=(12, 0))
        ttk.Entry(plc_bar, textvariable=self.plc_ss_db, width=4).pack(side="left", padx=(4, 8))
        btn_style = dict(font=("Segoe UI", 10, "bold"), width=7, cursor="hand2", bd=1, relief="solid")
        self.start_btn = tk.Button(
            plc_bar, text="START", bg=ACCENT, fg="#ffffff", activebackground=ACCENT_DARK,
            activeforeground="#ffffff", **btn_style,
        )
        self.stop_btn = tk.Button(
            plc_bar, text="STOP", bg="#ffffff", fg=ACCENT, activebackground="#e3f2fd",
            activeforeground=ACCENT, **btn_style,
        )
        self.start_btn.pack(side="left", padx=(0, 4))
        self.stop_btn.pack(side="left")
        for widget, bit in ((self.start_btn, BIT_START), (self.stop_btn, BIT_STOP_BTN)):
            widget.bind("<ButtonPress-1>", lambda _e, b=bit: self._press_run_button(b, True))
            widget.bind("<ButtonRelease-1>", lambda _e, b=bit: self._press_run_button(b, False))
        self.run_label = tk.Label(plc_bar, textvariable=self.run_status, width=10,
                                  font=("Segoe UI", 10, "bold"), bg="#e3f2fd", fg=ACCENT)
        self.run_label.pack(side="left", padx=(8, 0))

        cam_bar = ttk.Frame(self, padding=(12, 6, 12, 6))
        cam_bar.pack(side="bottom", fill="x")
        ttk.Button(cam_bar, text="Mở camera", command=self._open_camera).pack(side="left")
        ttk.Button(cam_bar, text="Dừng camera", command=self._close_camera).pack(side="left", padx=6)
        ttk.Button(cam_bar, text="Chụp ảnh", command=self._capture_clicked).pack(side="left")
        ttk.Button(cam_bar, text="Mở ảnh test", command=self._open_image).pack(side="left", padx=6)
        ttk.Button(cam_bar, text="Đổi khung RGB/Depth", command=self._toggle_view).pack(side="left")
        ttk.Checkbutton(cam_bar, text="Lật depth ngang", variable=self.flip_depth).pack(side="left", padx=6)
        ttk.Checkbutton(cam_bar, text="Dùng YOLO", variable=self.use_yolo, command=self._rerender_static,
                        state="normal" if self.yolo.available else "disabled").pack(side="left", padx=6)
        ttk.Checkbutton(cam_bar, text="CLAHE (YOLO)", variable=self.enhance_lighting, command=self._rerender_static,
                        state="normal" if self.yolo.available else "disabled").pack(side="left", padx=6)
        ttk.Label(cam_bar, textvariable=self.camera_status, style="Muted.TLabel").pack(side="left", padx=8)

        src_bar = ttk.Frame(self, padding=(12, 0, 12, 0))
        src_bar.pack(side="bottom", fill="x")
        ttk.Label(src_bar, text="Nguồn camera:").pack(side="left")
        self.cam_source_box = ttk.Combobox(
            src_bar, textvariable=self.cam_source, state="readonly", width=24,
            values=[f"Camera {i}" for i in range(3)],
        )
        self.cam_source_box.pack(side="left", padx=(6, 6))
        self.cam_source_box.bind("<<ComboboxSelected>>", self._on_source_changed)
        ttk.Button(src_bar, text="Quét camera", command=self._scan_cameras).pack(side="left")
        ttk.Checkbutton(src_bar, text="Dùng depth Astra (OpenNI2)", variable=self.use_astra_depth,
                        command=self._on_source_changed).pack(side="left", padx=10)
        ttk.Checkbutton(src_bar, text="Vùng canh chỉnh", variable=self.use_zone,
                        command=self._on_zone_changed).pack(side="left", padx=(10, 4))
        self.zone_label = ttk.Label(src_bar, text="60%", width=4, style="Muted.TLabel")
        ttk.Scale(src_bar, from_=20, to=100, variable=self.zone_pct, length=110,
                  command=self._on_zone_changed).pack(side="left")
        self.zone_label.pack(side="left")

        log_frame = ttk.Frame(self, padding=(12, 4, 12, 0))
        log_frame.pack(side="bottom", fill="x")
        log_header = ttk.Frame(log_frame)
        log_header.pack(fill="x")
        ttk.Label(log_header, text="Terminal", style="Muted.TLabel").pack(side="left")
        self.log_copy_button = ttk.Button(
            log_header, text="Copy", width=5, style="Terminal.TButton", command=self._copy_log,
        )
        self.log_copy_button.pack(side="right")
        self.log_clear_button = ttk.Button(log_header, text="🗑", width=3, style="Terminal.TButton",
                                           command=self._clear_log)
        self.log_clear_button.pack(side="right")
        self.log_scroll_button = ttk.Button(log_header, text="⏸", width=3, style="Terminal.TButton",
                                            command=self._toggle_log_scroll)
        self.log_scroll_button.pack(side="right", padx=(0, 4))
        self.log_hint = ttk.Label(log_header, text="", style="Muted.TLabel")
        self.log_hint.pack(side="right", padx=6)
        for event in ("<Enter>", "<FocusIn>"):
            self.log_scroll_button.bind(event, self._show_log_scroll_hint)
            self.log_clear_button.bind(event, lambda _event: self.log_hint.configure(text="Xóa terminal"))
            self.log_copy_button.bind(event, lambda _event: self.log_hint.configure(text="Sao chép terminal"))
        for event in ("<Leave>", "<FocusOut>"):
            self.log_scroll_button.bind(event, self._clear_log_hint)
            self.log_clear_button.bind(event, self._clear_log_hint)
            self.log_copy_button.bind(event, self._clear_log_hint)
        log_box = ttk.Frame(log_frame)
        log_box.pack(fill="x")
        scroll = ttk.Scrollbar(log_box, orient="vertical")
        scroll.pack(side="right", fill="y")
        self.log_text = tk.Text(
            log_box, height=4, bg="#f5faff", fg=TEXT, insertbackground=TEXT,
            font=("Consolas", 9), relief="solid", bd=1, highlightthickness=0, state="disabled", yscrollcommand=scroll.set,
        )
        self.log_text.pack(side="left", fill="x", expand=True)
        scroll.configure(command=self.log_text.yview)

        images = ttk.Frame(self, padding=(12, 0, 12, 0))
        images.pack(fill="both", expand=True)
        blank = ImageTk.PhotoImage(Image.new("RGB", (FRAME_W, FRAME_H), (227, 242, 253)))
        self.blank_photo = blank
        self.blank_color_photo = ImageTk.PhotoImage(
            Image.new("RGB", (FRAME_H * RGB_WIDTH // RGB_HEIGHT, FRAME_H), (227, 242, 253))
        )
        info_column = ttk.Frame(images)
        info_column.pack(side="left", padx=(0, 12), anchor="n")
        self.camera_coordinate_box = ttk.LabelFrame(
            info_column, text=f" Tọa độ camera (Z giả định {self.camera_z_mm:g} mm) ",
            style="Pose.TLabelframe", padding=(12, 8, 12, 8),
        )
        self.camera_coordinate_box.pack(fill="x")
        robot_box = ttk.LabelFrame(info_column, text=" Tọa độ robot C = A × B (mm) ",
                                   style="Pose.TLabelframe", padding=(12, 2, 12, 4))
        robot_box.pack(fill="x", pady=(4, 0))
        robot_box.columnconfigure(1, weight=1)
        for row, (key, variable) in enumerate(self.robot_xy.items()):
            ttk.Label(robot_box, text=f"{key} =").grid(row=row, column=0, sticky="w")
            ttk.Label(robot_box, textvariable=variable, style="Depth.TLabel").grid(row=row, column=1, sticky="e")
        ttk.Label(self.camera_coordinate_box, text="px", style="Muted.TLabel").grid(row=0, column=1, padx=(0, 12), sticky="e")
        ttk.Label(self.camera_coordinate_box, text="mm", style="Muted.TLabel").grid(row=0, column=2, sticky="e")
        for row, key in enumerate(BOX_KEYS, start=1):
            ttk.Label(self.camera_coordinate_box, text=BOX_LABELS[key], width=15).grid(row=row, column=0, sticky="w", pady=3)
            ttk.Label(self.camera_coordinate_box, textvariable=self.box_px[key], style="Depth.TLabel").grid(row=row, column=1, padx=(0, 12), sticky="e")
            ttk.Label(self.camera_coordinate_box, textvariable=self.box_mm[key], style="Depth.TLabel").grid(row=row, column=2, sticky="e")
        count_row = len(BOX_KEYS) + 1
        ttk.Label(self.camera_coordinate_box, text="Fomex:", style="Muted.TLabel").grid(
            row=count_row, column=0, sticky="w", pady=3,
        )
        ttk.Label(self.camera_coordinate_box, textvariable=self.vision_success_count, style="Depth.TLabel").grid(
            row=count_row, column=1, columnspan=2, sticky="w", pady=3,
        )
        host = ttk.Frame(images)
        host.pack(side="left", fill="both", expand=True)
        host.grid_rowconfigure(0, weight=1)
        host.grid_columnconfigure(0, weight=1)
        self.view_canvas = tk.Canvas(host, bg=BG, highlightthickness=0)
        self.view_canvas.grid(row=0, column=0, sticky="nsew")
        self.view_vbar = ttk.Scrollbar(host, orient="vertical", command=self.view_canvas.yview)
        self.view_hbar = ttk.Scrollbar(host, orient="horizontal", command=self.view_canvas.xview)
        self.view_canvas.configure(yscrollcommand=self.view_vbar.set, xscrollcommand=self.view_hbar.set)
        self.view_inner = ttk.Frame(self.view_canvas)
        self.view_canvas.create_window((0, 0), window=self.view_inner, anchor="nw")
        self.view_inner.bind("<Configure>", self._fit_view_canvas)
        self.bind_all("<MouseWheel>", self._scroll_view)
        self.color_panel = ttk.Frame(self.view_inner)
        title = ttk.Frame(self.color_panel)
        title.pack(fill="x")
        ttk.Label(title, text="Màu (RGB)", style="Muted.TLabel").pack(side="left")
        ttk.Label(title, textvariable=self.color_res, style="Muted.TLabel").pack(side="right")
        self.camera_label = tk.Label(self.color_panel, bg=FRAME_BG, image=self.blank_color_photo, bd=0)
        self.camera_label.pack()
        self.camera_label.bind("<ButtonPress-1>", self._start_zone_drag)
        self.camera_label.bind("<B1-Motion>", self._move_zone_drag)
        self.camera_label.bind("<ButtonRelease-1>", self._end_zone_drag)
        self.depth_panel = ttk.Frame(self.view_inner)
        title = ttk.Frame(self.depth_panel)
        title.pack(fill="x")
        ttk.Label(title, text="Depth (mm)", style="Muted.TLabel").pack(side="left")
        ttk.Label(title, textvariable=self.depth_res, style="Muted.TLabel").pack(side="right")
        self.depth_label = tk.Label(self.depth_panel, bg=FRAME_BG, image=blank, bd=0)
        self.depth_label.pack()
        self._apply_view()

    def _fit_view_canvas(self, _event=None) -> None:
        """Canvas vừa với ảnh; nếu ảnh gốc lớn hơn màn hình thì giới hạn kích thước và hiện thanh cuộn."""
        width, height = self.view_inner.winfo_reqwidth(), self.view_inner.winfo_reqheight()
        max_w = self.winfo_screenwidth() - VIEW_MARGIN_W
        max_h = self.winfo_screenheight() - VIEW_MARGIN_H
        self.view_canvas.configure(width=min(width, max_w), height=min(height, max_h),
                                   scrollregion=(0, 0, width, height))
        if height > max_h:
            self.view_vbar.grid(row=0, column=1, sticky="ns")
        else:
            self.view_vbar.grid_remove()
        if width > max_w:
            self.view_hbar.grid(row=1, column=0, sticky="ew")
        else:
            self.view_hbar.grid_remove()

    def _scroll_view(self, event) -> None:
        widget = self.winfo_containing(event.x_root, event.y_root)
        if widget is not None and str(widget).startswith(str(self.view_canvas)):
            self.view_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _apply_view(self) -> None:
        """Chỉ hiển thị một khung màu hoặc depth tại một thời điểm."""
        mode = self.view_mode.get()
        self.color_panel.pack_forget()
        self.depth_panel.pack_forget()
        if mode == "depth":
            self.depth_panel.pack(side="left", anchor="n")
        else:
            self._last_color_view_mode = mode
            self.color_panel.pack(side="left", anchor="n")
            if not self.camera_opened and self.static_frame is None:
                self.camera_label.configure(image=self.blank_color_photo if mode == "rgb" else self.blank_photo)
        if self.state() == "normal":
            self.geometry("")
        self._rerender_static()

    def _toggle_view(self) -> None:
        self.view_mode.set(self._last_color_view_mode if self.view_mode.get() == "depth" else "depth")
        self._apply_view()

    def _connect_plc(self) -> None:
        try:
            rack = int(self.plc_rack.get())
            slot = int(self.plc_slot.get())
            int(self.plc_db.get())
        except ValueError:
            self.plc_status.set("Rack, Slot, DB phải là số")
            self._log("PLC: Rack, Slot, DB phải là số")
            return
        ip = self.plc_ip.get().strip()
        self._log(f"PLC: đang kết nối {ip} (rack {rack}, slot {slot})...")
        try:
            name = self.plc.connect(ip, rack, slot)
        except RuntimeError as exc:
            self.plc_status.set(str(exc))
            self._log(f"PLC lỗi: {exc}")
            return
        self.plc_status.set(f"Đã kết nối: {name}")
        self._log(f"PLC đã kết nối: {name}")
        self._plc_state = None
        self._poll_plc()
        self._run_state = None
        if self._run_job is not None:
            self.after_cancel(self._run_job)
        self._poll_run()

    def _disconnect_plc(self) -> None:
        self._stop_vision("Đã dừng gửi vision do ngắt PLC.")
        self._reset_vision_send_lights()
        if self._plc_job is not None:
            self.after_cancel(self._plc_job)
            self._plc_job = None
        if self._run_job is not None:
            self.after_cancel(self._run_job)
            self._run_job = None
        if self.plc.connected:
            for bit in (BIT_START, BIT_STOP_BTN):
                try:
                    self.plc.set_run_button(int(self.plc_ss_db.get()), bit, False)
                except (RuntimeError, ValueError):
                    break
        self.plc.disconnect()
        self._set_run_label("--", "#e3f2fd", ACCENT)
        self.plc_status.set("PLC đã ngắt")
        self._log("PLC đã ngắt")

    def _press_run_button(self, bit: int, pressed: bool) -> None:
        try:
            self.plc.set_run_button(int(self.plc_ss_db.get()), bit, pressed)
        except ValueError:
            self.plc_status.set("DB Start/Stop phải là số")
            return
        except RuntimeError as exc:
            self.plc_status.set(str(exc))
            self._log(f"PLC lỗi: {exc}")
            return
        if pressed:
            self._log(f"PLC: nhấn {'START' if bit == BIT_START else 'STOP'} (DB{self.plc_ss_db.get()})")

    def _set_run_label(self, text: str, bg: str, fg: str) -> None:
        self.run_status.set(text)
        self.run_label.configure(bg=bg, fg=fg)

    def _poll_run(self) -> None:
        self._run_job = None
        if not self.plc.connected:
            return
        try:
            running, fault = self.plc.read_run_status(int(self.plc_ss_db.get()))
        except (RuntimeError, ValueError) as exc:
            if self._run_state != "error":
                self._run_state = "error"
                self._set_run_label("LỖI DB", "#d32f2f", "#ffffff")
                self._log(f"PLC lỗi đọc DB{self.plc_ss_db.get()}: {exc}")
        else:
            state = "fault" if fault else "running" if running else "stopped"
            if state != self._run_state:
                self._run_state = state
                if state == "fault":
                    self._set_run_label("FAULT", "#d32f2f", "#ffffff")
                elif state == "running":
                    self._set_run_label("RUNNING", ACCENT, "#ffffff")
                else:
                    self._set_run_label("STOPPED", "#e3f2fd", ACCENT)
                self._log(f"PLC Start/Stop: {state}")
        self._run_job = self.after(PLC_POLL_MS, self._poll_run)

    def _poll_plc(self) -> None:
        self._plc_job = None
        if not self.plc.connected:
            self.plc_status.set("Mất kết nối PLC")
            self._log("PLC: mất kết nối")
            return
        try:
            pose = self.plc.read_actual(int(self.plc_db.get()))
        except (RuntimeError, ValueError) as exc:
            self.plc_status.set(str(exc))
            self._log(f"PLC lỗi đọc: {exc}")
            return

        if pose.fault:
            state = "LỖI"
        elif pose.busy:
            state = "đang chạy"
        elif pose.ready:
            state = "sẵn sàng"
        else:
            state = "chờ"
        if state != self._plc_state:
            self._log(f"PLC trạng thái: {state}")
            self._plc_state = state
        self.plc_status.set(f"Trạng thái: {state}")
        self._plc_job = self.after(PLC_POLL_MS, self._poll_plc)

    def _update_box_panel(self, boxes, scale: float = 1.0, off_x: int = 0, work_w: int = FRAME_W) -> None:
        """Hiển thị hộp lớn nhất; tọa độ và kích thước dùng Z cấu hình, chiều cao dùng depth thực.

        Tọa độ hộp tính trên khung làm việc (rộng work_w, cao FRAME_H); px hiển thị nhân với scale
        để khớp ảnh đang xem, off_x là lề khung làm việc không có depth.
        """
        self.camera_point = None
        self.object_height.set("-")
        if not boxes:
            self.center_depth.set("không thấy hộp")
            for key in BOX_KEYS:
                self.box_px[key].set("-")
                self.box_mm[key].set("-")
            return
        b = boxes[0]
        pts = b.corners.astype(float)
        side_px = sorted((float(np.hypot(*(pts[i + 1] - pts[i]))) for i in range(2)), reverse=True)
        self.box_px["X"].set(f"{b.cx * scale:.0f}")
        self.box_px["Y"].set(f"{b.cy * scale:.0f}")
        self.box_px["Z"].set("-")
        self.box_px["W"].set(f"{side_px[0] * scale:.0f}")
        self.box_px["H"].set(f"{side_px[1] * scale:.0f}")
        self.box_px["angle"].set("-")
        self.box_px["angle_calib"].set("-")
        self.box_mm["angle"].set(f"{b.angle:+.1f}°")
        self.box_mm["angle_calib"].set(f"{_calibrated_angle(b.angle):+.1f}°")
        depth_position = _box_depth_position(b, off_x)
        if self.last_depth is None:
            self.center_depth.set("không có luồng depth")
            z = None
        elif depth_position is None:
            self.center_depth.set("tâm hộp ngoài vùng depth")
            z = None
        else:
            depth_x, depth_y = depth_position
            z = depth_at(self.last_depth, depth_x, depth_y, min_mm=DEPTH_ESTIMATE_MIN_MM)
            self.center_depth.set(_depth_text_at(self.last_depth, depth_x, depth_y, z))
        camera_z_mm = self.camera_z_mm
        x, y = pixel_to_mm(b.cx, b.cy, camera_z_mm, work_w, FRAME_H)
        self.camera_point = (x, y, camera_z_mm)
        self.box_mm["X"].set(f"{x:.1f}")
        self.box_mm["Y"].set(f"{y:.1f}")
        self.box_mm["Z"].set(f"{camera_z_mm:g}")
        w, h = side_lengths_mm(b.corners, camera_z_mm, work_w, FRAME_H)
        self.box_mm["W"].set(f"{w:.1f}")
        self.box_mm["H"].set(f"{h:.1f}")
        if z is not None:
            self.object_height.set(_height_text(z, camera_z_mm))

    def _selected_camera_index(self) -> int:
        label = self.cam_source.get()
        digits = "".join(ch for ch in label.split("(")[0] if ch.isdigit())
        return int(digits) if digits else 0

    def _scan_cameras(self) -> None:
        """Dò camera đang cắm vào máy và điền vào ô chọn nguồn."""
        in_use = (self._active_cam_index,) if self.camera_opened else ()
        self.camera_status.set("Đang dò camera...")
        self.update_idletasks()
        try:
            found = list_rgb_cameras(skip=in_use)
        except Exception as exc:
            self.camera_status.set("Dò camera lỗi")
            self._log(f"Dò camera lỗi: {exc}")
            return
        if not found:
            self.camera_status.set("Không thấy camera nào")
            self._log("Dò camera: không thấy camera nào")
            return
        labels = [label for _, label in found]
        self.cam_source_box.configure(values=labels)
        current = self._selected_camera_index()
        match = next((label for index, label in found if index == current), labels[0])
        self.cam_source.set(match)
        self.camera_status.set(f"Thấy {len(found)} camera")
        self._log("Dò camera: " + "; ".join(labels))

    def _on_zone_changed(self, _value=None) -> None:
        """Đổi bật/tắt hoặc cỡ vùng canh chỉnh: cập nhật nhãn %, vẽ lại ngay nếu đang xem ảnh test."""
        self.zone_label.configure(text=f"{round(self.zone_pct.get())}%")
        self._rerender_static()

    def _zone_work_position(self, event) -> tuple[float, float]:
        render = self.last_render
        image_x = (self.camera_label.winfo_width() - self.camera_photo.width()) / 2
        image_y = (self.camera_label.winfo_height() - self.camera_photo.height()) / 2
        display_scale = self.camera_photo.width() / render["annotated"].shape[1]
        scale = display_scale * render["scale"]
        return (event.x - image_x) / scale, (event.y - image_y) / scale

    def _start_zone_drag(self, event) -> None:
        self._zone_drag = None
        render = self.last_render
        if (not self.use_zone.get() or render is None or render["zone"] is None
                or render["mode"] != self.view_mode.get()
                or not (self.camera_opened or self.static_frame is not None)):
            return
        x, y = self._zone_work_position(event)
        x0, y0, side = render["zone"]
        if x0 <= x <= x0 + side and y0 <= y <= y0 + side:
            self._zone_drag = (x - x0, y - y0, render["mode"], render["work_w"], side)

    def _move_zone_drag(self, event) -> None:
        if self._zone_drag is None:
            return
        dx, dy, mode, work_w, side = self._zone_drag
        render = self.last_render
        if (not self.use_zone.get() or render is None or render["zone"] is None
                or render["mode"] != mode or self.view_mode.get() != mode
                or render["work_w"] != work_w or render["zone"][2] != side
                or not (self.camera_opened or self.static_frame is not None)):
            self._zone_drag = None
            return
        x, y = self._zone_work_position(event)
        x0 = max(0, min(work_w - side, round(x - dx)))
        y0 = max(0, min(FRAME_H - side, round(y - dy)))
        self.zone_offset = (x0 - (work_w - side) // 2, y0 - (FRAME_H - side) // 2)
        self._rerender_static()

    def _end_zone_drag(self, _event) -> None:
        self._zone_drag = None

    def _on_source_changed(self, _event=None) -> None:
        """Đổi nguồn khi camera đang chạy thì mở lại bằng nguồn mới."""
        if self.camera_opened:
            self._close_camera()
            self._open_camera()

    def _open_camera(self) -> None:
        if self.camera_opened:
            return
        if self._static_job is not None:
            self.after_cancel(self._static_job)
            self._static_job = None
        self.static_frame = None
        index = self._selected_camera_index()
        CAMERA_LOG.info("Mở camera %s; depth=%s; YOLO=%s.",
                        index, self.use_astra_depth.get(), self.use_yolo.get())
        self.camera_status.set("Đang mở camera...")
        self.update_idletasks()
        try:
            backend = self.camera.open(rgb_index=index, use_depth=self.use_astra_depth.get())
        except Exception as exc:
            CAMERA_LOG.exception("Mở camera thất bại.")
            self.camera_status.set("Không mở được camera")
            self._log(f"Camera lỗi: {exc}")
            messagebox.showerror("Camera Astra", str(exc))
            return
        self._active_cam_index = index
        self.camera_opened = True
        self._camera_first_frame = True
        CAMERA_LOG.info("Đã mở %s; chuẩn bị đọc khung hình đầu tiên.", backend)
        self.camera_status.set(f"Đang chạy — {backend}")
        self._log(f"Camera đã mở ({backend})")
        self._update_camera()

    def _close_camera(self) -> None:
        self._stop_vision("Đã dừng gửi vision do dừng camera.")
        if self._static_job is not None:
            self.after_cancel(self._static_job)
            self._static_job = None
        if self._camera_job is not None:
            self.after_cancel(self._camera_job)
            self._camera_job = None
        if not self.camera_opened:
            if self.static_frame is not None:
                self._clear_image()
            return
        self.camera_opened = False
        try:
            self.camera.close()
        except Exception as exc:
            self._log(f"Lỗi đóng camera: {exc}")
            messagebox.showerror("Camera Astra", f"Lỗi đóng camera: {exc}")
        self.camera_status.set("Camera đã dừng")
        self._reset_display()
        self._log("Camera đã dừng")

    def _reset_display(self) -> None:
        self.last_color = None
        self.last_render = None
        self.last_depth = None
        self.camera_label.configure(image=self.blank_color_photo if self.view_mode.get() == "rgb" else self.blank_photo)
        self.depth_label.configure(image=self.blank_photo)
        self.color_res.set("-")
        self.rgb_source_size.set("-")
        self.rgb_work_size.set("-")
        self._update_box_panel([])
        self._update_transform_sheet()
        self._update_robot_panel()
        self.center_depth.set("-")

    def _update_transform_sheet(self) -> None:
        sheet = self._sheets.get("transform")
        if sheet is not None and sheet.winfo_exists():
            sheet.set_camera_point(self.camera_point if self.camera_opened else None)

    def _open_image(self) -> None:
        """Mở ảnh từ file để thử nhận diện hộp (không cần camera, không có depth)."""
        path = filedialog.askopenfilename(
            title="Chọn ảnh để test",
            filetypes=[("Ảnh", "*.jpg *.jpeg *.png *.bmp *.webp"), ("Tất cả", "*.*")],
        )
        if not path:
            return
        # imdecode + fromfile để đọc được đường dẫn có dấu tiếng Việt
        frame = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            messagebox.showerror("Mở ảnh", f"Không đọc được ảnh:\n{path}")
            self._log(f"Mở ảnh lỗi: {path}")
            return
        self._close_camera()
        self.static_frame = frame
        self.static_path = path
        self._box_count = -1
        self.camera_status.set(f"Ảnh test: {Path(path).name}")
        self._log(f"Đã mở ảnh test: {path} ({frame.shape[1]}×{frame.shape[0]})")
        self._render_with_loading(frame, None)

    def _clear_image(self) -> None:
        self.static_frame = None
        self.camera_status.set("Camera chưa mở")
        self._reset_display()
        self._log("Đã bỏ ảnh test")

    def _rerender_static(self) -> None:
        """Vẽ lại ảnh test khi đổi YOLO hoặc kiểu khung hiển thị."""
        if self._static_job is not None:
            self.after_cancel(self._static_job)
            self._static_job = None
        if self.static_frame is not None and not self.camera_opened:
            self._box_count = -1
            self._render_with_loading(self.static_frame, None)

    @property
    def snapshot_db(self) -> SnapshotDB:
        if self._snapshot_db is None:
            self._snapshot_db = SnapshotDB(SNAPSHOT_DB)
        return self._snapshot_db

    def _measure_box(self, b, work_w: int) -> dict:
        """Tọa độ và kích thước mm của hộp, tính theo Z cấu hình."""
        pts = b.corners.astype(float)
        sides = sorted((float(np.hypot(*(pts[i + 1] - pts[i]))) for i in range(2)), reverse=True)
        det = {
            "cx_px": float(b.cx), "cy_px": float(b.cy), "w_px": sides[0], "h_px": sides[1],
            "angle_deg": float(b.angle), "conf": b.conf, "corners": b.corners.tolist(),
        }
        det["x_mm"], det["y_mm"] = pixel_to_mm(b.cx, b.cy, self.camera_z_mm, work_w, FRAME_H)
        det["z_mm"] = float(self.camera_z_mm)
        det["w_mm"], det["h_mm"] = side_lengths_mm(b.corners, self.camera_z_mm, work_w, FRAME_H)
        return det

    def snapshot_context(self) -> tuple[dict, list[dict], dict] | None:
        """Thông tin ảnh hiện tại + danh sách hộp + ảnh để lưu; None nếu chưa có khung hình."""
        render = self.last_render
        if render is None or self.last_color is None:
            return None
        from_file = self.static_frame is not None
        src_w, src_h = render["src_size"]
        info = {
            "source": "file" if from_file else "camera",
            "source_detail": self.static_path if from_file else self.camera_status.get(),
            "src_width": src_w, "src_height": src_h,
            "work_width": self.last_color.shape[1], "work_height": self.last_color.shape[0],
            "detector": render["detector"],
            "model": self.yolo.model_path.name if render["detector"] == "yolo" else None,
            "conf_threshold": self.yolo.conf if render["detector"] == "yolo" else None,
            "view_mode": render["mode"], "flip_depth": int(self.flip_depth.get()),
            "center_depth": self.center_depth.get(),
            "plc_connected": int(self.plc.connected), "plc_ip": self.plc_ip.get().strip(),
            "plc_status": self.plc_status.get(), "run_status": self.run_status.get(),
        }
        detections = [self._measure_box(b, render["work_w"]) for b in render["boxes"]]
        for det in detections:
            det["rx_mm"], det["ry_mm"] = self._robot_xy((det["x_mm"], det["y_mm"], det["z_mm"]))
        images = {"color": self.last_color, "annotated": render["annotated"], "depth": self.last_depth}
        return info, detections, images

    def capture_snapshot(self, note: str = "") -> tuple[int | None, str]:
        """Lưu khung hình hiện tại + thông tin nhận diện vào ảnh/CSDL. Trả về (id hoặc None, thông báo)."""
        context = self.snapshot_context()
        if context is None:
            return None, "Chưa có khung hình (mở camera hoặc ảnh test) — không có gì để chụp"
        info, detections, images = context
        now = datetime.now()
        stamp = now.strftime("%Y%m%d_%H%M%S_") + f"{now.microsecond // 1000:03d}"
        has_depth = images["depth"] is not None
        files = {
            "color_file": f"{stamp}_color.png",
            "annotated_file": f"{stamp}_annotated.png",
            "depth_file": f"{stamp}_depth.png" if has_depth else None,
            "depth_npy_file": f"{stamp}_depth_mm.npy" if has_depth else None,
        }
        written: list[Path] = []
        try:
            SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
            _write_png(SNAPSHOT_DIR / files["color_file"], images["color"], written)
            _write_png(SNAPSHOT_DIR / files["annotated_file"], images["annotated"], written)
            if has_depth:
                _write_png(SNAPSHOT_DIR / files["depth_file"], _colorize_depth(images["depth"]), written)
                np.save(SNAPSHOT_DIR / files["depth_npy_file"], images["depth"])
                written.append(SNAPSHOT_DIR / files["depth_npy_file"])
            snapshot_id = self.snapshot_db.add_snapshot(
                {**info, **files, "taken_at": now.isoformat(timespec="seconds"), "note": note},
                detections,
            )
        except Exception as exc:
            for path in written:
                path.unlink(missing_ok=True)
            self._log(f"Lưu ảnh chụp lỗi: {exc}")
            return None, f"Lỗi lưu ảnh: {exc}"
        message = f"Đã lưu ảnh #{snapshot_id} ({len(detections)} hộp) vào {SNAPSHOT_DB.name}"
        self._log(f"{message} — {SNAPSHOT_DIR}")
        return snapshot_id, message

    def _capture_clicked(self) -> None:
        snapshot_id, message = self.capture_snapshot()
        self.camera_status.set(message)
        sheet = self._sheets.get("snapshot")
        if snapshot_id is not None and sheet is not None and sheet.winfo_exists():
            sheet._refresh(select=snapshot_id)

    def _detect_in_zone(self, work: np.ndarray, zone: tuple[int, int, int] | None):
        """YOLO dùng toàn cảnh; chỉ giữ vật chạm vùng. Bộ nhận diện truyền thống vẫn dùng ảnh vùng."""
        if zone is None:
            return self._detect_boxes(work)
        if self.use_yolo.get():
            boxes = self._detect_boxes(work)
            if self.detector_used == "yolo":
                return [box for box in boxes if _box_intersects_zone(box, zone)]
        x0, y0, side = zone
        boxes = self._detect_boxes(np.ascontiguousarray(work[y0:y0 + side, x0:x0 + side]))
        offset = np.array([x0, y0])
        for box in boxes:
            box.cx += x0
            box.cy += y0
            box.corners = box.corners + offset
        return boxes

    def _detect_boxes(self, work: np.ndarray):
        """YOLO khi được bật; lỗi YOLO thì tự tắt và dùng xử lý ảnh truyền thống."""
        if self.use_yolo.get():
            try:
                if self.yolo._model is None:
                    self._log("Đang nạp model YOLO (lần đầu mất vài giây)...")
                    self.update_idletasks()
                boxes = self.yolo.detect(work, enhance_lighting=self.enhance_lighting.get())
                self.detector_used = "yolo"
                return boxes
            except Exception as exc:
                self.use_yolo.set(False)
                self._log(f"YOLO lỗi, chuyển sang xử lý ảnh truyền thống: {exc}")
        self.detector_used = "classic"
        return detect_boxes(work)

    def preload_yolo(self) -> None:
        """Nạp model ở luồng nền ngay khi mở phần mềm để bật camera là nhận diện được."""
        blank = np.zeros((FRAME_H, FRAME_H * 16 // 9, 3), dtype=np.uint8)
        if not self._prepare_yolo(blank):
            self.after(POLL_MS, self.preload_yolo)

    def _prepare_yolo(self, frame: np.ndarray) -> bool:
        if not self.use_yolo.get() or self._yolo_ready:
            return True
        if self._yolo_warmup is None:
            future = Future()
            self._yolo_warmup = future
            self._yolo_warmup_started = time.monotonic()
            detector = self.yolo
            src_h, src_w = frame.shape[:2]
            if self.view_mode.get() == "rgb":
                size = (FRAME_H * src_w // src_h, FRAME_H)
                image = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
            else:
                image = cv2.resize(_crop_4x3(frame), (FRAME_W, FRAME_H), interpolation=cv2.INTER_AREA)
            enhance_lighting = self.enhance_lighting.get()

            def warmup():
                try:
                    detector.detect(image, enhance_lighting=enhance_lighting)
                except Exception as exc:
                    future.set_exception(exc)
                else:
                    future.set_result(None)

            self._log("Đang khởi động YOLO; chưa nhận diện cho đến khi báo sẵn sàng.")
            threading.Thread(target=warmup, name="yolo-warmup", daemon=True).start()
            return False
        if not self._yolo_warmup.done():
            return False
        try:
            self._yolo_warmup.result()
        except Exception as exc:
            CAMERA_LOG.exception("Khởi động YOLO thất bại.")
            self.use_yolo.set(False)
            self._yolo_warmup = None
            self._log(f"YOLO lỗi, chuyển sang xử lý ảnh truyền thống: {exc}")
        else:
            self._yolo_ready = True
            CAMERA_LOG.info("YOLO sẵn sàng sau %.2f giây.", time.monotonic() - self._yolo_warmup_started)
            self._log("YOLO đã sẵn sàng.")
        return True

    def _render_with_loading(self, frame: np.ndarray, depth: np.ndarray | None) -> None:
        ready = self._prepare_yolo(frame)
        if not ready and (
                self.vision_gate.armed or self._vision_pulse_job is not None
                or self._vision_capture_job is not None):
            self._stop_vision("Đã dừng gửi vision trong khi YOLO khởi động.")
        self._render_frame(frame, depth, preview=not ready)
        if not ready and self.static_frame is not None and not self.camera_opened:
            self._static_job = self.after(POLL_MS, self._rerender_static)

    def _vision_configuration(self) -> tuple:
        if self.camera_z_load_error:
            raise ValueError(f"{self.camera_z_load_error} Kiểm tra và lưu lại Z chiều sâu.")
        if self.vision_db_config_load_error:
            raise ValueError(f"{self.vision_db_config_load_error} Kiểm tra và lưu lại địa chỉ DB vision.")
        if not self.camera_opened or self.last_render is None:
            raise ValueError("Cần mở camera và chờ khung hình.")
        if not self.use_zone.get() or self.last_render["zone"] is None:
            raise ValueError("Cần bật vùng canh chỉnh.")
        sheet = self._sheets.get("transform")
        if sheet is None or not sheet.winfo_exists():
            raise ValueError("Mở Ma trận camera → robot và chọn Camera realtime.")
        if sheet.translation_load_error:
            raise ValueError("Không đọc được a, b, c đã lưu; kiểm tra và lưu lại trước khi gửi vision.")
        if sheet.mode.get() != "live" or sheet.direction.get() != "forward":
            raise ValueError("Chọn Tính C = A × B và Camera realtime trong sheet ma trận.")
        matrix = tuple(tuple(value.get().strip() for value in row) for row in sheet.matrix)
        _transform_point(matrix, (0, 0, self.camera_z_mm))
        rotation = np.asarray(matrix, dtype=float)[:3, :3]
        if (not np.allclose(rotation.T @ rotation, np.eye(3), atol=0.001, rtol=0)
                or not np.isclose(np.linalg.det(rotation), 1.0, atol=0.001, rtol=0)):
            raise ValueError("Phần xoay của A không phải ma trận xoay hợp lệ.")
        render = self.last_render
        return (matrix, render["zone"], render["work_w"], render["mode"], render["src_size"],
                self._active_cam_index, render["detector"],
                self.enhance_lighting.get() if render["detector"] == "yolo" else False,
                self.camera_z_mm, self.vision_db_config)

    def _save_vision_db_config(self) -> None:
        self._stop_vision("Đã dừng gửi để lưu địa chỉ DB vision.")
        try:
            labels = {
                "db": "Số DB", "x_offset": "Offset X", "y_offset": "Offset Y",
                "angle_offset": "Offset góc lệch", "trigger_byte": "Byte trigger",
                "trigger_bit": "Bit trigger", "conveyor_off_byte": "Byte off băng tải",
                "conveyor_off_bit": "Bit off băng tải",
            }
            values = {
                key: _parse_db_integer(variable.get(), labels[key])
                for key, variable in self.vision_db_fields.items()
                if key not in ("conveyor_off_byte", "conveyor_off_bit")
            }
            conveyor_byte = self.vision_db_fields["conveyor_off_byte"].get().strip()
            conveyor_bit = self.vision_db_fields["conveyor_off_bit"].get().strip()
            if bool(conveyor_byte) != bool(conveyor_bit):
                raise ValueError("Cần nhập cả byte và bit cho off băng tải.")
            values["conveyor_off_byte"] = (
                _parse_db_integer(conveyor_byte, labels["conveyor_off_byte"]) if conveyor_byte else None
            )
            values["conveyor_off_bit"] = (
                _parse_db_integer(conveyor_bit, labels["conveyor_off_bit"]) if conveyor_bit else None
            )
            config = VisionDbConfig(**values)
            _write_vision_db_config(config)
        except (ValueError, OSError) as exc:
            self.vision_db_config_status.set(f"Không lưu được: {exc}")
            messagebox.showerror("Địa chỉ DB vision", str(exc))
            return
        self.vision_db_config = config
        self.vision_db_config_load_error = None
        conveyor_address = (
            f"DBX{config.conveyor_off_byte}.{config.conveyor_off_bit}"
            if config.has_conveyor_off else "chưa cấu hình"
        )
        self.vision_db_config_status.set(
            f"Đã lưu DB{config.db}: X={config.x_offset}, Y={config.y_offset}, "
            f"góc={config.angle_offset}, "
            f"trigger=DBX{config.trigger_byte}.{config.trigger_bit}, "
            f"off băng tải={conveyor_address}."
        )
        self._show_vision_status()
        self._log(self.vision_db_config_status.get())

    def _save_camera_z_config(self) -> None:
        try:
            value = float(self.camera_z_input.get().strip())
            if not math.isfinite(value) or value <= 0:
                raise ValueError
        except ValueError:
            message = "Z chiều sâu phải là số hữu hạn lớn hơn 0 mm."
            self.camera_z_config_status.set("Giá trị không hợp lệ")
            self._log(f"Cấu hình Z camera: {message}")
            messagebox.showerror("Z chiều sâu camera", message)
            return

        self._stop_vision("Đã dừng gửi vision để lưu Z chiều sâu.")
        try:
            _write_camera_z_config(value)
        except (OSError, ValueError) as exc:
            self.camera_z_config_status.set(f"Lỗi lưu: {exc}")
            self._log(f"Không lưu được Z chiều sâu camera: {exc}")
            messagebox.showerror("Z chiều sâu camera", f"Không lưu được cấu hình: {exc}")
            return

        self.camera_z_mm = value
        self.camera_z_load_error = None
        self.camera_z_input.set(f"{value:g}")
        self.camera_z_config_status.set("Đã lưu")
        self.camera_coordinate_box.configure(
            text=f" Tọa độ camera (Z giả định {value:g} mm) ",
        )
        transform_sheet = self._sheets.get("transform")
        if transform_sheet is not None and transform_sheet.winfo_exists():
            transform_sheet.z_assumption_label.configure(
                text=_camera_z_description(value),
            )
        if self.last_render is not None:
            render = self.last_render
            self._update_box_panel(
                render["boxes"], render["scale"], render["off_x"], render["work_w"],
            )
            self._update_transform_sheet()
            self._update_robot_panel()
        self._show_vision_status()
        self._log(f"Đã lưu Z chiều sâu camera={value:g} mm vào tệp cấu hình.")

    def _show_vision_status(self) -> None:
        self.vision_success_count.set(
            f"{self.vision_gate.count}/{self.vision_gate.MAX_SENDS}"
        )
        self.vision_status.set(
            f"DB{self.vision_db_config.db} "
            f"({self.vision_gate.count}/{self.vision_gate.MAX_SENDS}): {self.vision_gate.status}"
        )

    def _arm_vision(self) -> None:
        if self.vision_gate.armed:
            return
        try:
            if self._vision_pulse_job is not None or self._vision_capture_job is not None:
                raise ValueError("Chờ phiên gửi vision hiện tại kết thúc.")
            if self.vision_gate.count >= self.vision_gate.MAX_SENDS:
                raise ValueError("Đã xử lý đủ 20 Fomex, cần đặt lại thủ công.")
            if not self.plc.connected:
                raise ValueError("Cần kết nối PLC.")
            config = self._vision_configuration()
            vision_db = config[-1]
            if config[6] != "yolo":
                raise ValueError("Cần bật YOLO để nhận diện tấm trong vùng.")
            if not vision_db.has_conveyor_off:
                raise ValueError("Cần cấu hình địa chỉ bit Off băng tải trước khi bật gửi vision.")
            if self.plc.read_vision_trigger(vision_db):
                raise ValueError(
                    f"DB{vision_db.db}.DBX{vision_db.trigger_byte}.{vision_db.trigger_bit} "
                    "đang bật; kiểm tra PLC trước khi gửi."
                )
            if self.plc.read_conveyor_off(vision_db):
                raise ValueError("Bit Off băng tải đang bật; kiểm tra PLC trước khi bật gửi vision.")
        except (RuntimeError, ValueError) as exc:
            self.vision_status.set(f"Không thể bật gửi vision: {exc}")
            self._log(f"DB vision: không thể bật: {exc}")
            messagebox.showerror("Gửi vision", str(exc))
            return
        if not messagebox.askyesno(
            "Xác nhận gửi vision",
            "Đã kiểm tra liên động và giới hạn PLC, hàng đợi PLC trống, "
            "và PLC tự tạo xung Trigger 0,5 giây từ cạnh lên?\n\n"
            "Khi YOLO thấy tấm nằm gọn trong vùng, băng tải dừng tối đa 5 giây để lấy 5 mẫu ổn định. "
            f"Z camera được giả định {self.camera_z_mm:g} mm.",
        ):
            return
        self._vision_config = config
        self.vision_gate.arm()
        self._vision_zone_candidate_logged = False
        self._vision_missing_sample_logged = False
        self._vision_detection_present = False
        self._show_vision_status()
        if self.last_render.get("boxes"):
            self._log(
                "DB vision: đã bật giám sát nhưng đang thấy vật trong zone; "
                "chờ zone trống liên tục 1 giây trước khi nhận tấm."
            )
        else:
            self._log("DB vision: đã bật giám sát; chưa có Fomex, xác nhận zone trống liên tục 1 giây.")

    def _stop_vision(self, reason: str = "Đã dừng gửi vision.") -> None:
        was_active = (
            self.vision_gate.armed or self._vision_pulse_job is not None
            or self._vision_capture_job is not None
        )
        self.vision_gate.stop(reason)
        self._vision_config = None
        if self._vision_pulse_job is not None:
            self.after_cancel(self._vision_pulse_job)
            self._vision_pulse_job = None
        if self._vision_capture_job is not None:
            self.after_cancel(self._vision_capture_job)
            self._vision_capture_job = None
        output_config = self._vision_pulse_config or self._vision_capture_config
        if output_config is not None:
            try:
                self._clear_vision_outputs(output_config)
            except RuntimeError as exc:
                self.vision_gate.stop(f"LỖI hạ trigger; kiểm tra PLC: {exc}")
                self._log(f"DB vision: {self.vision_gate.status}")
                messagebox.showerror("Lỗi DB vision", self.vision_gate.status)
            else:
                self._vision_pulse_config = None
                self._vision_capture_config = None
        self._finish_vision_session(f"ĐÃ DỪNG: {reason}")
        self._show_vision_status()
        if was_active:
            self._log(f"DB vision: {self.vision_gate.status}")

    def _reset_vision_count(self) -> None:
        if (self.vision_gate.armed or self._vision_pulse_job is not None
                or self._vision_capture_job is not None):
            messagebox.showerror("DB vision", "Dừng gửi và chờ các xung PLC kết thúc trước khi đặt lại.")
            return
        if not self.camera_opened or self.last_render is None or self.last_render["boxes"]:
            messagebox.showerror("DB vision", "Cần mở camera và để vùng nhận diện trống trước khi đặt lại.")
            return
        if not messagebox.askyesno("Đặt lại DB vision", "Đã kiểm tra hàng đợi PLC trống và an toàn để gửi lại?"):
            return
        self.vision_gate.reset_count()
        self._show_vision_status()
        self._log("DB vision: người vận hành đã xác nhận đặt lại bộ đếm.")

    def _vision_error(self, message: str) -> None:
        self._finish_vision_session(f"LỖI: {message}")
        self.vision_gate.stop(message)
        self._vision_config = None
        self._show_vision_status()
        self._log(f"DB vision: {message}")
        messagebox.showerror("Lỗi DB vision", message)

    def _clear_vision_trigger(self) -> None:
        self._vision_pulse_job = None
        config = self._vision_pulse_config or self.vision_db_config
        try:
            self.plc.set_vision_trigger(False, config)
        except RuntimeError as exc:
            self._vision_error(f"Không hạ được trigger; kiểm tra PLC trước khi tiếp tục: {exc}")
        else:
            self._vision_pulse_config = None
            now = time.monotonic()
            self._log_vision_event("PLC: Trigger đã về 0; xung kết thúc.", now)
            self._finish_vision_session("HOÀN TẤT", now)

    def _begin_vision_capture(
        self, now: float, config: VisionDbConfig, sample: tuple[float, float, float],
    ) -> None:
        if not config.has_conveyor_off:
            raise ValueError("Chưa cấu hình địa chỉ bit Off băng tải.")
        if self._vision_capture_job is not None or self._vision_capture_config is not None:
            raise RuntimeError("Đang có một phiên đọc dữ liệu vision.")
        if self.plc.read_conveyor_off(config):
            raise RuntimeError("Bit Off băng tải đang bật; kiểm tra PLC trước khi tiếp tục.")
        self._vision_session_sequence += 1
        self._vision_active_session = self._vision_session_sequence
        self._vision_capture_started = now
        self._vision_last_process_time = now
        self._log_vision_event(
            f"BẮT ĐẦU: YOLO nhận diện một Fomex nằm gọn trong zone; "
            f"X={sample[0]:.2f}, Y={sample[1]:.2f}, góc hiệu chuẩn={sample[2]:.2f}°; "
            f"deadline={VisionGate.PROCESSING_TIMEOUT_SECONDS:.1f}s; "
            f"yêu cầu {VisionGate.REQUIRED_STABLE_SAMPLES} mẫu liên tiếp "
            f"(ngưỡng {VisionGate.MAX_DISTANCE_MM:.1f}mm/{VisionGate.MAX_ANGLE_DEG:.1f}°).",
            now,
        )
        self._vision_capture_config = config
        try:
            self.plc.set_conveyor_off(True, config)
            self.vision_gate.begin_capture(now)
            self._vision_capture_job = self.after(
                int(VisionGate.PROCESSING_TIMEOUT_SECONDS * 1000), self._vision_capture_timeout,
            )
            self._vision_missing_sample_logged = False
            self._log_vision_event(
                "YOLO đã bắt được Fomex nằm gọn trong zone: "
                f"X={sample[0]:.2f}, Y={sample[1]:.2f}, góc={sample[2]:.2f}°.",
                now,
            )
            self._log_vision_event(
                f"DB{config.db}.DBX{config.conveyor_off_byte}.{config.conveyor_off_bit}: "
                "đã bật Off băng tải; bắt đầu lấy mẫu.",
                now,
            )
        except (ValueError, tk.TclError) as exc:
            try:
                self.plc.set_conveyor_off(False, config)
            except RuntimeError as clear_error:
                raise RuntimeError(f"{exc}; không hạ được bit Off băng tải: {clear_error}") from clear_error
            self._vision_capture_config = None
            raise RuntimeError(f"Không thể bắt đầu phiên đọc vision: {exc}") from exc

    def _vision_capture_timeout(self) -> None:
        self._vision_capture_job = None
        config = self._vision_capture_config
        if config is None:
            return
        now = time.monotonic()
        timed_out = self.vision_gate.state == "capturing"
        try:
            self.plc.set_conveyor_off(False, config)
        except RuntimeError as exc:
            self._vision_error(f"Không hạ được bit Off băng tải sau timeout; kiểm tra PLC: {exc}")
            return
        self._vision_capture_config = None
        self._log_vision_event(
            f"DB{config.db}.DBX{config.conveyor_off_byte}.{config.conveyor_off_bit}: "
            "đã hạ Off băng tải khi kết thúc phiên.",
            now,
        )
        if timed_out:
            self._log_vision_event(
                "TIMEOUT: quá 5 giây nhưng chưa lấy đủ mẫu ổn định; phiên bị hủy.",
                now,
            )
            self._vision_error("Hết 5 giây nhưng chưa lấy đủ 5 mẫu ổn định; đã kết thúc phiên xử lý.")

    def _clear_vision_outputs(self, config: VisionDbConfig) -> None:
        errors = []
        try:
            self.plc.set_vision_trigger(False, config)
        except RuntimeError as exc:
            errors.append(str(exc))
        if config.has_conveyor_off:
            try:
                self.plc.set_conveyor_off(False, config)
            except RuntimeError as exc:
                errors.append(str(exc))
        if errors:
            raise RuntimeError("; ".join(errors))

    def _set_vision_send_lights(self, values: dict[str, bool]) -> None:
        self._vision_send_light_values = dict(values)
        sheet = self._sheets.get("hardware")
        if sheet is not None and sheet.winfo_exists():
            sheet.update_vision_send_lights(self._vision_send_light_values)

    def _clear_vision_send_lights(self) -> None:
        self._vision_send_lights_job = None
        self._set_vision_send_lights({
            "x": False, "y": False, "angle": False, "trigger": False,
        })

    def _reset_vision_send_lights(self) -> None:
        if self._vision_send_lights_job is not None:
            self.after_cancel(self._vision_send_lights_job)
            self._vision_send_lights_job = None
        self._clear_vision_send_lights()

    def _send_vision(
        self, sample: tuple[float, float, float], config: VisionDbConfig, now: float | None = None,
    ) -> None:
        self._reset_vision_send_lights()
        outputs_attempted = False
        try:
            if self.vision_gate.state != "capturing" or self._vision_capture_config != config:
                raise RuntimeError("Phiên đọc vision không còn hoạt động.")
            if not self.plc.read_conveyor_off(config):
                raise RuntimeError("Bit Off băng tải đã tắt trước khi gửi.")
            if self.plc.read_vision_trigger(config):
                raise RuntimeError("Trigger đang bật; không gửi tiếp.")
            self._log_vision_event(
                f"PLC WRITE: X={sample[0]:.3f} -> DB{config.db}.DBD{config.x_offset}; "
                f"Y={sample[1]:.3f} -> DB{config.db}.DBD{config.y_offset}; "
                f"góc hiệu chuẩn={sample[2]:.3f}° -> "
                f"DB{config.db}.DBD{config.angle_offset}.",
                now,
            )
            self.plc.write_vision_pose(*sample, config=config)
            self._log_vision_event(
                f"PLC WRITE OK: đã xác nhận ghi đủ X/Y/góc vào DB{config.db}; "
                "chỉ bây giờ mới phát Trigger.",
                now,
            )
            outputs_attempted = True
            self._vision_pulse_config = config
            self.plc.set_vision_trigger(True, config)
            self._vision_pulse_job = self.after(500, self._clear_vision_trigger)
            self._log_vision_event(
                f"DB{config.db}.DBX{config.trigger_byte}.{config.trigger_bit}: "
                "Trigger=1, bắt đầu xung 0,5 giây cho robot.",
                now,
            )
            self.vision_gate.mark_sent()
            self._set_vision_send_lights({
                "x": True, "y": True, "angle": True, "trigger": True,
            })
            self._vision_send_lights_job = self.after(1000, self._clear_vision_send_lights)
            try:
                self.plc.set_conveyor_off(False, config)
            except RuntimeError as exc:
                self._vision_error(
                    f"Đã gửi tọa độ và Trigger nhưng không hạ được bit Off băng tải: {exc}"
                )
                return
            self._log_vision_event(
                f"DB{config.db}.DBX{config.conveyor_off_byte}.{config.conveyor_off_bit}: "
                "Off băng tải=0 sau khi gửi đủ thông số.",
                now,
            )
            if self._vision_capture_job is not None:
                self.after_cancel(self._vision_capture_job)
                self._vision_capture_job = None
            self._vision_capture_config = None
        except (RuntimeError, ValueError, tk.TclError) as exc:
            self._reset_vision_send_lights()
            if self._vision_capture_job is not None:
                self.after_cancel(self._vision_capture_job)
                self._vision_capture_job = None
            if self._vision_pulse_job is not None:
                self.after_cancel(self._vision_pulse_job)
                self._vision_pulse_job = None
            if outputs_attempted:
                try:
                    self._clear_vision_outputs(config)
                except RuntimeError as clear_error:
                    self._vision_error(
                        f"Gửi thất bại, không hạ được trigger/off băng tải: {exc}; {clear_error}. Kiểm tra PLC."
                    )
                    return
            elif self._vision_capture_config is not None:
                try:
                    self.plc.set_conveyor_off(False, self._vision_capture_config)
                except RuntimeError as clear_error:
                    self._vision_error(
                        f"Gửi thất bại, không hạ được bit Off băng tải: {exc}; {clear_error}. Kiểm tra PLC."
                    )
                    return
            self._vision_capture_config = None
            self._vision_pulse_config = None
            self._vision_error(f"Gửi thất bại hoặc trạng thái không chắc chắn: {exc}. Kiểm tra PLC trước khi bật lại.")
            return
        self._show_vision_status()
        self._log_vision_event(
            f"SESSION RESULT: Fomex đủ thông số #{self.vision_gate.count}/20; "
            f"X={sample[0]:.3f}, Y={sample[1]:.3f}, góc={sample[2]:.3f}°; gửi thành công.",
            now,
        )

    def _log_vision_zone_detection(self, boxes, zone) -> None:
        if zone is None or not self.use_yolo.get() or self.detector_used != "yolo":
            self._vision_detection_present = False
            return
        detected = bool(boxes)
        previous = getattr(self, "_vision_detection_present", False)
        if detected and not previous:
            self._log(f"[VISION] YOLO DETECTION: {len(boxes)} vật giao với zone.")
            for index, box in enumerate(boxes, start=1):
                inside = _box_inside_zone(box, zone)
                self._log(
                    f"[VISION] vật {index}/{len(boxes)}: tâm=({box.cx:.1f},{box.cy:.1f})px; "
                    f"kích thước=({box.w:.1f},{box.h:.1f})px; "
                    f"góc YOLO={box.angle:.2f}°; "
                    f"góc hiệu chuẩn={_calibrated_angle(box.angle):.2f}°; "
                    f"nằm trọn zone={'có' if inside else 'không'}."
                )
            if not self.vision_gate.armed:
                self._log("[VISION] Chưa bật gửi vision; chỉ ghi nhận, không tác động PLC.")
            elif self.vision_gate.state == "wait_empty":
                self._log("[VISION] Chưa bắt đầu phiên: đang chờ zone trống liên tục 1 giây.")
            elif len(boxes) != 1 or not _box_inside_zone(boxes[0], zone):
                self._log("[VISION] Chưa bắt đầu phiên: cần đúng 1 Fomex nằm trọn trong zone.")
        elif previous and not detected:
            self._log("[VISION] YOLO không còn thấy Fomex trong zone.")
        self._vision_detection_present = detected

    def _process_vision_frame(self, boxes, zone) -> None:
        self._log_vision_zone_detection(boxes, zone)
        if not self.vision_gate.armed:
            return
        try:
            if not self.plc.connected:
                raise RuntimeError("Mất kết nối PLC.")
            config = self._vision_configuration()
            if config != self._vision_config:
                raise ValueError("Vùng, camera, bộ nhận diện hoặc ma trận đã thay đổi.")
            sample = None
            if len(boxes) == 1 and zone is not None and _box_inside_zone(boxes[0], zone):
                point = _transform_point(config[0], self.camera_point)
                sample = (
                    float(point[0]), float(point[1]), _calibrated_angle(boxes[0].angle),
                )
        except (RuntimeError, ValueError) as exc:
            self._stop_vision(f"Đã dừng: {exc}")
            self._log(f"DB vision: kiểm tra và bật lại: {exc}")
            return
        now = time.monotonic()
        self._vision_last_process_time = now
        try:
            state_before = self.vision_gate.state
            if state_before == "wait_object":
                if sample is not None:
                    self._vision_zone_candidate_logged = False
                    self._begin_vision_capture(now, config[-1], sample)
                elif boxes and not self._vision_zone_candidate_logged:
                    self._vision_zone_candidate_logged = True
                    self._log("YOLO phát hiện Fomex đang vào zone; chờ tấm nằm gọn để lấy thông số.")
                elif not boxes:
                    self._vision_zone_candidate_logged = False

            samples_before = self.vision_gate.stable_sample_count
            ready = self.vision_gate.observe(now, bool(boxes), sample)
            samples_after = self.vision_gate.stable_sample_count
            if state_before in ("wait_empty", "wait_leave") and self.vision_gate.state == "wait_object":
                if state_before == "wait_empty":
                    self._log_vision_event("ZONE READY: trống, chưa có Fomex; sẵn sàng nhận tấm.", now)
                else:
                    self._log_vision_event("Fomex đã rời zone; sẵn sàng nhận tấm tiếp theo.", now)
                self._vision_zone_candidate_logged = False
            if self.vision_gate.state == "capturing":
                sample_invalid = (
                    sample is not None and samples_after == 0
                    and "không hợp lệ" in self.vision_gate.status
                )
                if sample is None or sample_invalid:
                    if samples_before > 0 and samples_after == 0:
                        self._log_vision_event(
                            "Mất mẫu hợp lệ; hủy chuỗi và chờ lấy lại 5 mẫu.", now,
                        )
                    elif samples_before == 0 and not self._vision_missing_sample_logged:
                        status = (
                            self.vision_gate.status if sample_invalid
                            else "đang chờ tọa độ/góc hợp lệ từ Fomex"
                        )
                        self._log_vision_event(f"READ WAIT: {status}.", now)
                    self._vision_missing_sample_logged = True
                else:
                    self._vision_missing_sample_logged = False
                    if samples_after > samples_before:
                        self._log_vision_event(
                            f"Mẫu ổn định {samples_after}/"
                            f"{VisionGate.REQUIRED_STABLE_SAMPLES}: "
                            f"X={sample[0]:.3f}, Y={sample[1]:.3f}, góc={sample[2]:.3f}°.",
                            now,
                        )
                    elif samples_after < samples_before or (
                            samples_after == samples_before == 1):
                        self._log_vision_event(
                            f"Thông số dao động vượt ngưỡng; chuỗi bị đặt lại từ mẫu "
                            f"{samples_after}/{VisionGate.REQUIRED_STABLE_SAMPLES}.",
                            now,
                        )
                    elif samples_after == 0 and "không hợp lệ" in self.vision_gate.status:
                        self._log_vision_event(self.vision_gate.status, now)
                if ready:
                    averaged = self.vision_gate.stable_average()
                    self.vision_gate.mark_processed()
                    self._show_vision_status()
                    self._log_vision_event(
                        f"ĐỌC THÀNH CÔNG: Fomex #{self.vision_gate.count}/"
                        f"{self.vision_gate.MAX_SENDS}; băng tải đã dừng, "
                        f"đã lấy đủ {VisionGate.REQUIRED_STABLE_SAMPLES}/"
                        f"{VisionGate.REQUIRED_STABLE_SAMPLES} mẫu ổn định.",
                        now,
                    )
                    self._log_vision_event(
                        f"ĐỦ MẪU: trung bình 5/5 -> X={averaged[0]:.3f}, "
                        f"Y={averaged[1]:.3f}, góc={averaged[2]:.3f}°.",
                        now,
                    )
                    self._send_vision(averaged, config[-1], now)
        except (RuntimeError, ValueError, tk.TclError) as exc:
            self._stop_vision(f"Đã dừng phiên vision: {exc}")
            self._log(f"DB vision: kiểm tra và bật lại: {exc}")
        else:
            self._show_vision_status()

    def _update_camera(self) -> None:
        self._camera_job = None
        if not self.camera_opened:
            return
        try:
            frame, depth = self.camera.read()
            if self._camera_first_frame:
                CAMERA_LOG.info("Đã đọc khung hình đầu tiên; chuẩn bị xử lý và hiển thị.")
            self._render_with_loading(frame, depth)
            if self._camera_first_frame:
                CAMERA_LOG.info("Đã hiển thị khung hình đầu tiên.")
                self._camera_first_frame = False
        except Exception as exc:
            CAMERA_LOG.exception("Đọc hoặc xử lý khung hình thất bại.")
            self.camera_opened = False
            self._stop_vision("Đã dừng gửi vision do mất camera.")
            try:
                self.camera.close()
            except Exception as cleanup_error:
                exc = RuntimeError(f"{exc}; lỗi đóng camera: {cleanup_error}")
            self._reset_display()
            self.camera_status.set("Camera hoặc xử lý ảnh bị lỗi")
            self._log(f"Camera hoặc xử lý ảnh bị lỗi: {exc}")
            messagebox.showerror("Camera Astra", str(exc))
            return
        if self.camera_opened:
            self._camera_job = self.after(POLL_MS, self._update_camera)

    def _render_frame(self, frame: np.ndarray, depth: np.ndarray | None, *, preview: bool = False) -> None:
        mode = self.view_mode.get()
        src_h, src_w = frame.shape[:2]
        # Nhận diện hộp luôn chạy trên khung làm việc cao FRAME_H. Chế độ RGB một khung giữ cả khung 16:9
        # và hiển thị ảnh gốc (scale > 1); các chế độ còn lại cắt 4:3 như depth.
        if mode == "rgb":
            work_w = FRAME_H * src_w // src_h
            work = cv2.resize(frame, (work_w, FRAME_H), interpolation=cv2.INTER_AREA)
            view = frame.copy()
            scale = src_h / FRAME_H
        else:
            work_w = FRAME_W
            work = cv2.resize(_crop_4x3(frame), (FRAME_W, FRAME_H), interpolation=cv2.INTER_AREA)
            view = work
            scale = 1.0
        off_x = (work_w - FRAME_W) // 2
        self.last_color = work.copy()
        zone = _zone_rect(work_w, self.zone_pct.get(), self.zone_offset) if self.use_zone.get() else None
        boxes = [] if preview else self._detect_in_zone(work, zone)
        zone_state = "idle"
        if zone is not None and boxes:
            zone_state = "ok" if _box_inside_zone(boxes[0], zone) else "edge"
        thick = 2 if scale <= 1 else 3
        if zone is not None:
            _draw_zone(view, zone, scale, zone_state)
        for box in boxes:
            cv2.drawContours(view, [(box.corners * scale).astype(np.int32)], 0, (0, 200, 0), thick)
            label = f"{box.angle:+.0f} deg" if box.conf is None else f"fomex {box.conf:.2f} | {box.angle:+.0f} deg"
            _draw_label(view, label, box.corners, scale)
            _draw_orientation(view, box, scale)
        if not preview and len(boxes) != self._box_count:
            self._box_count = len(boxes)
            if boxes:
                b = boxes[0]
                self._log(f"Phát hiện {len(boxes)} hộp, hộp lớn nhất: tâm ({b.cx:.0f}, {b.cy:.0f}) px, "
                          f"{b.w:.0f}x{b.h:.0f} px, góc {b.angle:+.1f}°")
            else:
                self._log("Không thấy hộp")
        if boxes:
            cv2.drawMarker(view, (int(boxes[0].cx * scale), int(boxes[0].cy * scale)),
                           (0, 255, 255), cv2.MARKER_CROSS, int(20 * scale), thick)
        _draw_axes(view, scale)
        self.last_render = None if preview else {
            "boxes": boxes, "scale": scale, "off_x": off_x, "work_w": work_w, "mode": mode, "zone": zone,
            "annotated": view.copy(), "src_size": (src_w, src_h), "detector": self.detector_used,
        }
        self.rgb_source_size.set(f"{src_w}×{src_h}")
        self.rgb_work_size.set(f"{work.shape[1]}×{work.shape[0]}")

        if depth is not None:
            depth = _orient_depth(depth, self.flip_depth.get())
            work_depth = cv2.resize(depth, (FRAME_W, FRAME_H), interpolation=cv2.INTER_NEAREST)
            self.last_depth = work_depth
            depth_source_size = f"{depth.shape[1]}×{depth.shape[0]}"
        else:
            self.last_depth = None
            depth_source_size = "-"
        if mode == "depth":
            if depth is not None:
                depth_view = _colorize_depth(depth)
                dh, dw = depth_view.shape[:2]
                depth_position = _box_depth_position(boxes[0], off_x) if boxes else None
                if depth_position is not None:
                    depth_x, depth_y = depth_position
                    cv2.drawMarker(depth_view, (depth_x * dw // FRAME_W, depth_y * dh // FRAME_H),
                                   (255, 255, 255), cv2.MARKER_CROSS, 20 * dw // FRAME_W, 2)
            else:
                dw, dh = DEPTH_WIDTH, DEPTH_HEIGHT
                depth_view = np.zeros((dh, dw, 3), dtype=np.uint8)
                cv2.putText(depth_view, "không có depth", (dw // 2 - 110, dh // 2),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (200, 200, 200), 2)
            depth_preview = ImageOps.contain(
                Image.fromarray(cv2.cvtColor(depth_view, cv2.COLOR_BGR2RGB)), CAMERA_PREVIEW_SIZE,
            )
            self.depth_res.set(
                f"{depth_source_size} → {depth_preview.width}×{depth_preview.height}"
            )
            self.depth_photo = ImageTk.PhotoImage(depth_preview)
            self.depth_label.configure(image=self.depth_photo)

        self._update_box_panel(boxes, scale, off_x, work_w)
        if preview:
            self.center_depth.set("đang khởi động YOLO")
        self._update_transform_sheet()
        self._update_robot_panel()
        if not preview:
            self._process_vision_frame(boxes, zone)
        preview = ImageOps.contain(
            Image.fromarray(cv2.cvtColor(view, cv2.COLOR_BGR2RGB)), CAMERA_PREVIEW_SIZE,
        )
        self.color_res.set(f"{src_w}×{src_h} → {preview.width}×{preview.height}")
        self.camera_photo = ImageTk.PhotoImage(preview)
        self.camera_label.configure(image=self.camera_photo)

    def _on_close(self) -> None:
        self._close_camera()
        self._disconnect_plc()
        self.destroy()


class _Sheet(tk.Toplevel):
    """Cửa sổ phụ có thanh cuộn; lớp con đặt widget vào self.content."""

    def __init__(self, app: TeachPendant, title: str, size: str) -> None:
        super().__init__(app)
        self.app = app
        self.title(title)
        self.geometry(size)
        self.configure(bg=BG)
        self.transient(app)

        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.scroll_canvas = tk.Canvas(self, bg=BG, highlightthickness=0)
        self.scroll_canvas.grid(row=0, column=0, sticky="nsew")
        vbar = ttk.Scrollbar(self, orient="vertical", command=self.scroll_canvas.yview)
        vbar.grid(row=0, column=1, sticky="ns")
        self._hbar = ttk.Scrollbar(self, orient="horizontal", command=self.scroll_canvas.xview)
        self.scroll_canvas.configure(yscrollcommand=vbar.set, xscrollcommand=self._hbar.set)
        # minsize của holder = kích thước canvas: nội dung giãn theo cửa sổ, lớn hơn thì cuộn.
        self._holder = ttk.Frame(self.scroll_canvas)
        self.scroll_canvas.create_window((0, 0), window=self._holder, anchor="nw")
        self.content = ttk.Frame(self._holder)
        self.content.grid(row=0, column=0, sticky="nsew")
        self.scroll_canvas.bind("<Configure>", self._resize_content)
        self._holder.bind("<Configure>", self._update_scroll_region)
        self.bind("<MouseWheel>", self._scroll_sheet)

    def _resize_content(self, event) -> None:
        self._holder.grid_columnconfigure(0, minsize=event.width)
        self._holder.grid_rowconfigure(0, minsize=event.height)
        self._update_scroll_region()

    def _update_scroll_region(self, _event=None) -> None:
        width, height = self._holder.winfo_reqwidth(), self._holder.winfo_reqheight()
        self.scroll_canvas.configure(scrollregion=(0, 0, width, height))
        if width > self.scroll_canvas.winfo_width() > 1:
            self._hbar.grid(row=1, column=0, sticky="ew")
        else:
            self._hbar.grid_remove()

    def _scroll_sheet(self, event) -> None:
        # Bảng và ô văn bản tự cuộn; không cuộn thêm cả cửa sổ.
        if event.widget.winfo_class() not in ("Treeview", "Text"):
            self.scroll_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _fit_window(self) -> None:
        """Mở cửa sổ vừa nội dung, không vượt quá màn hình."""
        self.update_idletasks()
        self.scroll_canvas.configure(
            width=min(self.content.winfo_reqwidth(), self.winfo_screenwidth() - 60),
            height=min(self.content.winfo_reqheight(), self.winfo_screenheight() - 120),
        )
        self.geometry("+20+20")


def _transform_point(matrix_values, point_values, inverse: bool = False) -> np.ndarray:
    """Transform a homogeneous point in either direction."""
    matrix = np.asarray(matrix_values, dtype=float).reshape(4, 4)
    point = np.asarray(point_values, dtype=float).reshape(3)
    if not np.isfinite(matrix).all() or not np.isfinite(point).all():
        raise ValueError("Các giá trị phải là số hữu hạn.")
    if not np.array_equal(matrix[3], [0, 0, 0, 1]):
        raise ValueError("Hàng cuối của ma trận phải là 0 0 0 1.")
    if inverse:
        try:
            result = np.linalg.solve(matrix, np.append(point, 1.0))
        except np.linalg.LinAlgError as exc:
            raise ValueError("Ma trận A suy biến, không thể tính B.") from exc
    else:
        result = matrix @ np.append(point, 1.0)
    if not np.isfinite(result).all():
        raise ValueError("Kết quả vượt phạm vi số cho phép.")
    return result


def _calculate_translation(matrix_values, camera_values, robot_values) -> np.ndarray:
    matrix = np.asarray(matrix_values, dtype=float).reshape(4, 4)
    camera = np.asarray(camera_values, dtype=float).reshape(3)
    robot = np.asarray(robot_values, dtype=float).reshape(3)
    if not np.isfinite(matrix).all() or not np.isfinite(camera).all() or not np.isfinite(robot).all():
        raise ValueError("Các giá trị phải là số hữu hạn.")
    if not np.array_equal(matrix[3], [0, 0, 0, 1]):
        raise ValueError("Hàng cuối của ma trận phải là 0 0 0 1.")
    translation = robot - matrix[:3, :3] @ camera
    if not np.isfinite(translation).all():
        raise ValueError("Kết quả vượt phạm vi số cho phép.")
    return translation


def _load_vision_db_config() -> VisionDbConfig:
    try:
        with VISION_DB_CONFIG_FILE.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return DEFAULT_VISION_DB_CONFIG
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Không đọc được cấu hình DB vision: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Cấu hình DB vision không đủ hoặc sai trường.")
    required_keys = {"db", "x_offset", "y_offset", "angle_offset", "trigger_byte", "trigger_bit"}
    conveyor_keys = {"conveyor_off_byte", "conveyor_off_bit"}
    valid_keys = {
        frozenset(required_keys),
        frozenset(required_keys | {"c_offset"}),
        frozenset(required_keys | conveyor_keys),
        frozenset(required_keys | conveyor_keys | {"c_offset"}),
    }
    if frozenset(data) not in valid_keys:
        raise ValueError("Cấu hình DB vision không đủ hoặc sai trường.")
    data = dict(data)
    data.pop("c_offset", None)
    if not conveyor_keys <= set(data):
        data["conveyor_off_byte"] = None
        data["conveyor_off_bit"] = None
    if set(data) != required_keys | conveyor_keys:
        raise ValueError("Cấu hình DB vision không đủ hoặc sai trường.")
    try:
        return VisionDbConfig(**data)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Cấu hình DB vision không hợp lệ: {exc}") from exc


def _parse_db_integer(value: str, label: str) -> int:
    try:
        number = Decimal(value.strip())
    except InvalidOperation as exc:
        raise ValueError(f"{label} phải là số nguyên.") from exc
    if not number.is_finite() or number != number.to_integral_value():
        raise ValueError(f"{label} phải là số nguyên.")
    return int(number)


def _write_vision_db_config(config: VisionDbConfig) -> None:
    VISION_DB_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=VISION_DB_CONFIG_FILE.parent,
                prefix=".vision-db-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(
                {
                    "db": config.db,
                    "x_offset": config.x_offset,
                    "y_offset": config.y_offset,
                    "angle_offset": config.angle_offset,
                    "trigger_byte": config.trigger_byte,
                    "trigger_bit": config.trigger_bit,
                    "conveyor_off_byte": config.conveyor_off_byte,
                    "conveyor_off_bit": config.conveyor_off_bit,
                },
                stream, ensure_ascii=False, allow_nan=False, indent=2,
            )
            stream.write("\n")
        os.replace(temporary, VISION_DB_CONFIG_FILE)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def _load_camera_z_config() -> float:
    try:
        with CAMERA_Z_CONFIG_FILE.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return DEFAULT_CAMERA_Z_MM
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Không đọc được cấu hình Z chiều sâu: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Cấu hình Z chiều sâu phải là một đối tượng JSON.")
    value = data.get("z_mm")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Cấu hình Z chiều sâu phải có giá trị số z_mm.")
    try:
        z_mm = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError("Giá trị Z chiều sâu vượt phạm vi số cho phép.") from exc
    if not math.isfinite(z_mm) or z_mm <= 0:
        raise ValueError("Z chiều sâu phải là số hữu hạn lớn hơn 0 mm.")
    return z_mm


def _write_camera_z_config(z_mm: float) -> None:
    if (isinstance(z_mm, bool) or not isinstance(z_mm, (int, float))
            or not math.isfinite(z_mm) or z_mm <= 0):
        raise ValueError("Z chiều sâu phải là số hữu hạn lớn hơn 0 mm.")
    z_mm = float(z_mm)
    CAMERA_Z_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=CAMERA_Z_CONFIG_FILE.parent,
                prefix=".camera-z-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({"z_mm": z_mm}, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write("\n")
        os.replace(temporary, CAMERA_Z_CONFIG_FILE)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def _load_saved_translation() -> tuple[float, float, float] | None:
    try:
        with TRANSLATION_FILE.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Không đọc được tệp a, b, c: {exc}") from exc
    values = data.get("translation_mm") if isinstance(data, dict) else None
    if (not isinstance(values, list) or len(values) != 3
            or any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in values)):
        raise ValueError("Tệp a, b, c phải chứa ba số trong translation_mm.")
    try:
        result = tuple(float(value) for value in values)
    except (OverflowError, ValueError) as exc:
        raise ValueError("Giá trị a, b, c vượt phạm vi số cho phép.") from exc
    if not all(math.isfinite(value) for value in result):
        raise ValueError("Các giá trị a, b, c phải là số hữu hạn.")
    return result


def _write_saved_translation(values: tuple[float, float, float]) -> None:
    TRANSLATION_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=TRANSLATION_FILE.parent,
                prefix=".translation-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({"translation_mm": values}, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write("\n")
        os.replace(temporary, TRANSLATION_FILE)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


class TransformSheet(_Sheet):
    def __init__(self, app: TeachPendant) -> None:
        super().__init__(app, "Ma trận camera → robot", "")
        self.protocol("WM_DELETE_WINDOW", self.withdraw)
        self.mode = tk.StringVar(value="manual")
        self.direction = tk.StringVar(value="forward")
        defaults = (*((*row, "") for row in DEFAULT_ROTATION), ("0", "0", "0", "1"))
        self.matrix = [[tk.StringVar(value=value) for value in row] for row in defaults]
        self.manual_translation = [self.matrix[row][3] for row in range(3)]
        self.live_translation = [tk.StringVar(value=value) for value in DEFAULT_LIVE_TRANSLATION]
        self.saved_translation_input = [tk.StringVar() for _ in range(3)]
        self.translation_load_error = None
        try:
            saved_translation = _load_saved_translation()
        except ValueError as exc:
            self.translation_load_error = str(exc)
            saved_translation = None
        if saved_translation is not None:
            for variables in (self.manual_translation, self.live_translation, self.saved_translation_input):
                for variable, value in zip(variables, saved_translation):
                    variable.set(repr(value))
        if self.translation_load_error:
            saved_message = f"{self.translation_load_error} Nhập lại và lưu trước khi gửi vision."
        elif saved_translation is not None:
            saved_message = "Đã tải a, b, c. Sửa trực tiếp ma trận không tự lưu."
        else:
            saved_message = "Chưa lưu a, b, c. Sửa trực tiếp ma trận không tự lưu."
        self.saved_translation_status = tk.StringVar(value=saved_message)
        self.manual_point = [tk.StringVar() for _ in range(3)]
        self.live_point = [tk.StringVar(value="-") for _ in range(3)]
        self.robot_input = [tk.StringVar() for _ in range(3)]
        self.inverse_result = [tk.StringVar(value="-") for _ in range(3)]
        self.translation_result = [tk.StringVar(value="-") for _ in range(3)]
        self.calculated_translation = None
        self.result = [tk.StringVar(value="-") for _ in range(4)]
        self.xy_result = tk.StringVar(value="-")
        self.status = tk.StringVar()
        self.camera_point = app.camera_point if app.camera_opened else None

        body = ttk.Frame(self.content, padding=16)
        body.pack(fill="both", expand=True)
        direction_bar = ttk.Frame(body)
        direction_bar.pack(anchor="w")
        ttk.Label(direction_bar, text="Phép tính:").pack(side="left")
        ttk.Radiobutton(direction_bar, text="Tính C = A × B", variable=self.direction, value="forward",
                        command=self._mode_changed).pack(side="left", padx=8)
        ttk.Radiobutton(direction_bar, text="Tính B từ A và C", variable=self.direction, value="inverse",
                        command=self._mode_changed).pack(side="left", padx=8)
        ttk.Radiobutton(direction_bar, text="Tính a, b, c từ B và C", variable=self.direction, value="translation",
                        command=self._mode_changed).pack(side="left", padx=8)
        mode_bar = ttk.Frame(body)
        mode_bar.pack(anchor="w", pady=(8, 0))
        ttk.Label(mode_bar, text="Nguồn điểm B:").pack(side="left")
        self.source_buttons = []
        for text, value in (("Nhập tay", "manual"), ("Camera realtime", "live")):
            button = ttk.Radiobutton(mode_bar, text=text, variable=self.mode, value=value,
                                     command=self._mode_changed)
            button.pack(side="left", padx=8)
            self.source_buttons.append(button)

        saved_bar = ttk.Frame(body)
        saved_bar.pack(anchor="w", pady=(8, 0))
        ttk.Label(saved_bar, text="a, b, c (mm):").pack(side="left")
        for label, variable in zip(("a", "b", "c"), self.saved_translation_input):
            ttk.Label(saved_bar, text=f"{label} =").pack(side="left", padx=(8, 2))
            ttk.Entry(saved_bar, textvariable=variable, width=9).pack(side="left")
        ttk.Button(saved_bar, text="Lưu", command=self._save_translation).pack(side="left", padx=10)
        ttk.Label(body, textvariable=self.saved_translation_status, wraplength=850,
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 0))

        matrices = ttk.Frame(body)
        matrices.pack(anchor="w", pady=16)
        transform = ttk.LabelFrame(matrices, text="A: ma trận ⁰Tᶜ (a, b, c: mm)", padding=8)
        transform.pack(side="left")
        self.translation_entries = []
        for row in range(4):
            for col in range(4):
                entry = ttk.Entry(transform, textvariable=self.matrix[row][col], width=9)
                entry.grid(row=row, column=col, padx=2, pady=3)
                if col == 3 and row < 3:
                    self.translation_entries.append(entry)
        ttk.Label(matrices, text="×", font=("Segoe UI", 18)).pack(side="left", padx=10)
        camera = ttk.LabelFrame(matrices, text="B: điểm camera (mm)", padding=8)
        camera.pack(side="left")
        self.point_entries = []
        for row in range(3):
            entry = ttk.Entry(camera, textvariable=self.manual_point[row], width=11)
            entry.grid(row=row, column=0, padx=2, pady=3)
            self.point_entries.append(entry)
        ttk.Label(camera, text="1", width=11, anchor="center").grid(row=3, column=0, pady=3)
        ttk.Label(matrices, text="=", font=("Segoe UI", 18)).pack(side="left", padx=10)
        robot = ttk.LabelFrame(matrices, text="C: điểm robot (mm)", padding=8)
        robot.pack(side="left")
        self.robot_entries = []
        for row, variable in enumerate(self.result):
            entry = ttk.Entry(robot, textvariable=variable, state="readonly", width=12)
            entry.grid(row=row, column=0, padx=2, pady=3)
            self.robot_entries.append(entry)
        ttk.Label(robot, textvariable=self.xy_result, style="Depth.TLabel",
                  anchor="center").grid(row=4, column=0, pady=(8, 3), sticky="ew")

        ttk.Label(body, textvariable=self.status, wraplength=850).pack(anchor="w")
        self.apply_translation = ttk.Button(body, text="Dùng a, b, c vừa tính", command=self._apply_translation,
                                            state="disabled")
        self.apply_translation.pack(anchor="w", pady=(6, 0))
        self.z_assumption_label = ttk.Label(
            body, text=_camera_z_description(getattr(app, "camera_z_mm", DEFAULT_CAMERA_Z_MM)) +
            " Chỉ gửi PLC khi chủ động bật gửi vision; cần hiệu chuẩn trước khi dùng với robot.",
            style="Muted.TLabel", wraplength=850,
        )
        self.z_assumption_label.pack(anchor="w", pady=(8, 0))
        for variable in ([item for row in self.matrix for item in row] + self.live_translation
                         + self.manual_point + self.robot_input):
            variable.trace_add("write", self._recalculate)
        for variable in self.saved_translation_input:
            variable.trace_add("write", self._saved_translation_edited)
        self.set_camera_point(self.camera_point)
        self._fit_window()

    def _saved_translation_edited(self, *_args) -> None:
        if self.translation_load_error:
            self.saved_translation_status.set(
                f"{self.translation_load_error} Nhập lại và lưu trước khi gửi vision.")
        else:
            self.saved_translation_status.set("Giá trị mới chưa lưu; bấm Lưu để dùng chung hai chế độ.")

    def _save_translation(self) -> None:
        try:
            values = tuple(float(variable.get().strip()) for variable in self.saved_translation_input)
            if not all(math.isfinite(value) for value in values):
                raise ValueError("a, b, c phải là số hữu hạn.")
        except ValueError:
            self.saved_translation_status.set("Nhập đủ a, b, c là các số hữu hạn trước khi lưu.")
            return

        self.app._stop_vision("Đã dừng gửi vision để lưu a, b, c.")
        try:
            _write_saved_translation(values)
        except OSError as exc:
            self.saved_translation_status.set(f"Không lưu được a, b, c: {exc}")
            self.app._log(f"Lỗi lưu a, b, c: {exc}")
            return
        for variables in (self.manual_translation, self.live_translation):
            for variable, value in zip(variables, values):
                variable.set(repr(value))
        self.translation_load_error = None
        self.saved_translation_status.set("Đã lưu và áp dụng cho cả hai chế độ. Sửa trực tiếp ma trận không tự lưu.")
        self.app._log("Đã lưu a, b, c cho ma trận camera → robot; cần kiểm tra hiệu chuẩn trước khi gửi vision.")

    def _mode_changed(self) -> None:
        live = self.mode.get() == "live"
        inverse = self.direction.get() == "inverse"
        calculating_translation = self.direction.get() == "translation"
        translation = self.live_translation if live else self.manual_translation
        for row, variable in enumerate(translation):
            self.matrix[row][3] = variable
            self.translation_entries[row].configure(
                textvariable=self.translation_result[row] if calculating_translation else variable,
                state="readonly" if calculating_translation else "normal")
        for index, entry in enumerate(self.point_entries):
            point = self.inverse_result if inverse else (self.live_point if live else self.manual_point)
            entry.configure(textvariable=point[index], state="readonly" if inverse or live else "normal")
        for index, entry in enumerate(self.robot_entries[:3]):
            entry.configure(textvariable=(self.robot_input if inverse or calculating_translation else self.result)[index],
                            state="normal" if inverse or calculating_translation else "readonly")
        for button in self.source_buttons:
            button.configure(state="disabled" if inverse else "normal")
        self._recalculate()

    def set_camera_point(self, point) -> None:
        self.camera_point = point
        for variable, value in zip(self.live_point, point if point is not None else (None,) * 3):
            variable.set("-" if value is None else f"{value:.2f}")
        if self.mode.get() == "live" and self.direction.get() != "inverse":
            self._recalculate()
        elif not self.status.get():
            self._recalculate()

    def _recalculate(self, *_args) -> None:
        inverse = self.direction.get() == "inverse"
        calculating_translation = self.direction.get() == "translation"
        self.calculated_translation = None
        self.apply_translation.configure(state="disabled")
        for variable in self.result + self.inverse_result + self.translation_result:
            variable.set("-")
        self.xy_result.set("-")
        if inverse or calculating_translation:
            self.result[3].set("1")
        if inverse:
            point = [value.get().strip() for value in self.robot_input]
        elif self.mode.get() == "live":
            if self.camera_point is None:
                self.status.set("Chưa có tọa độ camera realtime: cần mở camera và thấy hộp.")
                return
            point = self.camera_point
        else:
            point = [value.get().strip() for value in self.manual_point]
        values = [[value.get().strip() for value in row] for row in self.matrix]
        if calculating_translation:
            for row in range(3):
                values[row][3] = "0"
            robot = [value.get().strip() for value in self.robot_input]
            if any(not value for row in values for value in row) or any(
                value == "" for value in point) or any(not value for value in robot):
                self.status.set("Nhập đủ phần xoay của A và tọa độ của cùng điểm B, C.")
                return
            try:
                self.calculated_translation = _calculate_translation(values, point, robot)
            except ValueError as exc:
                self.status.set(f"Không tính được: {exc}")
                return
            for variable, value in zip(self.translation_result, self.calculated_translation):
                variable.set(f"{value:.2f}")
            self.apply_translation.configure(state="normal")
            self.status.set("Đã tính a, b, c. Kiểm tra cùng điểm B, C và phần xoay A trước khi áp dụng.")
            return
        if any(not value for row in values for value in row) or any(value == "" for value in point):
            self.status.set("Nhập đủ ma trận A (bao gồm a, b, c) và tọa độ " + ("C." if inverse else "B."))
            return
        try:
            result = _transform_point(values, point, inverse=inverse)
        except ValueError as exc:
            self.status.set(f"Không tính được: {exc}")
            return
        output = self.inverse_result if inverse else self.result
        for variable, value in zip(output, result):
            variable.set(f"{value:.2f}")
        if not inverse:
            self.xy_result.set(f"X = {result[0]:.2f}  Y = {result[1]:.2f}")
        self.status.set("Đã tính. Kiểm tra hiệu chuẩn RGB/depth và ma trận trước khi sử dụng.")

    def _apply_translation(self) -> None:
        if self.calculated_translation is None:
            return
        translation = self.calculated_translation.copy()
        targets = self.live_translation if self.mode.get() == "live" else self.manual_translation
        for variable, value in zip(targets, translation):
            variable.set(repr(float(value)))
        for variable, value in zip(self.saved_translation_input, translation):
            variable.set(repr(float(value)))
        self.direction.set("forward")
        self._mode_changed()


class HardwareSheet(_Sheet):
    def __init__(self, app: TeachPendant) -> None:
        super().__init__(app, "Kết nối phần cứng", "")
        body = ttk.Frame(self.content, padding=16)
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body)
        left.pack(side="left", anchor="n")
        right = ttk.Frame(body)
        right.pack(side="left", anchor="n", padx=(14, 0))

        plc_box = ttk.LabelFrame(left, text="PLC S7-1214", padding=12, style="Pose.TLabelframe")
        plc_box.pack(fill="x")
        form = ttk.Frame(plc_box)
        form.pack(fill="x")
        fields = [("IP:", app.plc_ip), ("Rack:", app.plc_rack), ("Slot:", app.plc_slot), ("DB:", app.plc_db)]
        for row, (label, var) in enumerate(fields):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=3)
            ttk.Entry(form, textvariable=var, width=16).grid(row=row, column=1, sticky="w", padx=(8, 0), pady=3)
        plc_buttons = ttk.Frame(plc_box, padding=(0, 8, 0, 8))
        plc_buttons.pack(fill="x")
        ttk.Button(plc_buttons, text="Kết nối", command=app._connect_plc).pack(side="left")
        ttk.Button(plc_buttons, text="Ngắt", command=app._disconnect_plc).pack(side="left", padx=6)
        ttk.Button(plc_buttons, text="Kiểm tra (đọc 1 lần)", command=self._test_plc).pack(side="left")
        ttk.Label(plc_box, textvariable=app.plc_status, style="Muted.TLabel").pack(anchor="w")
        self.plc_result = tk.StringVar(value="Chưa kiểm tra")
        ttk.Label(plc_box, textvariable=self.plc_result, wraplength=420, justify="left").pack(anchor="w", pady=(6, 0))

        ttk.Separator(plc_box).pack(fill="x", pady=8)
        vision_bar = ttk.Frame(plc_box)
        vision_bar.pack(fill="x")
        ttk.Button(vision_bar, text="Bật gửi vision", command=app._arm_vision).pack(side="left")
        ttk.Button(vision_bar, text="Dừng gửi vision", command=app._stop_vision).pack(side="left", padx=6)
        ttk.Button(vision_bar, text="Đặt lại 20 lần", command=app._reset_vision_count).pack(side="left")
        ttk.Label(plc_box, textvariable=app.vision_status, style="Muted.TLabel", wraplength=420,
                  justify="left").pack(anchor="w", pady=(6, 0))
        vision_count = ttk.Frame(plc_box)
        vision_count.pack(fill="x", pady=(6, 0))
        counter_row = ttk.Frame(vision_count)
        counter_row.pack(fill="x")
        ttk.Label(counter_row, text="Fomex đã lấy đủ thông số:").pack(side="left")
        ttk.Entry(
            counter_row, textvariable=app.vision_success_count, width=7,
            state="readonly", justify="center",
        ).pack(side="left", padx=(8, 0))
        z_config_row = ttk.Frame(vision_count)
        z_config_row.pack(fill="x", pady=(4, 0))
        ttk.Label(z_config_row, text="Z chiều sâu (mm):").pack(side="left")
        ttk.Entry(z_config_row, textvariable=app.camera_z_input, width=8).pack(side="left", padx=(8, 0))
        ttk.Button(z_config_row, text="Lưu Z", command=app._save_camera_z_config).pack(
            side="left", padx=(4, 4),
        )
        ttk.Label(
            z_config_row, textvariable=app.camera_z_config_status, style="Muted.TLabel",
        ).pack(side="left")

        address_box = ttk.LabelFrame(right, text="Địa chỉ DB vision (offset tính theo byte)", padding=10)
        address_box.pack(fill="x")
        ttk.Label(address_box, text="Số DB:").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(address_box, textvariable=app.vision_db_fields["db"], width=8).grid(
            row=0, column=1, sticky="w", padx=(5, 8), pady=3,
        )
        ttk.Label(address_box, text="Dùng chung cho các địa chỉ bên dưới.", style="Muted.TLabel").grid(
            row=0, column=2, columnspan=3, sticky="w", pady=3,
        )
        self._vision_address_labels = {}
        self._vision_send_leds = {}
        address_fields = (
            ("x_offset", "X REAL"),
            ("y_offset", "Y REAL"),
            ("angle_offset", "Góc lệch REAL"),
        )
        for row, (key, label) in enumerate(address_fields, start=1):
            ttk.Label(address_box, text=f"{label}:").grid(row=row, column=0, sticky="w", pady=3)
            ttk.Entry(address_box, textvariable=app.vision_db_fields[key], width=8).grid(
                row=row, column=1, sticky="w", padx=(5, 8), pady=3,
            )
            address = tk.StringVar(value="Chưa hợp lệ")
            self._vision_address_labels[key] = address
            ttk.Label(address_box, textvariable=address, style="Depth.TLabel").grid(
                row=row, column=2, columnspan=3, sticky="w", pady=3,
            )
            self._create_vision_send_led(address_box, key, row)

        trigger_row = len(address_fields) + 1
        ttk.Label(address_box, text="Trigger BOOL:").grid(row=trigger_row, column=0, sticky="w", pady=3)
        ttk.Entry(address_box, textvariable=app.vision_db_fields["trigger_byte"], width=5).grid(
            row=trigger_row, column=1, sticky="w", padx=(5, 2), pady=3,
        )
        ttk.Label(address_box, text="bit").grid(row=trigger_row, column=2, sticky="w")
        ttk.Entry(address_box, textvariable=app.vision_db_fields["trigger_bit"], width=4).grid(
            row=trigger_row, column=3, sticky="w", padx=(2, 8), pady=3,
        )
        self._vision_address_labels["trigger"] = tk.StringVar(value="Chưa hợp lệ")
        ttk.Label(address_box, textvariable=self._vision_address_labels["trigger"],
                  style="Depth.TLabel").grid(row=trigger_row, column=4, sticky="w", pady=3)
        self._create_vision_send_led(address_box, "trigger", trigger_row)
        self.update_vision_send_lights(app._vision_send_light_values)

        conveyor_row = trigger_row + 1
        ttk.Label(address_box, text="Off băng tải (xung 0,5s):").grid(
            row=conveyor_row, column=0, sticky="w", pady=3,
        )
        ttk.Entry(address_box, textvariable=app.vision_db_fields["conveyor_off_byte"], width=5).grid(
            row=conveyor_row, column=1, sticky="w", padx=(5, 2), pady=3,
        )
        ttk.Label(address_box, text="bit").grid(row=conveyor_row, column=2, sticky="w")
        ttk.Entry(address_box, textvariable=app.vision_db_fields["conveyor_off_bit"], width=4).grid(
            row=conveyor_row, column=3, sticky="w", padx=(2, 8), pady=3,
        )
        self._vision_address_labels["conveyor_off"] = tk.StringVar(value="Chưa cấu hình")
        ttk.Label(address_box, textvariable=self._vision_address_labels["conveyor_off"],
                  style="Depth.TLabel").grid(row=conveyor_row, column=4, sticky="w", pady=3)
        for key in (
            "db", "x_offset", "y_offset", "angle_offset", "trigger_byte", "trigger_bit",
            "conveyor_off_byte", "conveyor_off_bit",
        ):
            app.vision_db_fields[key].trace_add("write", self._update_vision_addresses)
        self._update_vision_addresses()

        save_row = conveyor_row + 1
        ttk.Button(address_box, text="Lưu địa chỉ DB", command=app._save_vision_db_config).grid(
            row=save_row, column=0, columnspan=2, sticky="w", pady=(6, 2),
        )
        ttk.Label(address_box, textvariable=app.vision_db_config_status, style="Muted.TLabel",
                  wraplength=500, justify="left").grid(
            row=save_row + 1, column=0, columnspan=6, sticky="w", pady=(4, 0),
        )

        cam_box = ttk.LabelFrame(right, text="Camera Astra Pro", padding=12, style="Pose.TLabelframe")
        cam_box.pack(fill="x", pady=(14, 0))
        cam_buttons = ttk.Frame(cam_box, padding=(0, 0, 0, 8))
        cam_buttons.pack(fill="x")
        ttk.Button(cam_buttons, text="Mở camera", command=app._open_camera).pack(side="left")
        ttk.Button(cam_buttons, text="Dừng camera", command=app._close_camera).pack(side="left", padx=6)
        ttk.Button(cam_buttons, text="Kiểm tra", command=self._test_camera).pack(side="left")
        ttk.Label(cam_box, textvariable=app.camera_status, style="Muted.TLabel").pack(anchor="w")
        self.cam_result = tk.StringVar(value="Chưa kiểm tra")
        ttk.Label(cam_box, textvariable=self.cam_result, wraplength=420, justify="left").pack(anchor="w", pady=(6, 0))
        self._fit_window()

    def _create_vision_send_led(self, parent, key: str, row: int) -> None:
        lamp = tk.Canvas(parent, width=18, height=18, bg=BG, highlightthickness=0)
        led = lamp.create_oval(3, 3, 15, 15, fill="#607d8b", outline="#455a64")
        lamp.grid(row=row, column=5, sticky="w", padx=(6, 0), pady=3)
        self._vision_send_leds[key] = (lamp, led)

    def update_vision_send_lights(self, values: dict[str, bool]) -> None:
        for key, (lamp, led) in self._vision_send_leds.items():
            color = "#43a047" if values.get(key, False) else "#607d8b"
            lamp.itemconfigure(led, fill=color)

    def _update_vision_addresses(self, *_args) -> None:
        try:
            db = _parse_db_integer(self.app.vision_db_fields["db"].get(), "Số DB")
            if not 1 <= db <= 65535:
                raise ValueError("Số DB ngoài giới hạn.")
        except ValueError:
            db = None
        for key in ("x_offset", "y_offset", "angle_offset"):
            try:
                offset = _parse_db_integer(self.app.vision_db_fields[key].get(), key)
                if not 0 <= offset <= 65532:
                    raise ValueError("Offset ngoài giới hạn.")
                text = f"DB{db}.DBD{offset}" if db is not None else "Số DB chưa hợp lệ"
            except ValueError:
                text = "Offset chưa hợp lệ"
            self._vision_address_labels[key].set(text)
        try:
            byte = _parse_db_integer(self.app.vision_db_fields["trigger_byte"].get(), "Byte trigger")
            bit = _parse_db_integer(self.app.vision_db_fields["trigger_bit"].get(), "Bit trigger")
            if not 0 <= byte <= 65535 or not 0 <= bit <= 7:
                raise ValueError("Trigger ngoài giới hạn.")
            text = f"DB{db}.DBX{byte}.{bit}" if db is not None else "Số DB chưa hợp lệ"
        except ValueError:
            text = "Trigger chưa hợp lệ"
        self._vision_address_labels["trigger"].set(text)
        conveyor_byte_text = self.app.vision_db_fields["conveyor_off_byte"].get().strip()
        conveyor_bit_text = self.app.vision_db_fields["conveyor_off_bit"].get().strip()
        if not conveyor_byte_text and not conveyor_bit_text:
            text = "Chưa cấu hình"
        elif not conveyor_byte_text or not conveyor_bit_text:
            text = "Cần nhập byte và bit"
        else:
            try:
                byte = _parse_db_integer(conveyor_byte_text, "Byte off băng tải")
                bit = _parse_db_integer(conveyor_bit_text, "Bit off băng tải")
                if not 0 <= byte <= 65535 or not 0 <= bit <= 7:
                    raise ValueError("Off băng tải ngoài giới hạn.")
                text = f"DB{db}.DBX{byte}.{bit}" if db is not None else "Số DB chưa hợp lệ"
            except ValueError:
                text = "Địa chỉ off băng tải chưa hợp lệ"
        self._vision_address_labels["conveyor_off"].set(text)

    def _test_plc(self) -> None:
        app = self.app
        if not app.plc.connected:
            self.plc_result.set("Chưa kết nối PLC")
            app._log("PLC kiểm tra: chưa kết nối")
            return
        try:
            pose = app.plc.read_actual(int(app.plc_db.get()))
        except (RuntimeError, ValueError) as exc:
            self.plc_result.set(f"Lỗi: {exc}")
            app._log(f"PLC kiểm tra lỗi: {exc}")
            return
        v = pose.values
        text = f"X {v['X']:.1f}  Y {v['Y']:.1f}  Z {v['Z']:.1f}  C {v['C']:.1f}"
        self.plc_result.set(f"Đọc được: {text}")
        app._log(f"PLC kiểm tra OK: {text}")

    def _test_camera(self) -> None:
        app = self.app
        if not app.camera_opened or app.last_color is None:
            self.cam_result.set("Camera chưa mở hoặc chưa có khung hình")
            app._log("Camera kiểm tra: chưa có khung hình")
            return
        color_h, color_w = app.last_color.shape[:2]
        depth = app.last_depth
        if depth is None:
            text = f"Màu {color_w}x{color_h} — không có depth"
        else:
            valid = np.count_nonzero(depth) / depth.size * 100
            center = depth_at(depth, FRAME_W // 2, FRAME_H // 2)
            center_text = f"{center:.0f} mm" if center is not None else "không có"
            text = f"Màu {color_w}x{color_h} — depth hợp lệ {valid:.1f}% — tâm {center_text}"
        self.cam_result.set(text)
        app._log(f"Camera kiểm tra: {text}")


class SnapshotSheet(_Sheet):
    def __init__(self, app: TeachPendant) -> None:
        super().__init__(app, "Ảnh chụp (cơ sở dữ liệu)", "1280x560")
        self.viewer = None
        top = ttk.Frame(self.content, padding=(12, 12, 12, 6))
        top.pack(fill="x")
        ttk.Button(top, text="Chụp và lưu", command=self._capture).pack(side="left")
        ttk.Label(top, text="Ghi chú:").pack(side="left", padx=(12, 4))
        self.note_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.note_var, width=28).pack(side="left")
        ttk.Button(top, text="Lưu ghi chú", command=self._save_note).pack(side="left", padx=(6, 0))
        ttk.Button(top, text="Xóa ảnh", command=self._delete).pack(side="left", padx=6)
        self.status = tk.StringVar(value=f"CSDL: {SNAPSHOT_DB}")
        ttk.Label(self.content, textvariable=self.status, style="Muted.TLabel").pack(anchor="w", padx=12)

        style = ttk.Style(self)
        style.configure("Snapshot.Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                        rowheight=24, font=("Segoe UI", 10))
        style.configure("Snapshot.Treeview.Heading", background=ACCENT_LIGHT, foreground=ACCENT_DARK,
                        font=("Segoe UI", 9, "bold"))
        style.map("Snapshot.Treeview", background=[("selected", ACCENT)], foreground=[("selected", PANEL)])

        # Kích thước cố định để bảng cuộn bằng thanh riêng, không đẩy cửa sổ rộng theo tổng các cột.
        body = ttk.Frame(self.content, padding=(12, 6, 12, 12), width=640, height=300)
        body.pack(fill="both", expand=True)
        body.grid_propagate(False)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.table = ttk.Treeview(body, columns=[key for key, _, _ in SNAPSHOT_TABLE_COLUMNS],
                                  show="headings", selectmode="browse", style="Snapshot.Treeview")
        for key, title, width in SNAPSHOT_TABLE_COLUMNS:
            anchor = "w" if key == "note" else "center"
            self.table.heading(key, text=title, anchor=anchor)
            self.table.column(key, width=width, minwidth=40, anchor=anchor, stretch=key == "note")
        self.table.tag_configure("stripe", background="#f1f8ff")
        self.table.tag_configure("newest", background="#ffd59e")
        self.table.grid(row=0, column=0, sticky="nsew")
        vbar = ttk.Scrollbar(body, orient="vertical", command=self.table.yview)
        vbar.grid(row=0, column=1, sticky="ns")
        hbar = ttk.Scrollbar(body, orient="horizontal", command=self.table.xview)
        hbar.grid(row=1, column=0, sticky="ew")
        self.table.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)
        self.table.bind("<<TreeviewSelect>>", self._on_select)
        self.table.bind("<Double-1>", self._on_double_click)
        self.table.bind("<Return>", lambda _event: self._view())
        self._refresh()

    def _capture(self) -> None:
        snapshot_id, message = self.app.capture_snapshot(self.note_var.get().strip())
        self.status.set(message)
        if snapshot_id is not None:
            self.note_var.set("")
            self._refresh(select=snapshot_id)

    def _refresh(self, select: int | None = None) -> None:
        self.table.delete(*self.table.get_children())
        previous, stripe, target, newest = None, True, None, None
        for row in self.app.snapshot_db.list_rows():
            if row["id"] != previous:
                previous, stripe = row["id"], not stripe
            if newest is None:
                newest = row["id"]
            tags = ("newest",) if row["id"] == newest else ("stripe",) if stripe else ()
            item = self.table.insert("", "end", iid=f"{row['id']}:{row['idx'] or 0}",
                                     values=self._row_values(row), tags=tags)
            if target is None and row["id"] == select:
                target = item
        if target is not None:
            self.table.selection_set(target)
            self.table.focus(target)
            self.table.see(target)

    @staticmethod
    def _row_values(row) -> list[str]:
        def num(value, fmt: str = ".1f") -> str:
            return "-" if value is None else f"{value:{fmt}}"

        angle = row["angle_deg"]
        cells = {
            "id": str(row["id"]),
            "taken_at": datetime.fromisoformat(row["taken_at"]).strftime("%d/%m/%Y %H:%M:%S"),
            "box": "-" if row["idx"] is None else str(row["idx"] + 1),
            "conf": num(row["conf"], ".2f"),
            "angle": num(angle, "+.1f"),
            "angle_calib": num(None if angle is None else _calibrated_angle(angle), "+.1f"),
            "source": "file" if row["source"] == "file" else "camera",
            "note": row["note"] or "",
        }
        return [cells[key] if key in cells else num(row[key]) for key, _, _ in SNAPSHOT_TABLE_COLUMNS]

    def _selected_id(self) -> int | None:
        selection = self.table.selection()
        return int(selection[0].split(":")[0]) if selection else None

    def _on_select(self, _event=None) -> None:
        snapshot_id = self._selected_id()
        if snapshot_id is None:
            return
        snap, _ = self.app.snapshot_db.get_snapshot(snapshot_id)
        if snap is not None:
            self.note_var.set(snap["note"] or "")

    def _on_double_click(self, event) -> None:
        item = self.table.identify_row(event.y)
        if item and self.table.identify_region(event.x, event.y) == "cell":
            self.table.selection_set(item)
            self._view()

    def _view(self) -> None:
        snapshot_id = self._selected_id()
        if snapshot_id is None:
            return
        snap, dets = self.app.snapshot_db.get_snapshot(snapshot_id)
        if snap is None:
            return
        self._close_viewer()
        self.viewer = SnapshotViewer(self.app, snap, self._format_details(snap, dets))

    def _close_viewer(self) -> None:
        if self.viewer is not None and self.viewer.winfo_exists():
            self.viewer.destroy()
        self.viewer = None

    @staticmethod
    def _format_details(snap, dets) -> str:
        def num(value, fmt: str, unit: str = "") -> str:
            return "-" if value is None else f"{value:{fmt}}{unit}"

        source = snap["source"]
        lines = [
            f"Ảnh #{snap['id']:04d} — {snap['taken_at'].replace('T', ' ')}",
            f"Nguồn: {'ảnh từ file' if source == 'file' else 'camera'} — {snap['source_detail'] or '-'}",
            f"Khung gốc {snap['src_width']}×{snap['src_height']} → khung làm việc "
            f"{snap['work_width']}×{snap['work_height']} (chế độ hiển thị: {snap['view_mode']}, "
            f"lật depth: {'có' if snap['flip_depth'] else 'không'})",
            f"Nhận diện: {'YOLO' if snap['detector'] == 'yolo' else 'xử lý ảnh truyền thống'}"
            + (f" ({snap['model']}, conf ≥ {snap['conf_threshold']:.2f})" if snap["model"] else ""),
            f"Số hộp: {snap['num_boxes']} — {snap['center_depth'] or '-'}",
            "Ảnh mới: tọa độ và kích thước dùng Z cấu hình tại lúc chụp; ảnh cũ có thể dùng depth thực.",
            f"PLC: {'đã kết nối ' + (snap['plc_ip'] or '') if snap['plc_connected'] else 'chưa kết nối'}"
            f" — {snap['plc_status'] or '-'} — Start/Stop: {snap['run_status'] or '-'}",
            f"Ghi chú: {snap['note'] or '-'}",
            "File: " + ", ".join(f for f in (snap["color_file"], snap["annotated_file"], snap["depth_file"],
                                             snap["depth_npy_file"]) if f),
            "",
        ]
        for d in dets:
            lines += [
                f"Hộp {d['idx'] + 1}: conf {num(d['conf'], '.2f')} | góc {num(d['angle_deg'], '+.1f', '°')} so với trục x",
                f"   tâm ({num(d['cx_px'], '.0f')}, {num(d['cy_px'], '.0f')}) px | cạnh "
                f"{num(d['w_px'], '.0f')}×{num(d['h_px'], '.0f')} px",
                f"   camera: X {num(d['x_mm'], '.1f')}  Y {num(d['y_mm'], '.1f')}  Z {num(d['z_mm'], '.0f')} mm | "
                f"cạnh {num(d['w_mm'], '.1f')}×{num(d['h_mm'], '.1f')} mm",
                f"   robot:  X {num(d['rx_mm'], '.1f')}  Y {num(d['ry_mm'], '.1f')} mm",
            ]
        return "\n".join(lines)

    def _save_note(self) -> None:
        snapshot_id = self._selected_id()
        if snapshot_id is None:
            self.status.set("Chọn một dòng trong bảng để lưu ghi chú")
            return
        self.app.snapshot_db.update_note(snapshot_id, self.note_var.get().strip())
        self.status.set(f"Đã lưu ghi chú cho ảnh #{snapshot_id}")
        self._refresh(select=snapshot_id)

    def _delete(self) -> None:
        snapshot_id = self._selected_id()
        if snapshot_id is None:
            self.status.set("Chọn một dòng trong bảng để xóa")
            return
        if not messagebox.askyesno("Xóa ảnh", f"Xóa ảnh #{snapshot_id} (cả file ảnh và dữ liệu trong CSDL)?", parent=self):
            return
        db = self.app.snapshot_db
        snap, _ = db.get_snapshot(snapshot_id)
        db.delete_snapshot(snapshot_id)
        if snap is not None:
            for name in (snap["color_file"], snap["annotated_file"], snap["depth_file"], snap["depth_npy_file"]):
                if name:
                    (SNAPSHOT_DIR / name).unlink(missing_ok=True)
        self.status.set(f"Đã xóa ảnh #{snapshot_id}")
        self.app._log(f"Đã xóa ảnh chụp #{snapshot_id}")
        self.note_var.set("")
        self._close_viewer()
        self._refresh()


class SnapshotViewer(_Sheet):
    """Ảnh lớn và thông tin chi tiết của một lần chụp."""

    def __init__(self, app: TeachPendant, snap, details: str) -> None:
        super().__init__(app, f"Ảnh #{snap['id']:04d} — {snap['taken_at'].replace('T', ' ')}", "")
        body = ttk.Frame(self.content, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Ảnh đã nhận diện", style="Muted.TLabel").pack(anchor="w")
        name = snap["annotated_file"] or snap["color_file"]
        path = SNAPSHOT_DIR / name
        self.photo = None
        if path.exists():
            with Image.open(path) as image:
                self.photo = ImageTk.PhotoImage(ImageOps.contain(image.convert("RGB"), VIEWER_COLOR_SIZE))
            tk.Label(body, image=self.photo, bg=FRAME_BG, bd=0).pack(anchor="w")
        else:
            ttk.Label(body, text=f"Không tìm thấy file {name}").pack(anchor="w")

        text_frame = ttk.Frame(body)
        text_frame.pack(fill="both", expand=True, pady=(10, 0))
        scroll = ttk.Scrollbar(text_frame, orient="vertical")
        scroll.pack(side="right", fill="y")
        text = tk.Text(text_frame, height=16, width=100, bg="#f5faff", fg=TEXT, font=("Consolas", 9),
                       relief="solid", bd=1, highlightthickness=0, wrap="word", yscrollcommand=scroll.set)
        text.pack(side="left", fill="both", expand=True)
        scroll.configure(command=text.yview)
        text.insert("1.0", details)
        text.configure(state="disabled")
        self._fit_window()
        self.bind("<Escape>", lambda _event: self.destroy())
        self.focus_set()


def main() -> None:
    app = TeachPendant()
    app.after(POLL_MS, app.preload_yolo)
    app.mainloop()


if __name__ == "__main__":
    main()
