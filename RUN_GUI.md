# 🖥️ CÁCH CHẠY GIAO DIỆN (GUI)

## ⚡ Cách 1: Chạy Nhanh Nhất (Recommended) ✅

```bash
cd Robot_Scara_Parallel_4DOF
python run.py
```

Đó là tất cả! Giao diện sẽ mở ra. 🎉

---

## 📖 Cách 2: Chạy Module Trực Tiếp

```bash
python -m src.gui.main_window
```

---

## 🔧 Cách 3: Chạy từ Python Code

```bash
python -c "from src.gui import MainWindow; MainWindow().run()"
```

---

## 📋 Các Bước Chuẩn Bị

### 1️⃣ Cài Dependencies (Lần Đầu)

```bash
pip install -r requirements.txt
```

**Các package sẽ cài**:
- `python-snap7` - Kết nối PLC
- `opencv-python` - Xử lý ảnh
- `numpy` - Toán học
- `Pillow` - Xử lý ảnh
- `scikit-image` - Xử lý ảnh nâng cao

### 2️⃣ Kiểm Tra Thư Mục

Chạy từ **thư mục gốc** (nơi có `run.py`):

```bash
# ✅ ĐÚNG
cd Robot_Scara_Parallel_4DOF
python run.py

# ❌ SAI - không chạy từ trong subfolder
cd src
python gui/main_window.py  # ← Sẽ lỗi import!
```

### 3️⃣ Kiểm Tra PLC (Tuỳ Chọn)

Nếu có PLC S7-1200:
- Kiểm tra IP address
- Đảm bảo DB không "optimized"
- Bật PUT/GET trong Security

Nếu không có PLC: Giao diện vẫn chạy bình thường (chỉ show warning)

---

## 🎨 Giao Diện Chính

**Main Window** hiển thị:

```
┌─────────────────────────────────────────┐
│  Robot SCARA Parallel 4DOF              │
├─────────────────────────────────────────┤
│                                         │
│  Tọa Độ Hiện Tại:                      │
│    X: 100.0 mm                          │
│    Y: 200.0 mm                          │
│    Z: 150.0 mm                          │
│    C: 45.0 °                            │
│    J1-J4: ...                           │
│                                         │
│  [JOG Controls]                         │
│  [Learn Point]                          │
│  [Camera View]                          │
│  [Status: Connected/Disconnected]       │
│                                         │
└─────────────────────────────────────────┘
```

---

## ⚙️ Các Chức Năng Chính

| Chức Năng | Mô Tả |
|-----------|-------|
| **Hiển thị Tọa Độ** | Real-time X, Y, Z, C, J1, J2, J3, J4 |
| **JOG Trục** | Di chuyển từ từ từng trục |
| **Học Điểm** | Lưu vị trí hiện tại |
| **Camera Live** | Hiển thị ảnh real-time từ Astra Pro |
| **Trạng Thái PLC** | Kết nối/Ngắt kết nối |
| **Điều Khiển** | Gửi lệnh di chuyển tới PLC |

---

## 🐛 Troubleshooting

### ❌ Lỗi: "ModuleNotFoundError: No module named 'src'"

**Giải pháp**: Chạy từ thư mục gốc
```bash
cd Robot_Scara_Parallel_4DOF
python run.py
```

### ❌ Lỗi: "No module named 'cv2'"

**Giải pháp**: Cài OpenCV
```bash
pip install opencv-python
```

### ❌ Lỗi: "No module named 'snap7'"

**Giải pháp**: Cài python-snap7
```bash
pip install python-snap7
```

### ❌ Lỗi: "PLC connection failed"

**Nguyên nhân**: 
- PLC IP không đúng
- DB "Optimized block access" = ON (phải OFF)
- PUT/GET chưa bật

**Giải pháp**: Xem [README.md](./README.md) phần "PLC Requirements"

### ❌ Lỗi: "Camera not found"

**Nguyên nhân**: 
- Astra Pro chưa kết nối
- OpenNI2 SDK chưa cài

**Giải pháp**:
- Kết nối camera Astra Pro vào USB
- Hoặc cài OpenNI2 SDK
- GUI vẫn chạy được nhưng sẽ fallback sang webcam

### ❌ Giao diện không mở

**Giải pháp**: Check terminal output
```bash
python run.py
# Xem error message in console
```

---

## 🎯 Tính Năng Từng Lần

### 1. Lần Đầu Chạy

```bash
python run.py
```

- Giao diện TKinter sẽ mở
- Có thể tạo `config/` folder (nếu chưa có)
- Nếu có camera: Sẽ hiển thị video
- Nếu có PLC: Sẽ hiển thị tọa độ

### 2. Lưu Điểm Học

```
Nhấn "Learn" → Lưu vào config/learned_points.json
```

### 3. Load Điểm Học

```
Nhấn "Load" → Mở danh sách điểm đã lưu
```

### 4. Điều Khiển JOG

```
Chọn trục (X, Y, Z, J1, etc)
Nhấn "+" hoặc "-" để di chuyển
```

---

## 📸 Test Camera (Riêng Biệt)

Nếu muốn test camera độc lập:

```bash
python -m src.vision.camera_demo
```

Sẽ hiển thị:
- RGB video stream
- Depth map (nếu có Astra)
- Nhấn 'q' hoặc ESC để thoát

---

## 💡 Tips

| Tip | Làm Gì |
|-----|--------|
| **Mở lại GUI nhiều lần** | `python run.py` mỗi lần |
| **Chạy camera riêng** | `python -m src.vision.camera_demo` |
| **Debug issues** | Check `config/` folder |
| **Xem logs** | Terminal output |

---

## 🎓 Chạy từ IDE

### Visual Studio Code

Tạo file `.vscode/launch.json`:

```json
{
  "version": "0.2.0",
  "configurations": [
    {
      "name": "Run GUI",
      "type": "python",
      "request": "launch",
      "program": "${workspaceFolder}/run.py",
      "console": "integratedTerminal",
      "cwd": "${workspaceFolder}"
    }
  ]
}
```

Rồi nhấn F5 để chạy.

### PyCharm

1. Right-click `run.py`
2. Chọn "Run 'run'"

---

## ⚡ Shortcut Commands

```bash
# 🚀 Chạy GUI (Recommended)
python run.py

# 📸 Test Camera
python -m src.vision.camera_demo

# ✅ Check imports
python -c "from src.gui import MainWindow; print('OK')"

# 📦 Install deps
pip install -r requirements.txt

# 🔄 Upgrade pip
pip install --upgrade pip
```

---

## 📚 Thêm Thông Tin

- [README.md](./README.md) - Full documentation
- [STRUCTURE.md](./STRUCTURE.md) - Code organization
- [QUICK_START.md](./QUICK_START.md) - Quick setup

---

**Last Updated**: 2026-11-28  
**Status**: ✅ Ready to Use
