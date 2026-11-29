"""Giao dien camera Astra Pro: khung mau (trai) va khung depth (phai)."""

from __future__ import annotations

import sys
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

import cv2
import numpy as np
from PIL import Image, ImageTk

from ..plc.s7_controller import S7Robot
from ..vision.astra_camera import DEPTH_HEIGHT, DEPTH_MAX_MM, DEPTH_MIN_MM, DEPTH_WIDTH, RGB_HEIGHT, RGB_WIDTH, depth_at
from ..vision.box_detector import detect_boxes, pixel_to_mm, side_lengths_mm

FRAME_W = 480
FRAME_H = 360
DEPTH_ESTIMATE_MIN_MM = 500
BOX_KEYS = ("X", "Y", "Z", "W", "H", "angle")
BOX_LABELS = {"X": "X =", "Y": "Y =", "Z": "Z =", "W": "Rộng =", "H": "Cao =", "angle": "Góc ="}
THUMB_W = 320
THUMB_H = 240
SNAPSHOT_DIR = Path(__file__).resolve().parents[2] / "Anh_chup"
POLL_MS = 100
PLC_POLL_MS = 200
# Phần màn hình dành cho phần còn lại của cửa sổ (hộp tọa độ, thanh công cụ, terminal, viền cửa sổ).
VIEW_MARGIN_W = 220
VIEW_MARGIN_H = 420
VIEW_MODES = {"both": "Hiển thị cả hai khung", "rgb": "Chỉ khung màu (RGB)", "depth": "Chỉ khung Depth"}

BG = "#f3f5f8"
PANEL = "#ffffff"
BORDER = "#c5ccd6"
TEXT = "#1f2937"
MUTED = "#5b6676"
ACCENT = "#0b5cad"
FRAME_BG = "#e6eaf0"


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

        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vision"))
        from astra_camera import AstraCamera

        self.camera = AstraCamera()
        self.camera_opened = False
        self.camera_photo = None
        self.depth_photo = None
        self.camera_status = tk.StringVar(value="Camera chưa mở")
        self.center_depth = tk.StringVar(value="-")
        self.color_res = tk.StringVar(value=f"{RGB_WIDTH}×{RGB_HEIGHT} → {FRAME_W}×{FRAME_H}")
        self.depth_res = tk.StringVar(value=f"{DEPTH_WIDTH}×{DEPTH_HEIGHT} → {FRAME_W}×{FRAME_H}")

        self.view_mode = tk.StringVar(value="both")
        self.flip_depth = tk.BooleanVar(value=False)
        self.plc = S7Robot()
        self._plc_job = None
        self.plc_ip = tk.StringVar(value="192.168.0.1")
        self.plc_rack = tk.StringVar(value="0")
        self.plc_slot = tk.StringVar(value="1")
        self.plc_db = tk.StringVar(value="1")
        self.plc_status = tk.StringVar(value="PLC chưa kết nối")
        self.box_px = {key: tk.StringVar(value="-") for key in BOX_KEYS}
        self.box_mm = {key: tk.StringVar(value="-") for key in BOX_KEYS}
        self._plc_state = None
        self.log_text = None
        self.last_color = None
        self.last_depth = None
        self._box_count = 0
        self._sheets: dict[str, tk.Toplevel] = {}
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._log("Sẵn sàng. Bấm 'Mở camera' hoặc 'Kết nối PLC'.")

    def _log(self, message: str) -> None:
        if self.log_text is None:
            return
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{stamp}] {message}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _open_sheet(self, key: str) -> None:
        sheet = self._sheets.get(key)
        if sheet is not None and sheet.winfo_exists():
            sheet.deiconify()
            sheet.lift()
            return
        cls = {"hardware": HardwareSheet, "snapshot": SnapshotSheet}[key]
        self._sheets[key] = cls(self)

    def _build(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Depth.TLabel", background=BG, foreground=ACCENT, font=("Consolas", 14, "bold"))
        style.configure("TButton", font=("Segoe UI", 10), padding=6, background=PANEL, foreground=TEXT, bordercolor=BORDER)
        style.map("TButton", background=[("active", "#e2e8f0"), ("pressed", "#cbd5e1")])
        style.configure("TEntry", fieldbackground=PANEL, foreground=TEXT, bordercolor=BORDER)
        style.configure("Pose.TLabelframe", background=BG, bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER)
        style.configure("Pose.TLabelframe.Label", background=BG, foreground=ACCENT, font=("Segoe UI", 9, "bold"))

        top_bar = ttk.Frame(self, padding=(8, 8, 8, 0))
        top_bar.pack(fill="x")
        menu_btn = tk.Menubutton(
            top_bar, text="\u2630", font=("Segoe UI", 14), bg=PANEL, fg=TEXT,
            activebackground="#e2e8f0", relief="solid", bd=1, padx=8, cursor="hand2",
        )
        menu_btn.pack(side="left")
        menu = tk.Menu(menu_btn, tearoff=0, bg=PANEL, fg=TEXT, activebackground=ACCENT,
                       activeforeground=PANEL, font=("Segoe UI", 10))
        menu.add_command(label="Kết nối phần cứng (PLC + camera)", command=lambda: self._open_sheet("hardware"))
        menu.add_command(label="Ảnh chụp (lưu và xem)", command=lambda: self._open_sheet("snapshot"))
        menu.add_separator()
        for value, label in VIEW_MODES.items():
            menu.add_radiobutton(label=label, value=value, variable=self.view_mode, command=self._apply_view)
        menu_btn.configure(menu=menu)

        depth_row = ttk.Frame(self, padding=(12, 8, 12, 6))
        depth_row.pack(fill="x")
        ttk.Label(depth_row, text="Khoảng cách tâm hộp (Z):").pack(side="left")
        ttk.Label(depth_row, textvariable=self.center_depth, style="Depth.TLabel").pack(side="left", padx=(8, 0))

        plc_bar = ttk.Frame(self, padding=(12, 4, 12, 12))
        plc_bar.pack(side="bottom", fill="x")
        ttk.Label(plc_bar, text="PLC S7-1214 — IP:").pack(side="left")
        ttk.Entry(plc_bar, textvariable=self.plc_ip, width=16).pack(side="left", padx=(6, 10))
        ttk.Label(plc_bar, text="Rack:").pack(side="left")
        ttk.Entry(plc_bar, textvariable=self.plc_rack, width=4).pack(side="left", padx=(4, 10))
        ttk.Label(plc_bar, text="Slot:").pack(side="left")
        ttk.Entry(plc_bar, textvariable=self.plc_slot, width=4).pack(side="left", padx=(4, 10))
        ttk.Label(plc_bar, text="DB:").pack(side="left")
        ttk.Entry(plc_bar, textvariable=self.plc_db, width=5).pack(side="left", padx=(4, 10))
        ttk.Button(plc_bar, text="Kết nối PLC", command=self._connect_plc).pack(side="left")
        ttk.Button(plc_bar, text="Ngắt PLC", command=self._disconnect_plc).pack(side="left", padx=6)
        ttk.Label(plc_bar, textvariable=self.plc_status, style="Muted.TLabel").pack(side="left", padx=8)

        cam_bar = ttk.Frame(self, padding=(12, 6, 12, 6))
        cam_bar.pack(side="bottom", fill="x")
        ttk.Button(cam_bar, text="Mở camera", command=self._open_camera).pack(side="left")
        ttk.Button(cam_bar, text="Dừng camera", command=self._close_camera).pack(side="left", padx=6)
        ttk.Button(cam_bar, text="Đổi khung RGB/Depth", command=self._toggle_view).pack(side="left")
        ttk.Checkbutton(cam_bar, text="Lật depth ngang", variable=self.flip_depth).pack(side="left", padx=6)
        ttk.Label(cam_bar, textvariable=self.camera_status, style="Muted.TLabel").pack(side="left", padx=8)

        log_frame = ttk.Frame(self, padding=(12, 4, 12, 0))
        log_frame.pack(side="bottom", fill="x")
        ttk.Label(log_frame, text="Terminal", style="Muted.TLabel").pack(anchor="w")
        log_box = ttk.Frame(log_frame)
        log_box.pack(fill="x")
        scroll = ttk.Scrollbar(log_box, orient="vertical")
        scroll.pack(side="right", fill="y")
        self.log_text = tk.Text(
            log_box, height=7, bg=PANEL, fg=TEXT, insertbackground=TEXT,
            font=("Consolas", 9), relief="solid", bd=1, highlightthickness=0, state="disabled", yscrollcommand=scroll.set,
        )
        self.log_text.pack(side="left", fill="x", expand=True)
        scroll.configure(command=self.log_text.yview)

        images = ttk.Frame(self, padding=(12, 0, 12, 0))
        images.pack(fill="both", expand=True)
        blank = ImageTk.PhotoImage(Image.new("RGB", (FRAME_W, FRAME_H), (230, 234, 240)))
        self.blank_photo = blank
        box = ttk.LabelFrame(images, text=" Tọa độ hộp (camera, ước lượng) ", style="Pose.TLabelframe", padding=(12, 8, 12, 8))
        box.pack(side="left", padx=(0, 12), anchor="n")
        ttk.Label(box, text="px", style="Muted.TLabel").grid(row=0, column=1, padx=(0, 12), sticky="e")
        ttk.Label(box, text="mm", style="Muted.TLabel").grid(row=0, column=2, sticky="e")
        for row, key in enumerate(BOX_KEYS, start=1):
            ttk.Label(box, text=BOX_LABELS[key], width=7).grid(row=row, column=0, sticky="w", pady=3)
            ttk.Label(box, textvariable=self.box_px[key], style="Depth.TLabel").grid(row=row, column=1, padx=(0, 12), sticky="e")
            ttk.Label(box, textvariable=self.box_mm[key], style="Depth.TLabel").grid(row=row, column=2, sticky="e")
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
        self.camera_label = tk.Label(self.color_panel, bg=FRAME_BG, image=blank, bd=0)
        self.camera_label.pack()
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
        """Hiện cả hai khung hoặc chỉ một khung (khi cửa sổ không đủ chỗ)."""
        mode = self.view_mode.get()
        self.color_panel.pack_forget()
        self.depth_panel.pack_forget()
        if mode in ("both", "rgb"):
            self.color_panel.pack(side="left", padx=(0, 12), anchor="n")
        if mode in ("both", "depth"):
            self.depth_panel.pack(side="left", anchor="n")
        if self.state() == "normal":
            self.geometry("")

    def _toggle_view(self) -> None:
        self.view_mode.set("depth" if self.view_mode.get() == "rgb" else "rgb")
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

    def _disconnect_plc(self) -> None:
        if self._plc_job is not None:
            self.after_cancel(self._plc_job)
            self._plc_job = None
        self.plc.disconnect()
        self.plc_status.set("PLC đã ngắt")
        self._log("PLC đã ngắt")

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
        """Hiển thị hộp lớn nhất. Z lấy từ depth tại tâm hộp; không có depth thì chỉ hiện px.

        Tọa độ hộp tính trên khung làm việc (rộng work_w, cao FRAME_H); px hiển thị nhân với scale
        để khớp ảnh đang xem, off_x là lề khung làm việc không có depth.
        """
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
        self.box_mm["angle"].set(f"{b.angle:+.1f}°")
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
        if z is None:
            for key in ("X", "Y", "Z", "W", "H"):
                self.box_mm[key].set("-")
            return
        x, y = pixel_to_mm(b.cx, b.cy, z, work_w, FRAME_H)
        w, h = side_lengths_mm(b.corners, z, work_w, FRAME_H)
        self.box_mm["X"].set(f"{x:.1f}")
        self.box_mm["Y"].set(f"{y:.1f}")
        self.box_mm["Z"].set(f"{z:.0f}")
        self.box_mm["W"].set(f"{w:.1f}")
        self.box_mm["H"].set(f"{h:.1f}")

    def _open_camera(self) -> None:
        if self.camera_opened:
            return
        try:
            backend = self.camera.open()
        except Exception as exc:
            self.camera_status.set("Không mở được camera")
            self._log(f"Camera lỗi: {exc}")
            messagebox.showerror("Camera Astra", str(exc))
            return
        self.camera_opened = True
        self.camera_status.set(f"Đang chạy — {backend}")
        self._log(f"Camera đã mở ({backend})")
        self._update_camera()

    def _close_camera(self) -> None:
        if not self.camera_opened:
            return
        self.camera_opened = False
        self.camera.close()
        self.camera_status.set("Camera đã dừng")
        self.last_color = None
        self.last_depth = None
        self._log("Camera đã dừng")
        self.camera_label.configure(image=self.blank_photo)
        self.depth_label.configure(image=self.blank_photo)
        self._update_box_panel([])
        self.center_depth.set("-")

    def _update_camera(self) -> None:
        if not self.camera_opened:
            return
        try:
            frame, depth = self.camera.read()
        except Exception as exc:
            self.camera_opened = False
            self.camera_status.set("Camera bị ngắt")
            self._log(f"Camera bị ngắt: {exc}")
            messagebox.showerror("Camera Astra", str(exc))
            return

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
        boxes = detect_boxes(work)
        thick = 2 if scale <= 1 else 3
        for box in boxes:
            cv2.drawContours(view, [(box.corners * scale).astype(np.int32)], 0, (0, 200, 0), thick)
            cv2.putText(view, f"{box.angle:+.0f} deg", (int((box.cx - 30) * scale), int(box.cy * scale)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5 * scale, (0, 200, 0), max(1, round(scale)))
        if len(boxes) != self._box_count:
            self._box_count = len(boxes)
            if boxes:
                b = boxes[0]
                self._log(f"Phát hiện {len(boxes)} hộp, hộp lớn nhất: tâm ({b.cx:.0f}, {b.cy:.0f}) px, "
                          f"{b.w:.0f}x{b.h:.0f} px, góc {b.angle:+.1f}°")
            else:
                self._log("Không thấy hộp")
        view_h, view_w = view.shape[:2]
        if boxes:
            cv2.drawMarker(view, (int(boxes[0].cx * scale), int(boxes[0].cy * scale)),
                           (0, 255, 255), cv2.MARKER_CROSS, int(20 * scale), thick)
        _draw_axes(view, scale)
        self.color_res.set(f"{src_w}×{src_h} → {view_w}×{view_h}")

        if depth is not None:
            depth = _orient_depth(depth, self.flip_depth.get())
            work_depth = cv2.resize(depth, (FRAME_W, FRAME_H), interpolation=cv2.INTER_NEAREST)
            self.last_depth = work_depth
            depth_view = _colorize_depth(depth if mode == "depth" else work_depth)
            dh, dw = depth_view.shape[:2]
            depth_position = _box_depth_position(boxes[0], off_x) if boxes else None
            if depth_position is not None:
                depth_x, depth_y = depth_position
                cv2.drawMarker(depth_view, (depth_x * dw // FRAME_W, depth_y * dh // FRAME_H),
                               (255, 255, 255), cv2.MARKER_CROSS, 20 * dw // FRAME_W, 2)
            self.depth_res.set(f"{depth.shape[1]}×{depth.shape[0]} → {dw}×{dh}")
        else:
            dw, dh = (DEPTH_WIDTH, DEPTH_HEIGHT) if mode == "depth" else (FRAME_W, FRAME_H)
            self.depth_res.set(f"- → {dw}×{dh}")
            self.last_depth = None
            depth_view = np.zeros((dh, dw, 3), dtype=np.uint8)
            cv2.putText(depth_view, "không có depth", (dw // 2 - 110, dh // 2),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (200, 200, 200), 2)

        self._update_box_panel(boxes, scale, off_x, work_w)
        self.camera_photo = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(view, cv2.COLOR_BGR2RGB)))
        self.camera_label.configure(image=self.camera_photo)
        self.depth_photo = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(depth_view, cv2.COLOR_BGR2RGB)))
        self.depth_label.configure(image=self.depth_photo)
        self.after(POLL_MS, self._update_camera)

    def _on_close(self) -> None:
        self._close_camera()
        self._disconnect_plc()
        self.destroy()


class _Sheet(tk.Toplevel):
    def __init__(self, app: TeachPendant, title: str, size: str) -> None:
        super().__init__(app)
        self.app = app
        self.title(title)
        self.geometry(size)
        self.configure(bg=BG)
        self.transient(app)


class HardwareSheet(_Sheet):
    def __init__(self, app: TeachPendant) -> None:
        super().__init__(app, "Kết nối phần cứng", "480x560")
        body = ttk.Frame(self, padding=16)
        body.pack(fill="both", expand=True)

        plc_box = ttk.LabelFrame(body, text="PLC S7-1214", padding=12, style="Pose.TLabelframe")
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

        cam_box = ttk.LabelFrame(body, text="Camera Astra Pro", padding=12, style="Pose.TLabelframe")
        cam_box.pack(fill="x", pady=(14, 0))
        cam_buttons = ttk.Frame(cam_box, padding=(0, 0, 0, 8))
        cam_buttons.pack(fill="x")
        ttk.Button(cam_buttons, text="Mở camera", command=app._open_camera).pack(side="left")
        ttk.Button(cam_buttons, text="Dừng camera", command=app._close_camera).pack(side="left", padx=6)
        ttk.Button(cam_buttons, text="Kiểm tra", command=self._test_camera).pack(side="left")
        ttk.Label(cam_box, textvariable=app.camera_status, style="Muted.TLabel").pack(anchor="w")
        self.cam_result = tk.StringVar(value="Chưa kiểm tra")
        ttk.Label(cam_box, textvariable=self.cam_result, wraplength=420, justify="left").pack(anchor="w", pady=(6, 0))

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
        super().__init__(app, "Ảnh chụp", "780x600")
        top = ttk.Frame(self, padding=(12, 12, 12, 6))
        top.pack(fill="x")
        ttk.Button(top, text="Chụp và lưu", command=self._capture).pack(side="left")
        ttk.Label(top, text=str(SNAPSHOT_DIR), style="Muted.TLabel").pack(side="left", padx=10)
        self.status = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.status, style="Muted.TLabel").pack(anchor="w", padx=12)

        body = ttk.Frame(self, padding=(12, 6, 12, 12))
        body.pack(fill="both", expand=True)
        self.listbox = tk.Listbox(
            body, width=24, bg=PANEL, fg=TEXT, selectbackground=ACCENT, selectforeground=PANEL,
            relief="solid", bd=1, highlightthickness=0, font=("Consolas", 9), exportselection=False,
        )
        self.listbox.pack(side="left", fill="y")
        self.listbox.bind("<<ListboxSelect>>", self._show)

        right = ttk.Frame(body, padding=(12, 0, 0, 0))
        right.pack(side="left", fill="both", expand=True)
        ttk.Label(right, text="Màu (RGB)", style="Muted.TLabel").pack(anchor="w")
        self.color_label = tk.Label(right, bg=FRAME_BG, bd=0)
        self.color_label.pack(anchor="w")
        ttk.Label(right, text="Depth (mm)", style="Muted.TLabel").pack(anchor="w", pady=(8, 0))
        self.depth_label = tk.Label(right, bg=FRAME_BG, bd=0)
        self.depth_label.pack(anchor="w")
        self.blank = ImageTk.PhotoImage(Image.new("RGB", (THUMB_W, THUMB_H), (230, 234, 240)))
        self.color_label.configure(image=self.blank)
        self.depth_label.configure(image=self.blank)
        self._refresh()

    def _capture(self) -> None:
        app = self.app
        if app.last_color is None:
            self.status.set("Camera chưa mở — không có ảnh để chụp")
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(SNAPSHOT_DIR / f"{stamp}_color.png"), app.last_color)
        if app.last_depth is not None:
            cv2.imwrite(str(SNAPSHOT_DIR / f"{stamp}_depth.png"), _colorize_depth(app.last_depth))
            np.save(SNAPSHOT_DIR / f"{stamp}_depth_mm.npy", app.last_depth)
        self.status.set(f"Đã lưu: {stamp}")
        app._log(f"Đã lưu ảnh chụp {stamp} vào {SNAPSHOT_DIR}")
        self._refresh(select=stamp)

    def _refresh(self, select: str | None = None) -> None:
        names = []
        if SNAPSHOT_DIR.exists():
            names = sorted((p.name.removesuffix("_color.png") for p in SNAPSHOT_DIR.glob("*_color.png")), reverse=True)
        self.listbox.delete(0, "end")
        for name in names:
            self.listbox.insert("end", name)
        if select in names:
            index = names.index(select)
            self.listbox.selection_set(index)
            self.listbox.see(index)
            self._show()

    def _show(self, _event=None) -> None:
        selection = self.listbox.curselection()
        if not selection:
            return
        stamp = self.listbox.get(selection[0])
        self.color_photo = self._thumb(SNAPSHOT_DIR / f"{stamp}_color.png")
        self.color_label.configure(image=self.color_photo)
        depth_path = SNAPSHOT_DIR / f"{stamp}_depth.png"
        self.depth_photo = self._thumb(depth_path) if depth_path.exists() else None
        self.depth_label.configure(image=self.depth_photo or self.blank)

    @staticmethod
    def _thumb(path: Path) -> ImageTk.PhotoImage:
        img = Image.open(path).convert("RGB")
        img.thumbnail((THUMB_W, THUMB_H))
        return ImageTk.PhotoImage(img)


def main() -> None:
    app = TeachPendant()
    app.mainloop()


if __name__ == "__main__":
    main()
