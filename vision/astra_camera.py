from __future__ import annotations

import faulthandler
import logging
import multiprocessing
import os
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

# Yêu cầu RGB 1280x720; độ phân giải và FPS thực tế phụ thuộc thiết bị.
DEPTH_MIN_MM = 600
DEPTH_MAX_MM = 8000
DEPTH_WIDTH = 640
DEPTH_HEIGHT = 480
RGB_WIDTH = 1280
RGB_HEIGHT = 720
DEPTH_START_TIMEOUT = 20
DEPTH_READ_TIMEOUT = 5
DEPTH_CLOSE_TIMEOUT = 3
DEPTH_LOG = Path(__file__).resolve().parent / "Log" / "depth_diagnostic.log"
MAX_DEPTH_BUFFER_BYTES = 64 * 1024 * 1024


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


class _DepthFrame(NamedTuple):
    width: int
    height: int
    stride: int
    units_per_mm: int
    data: bytes


def _copy_depth_frame(depth_frame, openni2) -> _DepthFrame:
    """Copy the SDK-owned buffer while its frame is still alive."""
    width, height = int(depth_frame.width), int(depth_frame.height)
    stride, size = int(depth_frame.stride), int(depth_frame.dataSize)
    pixel_format = depth_frame.videoMode.pixelFormat
    if pixel_format == openni2.PIXEL_FORMAT_DEPTH_1_MM:
        units_per_mm = 1
    elif pixel_format == openni2.PIXEL_FORMAT_DEPTH_100_UM:
        units_per_mm = 10
    else:
        raise RuntimeError(f"OpenNI depth pixel format không hỗ trợ: {pixel_format}")
    if (width <= 0 or height <= 0 or stride < width * 2 or stride % 2
            or size < stride * height or size > MAX_DEPTH_BUFFER_BYTES):
        raise RuntimeError("Kích thước hoặc stride của khung depth không hợp lệ.")
    buffer = memoryview(depth_frame.get_buffer_as_uint16()).cast("B")
    if buffer.nbytes < stride * height:
        raise RuntimeError("Bộ đệm khung depth ngắn hơn kích thước đã báo.")
    return _DepthFrame(width, height, stride, units_per_mm, bytes(buffer[:stride * height]))


def _depth_frame_to_mm(frame: _DepthFrame):
    """Decode a copied depth frame outside the OpenNI process."""
    import numpy as np

    if (frame.units_per_mm not in (1, 10) or frame.width <= 0 or frame.height <= 0
            or frame.stride < frame.width * 2 or frame.stride % 2
            or len(frame.data) != frame.stride * frame.height
            or len(frame.data) > MAX_DEPTH_BUFFER_BYTES):
        raise RuntimeError("Dữ liệu khung depth nhận được không hợp lệ.")
    raw = np.frombuffer(frame.data, dtype=np.uint16).reshape(
        frame.height, frame.stride // 2)[:, :frame.width].copy()
    if frame.units_per_mm == 1:
        return raw
    return raw.astype(np.float32) / 10


def _depth_log(stream, message: str) -> None:
    if stream is not None:
        stream.write(f"{datetime.now().isoformat(timespec='seconds')} {message}\n")


def _depth_worker(connection) -> None:
    openni2 = None
    depth = None
    error = None
    diagnostic = None
    diagnostic_warning = None
    handler_enabled = False
    try:
        try:
            DEPTH_LOG.parent.mkdir(parents=True, exist_ok=True)
            diagnostic = DEPTH_LOG.open("a", encoding="utf-8", buffering=1)
            faulthandler.enable(file=diagnostic, all_threads=True)
            handler_enabled = True
        except (OSError, RuntimeError) as exc:
            diagnostic_warning = f"Không bật được nhật ký lỗi depth: {exc}"
        _depth_log(diagnostic, f"Bắt đầu tiến trình depth (PID {os.getpid()}).")
        try:
            from openni import openni2 as binding
        except ImportError:
            import openni2 as binding
        sdk_paths = [
            os.environ.get("OPENNI2_REDIST"),
            r"C:\Program Files\OpenNI2\Redist",
            r"C:\Program Files (x86)\OpenNI2\Redist",
            str(Path(__file__).with_name("OpenNI2").joinpath("Redist")),
        ]
        for sdk_path in sdk_paths:
            if sdk_path and os.path.isdir(sdk_path):
                binding.initialize(sdk_path)
                break
        else:
            binding.initialize()
        openni2 = binding
        _depth_log(diagnostic, "Đã khởi tạo OpenNI; đang mở thiết bị.")
        device = openni2.Device.open_any()
        depth = device.create_depth_stream()
        if depth is None:
            raise RuntimeError("Thiết bị không có luồng depth.")
        depth.start()
        _depth_log(diagnostic, "Đã bật luồng depth; chờ đọc khung đầu tiên.")
        connection.send(("ready", diagnostic_warning))
        first_frame = True
        while True:
            try:
                command = connection.recv()
            except EOFError:
                break
            if command == "close":
                break
            if command != "read":
                raise RuntimeError(f"Lệnh depth không hợp lệ: {command}")
            if first_frame:
                _depth_log(diagnostic, "Đang đọc khung depth đầu tiên.")
            with depth.read_frame() as frame:
                if first_frame:
                    _depth_log(diagnostic, "Đã đọc khung depth; đang sao chép bộ đệm.")
                copied_frame = _copy_depth_frame(frame, openni2)
            if first_frame:
                _depth_log(diagnostic, "Đã sao chép và giải phóng khung depth đầu tiên.")
            connection.send(("frame", copied_frame))
            first_frame = False
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        _depth_log(diagnostic, f"Lỗi depth: {error}")
    finally:
        cleanup_errors = []
        if depth is not None:
            try:
                depth.stop()
            except Exception as exc:
                cleanup_errors.append(f"dừng depth: {exc}")
        if openni2 is not None:
            try:
                openni2.unload()
            except Exception as exc:
                cleanup_errors.append(f"đóng OpenNI2: {exc}")
        if cleanup_errors:
            error = "; ".join(filter(None, (error, *cleanup_errors)))
        try:
            connection.send(("error", error) if error else ("closed", None))
        except (BrokenPipeError, EOFError, OSError):
            pass
        connection.close()
        if handler_enabled:
            faulthandler.disable()
        if diagnostic is not None:
            diagnostic.close()


class _DepthProcess:
    """Run OpenNI in a separate process from OpenCV and the GUI."""

    def __init__(self) -> None:
        self._process = None
        self._connection = None
        self._terminal = False

    def start(self) -> None:
        context = multiprocessing.get_context("spawn")
        parent, child = context.Pipe()
        process = context.Process(target=_depth_worker, args=(child,), daemon=True)
        try:
            process.start()
        except Exception:
            parent.close()
            child.close()
            raise
        child.close()
        self._process, self._connection, self._terminal = process, parent, False
        try:
            warning = self._receive("ready", DEPTH_START_TIMEOUT)
            if warning:
                logging.getLogger("scara.camera").warning("%s", warning)
        except Exception as exc:
            try:
                self.close()
            except RuntimeError as cleanup_error:
                raise RuntimeError(f"{exc}; {cleanup_error}") from exc
            raise

    def _receive(self, expected: str, timeout: float):
        try:
            if not self._connection.poll(timeout):
                raise RuntimeError(f"OpenNI không phản hồi trong {timeout} giây.")
            kind, value = self._connection.recv()
        except (EOFError, OSError) as exc:
            self._terminal = True
            self._process.join(timeout=0.1)
            code = self._process.exitcode
            detail = f" (mã thoát {code:#x})" if code is not None else ""
            raise RuntimeError(f"Tiến trình OpenNI đã dừng{detail}.") from exc
        if kind == "error":
            self._terminal = True
            raise RuntimeError(f"OpenNI lỗi: {value}")
        if kind != expected:
            raise RuntimeError(f"Phản hồi OpenNI không hợp lệ: {kind}")
        return value

    def read(self):
        try:
            self._connection.send("read")
        except (BrokenPipeError, EOFError, OSError) as exc:
            raise RuntimeError("Không gửi được yêu cầu tới OpenNI.") from exc
        return _depth_frame_to_mm(self._receive("frame", DEPTH_READ_TIMEOUT))

    def close(self) -> None:
        process, connection = self._process, self._connection
        if process is None:
            return
        error = None
        try:
            if process.is_alive() and not self._terminal:
                try:
                    connection.send("close")
                    self._receive("closed", DEPTH_CLOSE_TIMEOUT)
                except (BrokenPipeError, EOFError, OSError, RuntimeError) as exc:
                    error = exc
            process.join(timeout=DEPTH_CLOSE_TIMEOUT)
            if process.is_alive():
                process.terminate()
                process.join(timeout=DEPTH_CLOSE_TIMEOUT)
                error = error or RuntimeError("OpenNI không dừng đúng thời hạn.")
            if process.is_alive():
                error = RuntimeError("Không thể dừng tiến trình OpenNI.")
            else:
                process.close()
        finally:
            connection.close()
            self._process = self._connection = None
        if error is not None:
            raise RuntimeError(f"Lỗi đóng OpenNI: {error}") from error


class AstraCamera:
    """Astra RGB/depth reader; RGB fallback uses an available OpenCV camera."""

    def __init__(self) -> None:
        self._depth = None
        self._opencv = None

    def open(self, rgb_index: int = 0, use_depth: bool = True) -> str:
        """Mở camera màu số rgb_index (OpenCV). use_depth: thêm luồng depth Astra qua OpenNI2."""
        import cv2

        if not use_depth:
            camera = _open_rgb(cv2, rgb_index)
            if not camera.isOpened():
                camera.release()
                raise RuntimeError(f"Không mở được camera số {rgb_index}.")
            self._opencv = camera
            return f"Camera {rgb_index} (OpenCV, không depth)"

        try:
            self._depth = _DepthProcess()
            self._depth.start()

            camera = _open_rgb(cv2, rgb_index)
            if not camera.isOpened():
                camera.release()
                raise RuntimeError("Khong mo duoc camera mau cua Astra.")

            self._opencv = camera
            return f"Astra/OpenNI2 (màu: camera {rgb_index})"
        except Exception as openni_error:
            try:
                self.close()
            except RuntimeError as cleanup_error:
                raise RuntimeError(
                    f"Khong the dong OpenNI2 sau loi: {openni_error}; {cleanup_error}"
                ) from cleanup_error
            camera = _open_rgb(cv2, rgb_index)
            if camera.isOpened():
                self._opencv = camera
                reason = str(openni_error).splitlines()
                return f"OpenCV fallback (không có depth: {(reason[0] if reason else type(openni_error).__name__)[:80]})"
            camera.release()
            raise RuntimeError(
                "Khong mo duoc Astra/OpenNI2 hoac camera OpenCV.\n"
                f"Chi tiet Astra: {openni_error}"
            )

    def read(self):
        opened, bgr = self._opencv.read()
        if not opened:
            raise RuntimeError("Camera ngat khi dang chay.")

        depth_mm = None
        if self._depth is not None:
            depth_mm = self._depth.read()
        return bgr, depth_mm

    def close(self) -> None:
        depth, opencv = self._depth, self._opencv
        self._depth = self._opencv = None
        errors = []
        if depth is not None:
            try:
                depth.close()
            except Exception as exc:
                errors.append(f"dừng depth: {exc}")
        if opencv is not None:
            try:
                opencv.release()
            except Exception as exc:
                errors.append(f"đóng camera màu: {exc}")
        if errors:
            raise RuntimeError("; ".join(errors))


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
