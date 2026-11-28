# 📁 Cấu Trúc Dự Án Chi Tiết

## Giới Thiệu

Dự án Robot SCARA Parallel 4DOF được tái cấu trúc theo **best practices** Python:
- **Modular**: Mỗi phần chức năng riêng trong folder
- **Scalable**: Dễ mở rộng chức năng mới
- **Maintainable**: Code dễ bảo trì và tìm lỗi
- **Professional**: Chuẩn production-ready

---

## 📊 Cây Cấu Trúc

```
Robot_Scara_Parallel_4DOF/
│
├── 📂 src/                       ⭐ CODE CHÍNH
│   ├── __init__.py              # Package root
│   │
│   ├── 📂 gui/                  # Giao diện TKinter
│   │   ├── __init__.py
│   │   └── main_window.py       # Main app class (827 dòng)
│   │
│   ├── 📂 plc/                  # Điều khiển S7-1200
│   │   ├── __init__.py
│   │   └── s7_controller.py     # S7Robot class + DB structs
│   │
│   ├── 📂 vision/               # Xử lý ảnh & Camera
│   │   ├── __init__.py
│   │   ├── astra_camera.py      # AstraCamera class (RGB+Depth)
│   │   ├── camera_demo.py       # Script demo camera riêng
│   │   ├── box_detector.py      # 🆕 TODO: Detect boxes
│   │   └── calibration.py       # 🆕 TODO: Camera calib
│   │
│   └── 📂 utils/                # Tiện ích chung
│       ├── __init__.py
│       ├── geometry.py          # 🆕 TODO: Math helpers
│       └── config.py            # 🆕 TODO: Config loader
│
├── 📂 config/                   ⭐ FILE CẤU HÌNH
│   ├── learned_points.json      # Điểm đã học (tự động tạo)
│   ├── camera_calib.json        # Hiệu chuẩn camera (tự động tạo)
│   ├── learned_points.example.json
│   └── camera_calib.example.json
│
├── 📂 giao_dien/                ⚠️ CŨ (Lưu trữ, không sử dụng)
│   ├── cach_tay.py             # Copied to src/gui/main_window.py
│   ├── plc_s7.py               # Copied to src/plc/s7_controller.py
│   └── requirements.txt
│
├── 📂 vision/                   ⚠️ CŨ (Lưu trữ, không sử dụng)
│   ├── astra_camera.py         # Copied to src/vision/astra_camera.py
│   ├── main.py                 # Copied to src/vision/camera_demo.py
│   └── requirements.txt
│
├── 📄 run.py                    ⭐ ENTRY POINT
│   └── Entry point chính cho ứng dụng
│
├── 📄 requirements.txt          ⭐ DEPENDENCIES
│   └── Tất cả packages cần thiết
│
├── 📄 setup.py                  ⭐ PACKAGING
│   └── Cấu hình PyPI package
│
├── 📄 README.md                 ⭐ HƯỚNG DẪN
│   └── Tài liệu chính (tiếng Việt)
│
├── 📄 STRUCTURE.md              ⭐ TÀI LIỆU NÀY
│   └── Giải thích chi tiết cấu trúc
│
└── 📄 .gitignore                ⭐ GIT CONFIG
    └── Ignore __pycache__, .venv, etc.
```

---

## 🎯 Mô Tả Từng Phần

### `src/` - Code Chính

**Quy tắc import**:
```python
# ✅ ĐÚNG
from src.gui import MainWindow
from src.plc import S7Robot
from src.vision import AstraCamera

# ❌ SAI (cũ)
from giao_dien.cach_tay import ...
from giao_dien.plc_s7 import ...
```

**Chạy từ root directory**:
```bash
cd Robot_Scara_Parallel_4DOF
python run.py              # Chạy main app
python -m src.vision.camera_demo  # Chạy camera demo
```

---

### `src/gui/main_window.py`

**Chức năng**:
- Giao diện TKinter chính
- Hiển thị tọa độ real-time (X, Y, Z, C, J1, J2, J3, J4)
- JOG từng trục (di chuyển từ từ)
- Học/lưu điểm
- Hiển thị ảnh camera live

**Import config từ parent**:
```python
CONFIG_DIR = Path(__file__).parent.parent.parent / "config"
POINTS_PATH = CONFIG_DIR / "learned_points.json"
CALIB_PATH = CONFIG_DIR / "camera_calib.json"
```

---

### `src/plc/s7_controller.py`

**Chức năng**:
- Kết nối S7-1200 qua python-snap7
- Đọc/ghi DB (tọa độ, trạng thái, lệnh)
- Lớp `S7Robot`: 
  - `__init__(host, rack, slot)` - Kết nối
  - `read_pose()` → `ActualPose` namedtuple
  - `write_command(cmd)` - Gửi lệnh
  - `jog(axis, direction, speed)` - JOG trục

**Yêu cầu PLC**:
```
⚠️ DB phải: Optimized block access = OFF
⚠️ Bật PUT/GET trong Security settings
```

---

### `src/vision/`

#### `astra_camera.py` - Driver Camera
- Mở Astra Pro (OpenNI2 SDK)
- Fallback: OpenCV webcam
- Trả về: (frame RGB, depth map)

```python
camera = AstraCamera()
backend = camera.open()  # "Astra/OpenNI2" hoặc "OpenCV"
frame, depth = camera.read()
camera.close()
```

#### `camera_demo.py` - Script Demo
- Chạy độc lập: `python -m src.vision.camera_demo`
- Hiển thị RGB stream + Depth map
- Nhấn 'q' hoặc ESC để thoát

#### `box_detector.py` (TODO) 🆕
- Nhân dạng hộp chữ nhật trên băng tải
- Các hàm:
  - `find_boxes(frame)` → List[Box]
  - `draw_boxes(frame, boxes)` → annotated frame

#### `calibration.py` (TODO) 🆕
- Hiệu chuẩn camera với checkerboard
- Lưu intrinsic matrix + distortion vào config

---

### `src/utils/` - Tiện Ích

#### `geometry.py` (TODO) 🆕
- Toán học hình học:
  - `pixel_to_world(px, py)` - Chuyển pixel → world coordinates
  - `world_to_pixel(x, y)` - Chuyển world → pixel
  - Rotation matrices, quaternions

#### `config.py` (TODO) 🆕
- Load/save JSON config
- Default values cho camera, PLC

---

### `config/` - File Cấu Hình

**Tự động tạo lần đầu chạy**:
```
config/
├── learned_points.json        # [{name: "P1", X: 100, Y: 200, ...}, ...]
└── camera_calib.json          # {camera_matrix: [...], distortion: [...]}
```

**Không commit vào git** (`.gitignore` exclude *.json):
```
*.json
!*.example.json  # Lưu mẫu
```

---

### `giao_dien/` & `vision/` - Cũ (Legacy)

⚠️ **KHÔNG SỬ DỤNG NỮA!** Chỉ giữ để backup.

**Nội dung đã copy sang**:
- `giao_dien/cach_tay.py` → `src/gui/main_window.py`
- `giao_dien/plc_s7.py` → `src/plc/s7_controller.py`
- `vision/astra_camera.py` → `src/vision/astra_camera.py`
- `vision/main.py` → `src/vision/camera_demo.py`

**Có thể xoá sau khi chắc chắn hoạt động**:
```bash
rm -rf giao_dien/ vision/
```

---

## 🚀 Cách Chạy

### Setup Ban Đầu

```bash
# 1. Clone repo
git clone https://github.com/hoangnha999/Robot_Scara_Parallel_4DOF.git
cd Robot_Scara_Parallel_4DOF

# 2. Tạo virtual env
python -m venv venv
source venv/bin/activate  # Linux/Mac
# hoặc
venv\Scripts\activate      # Windows

# 3. Install dependencies
pip install -r requirements.txt

# 4. Chạy app
python run.py
```

### Chạy Các Demo

```bash
# Camera demo
python -m src.vision.camera_demo

# (Future) Box detection
python -m src.vision.box_detector
```

---

## 📦 Dependencies

**requirements.txt**:
```
python-snap7>=1.3        # PLC communication
opencv-python>=4.8      # Computer vision
numpy>=1.24             # Numerical computing
Pillow>=10              # Image processing
scikit-image>=0.21      # Advanced image processing
```

---

## 🔄 Development Workflow

### Thêm Module Mới

1. **Tạo file trong `src/`**:
   ```bash
   touch src/feature/my_module.py
   ```

2. **Cập nhật `src/feature/__init__.py`**:
   ```python
   from .my_module import MyClass
   __all__ = ["MyClass"]
   ```

3. **Import từ khác**:
   ```python
   from src.feature import MyClass
   ```

### Edit Import từ Cũ → Mới

```python
# ❌ Cũ
from giao_dien.plc_s7 import S7Robot

# ✅ Mới
from src.plc import S7Robot
```

---

## 🧪 Testing (Future)

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run tests
pytest

# Type checking
mypy src/

# Format code
black src/

# Lint
flake8 src/
```

---

## 📝 Checklist Restructure

- [x] Tạo cấu trúc `src/` modular
- [x] Copy files vào `src/gui`, `src/plc`, `src/vision`
- [x] Fix imports để tương đối
- [x] Tạo `__init__.py` cho packages
- [x] Tạo `run.py` entry point
- [x] Tạo `requirements.txt` chung
- [x] Tạo `README.md` (tiếng Việt)
- [x] Tạo `setup.py` cho packaging
- [x] Cập nhật `.gitignore`
- [x] Tạo `config/` cho file JSON
- [x] Viết `STRUCTURE.md` (file này)
- [ ] Test: `python run.py` ✓ (todo)
- [ ] Test: `python -m src.vision.camera_demo` ✓ (todo)
- [ ] Git commit & push

---

## ❓ FAQ

**Q: Tại sao cấu trúc này tốt hơn?**

A:
- 🔍 **Dễ tìm**: Mỗi chức năng riêng folder
- 🔧 **Dễ bảo trì**: Thay đổi một phần không ảnh hưởng khác
- 📚 **Dễ mở rộng**: Thêm chức năng mới vào folder tương ứng
- 🤝 **Team-friendly**: Nhiều người cùng làm không conflict
- 📦 **Professional**: Chuẩn industry standard

**Q: Có thể xoá folder `giao_dien/` và `vision/` cũ không?**

A: Có thể, nhưng nên giữ 1-2 commit để backup. Sau đó:
```bash
git rm -r giao_dien/ vision/
git commit -m "Remove legacy directories (moved to src/)"
```

**Q: Làm sao test code mới?**

A: Tạo test file bên cạnh module:
```
src/vision/
├── astra_camera.py
├── __init__.py
└── test_astra_camera.py  # ← test file
```

Chạy:
```bash
pytest src/vision/test_astra_camera.py -v
```

---

## 🔗 Liên Kết

- 📖 [README.md](./README.md) - Hướng dẫn chính
- 🔧 [setup.py](./setup.py) - Package config
- 📋 [requirements.txt](./requirements.txt) - Dependencies
- 🚀 [run.py](./run.py) - Entry point

---

**Updated**: 2026-11-28
**Status**: ✅ Ready for development
