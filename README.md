# Robot SCARA Parallel 4DOF

![Giao diện camera Astra Pro phát hiện hộp](docs/gui_demo.png)

## 1. Giới thiệu

Hệ thống điều khiển robot **SCARA song song 4 bậc tự do** gồm:

- **Giao diện Teach Pendant** (Tkinter): hiển thị tọa độ, JOG từng trục, học điểm, chụp ảnh.
- **Giao tiếp PLC Siemens S7-1200** qua `python-snap7` (đọc vị trí thực, gửi lệnh MOVE / JOG / STOP / HOME).
- **Thị giác máy tính** với camera **Orbbec Astra Pro** (RGB + Depth): phát hiện hộp chữ nhật, tính tọa độ và kích thước thực (mm), góc xoay.

Cấu trúc thư mục:

```
run.py                    # điểm chạy chính
src/gui/main_window.py    # giao diện TeachPendant
src/plc/s7_controller.py  # giao tiếp S7-1200
src/vision/astra_camera.py  # đọc camera RGB + Depth (OpenNI2)
src/vision/box_detector.py  # phát hiện hộp, đổi pixel -> mm
src/vision/camera_demo.py   # demo camera độc lập
config/                   # file cấu hình mẫu (*.example.json)
tests/                    # unit test
```

## 2. Cài đặt thư viện

Yêu cầu: Python >= 3.8 (khuyến nghị 3.10+), Windows.

```powershell
git clone https://github.com/hoangnha999/Robot_Scara_Parallel_4DOF.git
cd Robot_Scara_Parallel_4DOF

python -m venv .venv
.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

Thư viện chính: `python-snap7`, `opencv-python`, `numpy`, `Pillow`, `scikit-image`.

Với camera Astra Pro cần thêm:

- Cài driver Orbbec và **OpenNI2** (đường dẫn `Redist` được tìm trong biến môi trường `OPENNI2_REDIST`, `C:\Program Files\OpenNI2\Redist`, hoặc thư mục `src/vision/OpenNI2/Redist`).
- `pip install openni` (python binding cho OpenNI2).

Với PLC: cho phép truy cập PUT/GET trong TIA Portal và tắt "Optimized block access" cho DB dùng để trao đổi dữ liệu.

### Thông tin camera

Camera sử dụng: **Orbbec Astra Pro** (RGB + Depth).

| Thông số | Giá trị |
|---|---|
| Ảnh màu (RGB) | 1280x720 @30 fps, qua UVC/OpenCV (`cv2.CAP_DSHOW`) |
| Ảnh độ sâu (Depth) | 640x480 @30 fps, qua OpenNI2 |
| Tầm đo depth | 0.6 – 8 m (600 – 8000 mm) |
| FOV dọc (VFOV) | 49.5° |
| Khung xử lý | cắt tỉ lệ 4:3 rồi resize về 480x360 (pixel vuông) |
| Đơn vị depth | mm (hỗ trợ định dạng DEPTH_1_MM và DEPTH_100_UM) |

Lưu ý:
- Luồng màu của Astra Pro không cho khung hình qua OpenNI, nên ảnh màu lấy từ camera UVC bằng OpenCV, còn depth lấy từ OpenNI2.
- Nếu không mở được OpenNI2, chương trình tự chuyển sang chế độ OpenCV chỉ có ảnh màu (không có depth, khi đó Z dùng giá trị ước lượng).
- Vật nằm gần hơn 0.6 m hoặc xa hơn 8 m, hoặc bề mặt phản xạ/đen hấp thụ hồng ngoại, sẽ không có giá trị depth (hiển thị màu đen).
- Tọa độ hộp là tọa độ **hệ camera** (gốc ở tâm khung, X sang phải, Y xuống dưới), chưa phải hệ robot.

## 3. Cách chạy dự án

```powershell
python run.py                      # mở giao diện điều khiển
python -m src.vision.camera_demo   # (tuỳ chọn) kiểm tra camera
python -m pytest tests             # chạy test
```

Trong giao diện: nhập IP / rack / slot của PLC và số DB ở mục Hardware, bấm kết nối; mở camera để xem ảnh màu/depth và danh sách hộp phát hiện được.

Giao thức DB (offset byte): trạng thái thực `0..35` (tọa độ thực, status ở byte 32), lệnh `36..77` (tọa độ đích, trục JOG ở 68, hướng 70, bước 72, bit lệnh 76: MOVE/JOG/STOP/HOME, chế độ 77).

## 4. Lý thuyết và thuật toán

### 4.1 Phát hiện hộp (`box_detector.py`)

1. Chuyển ảnh sang xám và làm mờ Gaussian 5x5 để giảm nhiễu.
2. **Ngưỡng Otsu** tự động tách nền/vật; thử cả hai chiều (thường + đảo) và chọn mặt nạ có ít điểm trắng hơn (vật chiếm phần nhỏ khung hình).
3. Lọc hình thái học **Open** rồi **Close** (kernel 5x5) để loại nhiễu và lấp lỗ.
4. `findContours` lấy đường bao ngoài, lọc theo diện tích (>= 400 px và <= 50% khung hình).
5. `minAreaRect` tìm hình chữ nhật bao nhỏ nhất; giữ lại nếu độ lấp đầy `diện tích / (w*h) >= 0.8` và `approxPolyDP` cho tối đa 6 đỉnh.
6. Góc xoay được đưa về khoảng [-45°, 45°) vì hình chữ nhật đối xứng 90°, giúp robot xoay ít nhất khi gắp.

### 4.2 Đổi pixel sang mm (mô hình camera lỗ kim)

Tiêu cự tính từ góc nhìn dọc (VFOV = 49.5°):

```
f = (H / 2) / tan(VFOV / 2)
```

Với điểm ảnh (px, py) nằm ở độ sâu Z (mm), tọa độ trong hệ camera (gốc ở tâm ảnh):

```
X = (px - W/2) * Z / f
Y = (py - H/2) * Z / f
```

Kích thước cạnh hộp được tính bằng cách đổi hai đỉnh liên tiếp sang mm rồi lấy khoảng cách Euclid.

### 4.3 Đo độ sâu (`astra_camera.py`)

Ảnh depth đọc qua OpenNI2, quy đổi về mm, chỉ giữ giá trị trong [600, 8000] mm. Độ sâu tại một điểm lấy từ cửa sổ lân cận (half = 5 px) để bớt nhiễu và điểm mất dữ liệu (giá trị 0).

### 4.4 Điều khiển robot

Robot SCARA song song 4 bậc tự do: 3 bậc cho vị trí (X, Y, Z) và 1 bậc xoay đầu gắp. Giao diện chỉ gửi tọa độ đích / lệnh JOG cho PLC; PLC thực hiện điều khiển chuyển động các trục và phản hồi vị trí thực, trạng thái (Ready, Busy, Fault, Manual) qua DB, được giao diện đọc định kỳ (200 ms).

Chuyển đổi từ hệ camera sang hệ robot cần hiệu chuẩn (file mẫu `config/camera_calib.example.json`); điểm đã học lưu trong `config/learned_points.example.json`.

## 5. Tác giả

Hoang Nha - https://github.com/hoangnha999
