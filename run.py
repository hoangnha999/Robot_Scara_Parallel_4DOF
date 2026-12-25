#!/usr/bin/env python3
"""
Robot SCARA Parallel 4DOF - Main Entry Point

Chạy giao diện điều khiển robot SCARA song song 4 bậc.
Kết nối S7-1200, hiển thị tọa độ, JOG trục, học điểm.

Usage:
    python run.py
"""

import faulthandler
import logging
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

# Tự chuyển sang Python của .venv (đã cài đủ thư viện) nếu đang chạy bằng Python khác
_VENV_PY = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"

@contextmanager
def camera_diagnostics():
    """Keep camera milestones and native crash traces available after the window closes."""
    path = PROJECT_ROOT / "giaodien" / "Log" / "camera_diagnostic.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = path.open("a", encoding="utf-8", buffering=1)
    except OSError as exc:
        message = f"Không ghi được nhật ký camera ({path}): {exc}"
        print(message, file=sys.stderr)
        yield message
        return

    logger = logging.getLogger("scara.camera")
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    previous_level, previous_propagate = logger.level, logger.propagate
    logger.setLevel(logging.INFO)
    logger.propagate = False
    enabled = False
    try:
        warning = None
        try:
            faulthandler.enable(file=stream, all_threads=True)
            enabled = True
        except (OSError, RuntimeError) as exc:
            warning = f"Không bật được chẩn đoán lỗi native: {exc}"
            logger.warning(warning)
            print(warning, file=sys.stderr)
        logger.info("Bắt đầu ứng dụng (PID %s).", os.getpid())
        yield warning
    finally:
        if enabled:
            faulthandler.disable()
        logger.removeHandler(handler)
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate
        handler.close()
        stream.close()


def main():
    """Launch main GUI application."""
    with camera_diagnostics() as warning:
        from giaodien.migration import migrate_runtime_data

        try:
            migrate_runtime_data(PROJECT_ROOT)
        except (OSError, RuntimeError) as exc:
            logging.getLogger("scara.camera").exception("Không chuyển được dữ liệu cũ.")
            import tkinter as tk
            from tkinter import messagebox

            root = tk.Tk()
            root.withdraw()
            try:
                messagebox.showerror("Dữ liệu dự án", str(exc))
            finally:
                root.destroy()
            raise

        from giaodien.gui.main_window import TeachPendant

        app = TeachPendant()
        if warning:
            app._log(warning)
        app.after(100, app.preload_yolo)
        app.mainloop()


if __name__ == "__main__":
    if _VENV_PY.exists() and Path(sys.prefix).resolve() != (PROJECT_ROOT / ".venv").resolve():
        sys.exit(subprocess.call([str(_VENV_PY), str(Path(__file__).resolve()), *sys.argv[1:]]))
    main()
