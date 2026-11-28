# Robot SCARA Parallel 4DOF

Robot song song 4 bậc tự do với điều khiển S7-1200, giao diện TKinter, và hệ thống nhận dạng ảnh.

## 📁 Cấu Trúc Thư Mục

```
Robot_Scara_Parallel_4DOF/
├── src/                          # Code chính
│   ├── gui/                      # Giao diện người dùng
│   │   ├── __init__.py
│   │   └── main_window.py        # Ứng dụng chính (Tkinter)
│   │
│   ├── plc/                      # Điều khiển PLC S7-1200
│   │   ├── __init__.py
│   │   └── s7_controller.py      # Kết nối Snap7, gửi/nhận dữ liệu
│   │
│   ├── vision/                   # Xử lý ảnh & Camera
│   │   ├── __init__.py
│   │   ├── astra_camera.py       # Driver camera Astra Pro (RGB + Depth)
│   │   ├── camera_demo.py        # Demo camera (chạy độc lập)
│   │   ├── box_detector.py       # Nhân dạng hộp chữ nhật (TODO)
│   │   └── calibration.py        # Hiệu chuẩn camera (TODO)
│   │
│   └── utils/                    # Tiện ích chung
│       ├── __init__.py
│       ├── geometry.py           # Toán học hình học (TODO)
│       └── config.py             # Cấu hình chung (TODO)
│
├── config/                       # File cấu hình & dữ liệu
│   ├── learned_points.json       # Điểm đã học (tạo tự động)
│   └── camera_calib.json         # Hiệu chuẩn camera (tạo tự động)
│
├── run.py                        # Entry point chính
├── requirements.txt              # Python dependencies
├── .gitignore                    # Git ignore
└── README.md                     # Tài liệu này

## 🚀 Cách Sử Dụng

### Cài Đặt Dependencies

```bash
pip install -r requirements.txt
```

### Chạy Giao Diện Chính

```bash
python run.py
```

### Chạy Demo Camera

```bash
python -m src.vision.camera_demo
```

## 🔧 Các Module

### `src/gui/main_window.py` - Giao Diện Chính
- **Chức năng**:
  - Hiển thị tọa độ thực tế (X, Y, Z, C, J1, J2, J3, J4)
  - JOG từng trục (di chuyển từ từ)
  - Học điểm, lưu/tải vị trí
  - Hiển thị ảnh camera real-time
  - Trạng thái kết nối PLC

### `src/plc/s7_controller.py` - Điều Khiển PLC
- **Chức năng**:
  - Kết nối S7-1200 qua Snap7
  - Đọc tọa độ hiện tại từ DB
  - Gửi lệnh di chuyển đến PLC
  - Điều khiển JOG, home, stop

**Yêu cầu PLC**:
- DB phải tắt "Optimized block access"
- Bật PUT/GET: Device configuration → Protection & Security → Permit access with PUT/GET

### `src/vision/astra_camera.py` - Camera Astra Pro
- **Chức năng**:
  - Mở camera Astra Pro (RGB + Depth)
  - Fallback sang OpenCV camera nếu không có Astra
  - Trả về frame RGB và depth map

## 📋 TODO - Phát Triển Tiếp

- [ ] `src/vision/box_detector.py` - Nhân dạng hộp chữ nhật trên băng tải
- [ ] `src/vision/calibration.py` - Hiệu chuẩn camera (checkerboard)
- [ ] `src/utils/geometry.py` - Chuyển đổi tọa độ, tính toán hình học
- [ ] Tích hợp detection → giao diện
- [ ] Real-time display tọa độ detected boxes
- [ ] Export dữ liệu (CSV, log files)

## 🔌 Kết Nối PLC

**Cấu trúc DB (DB lưu tạm, không tối ưu)**:

```
Offset  | Type  | Tên        | Mô tả
--------|-------|------------|------------------
0-3     | Real  | X          | Tọa độ X (mm)
4-7     | Real  | Y          | Tọa độ Y (mm)
8-11    | Real  | Z          | Tọa độ Z (mm)
12-15   | Real  | C          | Tọa độ C (độ)
16-19   | Real  | J1         | Góc J1 (độ)
20-23   | Real  | J2         | Góc J2 (độ)
24-27   | Real  | J3         | Góc J3 (độ)
28-31   | Real  | J4         | Góc J4 (độ)
32      | Byte  | Status     | Bit trạng thái
33      | Byte  | (reserved) | Dự trữ
36+     | ...   | Lệnh       | PC ghi lệnh vào đây
```

## 📸 Camera

**Astra Pro**:
- RGB stream: 640×480
- Depth stream: 640×480
- OpenNI2 SDK

**Fallback**: OpenCV mặc định camera 0 nếu không có Astra

## ⚙️ Cấu Hình

Các file cấu hình tự động lưu vào thư mục `config/`:
- `learned_points.json` - Danh sách điểm đã học
- `camera_calib.json` - Ma trận hiệu chuẩn camera

## 🐛 Debug

Chạy với verbose logging:

```bash
# (Thêm logging vào future updates)
```

## 📝 License

Nội bộ

---

**Liên hệ**: hoangnha999@example.com
