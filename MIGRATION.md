📋 MIGRATION GUIDE - Từ cấu trúc cũ sang mới
==============================================

## 🔄 Những gì đã thay đổi

### CŨNG CÓ
✅ giao_dien/      → src/gui/
✅ vision/         → src/vision/
✅ Toàn bộ code    → Chính xác giống, chỉ di chuyển vị trí

### MỚI THÊM
✨ src/            → Root package directory
✨ run.py          → Entry point chính
✨ requirements.txt → Chung cho toàn bộ project
✨ setup.py        → Packaging config
✨ README.md       → Documentation (Tiếng Việt)
✨ STRUCTURE.md    → Giải thích chi tiết cấu trúc này
✨ config/         → Lưu trữ file cấu hình & dữ liệu JSON

### KHÔNG THAY ĐỔI
📌 PLC logic (s7_controller.py)
📌 GUI logic (main_window.py)
📌 Camera logic (astra_camera.py)

---

## 🚀 Cách Chạy - CŨ vs MỚI

### ❌ CŨ
```bash
cd giao_dien
python cach_tay.py
```

```bash
cd vision
python main.py
```

### ✅ MỚI (Preferred)
```bash
cd Robot_Scara_Parallel_4DOF
python run.py              # Chạy main app
```

```bash
python -m src.vision.camera_demo  # Chạy camera demo
```

---

## 📦 File Mapping

| File Cũ                      | File Mới                     | Ghi chú |
|------------------------------|------------------------------|---------|
| `giao_dien/cach_tay.py`      | `src/gui/main_window.py`     | Main GUI |
| `giao_dien/plc_s7.py`        | `src/plc/s7_controller.py`   | PLC control |
| `vision/astra_camera.py`     | `src/vision/astra_camera.py` | Camera driver |
| `vision/main.py`             | `src/vision/camera_demo.py`  | Camera demo |
| `giao_dien/diem_hoc.json`    | `config/learned_points.json` | Learned points |
| `giao_dien/hieu_chuan_camera.json` | `config/camera_calib.json` | Calibration |

---

## 🔧 Import Changes

### ❌ CŨ
```python
from plc_s7 import S7Robot, ActualPose
from cach_tay import MainWindow
from vision.astra_camera import AstraCamera
```

### ✅ MỚI
```python
from src.plc import S7Robot, ActualPose
from src.gui import MainWindow
from src.vision import AstraCamera
```

---

## ⚙️ Configuration Files

Các file JSON tự động lưu vào `config/`:

```
config/
├── learned_points.json        # Auto-created by main_window.py
├── camera_calib.json          # Auto-created by calibration module
├── learned_points.example.json # Mẫu (commit vào git)
└── camera_calib.example.json  # Mẫu (commit vào git)
```

**Git ignore**:
```
*.json          # Ignore actual config
!*.example.json # Nhưng keep example files
```

---

## ✅ Verification

### 1. Cấu trúc folder
```bash
ls -la src/
# Nên có: __init__.py, gui/, plc/, vision/, utils/
```

### 2. Config folder
```bash
ls -la config/
# Nên có: *.example.json files
```

### 3. Test import
```bash
python -c "from src.plc import S7Robot; print('✓ Import OK')"
python -c "from src.gui import MainWindow; print('✓ Import OK')"
python -c "from src.vision import AstraCamera; print('✓ Import OK')"
```

### 4. Test run
```bash
python run.py
# Phải chạy GUI mà không lỗi import
```

---

## 🗑️ Cleanup (Optional)

Sau khi chắc chắn hoạt động, có thể xoá folder cũ:

```bash
# Backup first (git commit)
git add -A && git commit -m "Move to new structure"

# Remove old directories
rm -rf giao_dien/ vision/

# Update git
git add -A && git commit -m "Remove legacy directories"
```

---

## 🆘 Troubleshooting

### ImportError: No module named 'src'
**Giải pháp**: Chạy từ root directory
```bash
cd Robot_Scara_Parallel_4DOF
python run.py
```

### File not found: diem_hoc.json
**Giải pháp**: Tự động tạo lần đầu chạy
```bash
python run.py
# App sẽ create config/learned_points.json
```

### PLC connection failed
**Kiểm tra**:
1. PLC DB: Optimized block access = OFF
2. PLC Security: PUT/GET = enabled
3. Network: PC → PLC IP reachable

---

## 📚 Documentation

- **README.md** - Hướng dẫn sử dụng (Tiếng Việt)
- **STRUCTURE.md** - Giải thích chi tiết cấu trúc
- **setup.py** - Package info & dependencies
- **requirements.txt** - Python packages

---

## 🎯 Next Steps

1. ✅ Test all functionality works
2. ✅ Commit new structure to git
3. ✅ Delete old folders (giao_dien/, vision/)
4. ✅ Implement TODO items:
   - [ ] `src/vision/box_detector.py` - Box detection
   - [ ] `src/vision/calibration.py` - Camera calibration
   - [ ] `src/utils/geometry.py` - Math helpers
   - [ ] `src/utils/config.py` - Config loader

---

**Last Updated**: 2026-11-28
**Status**: Ready for use ✅
