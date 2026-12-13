"""Gate one vision measurement per object before triggering the PLC."""
from __future__ import annotations

import math


class VisionGate:
    MAX_SENDS = 20
    STABLE_SECONDS = 10.0
    EMPTY_SECONDS = 1.0
    MAX_FRAME_GAP = 1.0
    MAX_DISTANCE_MM = 20.0
    MAX_ANGLE_DEG = 10.0

    def __init__(self) -> None:
        self.count = 0
        self.armed = False
        self.state = "off"
        self.status = "Chưa bật gửi DB19"
        self._last_frame = None
        self._empty_since = None
        self._samples = []

    def arm(self) -> None:
        if self.count >= self.MAX_SENDS:
            raise ValueError("Đã đủ 20 lần gửi, cần xác nhận đặt lại.")
        self.armed = True
        self.state = "wait_empty"
        self.status = "Chờ vùng trống liên tục 1 giây."
        self._last_frame = None
        self._empty_since = None
        self._samples.clear()

    def stop(self, reason: str) -> None:
        self.armed = False
        self.state = "off"
        self.status = reason
        self._samples.clear()
        self._empty_since = None
        self._last_frame = None

    def reset_count(self) -> None:
        if self.armed:
            raise ValueError("Dừng gửi trước khi đặt lại bộ đếm.")
        self.count = 0
        self.status = "Đã đặt lại bộ đếm; cần bật gửi lại."

    def observe(self, now: float, occupied: bool, sample: tuple[float, float, float] | None) -> bool:
        if not self.armed:
            return False
        if self._last_frame is not None and (now < self._last_frame or now - self._last_frame > self.MAX_FRAME_GAP):
            self._empty_since = None
            self._samples.clear()
        self._last_frame = now

        if self.state in ("wait_empty", "wait_leave"):
            if occupied:
                self._empty_since = None
                self.status = "Chờ vùng trống liên tục 1 giây."
                return False
            if self._empty_since is None:
                self._empty_since = now
            if now - self._empty_since >= self.EMPTY_SECONDS:
                self.state = "wait_object"
                self._empty_since = None
                self.status = "Chờ một hộp nằm gọn trong vùng."
            return False

        if not occupied or sample is None:
            self._samples.clear()
            self.status = "Chờ một hộp nằm gọn trong vùng và tọa độ hợp lệ."
            return False
        if not all(math.isfinite(value) for value in sample) or not -180 <= sample[2] <= 180:
            self._samples.clear()
            self.status = "Tọa độ hoặc góc không hợp lệ; không gửi."
            return False
        if any(math.hypot(sample[0] - x, sample[1] - y) > self.MAX_DISTANCE_MM
               or abs(sample[2] - angle) > self.MAX_ANGLE_DEG for _, (x, y, angle) in self._samples):
            self._samples.clear()
        self._samples.append((now, sample))
        elapsed = now - self._samples[0][0]
        self.status = f"Đang theo dõi ổn định: {min(elapsed, self.STABLE_SECONDS):.1f}/{self.STABLE_SECONDS:.0f} giây."
        return elapsed >= self.STABLE_SECONDS

    def mark_attempt(self) -> None:
        if (not self.armed or not self._samples
                or self._samples[-1][0] - self._samples[0][0] < self.STABLE_SECONDS):
            raise ValueError("Chưa có dữ liệu ổn định để gửi.")
        self.count += 1
        self._samples.clear()
        if self.count >= self.MAX_SENDS:
            self.stop("Đã đủ 20 lần gửi; kiểm tra PLC và đặt lại thủ công.")
        else:
            self.state = "wait_leave"
            self._empty_since = None
            self.status = "Đã gửi; chờ vùng trống liên tục 1 giây."
