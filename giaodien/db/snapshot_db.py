"""SQLite lưu ảnh chụp: mỗi ảnh một dòng `snapshots`, mỗi hộp trong ảnh một dòng `detections`.

File ảnh nằm trong thư mục ảnh chụp, DB chỉ lưu tên file (đường dẫn tương đối) để chuyển thư mục được.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    taken_at        TEXT NOT NULL,          -- ISO 8601, giờ máy
    source          TEXT NOT NULL,          -- 'camera' hoặc 'file'
    source_detail   TEXT,                   -- backend camera hoặc đường dẫn ảnh gốc
    src_width       INTEGER,                -- kích thước khung gốc
    src_height      INTEGER,
    work_width      INTEGER,                -- kích thước khung làm việc dùng để nhận diện
    work_height     INTEGER,
    detector        TEXT,                   -- 'yolo' hoặc 'classic'
    model           TEXT,                   -- tên file model YOLO (nếu có)
    conf_threshold  REAL,
    view_mode       TEXT,
    flip_depth      INTEGER,
    num_boxes       INTEGER NOT NULL,
    center_depth    TEXT,                   -- dòng mô tả khoảng cách Z hiển thị trên giao diện
    plc_connected   INTEGER,
    plc_ip          TEXT,
    plc_status      TEXT,
    run_status      TEXT,
    color_file      TEXT NOT NULL,          -- ảnh màu gốc (khung làm việc, chưa vẽ)
    annotated_file  TEXT,                   -- ảnh đã vẽ viền/mũi tên
    depth_file      TEXT,                   -- ảnh depth tô màu
    depth_npy_file  TEXT,                   -- depth thô (mm)
    note            TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS detections (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
    idx         INTEGER NOT NULL,           -- thứ tự (0 = hộp lớn nhất)
    cx_px       REAL, cy_px REAL,           -- tâm, pixel khung làm việc
    w_px        REAL, h_px  REAL,           -- hai cạnh, pixel (cạnh dài, cạnh ngắn)
    angle_deg   REAL,                       -- so với trục x, âm = quay lên trên
    conf        REAL,                       -- độ tin cậy YOLO (NULL nếu xử lý ảnh truyền thống)
    x_mm        REAL, y_mm REAL, z_mm REAL, -- hệ camera, NULL nếu không có depth
    w_mm        REAL, h_mm REAL,
    corners     TEXT,                       -- JSON [[x,y],...] 4 đỉnh
    rx_mm       REAL, ry_mm REAL            -- hệ robot (C = A × B) lúc chụp, NULL nếu không tính được
);
CREATE INDEX IF NOT EXISTS idx_detections_snapshot ON detections(snapshot_id);
CREATE INDEX IF NOT EXISTS idx_snapshots_taken_at ON snapshots(taken_at);
"""

SNAPSHOT_COLUMNS = (
    "taken_at", "source", "source_detail", "src_width", "src_height", "work_width", "work_height",
    "detector", "model", "conf_threshold", "view_mode", "flip_depth", "num_boxes", "center_depth",
    "plc_connected", "plc_ip", "plc_status", "run_status",
    "color_file", "annotated_file", "depth_file", "depth_npy_file", "note",
)
DETECTION_COLUMNS = (
    "cx_px", "cy_px", "w_px", "h_px", "angle_deg", "conf",
    "x_mm", "y_mm", "z_mm", "w_mm", "h_mm", "rx_mm", "ry_mm",
)


class SnapshotDB:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            conn.executescript(SCHEMA)
            existing = {row["name"] for row in conn.execute("PRAGMA table_info(detections)")}
            for column in ("rx_mm", "ry_mm"):  # CSDL tạo bởi phiên bản cũ
                if column not in existing:
                    conn.execute(f"ALTER TABLE detections ADD COLUMN {column} REAL")
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def add_snapshot(self, info: dict, detections: list[dict]) -> int:
        """Ghi 1 ảnh và các hộp của nó trong cùng một giao dịch. Trả về id ảnh."""
        row = {col: info.get(col) for col in SNAPSHOT_COLUMNS}
        row["num_boxes"] = len(detections)
        row["note"] = row["note"] or ""
        conn = self._connect()
        try:
            with conn:
                cur = conn.execute(
                    f"INSERT INTO snapshots ({', '.join(SNAPSHOT_COLUMNS)}) "
                    f"VALUES ({', '.join('?' * len(SNAPSHOT_COLUMNS))})",
                    [row[col] for col in SNAPSHOT_COLUMNS],
                )
                snapshot_id = cur.lastrowid
                for idx, det in enumerate(detections):
                    values = [det.get(col) for col in DETECTION_COLUMNS]
                    corners = json.dumps(det["corners"]) if det.get("corners") is not None else None
                    conn.execute(
                        f"INSERT INTO detections (snapshot_id, idx, {', '.join(DETECTION_COLUMNS)}, corners) "
                        f"VALUES (?, ?, {', '.join('?' * len(DETECTION_COLUMNS))}, ?)",
                        [snapshot_id, idx, *values, corners],
                    )
        finally:
            conn.close()
        return snapshot_id

    def list_rows(self) -> list[sqlite3.Row]:
        """Mỗi hộp một dòng (ảnh không có hộp vẫn có một dòng), ảnh mới nhất trước."""
        conn = self._connect()
        try:
            return conn.execute(
                "SELECT s.id, s.taken_at, s.source, s.note, d.idx, d.angle_deg, d.conf, "
                "d.x_mm, d.y_mm, d.z_mm, d.w_mm, d.h_mm, d.rx_mm, d.ry_mm "
                "FROM snapshots s LEFT JOIN detections d ON d.snapshot_id = s.id "
                "ORDER BY s.taken_at DESC, s.id DESC, d.idx"
            ).fetchall()
        finally:
            conn.close()

    def get_snapshot(self, snapshot_id: int) -> tuple[sqlite3.Row | None, list[sqlite3.Row]]:
        conn = self._connect()
        try:
            snap = conn.execute("SELECT * FROM snapshots WHERE id = ?", (snapshot_id,)).fetchone()
            dets = conn.execute(
                "SELECT * FROM detections WHERE snapshot_id = ? ORDER BY idx", (snapshot_id,)
            ).fetchall()
            return snap, dets
        finally:
            conn.close()

    def update_note(self, snapshot_id: int, note: str) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute("UPDATE snapshots SET note = ? WHERE id = ?", (note, snapshot_id))
        finally:
            conn.close()

    def delete_snapshot(self, snapshot_id: int) -> None:
        """Xóa dòng trong DB (các hộp xóa theo). File ảnh do nơi gọi xóa."""
        conn = self._connect()
        try:
            with conn:
                conn.execute("DELETE FROM snapshots WHERE id = ?", (snapshot_id,))
        finally:
            conn.close()
