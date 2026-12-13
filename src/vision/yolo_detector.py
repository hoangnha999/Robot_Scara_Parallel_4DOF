"""Nhận diện hộp giấy bằng YOLO11 segment (models/best.pt), trả về cùng kiểu Box với box_detector."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .box_detector import MIN_AREA_PX, Box, long_side_angle

DEFAULT_MODEL = Path(__file__).resolve().parents[2] / "models" / "best.pt"
CONF = 0.4
IMGSZ = 640


def polygon_to_box(polygon: np.ndarray, conf: float | None = None) -> Box | None:
    """Đường viền mask -> hình chữ nhật xoay nhỏ nhất; angle là góc của cạnh dài so với trục x, trong [-90, 90)."""
    pts = np.asarray(polygon, dtype=np.float32).reshape(-1, 2)
    if len(pts) < 3 or cv2.contourArea(pts) < MIN_AREA_PX:
        return None
    (cx, cy), (w, h), angle = cv2.minAreaRect(pts)
    if w * h == 0:
        return None
    points = cv2.boxPoints(((cx, cy), (w, h), angle))
    return Box(cx, cy, w, h, long_side_angle(points), points.astype(np.int32), conf)


class YoloBoxDetector:
    def __init__(self, model_path: Path = DEFAULT_MODEL, conf: float = CONF, imgsz: int = IMGSZ) -> None:
        self.model_path = Path(model_path)
        self.conf = conf
        self.imgsz = imgsz
        self._model = None

    @property
    def available(self) -> bool:
        return self.model_path.is_file()

    def _load(self):
        if self._model is None:
            if not self.available:
                raise FileNotFoundError(f"Không thấy model YOLO: {self.model_path}")
            from ultralytics import YOLO

            self._model = YOLO(str(self.model_path))
        return self._model

    def detect(self, bgr: np.ndarray) -> list[Box]:
        """Trả về các hộp, sắp theo diện tích giảm dần. Tọa độ tính bằng pixel của ảnh đưa vào."""
        result = self._load().predict(bgr, imgsz=self.imgsz, conf=self.conf, verbose=False)[0]
        if result.masks is not None:
            polygons = result.masks.xy
        elif result.boxes is not None:
            polygons = [
                np.array([[x1, y1], [x2, y1], [x2, y2], [x1, y2]])
                for x1, y1, x2, y2 in result.boxes.xyxy.cpu().numpy()
            ]
        else:
            polygons = []
        confs = result.boxes.conf.cpu().numpy() if result.boxes is not None else []
        boxes = [b for b in (polygon_to_box(p, float(c)) for p, c in zip(polygons, confs)) if b is not None]
        boxes.sort(key=lambda b: b.w * b.h, reverse=True)
        return boxes
