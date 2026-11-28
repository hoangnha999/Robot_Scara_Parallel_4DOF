"""Giao dien cach tay robot SCARA song song 4 bac.

Hien toa do thuc/lenh, jog tung truc, hoc diem, ket noi S7-1200 qua Snap7.
Chay: py cach_tay.py
"""

from __future__ import annotations

import json
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from plc_s7 import (
    AXES,
    AXIS_INDEX,
    DB_STRUCT_NOTE,
    ActualPose,
    S7Robot,
    pack_command,
)

POINTS_PATH = Path(__file__).with_name("diem_hoc.json")
POLL_MS = 200
JOG_TICK_MS = 120

CARTESIAN = ("X", "Y", "Z", "C")
JOINTS = ("J1", "J2", "J3", "J4")
UNITS = {"X": "mm", "Y": "mm", "Z": "mm", "C": "°", "J1": "°", "J2": "°", "J3": "°", "J4": "°"}


def _load_points() -> list[dict]:
    if not POINTS_PATH.exists():
        return []
    try:
        data = json.loads(POINTS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    points = []
    for item in data:
        if not isinstance(item, dict) or "name" not in item:
            continue
        pose = {axis: float(item.get(axis, 0.0)) for axis in AXES}
        pose["name"] = str(item["name"])
        points.append(pose)
    return points


def _save_points(points: list[dict]) -> None:
    POINTS_PATH.write_text(
        json.dumps(points, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


class TeachPendant(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Cách tay robot SCARA 4DOF — S7-1200")
        self.geometry("1100x720")
        self.minsize(980, 640)
        self.configure(bg="#1b1f24")

        self.plc = S7Robot()
        self.actual = ActualPose.zeros()
        self.command = {axis: 0.0 for axis in AXES}
        self.points = _load_points()
        self._jog_axis: str | None = None
        self._jog_dir = 0
        self._jog_job: str | None = None
        self._pulse_job: str | None = None
        self._connected = False

        self.ip_var = tk.StringVar(value="192.168.0.1")
        self.rack_var = tk.StringVar(value="0")
        self.slot_var = tk.StringVar(value="1")
        self.db_var = tk.StringVar(value="1")
        self.step_var = tk.StringVar(value="1.0")
        self.mode_var = tk.StringVar(value="cartesian")
        self.point_name = tk.StringVar(value="P1")
        self.status_var = tk.StringVar(value="Chưa kết nối — đang mô phỏng trên máy tính")
        self.plc_flags = tk.StringVar(value="PLC: —")

        self._pose_labels: dict[str, tuple[tk.StringVar, tk.StringVar]] = {}
        self._build_style()
        self._build()
        self._refresh_point_list()
        self._show_pose()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(POLL_MS, self._poll)
        self.bind("<KeyPress>", self._key_press)
        self.bind("<KeyRelease>", self._key_release)

    def _build_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", background="#1b1f24", foreground="#e8eef7", fieldbackground="#12161b")
        style.configure("TFrame", background="#1b1f24")
        style.configure("Card.TFrame", background="#252b33")
        style.configure("TLabel", background="#1b1f24", foreground="#e8eef7", font=("Segoe UI", 10))
        style.configure("Card.TLabel", background="#252b33", foreground="#e8eef7", font=("Segoe UI", 10))
        style.configure("Title.TLabel", background="#1b1f24", foreground="#e8eef7", font=("Segoe UI", 16, "bold"))
        style.configure("Muted.TLabel", background="#252b33", foreground="#93a1b5", font=("Segoe UI", 9))
        style.configure("Pose.TLabel", background="#252b33", foreground="#8fb4ff", font=("Consolas", 20, "bold"))
        style.configure("Cmd.TLabel", background="#252b33", foreground="#e8eef7", font=("Consolas", 14))
        style.configure("TButton", font=("Segoe UI", 10), padding=6)
        style.configure("Jog.TButton", font=("Segoe UI", 12, "bold"), padding=8)
        style.configure("Danger.TButton", font=("Segoe UI", 11, "bold"), padding=8)
        style.configure("TEntry", fieldbackground="#12161b", foreground="#e8eef7")
        style.configure("TRadiobutton", background="#252b33", foreground="#e8eef7", font=("Segoe UI", 10))
        style.configure("Treeview", background="#12161b", fieldbackground="#12161b", foreground="#e8eef7", rowheight=24)
        style.configure("Treeview.Heading", background="#323a46", foreground="#e8eef7")
        style.map("Treeview", background=[("selected", "#1f4f8a")])

    def _build(self) -> None:
        root = ttk.Frame(self, padding=12)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=3)
        root.columnconfigure(1, weight=2)
        root.rowconfigure(1, weight=1)
        root.rowconfigure(2, weight=0)

        header = ttk.Frame(root)
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        ttk.Label(header, text="Cách tay robot — học điểm", style="Title.TLabel").pack(side="left")
        ttk.Label(header, textvariable=self.status_var).pack(side="right")

        self._build_pose(root)
        self._build_points(root)
        self._build_jog(root)
        self._build_link(root)

    def _card(self, parent, title: str) -> ttk.Frame:
        wrap = ttk.Frame(parent, style="Card.TFrame", padding=12)
        ttk.Label(wrap, text=title, style="Card.TLabel", font=("Segoe UI", 12, "bold")).pack(anchor="w", pady=(0, 8))
        return wrap

    def _build_pose(self, root: ttk.Frame) -> None:
        card = self._card(root, "Tọa độ")
        card.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        grid = ttk.Frame(card, style="Card.TFrame")
        grid.pack(fill="both", expand=True)
        ttk.Label(grid, text="Trục", style="Muted.TLabel").grid(row=0, column=0, sticky="w", padx=4)
        ttk.Label(grid, text="Thực (PLC)", style="Muted.TLabel").grid(row=0, column=1, sticky="e", padx=8)
        ttk.Label(grid, text="Lệnh", style="Muted.TLabel").grid(row=0, column=2, sticky="e", padx=8)
        ttk.Label(grid, text="", style="Muted.TLabel").grid(row=0, column=3)

        for row, axis in enumerate(AXES, start=1):
            actual_var = tk.StringVar(value="0.00")
            cmd_var = tk.StringVar(value="0.00")
            self._pose_labels[axis] = (actual_var, cmd_var)
            ttk.Label(grid, text=axis, style="Card.TLabel", font=("Segoe UI", 14, "bold")).grid(
                row=row, column=0, sticky="w", pady=3, padx=4
            )
            ttk.Label(grid, textvariable=actual_var, style="Pose.TLabel").grid(row=row, column=1, sticky="e", padx=8)
            ttk.Label(grid, textvariable=cmd_var, style="Cmd.TLabel").grid(row=row, column=2, sticky="e", padx=8)
            ttk.Label(grid, text=UNITS[axis], style="Muted.TLabel").grid(row=row, column=3, sticky="w")
        ttk.Label(card, textvariable=self.plc_flags, style="Muted.TLabel").pack(anchor="w", pady=(8, 0))

    def _build_points(self, root: ttk.Frame) -> None:
        card = self._card(root, "Điểm đã học")
        card.grid(row=1, column=1, sticky="nsew")
        cols = ("name", "x", "y", "z", "c")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=12)
        tree.heading("name", text="Tên")
        tree.heading("x", text="X")
        tree.heading("y", text="Y")
        tree.heading("z", text="Z")
        tree.heading("c", text="C")
        tree.column("name", width=70, anchor="w")
        for col in ("x", "y", "z", "c"):
            tree.column(col, width=70, anchor="e")
        tree.pack(fill="both", expand=True)
        tree.bind("<<TreeviewSelect>>", self._on_point_select)
        self.tree = tree

        form = ttk.Frame(card, style="Card.TFrame")
        form.pack(fill="x", pady=(8, 0))
        ttk.Label(form, text="Tên điểm", style="Card.TLabel").pack(side="left")
        ttk.Entry(form, textvariable=self.point_name, width=12).pack(side="left", padx=6)
        ttk.Button(form, text="Học điểm", command=self._teach).pack(side="left", padx=2)
        ttk.Button(form, text="Xóa", command=self._delete_point).pack(side="left", padx=2)
        ttk.Button(form, text="Chạy tới điểm", command=self._move_to_point).pack(side="left", padx=2)

    def _build_jog(self, root: ttk.Frame) -> None:
        card = self._card(root, "Cách tay")
        card.grid(row=2, column=0, sticky="ew", padx=(0, 8), pady=(8, 0))

        top = ttk.Frame(card, style="Card.TFrame")
        top.pack(fill="x")
        ttk.Radiobutton(
            top, text="Descartes (X Y Z C)", variable=self.mode_var, value="cartesian", command=self._switch_mode
        ).pack(side="left")
        ttk.Radiobutton(
            top, text="Khớp (J1–J4)", variable=self.mode_var, value="joint", command=self._switch_mode
        ).pack(side="left", padx=12)
        ttk.Label(top, text="Bước", style="Card.TLabel").pack(side="left", padx=(12, 4))
        ttk.Entry(top, textvariable=self.step_var, width=8).pack(side="left")
        ttk.Label(top, text="mm hoặc độ", style="Muted.TLabel").pack(side="left", padx=6)

        self.jog_frame = ttk.Frame(card, style="Card.TFrame")
        self.jog_frame.pack(fill="x", pady=8)
        self._switch_mode()

        actions = ttk.Frame(card, style="Card.TFrame")
        actions.pack(fill="x")
        ttk.Button(actions, text="DỪNG", style="Danger.TButton", command=self._stop).pack(side="left")
        ttk.Button(actions, text="Về gốc", command=self._home).pack(side="left", padx=8)
        ttk.Label(
            actions,
            text="Giữ nút hoặc phím mũi tên để jog. Thả ra thì dừng.",
            style="Muted.TLabel",
        ).pack(side="left", padx=8)

    def _switch_mode(self) -> None:
        for child in self.jog_frame.winfo_children():
            child.destroy()
        axes = CARTESIAN if self.mode_var.get() == "cartesian" else JOINTS
        for axis in axes:
            box = ttk.Frame(self.jog_frame, style="Card.TFrame")
            box.pack(side="left", padx=6)
            ttk.Label(box, text=f"{axis} ({UNITS[axis]})", style="Card.TLabel").pack()
            row = ttk.Frame(box, style="Card.TFrame")
            row.pack()
            minus = ttk.Button(row, text=f"{axis} −", style="Jog.TButton", width=8)
            plus = ttk.Button(row, text=f"{axis} +", style="Jog.TButton", width=8)
            minus.pack(side="left", padx=2)
            plus.pack(side="left", padx=2)
            self._bind_jog(minus, axis, -1)
            self._bind_jog(plus, axis, 1)

    def _bind_jog(self, button: ttk.Button, axis: str, direction: int) -> None:
        button.bind("<ButtonPress-1>", lambda _e: self._jog_start(axis, direction))
        button.bind("<ButtonRelease-1>", lambda _e: self._jog_end())

    def _build_link(self, root: ttk.Frame) -> None:
        card = self._card(root, "Kết nối S7-1200  (Snap7)")
        card.grid(row=2, column=1, sticky="nsew", pady=(8, 0))
        form = ttk.Frame(card, style="Card.TFrame")
        form.pack(fill="x")

        def field(label: str, var: tk.StringVar, width: int) -> None:
            ttk.Label(form, text=label, style="Card.TLabel").pack(side="left", padx=(0, 4))
            ttk.Entry(form, textvariable=var, width=width).pack(side="left", padx=(0, 8))

        field("IP", self.ip_var, 14)
        field("Rack", self.rack_var, 3)
        field("Slot", self.slot_var, 3)
        field("DB", self.db_var, 4)

        buttons = ttk.Frame(card, style="Card.TFrame")
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="Kết nối", command=self._connect).pack(side="left")
        ttk.Button(buttons, text="Ngắt", command=self._disconnect).pack(side="left", padx=6)
        ttk.Button(buttons, text="Sơ đồ DB", command=self._show_map).pack(side="left", padx=6)
        self.log = tk.Text(
            card,
            height=5,
            bg="#12161b",
            fg="#c5d0de",
            insertbackground="#e8eef7",
            relief="flat",
            font=("Consolas", 9),
        )
        self.log.pack(fill="both", expand=True, pady=(8, 0))
        self._log("Sẵn sàng. Chưa cắm PLC thì jog vẫn chạy mô phỏng.")

    def _log(self, text: str) -> None:
        self.log.insert("end", text + "\n")
        self.log.see("end")

    def _db(self) -> int:
        return int(self.db_var.get().strip())

    def _step(self) -> float:
        return abs(float(self.step_var.get().replace(",", ".")))

    def _show_pose(self) -> None:
        for axis in AXES:
            actual_var, cmd_var = self._pose_labels[axis]
            actual_var.set(f"{self.actual.values[axis]:8.2f}")
            cmd_var.set(f"{self.command[axis]:8.2f}")
        if self._connected:
            flags = []
            flags.append("sẵn sàng" if self.actual.ready else "chưa sẵn sàng")
            if self.actual.busy:
                flags.append("đang chạy")
            if self.actual.fault:
                flags.append("LỖI")
            flags.append("cho phép cách tay" if self.actual.manual_ok else "PLC chưa bật bit cách tay")
            self.plc_flags.set("PLC: " + " · ".join(flags))
        else:
            self.plc_flags.set("PLC: mô phỏng — tọa độ thực bám theo lệnh trên máy này")

    def _connect(self) -> None:
        try:
            rack = int(self.rack_var.get())
            slot = int(self.slot_var.get())
            db = self._db()
            name = self.plc.connect(self.ip_var.get().strip(), rack, slot)
            pose = self.plc.read_actual(db)
        except Exception as exc:
            self.plc.disconnect()
            self._connected = False
            self.status_var.set("Kết nối thất bại")
            self._log(str(exc))
            messagebox.showerror("Snap7", str(exc))
            return
        self._connected = True
        self.actual = pose
        self.command = dict(pose.values)
        self.status_var.set(f"Đã nối {self.ip_var.get().strip()}  ·  {name}")
        self._log(f"Kết nối {name}. Đọc DB{db} xong.")
        if not pose.manual_ok:
            self._log("Bit cách tay (DB status .3) đang tắt. PLC nên bỏ qua jog khi bit này = 0.")
        self._show_pose()

    def _disconnect(self) -> None:
        self._jog_end()
        self.plc.disconnect()
        self._connected = False
        self.status_var.set("Đã ngắt — đang mô phỏng")
        self._log("Đã ngắt PLC.")
        self._show_pose()

    def _poll(self) -> None:
        if self._connected:
            try:
                self.actual = self.plc.read_actual(self._db())
                self.status_var.set(f"Đã nối {self.plc.ip}  ·  {self.plc.cpu_name}")
            except Exception as exc:
                self._connected = False
                self.plc.disconnect()
                self.status_var.set("Mất kết nối PLC")
                self._log(str(exc))
            self._show_pose()
        self.after(POLL_MS, self._poll)

    def _write(self, **flags: bool) -> None:
        payload = pack_command(
            self.command,
            AXIS_INDEX[self._jog_axis] if self._jog_axis else 0,
            self._jog_dir,
            self._step() if self._jog_axis else 0.0,
            **flags,
        )
        self.plc.write_command(self._db(), payload)

    def _pulse(self, **flags: bool) -> None:
        if not self._connected:
            return
        try:
            self._write(**flags)
        except Exception as exc:
            self._log(str(exc))
            return
        if self._pulse_job:
            self.after_cancel(self._pulse_job)
        self._pulse_job = self.after(180, self._clear_pulse)

    def _clear_pulse(self) -> None:
        self._pulse_job = None
        if not self._connected:
            return
        try:
            self._write()
        except Exception as exc:
            self._log(str(exc))

    def _jog_start(self, axis: str, direction: int) -> None:
        try:
            step = self._step()
        except ValueError:
            self._log("Bước jog không phải số.")
            return
        if step == 0:
            return
        self._jog_axis = axis
        self._jog_dir = direction
        self._jog_tick()

    def _jog_end(self) -> None:
        self._jog_axis = None
        self._jog_dir = 0
        if self._jog_job:
            self.after_cancel(self._jog_job)
            self._jog_job = None
        if self._connected:
            try:
                self._write()
            except Exception as exc:
                self._log(str(exc))

    def _jog_tick(self) -> None:
        if not self._jog_axis:
            return
        step = self._step() * self._jog_dir
        self.command[self._jog_axis] = self.command[self._jog_axis] + step
        if self._connected:
            try:
                self._write(jog=True)
            except Exception as exc:
                self._log(str(exc))
                self._jog_axis = None
                return
        else:
            self.actual.values[self._jog_axis] = self.command[self._jog_axis]
            self._show_pose()
        self._jog_job = self.after(JOG_TICK_MS, self._jog_tick)

    def _stop(self) -> None:
        self._jog_end()
        self._log("Dừng.")
        self._pulse(stop=True)

    def _home(self) -> None:
        self._jog_end()
        for axis in AXES:
            self.command[axis] = 0.0
        if not self._connected:
            self.actual = ActualPose.zeros()
            self._show_pose()
        self._log("Lệnh về gốc.")
        self._pulse(home=True)

    def _teach(self) -> None:
        name = self.point_name.get().strip()
        if not name:
            messagebox.showwarning("Điểm học", "Nhập tên điểm.")
            return
        pose = {"name": name, **{axis: self.command[axis] for axis in AXES}}
        for item in self.points:
            if item["name"] == name:
                item.update(pose)
                break
        else:
            self.points.append(pose)
        _save_points(self.points)
        self._refresh_point_list()
        self._log(f"Đã học {name}.")
        self._suggest_next_name()

    def _suggest_next_name(self) -> None:
        n = 1
        names = {item["name"] for item in self.points}
        while f"P{n}" in names:
            n += 1
        self.point_name.set(f"P{n}")

    def _selected_point(self) -> dict | None:
        selected = self.tree.selection()
        if not selected:
            return None
        name = self.tree.item(selected[0], "values")[0]
        for item in self.points:
            if item["name"] == name:
                return item
        return None

    def _on_point_select(self, _event) -> None:
        item = self._selected_point()
        if item:
            self.point_name.set(item["name"])

    def _delete_point(self) -> None:
        item = self._selected_point()
        if not item:
            return
        self.points = [p for p in self.points if p["name"] != item["name"]]
        _save_points(self.points)
        self._refresh_point_list()
        self._log(f"Đã xóa {item['name']}.")

    def _move_to_point(self) -> None:
        item = self._selected_point()
        if not item:
            messagebox.showwarning("Điểm học", "Chọn một điểm trong danh sách.")
            return
        for axis in AXES:
            self.command[axis] = float(item[axis])
        self._show_pose()
        self._log(f"Chạy tới {item['name']}.")
        if self._connected:
            self._pulse(move=True)
        else:
            self.actual.values = {axis: self.command[axis] for axis in AXES}
            self._show_pose()

    def _refresh_point_list(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for item in self.points:
            self.tree.insert(
                "",
                "end",
                values=(
                    item["name"],
                    f"{item['X']:.2f}",
                    f"{item['Y']:.2f}",
                    f"{item['Z']:.2f}",
                    f"{item['C']:.2f}",
                ),
            )

    def _show_map(self) -> None:
        win = tk.Toplevel(self)
        win.title("Sơ đồ DB Snap7")
        win.geometry("640x520")
        win.configure(bg="#1b1f24")
        text = tk.Text(win, bg="#12161b", fg="#e8eef7", font=("Consolas", 10), relief="flat")
        text.pack(fill="both", expand=True, padx=10, pady=10)
        text.insert("end", DB_STRUCT_NOTE)
        text.configure(state="disabled")

    def _typing(self) -> bool:
        return isinstance(self.focus_get(), (tk.Entry, ttk.Entry, tk.Text))

    def _key_press(self, event: tk.Event) -> None:
        if self._typing() or self._jog_axis:
            return
        key = event.keysym.lower()
        mapping = {
            "left": ("X", -1),
            "right": ("X", 1),
            "up": ("Y", 1),
            "down": ("Y", -1),
            "prior": ("Z", 1),
            "next": ("Z", -1),
            "q": ("C", -1),
            "e": ("C", 1),
        }
        if self.mode_var.get() == "joint":
            mapping = {
                "left": ("J1", -1),
                "right": ("J1", 1),
                "up": ("J2", 1),
                "down": ("J2", -1),
                "prior": ("J3", 1),
                "next": ("J3", -1),
                "q": ("J4", -1),
                "e": ("J4", 1),
            }
        if key in mapping:
            axis, direction = mapping[key]
            self._jog_start(axis, direction)

    def _key_release(self, event: tk.Event) -> None:
        if event.keysym.lower() in {"left", "right", "up", "down", "prior", "next", "q", "e"}:
            self._jog_end()

    def _on_close(self) -> None:
        self._jog_end()
        self.plc.disconnect()
        self.destroy()


def main() -> None:
    app = TeachPendant()
    app.mainloop()


if __name__ == "__main__":
    main()
