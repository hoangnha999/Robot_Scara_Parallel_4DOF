"""Phát hiện hộp hình chữ nhật bằng xử lý ảnh truyền thống (không cần depth)."""
from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

MIN_AREA_PX = 400
MAX_AREA_FRACTION = 0.5
MIN_RECT_FILL = 0.80
MAX_CORNERS = 6
# FOV dọc của camera màu Astra Pro theo ProE. Khung được cắt 4:3 và resize đều hai chiều (pixel vuông),
# FOV dọc không đổi khi cắt/resize nên dùng được cho mọi kích thước khung.
VFOV_DEG = 49.5


@dataclass
class Box:
    cx: float
    cy: float
    w: float
    h: float
    angle: float
    corners: np.ndarray
    conf: float | None = None  # độ tin cậy (chỉ có khi nhận diện bằng YOLO)


def long_side_angle(corners: np.ndarray) -> float:
    """Góc (độ) của cạnh dài hình chữ nhật so với trục x của ảnh, trong [-90, 90).

    Trục y của ảnh hướng xuống nên góc âm là cạnh dài chếch lên trên, dương là chếch xuống dưới.
    Cạnh dài là một đường thẳng không có chiều nên góc lấy modulo 180°.
    """
    pts = np.asarray(corners, dtype=float).reshape(4, 2)
    edges = [pts[1] - pts[0], pts[2] - pts[1]]
    dx, dy = max(edges, key=lambda e: math.hypot(*e))
    return ((math.degrees(math.atan2(dy, dx)) + 90.0) % 180.0) - 90.0


def _foreground_mask(gray: np.ndarray) -> np.ndarray:
    _, normal = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    _, inverted = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    # Vật thường chiếm phần nhỏ khung hình, nên chọn mặt nạ có ít điểm trắng hơn.
    mask = normal if np.count_nonzero(normal) <= np.count_nonzero(inverted) else inverted
    kernel = np.ones((5, 5), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)


def detect_boxes(bgr: np.ndarray) -> list[Box]:
    """Trả về các hộp, sắp theo diện tích giảm dần. Tọa độ tính bằng pixel."""
    gray = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    contours, _ = cv2.findContours(_foreground_mask(gray), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    max_area = MAX_AREA_FRACTION * bgr.shape[0] * bgr.shape[1]
    boxes: list[Box] = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if not MIN_AREA_PX <= area <= max_area:
            continue
        (cx, cy), (w, h), angle = cv2.minAreaRect(contour)
        if w * h == 0 or area / (w * h) < MIN_RECT_FILL:
            continue
        approx = cv2.approxPolyDP(contour, 0.03 * cv2.arcLength(contour, True), True)
        if len(approx) > MAX_CORNERS:
            continue
        points = cv2.boxPoints(((cx, cy), (w, h), angle))
        boxes.append(Box(cx, cy, w, h, long_side_angle(points), points.astype(np.int32)))
    boxes.sort(key=lambda b: b.w * b.h, reverse=True)
    return boxes


def _focal_px(frame_w: int, frame_h: int) -> tuple[float, float]:
    f = (frame_h / 2) / math.tan(math.radians(VFOV_DEG) / 2)
    return f, f


def pixel_to_mm(px: float, py: float, z_mm: float, frame_w: int, frame_h: int) -> tuple[float, float]:
    """Đổi pixel sang mm trong hệ camera (gốc tại tâm khung), với mặt phẳng cách camera z_mm."""
    fx, fy = _focal_px(frame_w, frame_h)
    return (px - frame_w / 2) * z_mm / fx, (py - frame_h / 2) * z_mm / fy


def side_lengths_mm(corners: np.ndarray, z_mm: float, frame_w: int, frame_h: int) -> tuple[float, float]:
    """Độ dài hai cạnh (mm), trả về (cạnh dài, cạnh ngắn), tính từ 4 đỉnh."""
    fx, fy = _focal_px(frame_w, frame_h)
    pts = corners.astype(float)
    sides = []
    for i in range(2):
        dx, dy = pts[i + 1] - pts[i]
        sides.append(math.hypot(dx * z_mm / fx, dy * z_mm / fy))
    return max(sides), min(sides)
