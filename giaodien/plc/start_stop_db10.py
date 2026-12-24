"""Nut START / STOP cho PLC S7-1200 (1214C DC/DC/DC) qua python-snap7, vung nho DB10.

Chay:  python -m giaodien.plc.start_stop_db10 [--ip 192.168.0.1] [--db 10]

DB10 (tat Optimized block access; bat PUT/GET trong TIA Portal):
  Byte 0  PC ghi   : .0 Start  .1 Stop         (DB10.DBX0.0, DB10.DBX0.1)
  Byte 1  PLC ghi  : .0 Running .1 Fault       (DB10.DBX1.0, DB10.DBX1.1)

Nut bam la dang nhan-giu (momentary): nhan = 1, nha = 0. PC chi ghi byte 0,
byte 1 do PLC ghi nen khong bi ghi de.

Logic PLC goi y (tu giu, Stop uu tien):
  Running := (Start OR Running) AND NOT Stop AND NOT Fault
"""

from __future__ import annotations

import argparse
import tkinter as tk
from tkinter import ttk

DEFAULT_IP = "192.168.0.1"
DEFAULT_DB = 10
RACK, SLOT = 0, 1

OFF_CMD = 0
BIT_START = 0
BIT_STOP = 1
OFF_STATUS = 1
BIT_RUNNING = 0
BIT_FAULT = 1


class StartStopPLC:
    def __init__(self, ip: str = DEFAULT_IP, db: int = DEFAULT_DB) -> None:
        self.ip = ip
        self.db = db
        self._client = None

    @property
    def connected(self) -> bool:
        try:
            return self._client is not None and bool(self._client.get_connected())
        except Exception:
            return False

    def connect(self) -> None:
        import snap7

        self.disconnect()
        client = snap7.Client()
        client.connect(self.ip, RACK, SLOT)
        if not client.get_connected():
            raise RuntimeError(f"Khong vao duoc CPU {self.ip} (rack {RACK}, slot {SLOT})")
        self._client = client

    def disconnect(self) -> None:
        client, self._client = self._client, None
        if client is None:
            return
        try:
            client.disconnect()
        finally:
            client.destroy()

    def _require(self):
        if not self.connected:
            raise RuntimeError("Chua ket noi PLC")
        return self._client

    def set_button(self, bit: int, value: bool) -> None:
        """Ghi 1 nut (Start/Stop); byte lenh chi gom 2 bit cua PC nen ghi ca byte."""
        client = self._require()
        current = bytearray(client.db_read(self.db, OFF_CMD, 1))
        if value:
            current[0] |= 1 << bit
        else:
            current[0] &= ~(1 << bit) & 0xFF
        client.db_write(self.db, OFF_CMD, current)

    def read_status(self) -> tuple[bool, bool]:
        """Tra ve (running, fault)."""
        data = self._require().db_read(self.db, OFF_STATUS, 1)
        return bool(data[0] & (1 << BIT_RUNNING)), bool(data[0] & (1 << BIT_FAULT))


BLUE = "#1565c0"
BLUE_DARK = "#0d47a1"
BLUE_LIGHT = "#e3f2fd"
BLUE_MUTED = "#90caf9"
WHITE = "#ffffff"
FAULT_RED = "#d32f2f"


class App(tk.Tk):
    POLL_MS = 200

    def __init__(self, ip: str, db: int) -> None:
        super().__init__()
        self.title("S7-1214C - Start / Stop (DB10)")
        self.resizable(False, False)
        self.configure(bg=WHITE)
        self._apply_style()
        self.plc = StartStopPLC(ip, db)

        self.ip_var = tk.StringVar(value=ip)
        self.db_var = tk.IntVar(value=db)
        self.msg_var = tk.StringVar(value="Chua ket noi")

        header = tk.Label(self, text="DIEU KHIEN START / STOP", bg=BLUE, fg=WHITE,
                          font=("Segoe UI", 13, "bold"), pady=10)
        header.grid(row=0, column=0, sticky="ew")

        top = ttk.Frame(self, padding=10)
        top.grid(row=1, column=0)
        ttk.Label(top, text="IP").grid(row=0, column=0)
        ttk.Entry(top, textvariable=self.ip_var, width=15).grid(row=0, column=1, padx=4)
        ttk.Label(top, text="DB").grid(row=0, column=2)
        ttk.Entry(top, textvariable=self.db_var, width=5).grid(row=0, column=3, padx=4)
        self.conn_btn = ttk.Button(top, text="Ket noi", command=self.toggle_connection)
        self.conn_btn.grid(row=0, column=4, padx=4)

        btns = ttk.Frame(self, padding=10)
        btns.grid(row=2, column=0)
        common = dict(width=12, height=3, font=("Segoe UI", 12, "bold"),
                      relief="flat", bd=0, cursor="hand2", state="disabled",
                      disabledforeground="#90a4ae")
        self.start_btn = tk.Button(
            btns, text="START", bg=BLUE, fg=WHITE,
            activebackground=BLUE_DARK, activeforeground=WHITE, **common,
        )
        self.stop_border = tk.Frame(btns, bg=BLUE, padx=2, pady=2)
        self.stop_btn = tk.Button(
            self.stop_border, text="STOP", bg=WHITE, fg=BLUE,
            activebackground=BLUE_LIGHT, activeforeground=BLUE_DARK, **common,
        )
        self.stop_btn.pack()
        self.start_btn.grid(row=0, column=0, padx=6)
        self.stop_border.grid(row=0, column=1, padx=6)
        self._set_buttons_enabled(False)
        self._bind_momentary(self.start_btn, BIT_START)
        self._bind_momentary(self.stop_btn, BIT_STOP)

        self.led = tk.Label(self, text="STOPPED", width=24, pady=4,
                            font=("Segoe UI", 11, "bold"))
        self.led.grid(row=3, column=0, pady=4)
        self._set_led("STOPPED", BLUE_LIGHT, BLUE)
        ttk.Label(self, textvariable=self.msg_var, padding=6).grid(row=4, column=0)

        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _apply_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TFrame", background=WHITE)
        style.configure("TLabel", background=WHITE, foreground=BLUE_DARK)
        style.configure("TEntry", fieldbackground=WHITE, bordercolor=BLUE, lightcolor=BLUE)
        style.configure("TButton", background=BLUE, foreground=WHITE, borderwidth=0, padding=6)
        style.map("TButton", background=[("active", BLUE_DARK)])

    def _set_led(self, text: str, bg: str, fg: str) -> None:
        self.led.config(text=text, bg=bg, fg=fg)

    def _set_buttons_enabled(self, enabled: bool) -> None:
        if enabled:
            self.start_btn.config(state="normal", bg=BLUE)
            self.stop_btn.config(state="normal", fg=BLUE)
            self.stop_border.config(bg=BLUE)
        else:
            self.start_btn.config(state="disabled", bg=BLUE_MUTED, disabledforeground=WHITE)
            self.stop_btn.config(state="disabled", disabledforeground=BLUE_MUTED)
            self.stop_border.config(bg=BLUE_MUTED)

    def _bind_momentary(self, widget: tk.Button, bit: int) -> None:
        widget.bind("<ButtonPress-1>", lambda _e: self._press(bit, True))
        widget.bind("<ButtonRelease-1>", lambda _e: self._press(bit, False))

    def _press(self, bit: int, value: bool) -> None:
        try:
            self.plc.set_button(bit, value)
        except Exception as exc:
            self._lost(exc)

    def toggle_connection(self) -> None:
        if self.plc.connected:
            self._disconnect()
            return
        self.plc.ip = self.ip_var.get().strip()
        self.plc.db = int(self.db_var.get())
        try:
            self.plc.connect()
        except Exception as exc:
            self.msg_var.set(f"Loi ket noi: {exc}")
            return
        self.conn_btn.config(text="Ngat ket noi")
        self._set_buttons_enabled(True)
        self.msg_var.set(f"Da ket noi {self.plc.ip}, DB{self.plc.db}")
        self.poll()

    def _disconnect(self) -> None:
        try:
            if self.plc.connected:
                self.plc.set_button(BIT_START, False)
                self.plc.set_button(BIT_STOP, False)
        except Exception:
            pass
        self.plc.disconnect()
        self.conn_btn.config(text="Ket noi")
        self._set_buttons_enabled(False)
        self._set_led("STOPPED", BLUE_LIGHT, BLUE)
        self.msg_var.set("Da ngat ket noi")

    def _lost(self, exc: Exception) -> None:
        self.plc.disconnect()
        self.conn_btn.config(text="Ket noi")
        self._set_buttons_enabled(False)
        self._set_led("MAT KET NOI", BLUE_LIGHT, FAULT_RED)
        self.msg_var.set(f"Loi PLC: {exc}")

    def poll(self) -> None:
        if not self.plc.connected:
            return
        try:
            running, fault = self.plc.read_status()
        except Exception as exc:
            self._lost(exc)
            return
        if fault:
            self._set_led("FAULT", FAULT_RED, WHITE)
        elif running:
            self._set_led("RUNNING", BLUE, WHITE)
        else:
            self._set_led("STOPPED", BLUE_LIGHT, BLUE)
        self.after(self.POLL_MS, self.poll)

    def on_close(self) -> None:
        self._disconnect()
        self.destroy()


def main() -> None:
    parser = argparse.ArgumentParser(description="Start/Stop S7-1214C qua DB10")
    parser.add_argument("--ip", default=DEFAULT_IP)
    parser.add_argument("--db", type=int, default=DEFAULT_DB)
    args = parser.parse_args()
    App(args.ip, args.db).mainloop()


if __name__ == "__main__":
    main()
