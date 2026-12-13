#!/usr/bin/env python3
"""
Robot SCARA Parallel 4DOF - Main Entry Point

Chạy giao diện điều khiển robot SCARA song song 4 bậc.
Kết nối S7-1200, hiển thị tọa độ, JOG trục, học điểm.

Usage:
    python run.py
"""

import subprocess
import sys
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

# Tự chuyển sang Python của .venv (đã cài đủ thư viện) nếu đang chạy bằng Python khác
_VENV_PY = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
if _VENV_PY.exists() and Path(sys.prefix).resolve() != (PROJECT_ROOT / ".venv").resolve():
    sys.exit(subprocess.call([str(_VENV_PY), str(Path(__file__).resolve()), *sys.argv[1:]]))

from src.gui.main_window import TeachPendant


def main():
    """Launch main GUI application."""
    app = TeachPendant()
    app.mainloop()


if __name__ == "__main__":
    main()
