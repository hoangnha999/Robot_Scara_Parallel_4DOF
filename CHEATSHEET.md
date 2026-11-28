# 🎯 CHEATSHEET - CÁCH CHẠY GIAO DIỆN

## ⚡ TL;DR - Nhanh Nhất

```bash
cd Robot_Scara_Parallel_4DOF
python run.py
```

Xong! 🎉

---

## 📋 Tất Cả Lệnh Cần Dùng

### 1️⃣ Lần Đầu (Setup)

```bash
# Cài dependencies
pip install -r requirements.txt

# Chạy GUI
python run.py
```

### 2️⃣ Những Lần Sau

```bash
# Chạy GUI (cách 1 - recommended)
python run.py

# Chạy GUI (cách 2 - module)
python -m src.gui.main_window

# Chạy camera test
python -m src.vision.camera_demo
```

---

## ✅ Checklist Trước Chạy

- [ ] Python 3.8+ đã cài
- [ ] Ở thư mục `Robot_Scara_Parallel_4DOF`
- [ ] Dependencies cài xong (`pip install -r requirements.txt`)
- [ ] (Tuỳ chọn) PLC kết nối & cấu hình đúng
- [ ] (Tuỳ chọn) Camera Astra Pro kết nối (hoặc fallback webcam)

---

## 🎨 Giao Diện Hiển Thị

```
┌─────────────────────────────────────┐
│  ROBOT SCARA CONTROL GUI            │
├─────────────────────────────────────┤
│                                     │
│  ACTUAL POSE:                       │
│    X: 100.0  Y: 200.0  Z: 150.0   │
│    C: 45.0  J1: 30.0 J2: 60.0     │
│    J3: 20.0  J4: 15.0              │
│                                     │
│  [CAMERA VIEW]                      │
│                                     │
│  [JOG CONTROLS] [LEARN] [LOAD]      │
│                                     │
│  Status: Connected ✅               │
│                                     │
└─────────────────────────────────────┘
```

---

## 🆘 Lỗi Thường Gặp & Giải Pháp

| Lỗi | Giải Pháp |
|-----|----------|
| `ModuleNotFoundError: No module named 'src'` | Chạy từ thư mục gốc |
| `No module named 'cv2'` | `pip install opencv-python` |
| `No module named 'snap7'` | `pip install python-snap7` |
| Camera không hiển thị | Kết nối Astra / cài OpenNI2 |
| PLC không kết nối | Check IP, DB settings, PUT/GET |
| Giao diện chậm | Close other apps, check CPU |

---

## 📂 File Locations

| Gì | Ở Đâu |
|----|-------|
| **Entry point** | `run.py` |
| **GUI code** | `src/gui/main_window.py` |
| **PLC code** | `src/plc/s7_controller.py` |
| **Camera code** | `src/vision/astra_camera.py` |
| **Config data** | `config/` (auto-created) |

---

## 🔗 Xem Thêm

- [RUN_GUI.md](./RUN_GUI.md) - Chi tiết đầy đủ
- [README.md](./README.md) - Full documentation
- [QUICK_START.md](./QUICK_START.md) - Quick setup

---

**Last Updated**: 2026-11-28  
**Status**: ✅ Ready
