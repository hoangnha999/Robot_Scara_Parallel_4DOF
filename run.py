#!/usr/bin/env python3
"""
Robot SCARA Parallel 4DOF - Main Entry Point

Chạy giao diện điều khiển robot SCARA song song 4 bậc.
Kết nối S7-1200, hiển thị tọa độ, JOG trục, học điểm.

Usage:
    python run.py
"""

import sys
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.gui.main_window import TeachPendant


def main():
    """Launch main GUI application."""
    app = TeachPendant()
    app.mainloop()


if __name__ == "__main__":
    main()
