"""Ket noi S7-1200 bang python-snap7 va map DB cach tay.

DB phai tat Optimized block access. PLC phai bat PUT/GET.
DB dieu khien: PC chi ghi vung lenh (tu byte 36); toa do thuc do PLC ghi.
DB vision mac dinh: PC ghi X/Y/goc tai byte 0..11 va trigger tai DBX12.0.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass


AXES = ("X", "Y", "Z", "C", "J1", "J2", "J3", "J4")
AXIS_INDEX = {name: i + 1 for i, name in enumerate(AXES)}

# Vung PLC ghi
OFF_ACT = 0
OFF_STATUS = 32
ACT_BYTES = 34

# Vung PC ghi
OFF_CMD = 36
OFF_JOG_AXIS = 68
OFF_JOG_DIR = 70
OFF_STEP = 72
OFF_CMD_BITS = 76
OFF_MODE = 77
CMD_BYTES = 42  # 36..77

BIT_READY = 0
BIT_BUSY = 1
BIT_FAULT = 2
BIT_MANUAL = 3

BIT_MOVE = 0
BIT_JOG = 1
BIT_STOP = 2
BIT_HOME = 3

# Nut Start/Stop rieng (mac dinh DB10): byte 0 PC ghi, byte 1 PLC ghi
OFF_RUN_CMD = 0
BIT_START = 0
BIT_STOP_BTN = 1
OFF_RUN_STATUS = 1
BIT_RUNNING = 0
BIT_RUN_FAULT = 1


DB_STRUCT_NOTE = """\
DB khong toi uu (Optimized block access = OFF).
Bat PUT/GET: Device configuration -> Protection & Security
-> Connection mechanisms -> Permit access with PUT/GET communication.

STRUCT  // bat dau offset 0
  X, Y, Z, C : Real;          // 0, 4, 8, 12   mm / do
  J1, J2, J3, J4 : Real;      // 16, 20, 24, 28  do
  Status : Byte;              // 32
    // .0 san sang  .1 dang chay  .2 loi  .3 cho phep cach tay
  Pad1 : Byte;                // 33
  Pad2 : Word;                // 34  (canh REAL ve byte 36)
  CmdX, CmdY, CmdZ, CmdC : Real;      // 36..48
  CmdJ1, CmdJ2, CmdJ3, CmdJ4 : Real;  // 52..64
  JogAxis : Int;              // 68   1=X 2=Y 3=Z 4=C 5=J1 6=J2 7=J3 8=J4
  JogDir : Int;               // 70   -1 / 0 / +1
  Step : Real;                // 72
  Cmd : Byte;                 // 76
    // .0 chay toi lenh (xung)  .1 giu jog  .2 dung  .3 home
  Mode : Byte;                // 77  .0 = 1 khi phan mem dang cach tay
END_STRUCT

Rack 0, Slot 1, cong TCP 102. Ket noi kieu S7 Basic (OP).
"""


def _real(buf: bytearray | bytes, offset: int) -> float:
    return struct.unpack_from(">f", buf, offset)[0]


def _put_real(buf: bytearray, offset: int, value: float) -> None:
    struct.pack_into(">f", buf, offset, float(value))


def _put_int(buf: bytearray, offset: int, value: int) -> None:
    struct.pack_into(">h", buf, offset, int(value))


def _bit(buf: bytes, byte_index: int, bit: int) -> bool:
    return bool(buf[byte_index] & (1 << bit))


@dataclass(frozen=True)
class VisionDbConfig:
    db: int = 19
    x_offset: int = 0
    y_offset: int = 4
    angle_offset: int = 8
    trigger_byte: int = 12
    trigger_bit: int = 0
    conveyor_off_byte: int | None = None
    conveyor_off_bit: int | None = None

    def __post_init__(self) -> None:
        if isinstance(self.db, bool) or not isinstance(self.db, int) or not 1 <= self.db <= 65535:
            raise ValueError("Số DB vision phải là số nguyên từ 1 đến 65535.")
        offsets = (self.x_offset, self.y_offset, self.angle_offset)
        if any(isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 65532
               for offset in offsets):
            raise ValueError("Offset REAL phải là số nguyên từ 0 đến 65532.")
        if (isinstance(self.trigger_byte, bool) or not isinstance(self.trigger_byte, int)
                or not 0 <= self.trigger_byte <= 65535):
            raise ValueError("Byte trigger phải là số nguyên từ 0 đến 65535.")
        if (isinstance(self.trigger_bit, bool) or not isinstance(self.trigger_bit, int)
                or not 0 <= self.trigger_bit <= 7):
            raise ValueError("Bit trigger phải là số nguyên từ 0 đến 7.")
        if (self.conveyor_off_byte is None) != (self.conveyor_off_bit is None):
            raise ValueError("Cần nhập cả byte và bit cho tín hiệu off băng tải.")
        if self.conveyor_off_byte is not None:
            if (isinstance(self.conveyor_off_byte, bool) or not isinstance(self.conveyor_off_byte, int)
                    or not 0 <= self.conveyor_off_byte <= 65535):
                raise ValueError("Byte off băng tải phải là số nguyên từ 0 đến 65535.")
            if (isinstance(self.conveyor_off_bit, bool) or not isinstance(self.conveyor_off_bit, int)
                    or not 0 <= self.conveyor_off_bit <= 7):
                raise ValueError("Bit off băng tải phải là số nguyên từ 0 đến 7.")
        occupied = set()
        for offset in offsets:
            current = set(range(offset, offset + 4))
            if occupied & current:
                raise ValueError("Các offset REAL không được chồng lấn.")
            occupied.update(current)
        if self.trigger_byte in occupied:
            raise ValueError("Byte trigger không được chồng lấn với vùng REAL.")
        if self.conveyor_off_byte is not None:
            if self.conveyor_off_byte in occupied:
                raise ValueError("Byte off băng tải không được chồng lấn với vùng REAL.")
            if (self.conveyor_off_byte == self.trigger_byte
                    and self.conveyor_off_bit == self.trigger_bit):
                raise ValueError("Bit off băng tải phải khác bit trigger.")

    @property
    def real_offsets(self) -> tuple[int, int, int]:
        return self.x_offset, self.y_offset, self.angle_offset

    @property
    def has_conveyor_off(self) -> bool:
        return self.conveyor_off_byte is not None


DEFAULT_VISION_DB_CONFIG = VisionDbConfig()


@dataclass
class ActualPose:
    values: dict[str, float]
    ready: bool
    busy: bool
    fault: bool
    manual_ok: bool

    @classmethod
    def from_bytes(cls, data: bytes) -> "ActualPose":
        values = {
            name: _real(data, OFF_ACT + i * 4) for i, name in enumerate(AXES)
        }
        status = data[OFF_STATUS] if len(data) > OFF_STATUS else 0
        raw = bytes([status])
        return cls(
            values=values,
            ready=_bit(raw, 0, BIT_READY),
            busy=_bit(raw, 0, BIT_BUSY),
            fault=_bit(raw, 0, BIT_FAULT),
            manual_ok=_bit(raw, 0, BIT_MANUAL),
        )

    @classmethod
    def zeros(cls) -> "ActualPose":
        return cls(
            values={name: 0.0 for name in AXES},
            ready=False,
            busy=False,
            fault=False,
            manual_ok=False,
        )


def pack_command(
    pose: dict[str, float],
    jog_axis: int,
    jog_dir: int,
    step: float,
    *,
    move: bool = False,
    jog: bool = False,
    stop: bool = False,
    home: bool = False,
) -> bytearray:
    buf = bytearray(CMD_BYTES)
    for i, name in enumerate(AXES):
        _put_real(buf, i * 4, pose.get(name, 0.0))
    _put_int(buf, OFF_JOG_AXIS - OFF_CMD, jog_axis)
    _put_int(buf, OFF_JOG_DIR - OFF_CMD, jog_dir)
    _put_real(buf, OFF_STEP - OFF_CMD, step)
    bits = 0
    if move:
        bits |= 1 << BIT_MOVE
    if jog:
        bits |= 1 << BIT_JOG
    if stop:
        bits |= 1 << BIT_STOP
    if home:
        bits |= 1 << BIT_HOME
    buf[OFF_CMD_BITS - OFF_CMD] = bits
    buf[OFF_MODE - OFF_CMD] = 0x01  # dang cach tay
    return buf


class S7Robot:
    """Client Snap7. Moi loi ket noi nem RuntimeError tieng Viet."""

    def __init__(self) -> None:
        self._client = None
        self.ip = ""
        self.cpu_name = ""

    @property
    def connected(self) -> bool:
        if self._client is None:
            return False
        try:
            return bool(self._client.get_connected())
        except Exception:
            return False

    def connect(self, ip: str, rack: int, slot: int) -> str:
        try:
            import snap7
        except ImportError as exc:
            raise RuntimeError(
                "Chua cai python-snap7. Chay: "
                "py -m pip install python-snap7"
            ) from exc

        self.disconnect()
        client = snap7.Client()
        try:
            client.set_connection_type(3)  # S7 Basic, dung cho S7-1200
        except Exception:
            pass
        try:
            client.connect(ip, rack, slot)
        except Exception as exc:
            raise RuntimeError(f"Khong ket noi duoc {ip}: {exc}") from exc
        if not client.get_connected():
            raise RuntimeError(f"Snap7 khong vao duoc CPU {ip} (rack {rack}, slot {slot}).")

        name = ip
        try:
            info = client.get_cpu_info()
            raw = getattr(info, "ModuleTypeName", b"")
            if isinstance(raw, bytes):
                name = raw.decode("ascii", errors="ignore").strip("\x00 ").strip() or ip
            elif raw:
                name = str(raw).strip() or ip
        except Exception:
            name = ip

        self._client = client
        self.ip = ip
        self.cpu_name = name
        return name

    def disconnect(self) -> None:
        client = self._client
        self._client = None
        self.cpu_name = ""
        if client is None:
            return
        try:
            client.disconnect()
        except Exception:
            pass
        try:
            client.destroy()
        except Exception:
            pass

    def read_actual(self, db: int) -> ActualPose:
        client = self._require()
        try:
            data = client.db_read(db, OFF_ACT, ACT_BYTES)
        except Exception as exc:
            raise RuntimeError(f"Khong doc duoc DB{db}: {exc}") from exc
        return ActualPose.from_bytes(bytes(data))

    def write_command(self, db: int, payload: bytearray) -> None:
        client = self._require()
        try:
            client.db_write(db, OFF_CMD, payload)
        except Exception as exc:
            raise RuntimeError(f"Khong ghi duoc DB{db}: {exc}") from exc

    def write_vision_pose(
        self, x: float, y: float, angle: float,
        config: VisionDbConfig = DEFAULT_VISION_DB_CONFIG,
    ) -> None:
        values = (x, y, angle)
        if not all(math.isfinite(value) for value in values) or not -180 <= angle <= 180:
            raise ValueError("Tọa độ hoặc góc lệch không hợp lệ.")
        try:
            payloads = tuple(struct.pack(">f", value) for value in values)
        except (OverflowError, struct.error) as exc:
            raise ValueError("Giá trị vượt phạm vi REAL của PLC.") from exc
        client = self._require()
        for offset, payload in zip(config.real_offsets, payloads):
            try:
                client.db_write(config.db, offset, payload)
            except Exception as exc:
                raise RuntimeError(f"Không ghi được DB{config.db}.DBD{offset}: {exc}") from exc

    def read_vision_trigger(self, config: VisionDbConfig = DEFAULT_VISION_DB_CONFIG) -> bool:
        return self._read_db_bit(config.db, config.trigger_byte, config.trigger_bit)

    def set_vision_trigger(
        self, value: bool, config: VisionDbConfig = DEFAULT_VISION_DB_CONFIG,
    ) -> None:
        self._set_db_bit(config.db, config.trigger_byte, config.trigger_bit, value)

    def read_conveyor_off(self, config: VisionDbConfig) -> bool:
        byte, bit = self._conveyor_off_address(config)
        return self._read_db_bit(config.db, byte, bit)

    def set_conveyor_off(self, value: bool, config: VisionDbConfig) -> None:
        byte, bit = self._conveyor_off_address(config)
        self._set_db_bit(config.db, byte, bit, value)

    @staticmethod
    def _conveyor_off_address(config: VisionDbConfig) -> tuple[int, int]:
        byte = config.conveyor_off_byte
        bit = config.conveyor_off_bit
        if byte is None or bit is None:
            raise ValueError("Chưa cấu hình địa chỉ bit off băng tải.")
        return byte, bit

    def _read_db_bit(self, db: int, byte: int, bit: int) -> bool:
        client = self._require()
        try:
            data = client.db_read(db, byte, 1)
            return bool(data[0] & (1 << bit))
        except Exception as exc:
            raise RuntimeError(f"Không đọc được DB{db}.DBX{byte}.{bit}: {exc}") from exc

    def _set_db_bit(self, db: int, byte: int, bit: int, value: bool) -> None:
        client = self._require()
        try:
            data = bytearray(client.db_read(db, byte, 1))
            mask = 1 << bit
            data[0] = (data[0] | mask) if value else (data[0] & ~mask & 0xFF)
            client.db_write(db, byte, data)
        except Exception as exc:
            raise RuntimeError(f"Không ghi được DB{db}.DBX{byte}.{bit}: {exc}") from exc

    def set_run_button(self, db: int, bit: int, value: bool) -> None:
        """Ghi bit Start/Stop (DBX0.0 / DBX0.1). Byte 0 chi PC ghi nen ghi ca byte."""
        client = self._require()
        try:
            current = bytearray(client.db_read(db, OFF_RUN_CMD, 1))
            if value:
                current[0] |= 1 << bit
            else:
                current[0] &= ~(1 << bit) & 0xFF
            client.db_write(db, OFF_RUN_CMD, current)
        except Exception as exc:
            raise RuntimeError(f"Khong ghi duoc DB{db}.DBX{OFF_RUN_CMD}.{bit}: {exc}") from exc

    def read_run_status(self, db: int) -> tuple[bool, bool]:
        """Doc (running, fault) tu DBX1.0 / DBX1.1 do PLC ghi."""
        client = self._require()
        try:
            data = client.db_read(db, OFF_RUN_STATUS, 1)
        except Exception as exc:
            raise RuntimeError(f"Khong doc duoc DB{db}: {exc}") from exc
        return _bit(data, 0, BIT_RUNNING), _bit(data, 0, BIT_RUN_FAULT)

    def _require(self):
        if not self.connected or self._client is None:
            raise RuntimeError("Chua ket noi PLC.")
        return self._client
