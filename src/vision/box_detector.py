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
# FOV màu của Astra Pro theo ProE. Resize khung giữ nguyên FOV nên dùng được cho mọi kích thước khung.
HFOV_DEG = 60.0
VFOV_DEG = 49.5


@dataclass
class Box:
    cx: float
    cy: float
    w: float
    h: float
    angle: float
    corners: np.ndarray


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
        corners = cv2.boxPoints(((cx, cy), (w, h), angle)).astype(np.int32)
        # Hộp chữ nhật đối xứng qua 90°, đưa góc về [-45, 45) để xoay ít nhất.
        reported = ((angle + 45.0) % 90.0) - 45.0
        boxes.append(Box(cx, cy, w, h, reported, corners))
    boxes.sort(key=lambda b: b.w * b.h, reverse=True)
    return boxes


def _focal_px(frame_w: int, frame_h: int) -> tuple[float, float]:
    fx = (frame_w / 2) / math.tan(math.radians(HFOV_DEG) / 2)
    fy = (frame_h / 2) / math.tan(math.radians(VFOV_DEG) / 2)
    return fx, fy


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
