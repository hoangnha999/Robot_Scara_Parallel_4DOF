from types import SimpleNamespace

import numpy as np
import pytest

from giaodien.gui.main_window import TeachPendant, _box_inside_zone, _box_intersects_zone
from vision.yolo_detector import YoloBoxDetector, polygon_to_box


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


class _Tensor:
    def __init__(self, value):
        self.value = np.asarray(value)

    def cpu(self):
        return self

    def numpy(self):
        return self.value


def _detector_for(result):
    detector = YoloBoxDetector()
    detector._model = SimpleNamespace(predict=lambda *args, **kwargs: [result])
    return detector


def test_obb_uses_rotated_corners_confidence_and_largest_first():
    small = _rect(100, 100, 50, 25, -25)
    large = _rect(240, 180, 200, 80, 35)
    obb = SimpleNamespace(xyxyxyxy=_Tensor([small, large]), conf=_Tensor([0.6, 0.9]))
    result = SimpleNamespace(obb=obb, masks=None, boxes=None)

    boxes = _detector_for(result).detect(np.zeros((360, 480, 3), dtype=np.uint8))

    assert len(boxes) == 2
    assert boxes[0].cx == pytest.approx(240, abs=0.01)
    assert boxes[0].cy == pytest.approx(180, abs=0.01)
    assert boxes[0].angle == pytest.approx(35, abs=0.01)
    assert boxes[0].conf == pytest.approx(0.9)
    assert boxes[1].angle == pytest.approx(-25, abs=0.01)
    assert boxes[1].conf == pytest.approx(0.6)


def test_empty_obb_returns_no_boxes():
    obb = SimpleNamespace(xyxyxyxy=_Tensor(np.empty((0, 4, 2))), conf=_Tensor([]))
    result = SimpleNamespace(obb=obb, masks=None, boxes=None)
    assert _detector_for(result).detect(np.zeros((10, 10, 3), dtype=np.uint8)) == []


def test_optional_clahe_only_changes_model_input():
    corners = _rect(100, 100, 100, 40, 20)
    obb = SimpleNamespace(xyxyxyxy=_Tensor([corners]), conf=_Tensor([0.85]))
    result = SimpleNamespace(obb=obb, masks=None, boxes=None)
    images = []
    detector = YoloBoxDetector()
    detector._model = SimpleNamespace(predict=lambda image, **kwargs: images.append(image.copy()) or [result])
    image = np.full((200, 200, 3), 30, dtype=np.uint8)
    image[50:150, 50:150] = 45
    original = image.copy()

    plain = detector.detect(image)
    enhanced = detector.detect(image, enhance_lighting=True)

    np.testing.assert_array_equal(image, original)
    np.testing.assert_array_equal(images[0], original)
    assert images[1].shape == original.shape
    assert images[1].dtype == original.dtype
    assert not np.array_equal(images[1], original)
    np.testing.assert_array_equal(plain[0].corners, enhanced[0].corners)
    assert plain[0].angle == enhanced[0].angle


def test_obb_uses_full_frame_with_zone_without_adding_offset():
    corners = _rect(150, 135, 100, 40, 30)
    obb = SimpleNamespace(xyxyxyxy=_Tensor([corners]), conf=_Tensor([0.85]))
    detector = _detector_for(SimpleNamespace(obb=obb, masks=None, boxes=None))
    shapes = []

    def detect(work):
        shapes.append(work.shape)
        return detector.detect(work)

    app = SimpleNamespace(_detect_boxes=detect, use_yolo=SimpleNamespace(get=lambda: True), detector_used="yolo")
    zone = (50, 35, 200)

    boxes = TeachPendant._detect_in_zone(app, np.zeros((300, 300, 3), dtype=np.uint8), zone)

    assert len(boxes) == 1
    assert boxes[0].cx == pytest.approx(150, abs=0.01)
    assert boxes[0].cy == pytest.approx(135, abs=0.01)
    assert boxes[0].angle == pytest.approx(30, abs=0.01)
    assert _box_inside_zone(boxes[0], zone)
    assert shapes == [(300, 300, 3)]


def test_zone_keeps_touching_boxes_and_excludes_rotated_boxes_outside():
    zone = (100, 100, 100)
    inside = polygon_to_box(_rect(150, 150, 50, 20, 0))
    touching = polygon_to_box(_rect(80, 150, 40, 20, 0))
    partial = polygon_to_box(_rect(95, 150, 40, 20, 0))
    outside = polygon_to_box(_rect(84, 84, 50, 12, -45))
    app = SimpleNamespace(
        _detect_boxes=lambda work: [inside, touching, partial, outside],
        use_yolo=SimpleNamespace(get=lambda: True),
        detector_used="yolo",
    )

    boxes = TeachPendant._detect_in_zone(app, np.zeros((300, 300, 3), dtype=np.uint8), zone)

    assert boxes == [inside, touching, partial]
    assert not _box_inside_zone(touching, zone)
    assert not _box_inside_zone(partial, zone)
    assert not _box_intersects_zone(outside, zone)


@pytest.mark.parametrize("polygons, confidences", [
    (np.zeros((1, 4, 2)), []),
    (np.full((1, 4, 2), np.nan), [0.9]),
    (np.zeros((1, 4, 2)), [np.nan]),
])
def test_invalid_obb_raises_instead_of_reporting_empty(polygons, confidences):
    obb = SimpleNamespace(xyxyxyxy=_Tensor(polygons), conf=_Tensor(confidences))
    result = SimpleNamespace(obb=obb, masks=None, boxes=None)
    with pytest.raises(ValueError, match="OBB"):
        _detector_for(result).detect(np.zeros((10, 10, 3), dtype=np.uint8))


def test_segmentation_result_remains_supported():
    polygon = _rect(100, 100, 100, 40, 20)
    result = SimpleNamespace(
        obb=None, masks=SimpleNamespace(xy=[polygon]),
        boxes=SimpleNamespace(conf=_Tensor([0.7])),
    )
    boxes = _detector_for(result).detect(np.zeros((200, 200, 3), dtype=np.uint8))
    assert len(boxes) == 1
    assert boxes[0].angle == pytest.approx(20, abs=0.01)
    assert boxes[0].conf == pytest.approx(0.7)
