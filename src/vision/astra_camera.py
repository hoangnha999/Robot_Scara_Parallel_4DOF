from __future__ import annotations

import os
from pathlib import Path


class AstraCamera:
    """Astra RGB/depth reader; RGB fallback uses an available OpenCV camera."""

    def __init__(self) -> None:
        self._openni = None
        self._device = None
        self._color = None
        self._depth = None
        self._opencv = None

    def open(self) -> str:
        import cv2
        import numpy as np

        try:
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
            color = device.create_color_stream()
            color.start()
            depth = None
            try:
                depth = device.create_depth_stream()
                depth.start()
            except Exception:
                depth = None

            self._openni = openni2
            self._device = device
            self._color = color
            self._depth = depth
            return "Astra/OpenNI2"
        except Exception as openni_error:
            camera = cv2.VideoCapture(0)
            if camera.isOpened():
                self._opencv = camera
                return "OpenCV fallback"
            camera.release()
            raise RuntimeError(
                "Khong mo duoc Astra/OpenNI2 hoac camera OpenCV.\n"
                f"Chi tiet Astra: {openni_error}"
            )

    def read(self):
        import cv2
        import numpy as np

        if self._color is not None:
            frame = self._color.read_frame()
            rgb = np.frombuffer(frame.get_buffer_as_uint8(), dtype=np.uint8)
            rgb = rgb.reshape((frame.height, frame.width, 3))
            bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)

            depth_mm = None
            if self._depth is not None:
                depth_frame = self._depth.read_frame()
                depth_mm = np.frombuffer(
                    depth_frame.get_buffer_as_uint16(), dtype=np.uint16
                ).reshape((depth_frame.height, depth_frame.width))
                depth_mm = cv2.resize(depth_mm, (bgr.shape[1], bgr.shape[0]))
            return bgr, depth_mm

        opened, bgr = self._opencv.read()
        if not opened:
            raise RuntimeError("Camera ngat khi dang chay.")
        return bgr, None

    def close(self) -> None:
        if self._depth is not None:
            try:
                self._depth.stop()
            except Exception:
                pass
        if self._color is not None:
            try:
                self._color.stop()
            except Exception:
                pass
        if self._opencv is not None:
            self._opencv.release()
        if self._openni is not None:
            try:
                self._openni.unload()
            except Exception:
                pass
