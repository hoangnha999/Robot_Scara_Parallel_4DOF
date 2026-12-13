from __future__ import annotations

import os
from pathlib import Path

# Thông số Astra Pro: đo 0.6–8 m, RGB 1280x720 @30fps, depth 640x480 @30fps.
DEPTH_MIN_MM = 600
DEPTH_MAX_MM = 8000
DEPTH_WIDTH = 640
DEPTH_HEIGHT = 480
RGB_WIDTH = 1280
RGB_HEIGHT = 720


def _open_rgb(cv2, index: int = 0):
    camera = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    if camera.isOpened():
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, RGB_WIDTH)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, RGB_HEIGHT)
    return camera


def list_rgb_cameras(max_index: int = 6, skip: tuple[int, ...] = ()) -> list[tuple[int, str]]:
    """Dò các camera OpenCV (DSHOW) chỉ số 0..max_index-1. Chỉ số trong skip (đang dùng) coi như có sẵn."""
    import cv2

    found = []
    for index in range(max_index):
        if index in skip:
            found.append((index, f"Camera {index} (đang dùng)"))
            continue
        camera = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        try:
            if not camera.isOpened():
                continue
            camera.set(cv2.CAP_PROP_FRAME_WIDTH, RGB_WIDTH)
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, RGB_HEIGHT)
            ok, frame = camera.read()
            if ok and frame is not None:
                found.append((index, f"Camera {index} ({frame.shape[1]}×{frame.shape[0]})"))
        finally:
            camera.release()
    return found


def _depth_frame_to_mm(depth_frame, openni2):
    """Convert supported OpenNI depth pixel formats to millimeters."""
    import numpy as np

    raw = np.array(depth_frame.get_buffer_as_uint16(), dtype=np.uint16).reshape(
        (depth_frame.height, depth_frame.width)
    )
    pixel_format = depth_frame.videoMode.pixelFormat
    if pixel_format == openni2.PIXEL_FORMAT_DEPTH_1_MM:
        return raw
    if pixel_format == openni2.PIXEL_FORMAT_DEPTH_100_UM:
        return raw.astype(np.float32) / 10
    raise RuntimeError(f"OpenNI depth pixel format không hỗ trợ: {pixel_format}")


class AstraCamera:
    """Astra RGB/depth reader; RGB fallback uses an available OpenCV camera."""

    def __init__(self) -> None:
        self._openni = None
        self._device = None
        self._depth = None
        self._opencv = None

    def open(self, rgb_index: int = 0, use_depth: bool = True) -> str:
        """Mở camera màu số rgb_index (OpenCV). use_depth: thêm luồng depth Astra qua OpenNI2."""
        import cv2
        import numpy as np

        if not use_depth:
            camera = _open_rgb(cv2, rgb_index)
            if not camera.isOpened():
                camera.release()
                raise RuntimeError(f"Không mở được camera số {rgb_index}.")
            self._opencv = camera
            return f"Camera {rgb_index} (OpenCV, không depth)"

        try:
            try:
                from openni import openni2
            except ImportError:
                import openni2
            sdk_paths = [
                os.environ.get("OPENNI2_REDIST"),
                r"C:\Program Files\OpenNI2\Redist",
                r"C:\Program Files (x86)\OpenNI2\Redist",
                str(Path(__file__).with_name("OpenNI2").joinpath("Redist")),
            ]
            for sdk_path in sdk_paths:
                if sdk_path and os.path.isdir(sdk_path):
                    openni2.initialize(sdk_path)
                    break
            else:
                openni2.initialize()

            device = openni2.Device.open_any()
            depth = device.create_depth_stream()
            depth.start()

            # OpenNI color stream does not deliver frames on Astra Pro here,
            # so color comes from the UVC camera via OpenCV (DSHOW avoids a crash with OpenNI).
            camera = _open_rgb(cv2, rgb_index)
            if not camera.isOpened():
                camera.release()
                raise RuntimeError("Khong mo duoc camera mau cua Astra.")

            self._openni = openni2
            self._device = device
            self._depth = depth
            self._opencv = camera
            return f"Astra/OpenNI2 (màu: camera {rgb_index})"
        except Exception as openni_error:
            camera = _open_rgb(cv2, rgb_index)
            if camera.isOpened():
                self._opencv = camera
                return f"OpenCV fallback (không có depth: {str(openni_error).splitlines()[0][:80]})"
            camera.release()
            raise RuntimeError(
                "Khong mo duoc Astra/OpenNI2 hoac camera OpenCV.\n"
                f"Chi tiet Astra: {openni_error}"
            )

    def read(self):
        import numpy as np

        opened, bgr = self._opencv.read()
        if not opened:
            raise RuntimeError("Camera ngat khi dang chay.")

        depth_mm = None
        if self._depth is not None:
            depth_frame = self._depth.read_frame()
            depth_mm = _depth_frame_to_mm(depth_frame, self._openni)
        return bgr, depth_mm

    def close(self) -> None:
        depth, opencv, openni = self._depth, self._opencv, self._openni
        self._depth = self._opencv = self._openni = self._device = None
        if depth is not None:
            try:
                depth.stop()
            except Exception:
                pass
        if opencv is not None:
            opencv.release()
        if openni is not None:
            try:
                openni.unload()
            except Exception:
                pass


def depth_at(depth, x: int, y: int, half: int = 5, min_mm: int = DEPTH_MIN_MM, max_mm: int = DEPTH_MAX_MM):
    """Median depth (mm) of a (2*half+1)^2 patch around pixel (x, y); None if no valid pixel.

    Zero pixels (no depth) and values outside [min_mm, max_mm] are ignored; the median
    suppresses speckle noise and edge pixels.
    """
    if depth is None:
        return None
    import numpy as np

    h, w = depth.shape[:2]
    x = min(w - 1, max(0, int(x)))
    y = min(h - 1, max(0, int(y)))
    patch = depth[max(0, y - half):y + half + 1, max(0, x - half):x + half + 1]
    valid = patch[(patch > 0) & (patch >= min_mm) & (patch <= max_mm)]
    if valid.size == 0:
        return None
    return float(np.median(valid))
