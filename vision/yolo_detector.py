"""Nhận diện vật bằng YOLO, trả về cùng kiểu Box với box_detector."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .box_detector import MIN_AREA_PX, Box, long_side_angle

DEFAULT_MODEL = Path(__file__).resolve().parent / "models" / "best.pt"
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
        self._clahe = None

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

    def detect(self, bgr: np.ndarray, enhance_lighting: bool = False) -> list[Box]:
        """Trả về các hộp, sắp theo diện tích giảm dần. Tọa độ tính bằng pixel của ảnh đưa vào."""
        image = bgr
        if enhance_lighting:
            if self._clahe is None:
                self._clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
            lab[:, :, 0] = self._clahe.apply(lab[:, :, 0])
            image = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
        result = self._load().predict(image, imgsz=self.imgsz, conf=self.conf, verbose=False)[0]
        if result.obb is not None:
            polygons = result.obb.xyxyxyxy.cpu().numpy()
            confs = result.obb.conf.cpu().numpy()
            if (polygons.shape != (len(confs), 4, 2)
                    or not np.isfinite(polygons).all() or not np.isfinite(confs).all()):
                raise ValueError("Kết quả YOLO OBB không hợp lệ.")
        elif result.masks is not None:
            polygons = result.masks.xy
            confs = result.boxes.conf.cpu().numpy() if result.boxes is not None else []
        elif result.boxes is not None:
            polygons = [
                np.array([[x1, y1], [x2, y1], [x2, y2], [x1, y2]])
                for x1, y1, x2, y2 in result.boxes.xyxy.cpu().numpy()
            ]
            confs = result.boxes.conf.cpu().numpy()
        else:
            polygons = []
            confs = []
        boxes = [b for b in (polygon_to_box(p, float(c)) for p, c in zip(polygons, confs)) if b is not None]
        boxes.sort(key=lambda b: b.w * b.h, reverse=True)
        return boxes
