import sqlite3

from giaodien.db.snapshot_db import SnapshotDB


def _info(**extra):
    base = {"taken_at": "2026-12-13T01:50:00", "source": "file", "color_file": "a_color.png"}
    base.update(extra)
    return base


def test_snapshot_with_detections_round_trip(tmp_path):
    db = SnapshotDB(tmp_path / "snap.db")
    detections = [
        {"cx_px": 240.0, "cy_px": 180.0, "w_px": 300.0, "h_px": 200.0, "angle_deg": -39.4,
         "conf": 0.94, "z_mm": 800.0, "corners": [[0, 0], [10, 0], [10, 10], [0, 10]]},
        {"cx_px": 100.0, "cy_px": 90.0, "w_px": 50.0, "h_px": 40.0, "angle_deg": 5.0},
    ]
    snapshot_id = db.add_snapshot(_info(detector="yolo", note="thu"), detections)

    snap, dets = db.get_snapshot(snapshot_id)
    assert snap["num_boxes"] == 2 and snap["detector"] == "yolo" and snap["note"] == "thu"
    assert [d["idx"] for d in dets] == [0, 1]
    assert dets[0]["conf"] == 0.94 and dets[0]["angle_deg"] == -39.4
    assert dets[1]["conf"] is None and dets[1]["z_mm"] is None


def test_delete_snapshot_removes_detections(tmp_path):
    db = SnapshotDB(tmp_path / "snap.db")
    first = db.add_snapshot(_info(), [{"cx_px": 1.0}])
    second = db.add_snapshot(_info(), [])
    db.delete_snapshot(first)

    assert [row["id"] for row in db.list_rows()] == [second]
    assert db.get_snapshot(first) == (None, [])


def test_rows_are_ordered_by_capture_time_newest_first(tmp_path):
    db = SnapshotDB(tmp_path / "snap.db")
    newer = db.add_snapshot(_info(taken_at="2026-12-13T09:00:00"), [{"conf": 0.9}, {"conf": 0.5}])
    older = db.add_snapshot(_info(taken_at="2026-12-12T09:00:00"), [])

    assert [(row["id"], row["conf"]) for row in db.list_rows()] == [(newer, 0.9), (newer, 0.5), (older, None)]


def test_old_database_gains_robot_columns_without_losing_data(tmp_path):
    path = tmp_path / "snap.db"
    old_id = SnapshotDB(path).add_snapshot(_info(), [{"x_mm": 1.0}])
    conn = sqlite3.connect(path)
    conn.executescript("ALTER TABLE detections DROP COLUMN rx_mm; ALTER TABLE detections DROP COLUMN ry_mm;")
    conn.close()

    db = SnapshotDB(path)
    new_id = db.add_snapshot(_info(), [{"rx_mm": 29.0, "ry_mm": 40.0}, {"rx_mm": 5.0}])

    assert [(row["id"], row["idx"], row["x_mm"], row["rx_mm"], row["ry_mm"]) for row in db.list_rows()] == [
        (new_id, 0, None, 29.0, 40.0), (new_id, 1, None, 5.0, None), (old_id, 0, 1.0, None, None)]
