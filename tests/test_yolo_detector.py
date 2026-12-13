import numpy as np

from src.vision.yolo_detector import polygon_to_box


def _rect(cx, cy, long_len, short_len, long_deg):
    """4 đỉnh hình chữ nhật có cạnh dài hợp với trục x góc long_deg (y ảnh hướng xuống)."""
    t = np.radians(long_deg)
    d = np.array([np.cos(t), np.sin(t)])
    n = np.array([-d[1], d[0]])
    c = np.array([cx, cy], dtype=float)
    return np.array([c + d * long_len / 2 + n * short_len / 2, c + d * long_len / 2 - n * short_len / 2,
                     c - d * long_len / 2 - n * short_len / 2, c - d * long_len / 2 + n * short_len / 2])


def test_polygon_to_box_rectangle():
    polygon = np.array([[100, 100], [300, 100], [300, 200], [100, 200]], dtype=float)
    box = polygon_to_box(polygon)
    assert box is not None
    assert abs(box.cx - 200) < 1 and abs(box.cy - 150) < 1
    assert sorted((round(box.w), round(box.h))) == [100, 200]
    assert abs(box.angle) < 1e-6


def test_angle_follows_long_side_not_nearest_axis():
    # Cạnh dài nghiêng 60° (và -60°): trước đây bị đổi thành cạnh ngắn (-30° / +30°).
    for long_deg, expected in ((60, 60), (-60, -60), (-39, -39), (20, 20), (120, -60), (-90, -90)):
        box = polygon_to_box(_rect(240, 180, 200, 80, long_deg))
        assert abs(box.angle - expected) < 1e-3, (long_deg, box.angle)
        assert -90 <= box.angle < 90


def test_angle_is_same_when_long_side_is_the_other_edge():
    # Cùng một hộp nhưng thứ tự đỉnh bắt đầu ở cạnh ngắn vẫn cho góc theo cạnh dài.
    pts = _rect(100, 100, 200, 80, 35)
    box = polygon_to_box(np.roll(pts, 1, axis=0))
    assert abs(box.angle - 35) < 1e-3


def test_polygon_to_box_ignores_tiny_polygon():
    polygon = np.array([[0, 0], [5, 0], [5, 5], [0, 5]], dtype=float)
    assert polygon_to_box(polygon) is None
