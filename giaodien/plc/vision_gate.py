"""Gate one vision measurement per object before triggering the PLC."""
from __future__ import annotations

import math


class VisionGate:
    MAX_SENDS = 20
    EMPTY_SECONDS = 1.0
    MAX_FRAME_GAP = 1.0
    MAX_DISTANCE_MM = 20.0
    MAX_ANGLE_DEG = 10.0
    REQUIRED_STABLE_SAMPLES = 5
    PROCESSING_TIMEOUT_SECONDS = 5.0

    def __init__(self) -> None:
        self.count = 0
        self.armed = False
        self.state = "off"
        self.status = "Chưa bật gửi DB19"
        self._last_frame = None
        self._empty_since = None
        self._capture_started = None
        self._samples = []
        self._processed = False

    def arm(self) -> None:
        if self.count >= self.MAX_SENDS:
            raise ValueError("Đã xử lý đủ 20 Fomex, cần xác nhận đặt lại.")
        self.armed = True
        self.state = "wait_empty"
        self.status = "Chờ vùng trống liên tục 1 giây."
        self._last_frame = None
        self._empty_since = None
        self._capture_started = None
        self._samples.clear()
        self._processed = False

    def stop(self, reason: str) -> None:
        self.armed = False
        self.state = "off"
        self.status = reason
        self._samples.clear()
        self._empty_since = None
        self._capture_started = None
        self._last_frame = None
        self._processed = False

    def reset_count(self) -> None:
        if self.armed:
            raise ValueError("Dừng gửi trước khi đặt lại bộ đếm.")
        self.count = 0
        self.status = "Đã đặt lại bộ đếm; cần bật gửi lại."

    def begin_capture(self, now: float) -> None:
        if not self.armed or self.state != "wait_object":
            raise ValueError("Chưa sẵn sàng nhận vật để đọc dữ liệu.")
        self.state = "capturing"
        self._capture_started = now
        self._samples.clear()
        self._processed = False
        self.status = f"Đang lấy dữ liệu ổn định: 0/{self.REQUIRED_STABLE_SAMPLES}."

    @property
    def stable_sample_count(self) -> int:
        return len(self._samples)

    def observe(self, now: float, occupied: bool, sample: tuple[float, float, float] | None) -> bool:
        if not self.armed:
            return False
        if self._last_frame is not None and (
                now < self._last_frame or now - self._last_frame > self.MAX_FRAME_GAP):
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
                self.status = "Chờ một tấm nằm gọn trong vùng."
            return False

        if self.state != "capturing":
            return False
        if self._processed:
            return False
        if (self._capture_started is None
                or now - self._capture_started > self.PROCESSING_TIMEOUT_SECONDS):
            self.status = "Hết thời gian lấy dữ liệu."
            return False
        if not occupied or sample is None:
            self._samples.clear()
            self.status = "Đang chờ tọa độ và góc hợp lệ."
            return False
        if not all(math.isfinite(value) for value in sample) or not -180 <= sample[2] <= 180:
            self._samples.clear()
            self.status = "Tọa độ hoặc góc không hợp lệ; không gửi."
            return False

        if self._samples and not self._matches_stable_sample(sample, self._samples[0][1]):
            self._samples.clear()
        self._samples.append((now, sample))
        self.status = (
            f"Đang lấy dữ liệu ổn định: "
            f"{min(len(self._samples), self.REQUIRED_STABLE_SAMPLES)}/{self.REQUIRED_STABLE_SAMPLES}."
        )
        return len(self._samples) >= self.REQUIRED_STABLE_SAMPLES

    def stable_average(self) -> tuple[float, float, float]:
        if self.state != "capturing" or len(self._samples) < self.REQUIRED_STABLE_SAMPLES:
            raise ValueError("Chưa có đủ 5 mẫu ổn định.")
        samples = [sample for _, sample in self._samples[-self.REQUIRED_STABLE_SAMPLES:]]
        x = sum(sample[0] for sample in samples) / len(samples)
        y = sum(sample[1] for sample in samples) / len(samples)
        sine = sum(math.sin(math.radians(sample[2])) for sample in samples)
        cosine = sum(math.cos(math.radians(sample[2])) for sample in samples)
        angle = math.degrees(math.atan2(sine, cosine))
        return x, y, angle

    @classmethod
    def _matches_stable_sample(
        cls, sample: tuple[float, float, float], reference: tuple[float, float, float],
    ) -> bool:
        angle_delta = (sample[2] - reference[2] + 180.0) % 360.0 - 180.0
        return (
            math.hypot(sample[0] - reference[0], sample[1] - reference[1]) <= cls.MAX_DISTANCE_MM
            and abs(angle_delta) <= cls.MAX_ANGLE_DEG
        )

    def mark_processed(self) -> None:
        if (not self.armed or self.state != "capturing"
                or len(self._samples) < self.REQUIRED_STABLE_SAMPLES or self._processed):
            raise ValueError("Chưa có đủ 5 dữ liệu ổn định để ghi nhận xử lý.")
        self.count += 1
        self._processed = True
        self.status = f"Đã dừng băng tải và lấy đủ thông số: {self.count}/{self.MAX_SENDS}."

    def mark_sent(self) -> None:
        if not self.armed or self.state != "capturing" or not self._processed:
            raise ValueError("Chưa ghi nhận Fomex đã lấy đủ thông số.")
        self._samples.clear()
        self._capture_started = None
        if self.count >= self.MAX_SENDS:
            self.stop("Đã xử lý đủ 20 Fomex; kiểm tra PLC và đặt lại thủ công.")
        else:
            self.state = "wait_leave"
            self._empty_since = None
            self._processed = False
            self.status = "Đã gửi PLC; chờ vùng trống liên tục 1 giây."
