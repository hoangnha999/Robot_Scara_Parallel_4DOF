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
python -m src.plc.start_stop_db10 --ip 192.168.0.1 --db 10   # nút START/STOP độc lập qua DB10
python -m pytest tests             # chạy test
```

Trong giao diện: nhập IP / rack / slot của PLC và số DB ở mục Hardware, bấm kết nối; mở camera để xem ảnh màu/depth và danh sách hộp phát hiện được.

Thanh PLC phía dưới có nút **START / STOP** (nhấn-giữ) ghi vào DB Start/Stop (mặc định DB10): `DBX0.0` Start, `DBX0.1` Stop do PC ghi; `DBX1.0` Running, `DBX1.1` Fault do PLC ghi và hiển thị bên cạnh nút.

Nhận diện hộp mặc định dùng **YOLO11 segment** (`models/best.pt`, 1 lớp `box`); tick/bỏ tick **Dùng YOLO** ở thanh camera để chuyển sang xử lý ảnh truyền thống. Nút **Mở ảnh test** cho chọn một file ảnh (jpg/png/bmp/webp) để thử nhận diện mà không cần camera; không có depth nên chiều cao và kích thước mm không hiển thị. Bấm **Dừng camera** để bỏ ảnh.

Hàng **Nguồn camera** (phía trên thanh nút camera): chọn camera màu số 0, 1, 2… trong ô chọn, bấm **Quét camera** để dò camera đang cắm vào máy (kèm độ phân giải). Tick **Dùng depth Astra (OpenNI2)** khi dùng Astra Pro; bỏ tick để dùng webcam thường (không có depth thực). Đổi nguồn khi camera đang chạy thì tự mở lại bằng nguồn mới.

Khi bật **Vùng canh chỉnh**, giữ chuột trái bên trong khung zone trên ảnh màu và kéo để di chuyển vùng nhận diện; thanh % thay đổi kích thước vùng. Zone luôn nằm trong ảnh và vị trí chỉ được giữ trong lúc ứng dụng đang chạy.

Góc lệch được đọc liên tục theo cạnh dài của hộp so với trục X ảnh (dương: cùng chiều kim đồng hồ). **Góc sau calib** hiển thị ngay bên dưới: góc dương tính `180° − góc lệch`, góc âm tính `−(180° − |góc lệch|)`; góc bằng 0° hiển thị +180°. Giá trị này chỉ gửi PLC khi chủ động bật gửi DB19.

Tọa độ X, Y, Z của hộp và chuyển đổi realtime sang hệ robot dùng **Z giả định cố định 655 mm**, kể cả khi không có depth; X, Y được tính theo Z giả định này. Đây không phải Z đo thực của mặt hộp. Chiều cao ước tính của hộp so với băng tải được hiển thị bằng **655 mm − depth thực tại tâm hộp**; depth camera gốc hiển thị riêng và cũng được dùng để tính kích thước mm của hộp. Mốc 655 mm phải là depth của mặt băng tải theo cùng hệ đo, camera cần hướng vuông góc với băng tải. Số đo dưới 600 mm được cảnh báo không đảm bảo; nếu depth lớn hơn mốc thì chiều cao âm để báo cần kiểm tra. Chiều cao này chỉ là ước tính và không gửi PLC.

Menu ☰ → **Ảnh chụp**: bấm **Chụp và lưu** để lưu khung hình hiện tại (từ camera hoặc ảnh test) vào cơ sở dữ liệu SQLite `Anh_chup/snapshots.db` cùng các file ảnh trong `Anh_chup/` (màu gốc, ảnh đã vẽ nhận diện, depth). Mỗi ảnh lưu thời gian, nguồn, bộ nhận diện (YOLO/truyền thống, model, ngưỡng conf), trạng thái PLC, ghi chú, và từng hộp (tâm/cạnh px, góc, conf, X/Y/Z với Z giả định, cạnh mm nếu có depth). Ảnh lưu trước thay đổi này có thể dùng Z đo thực. Cửa sổ này cho xem chi tiết, sửa ghi chú, xóa ảnh. Dữ liệu và script huấn luyện nằm trong `training/` (`download_dataset.py`, `train_yolo.py`).

Menu ☰ → **Ma trận camera → robot**: nhập các phần tử ma trận 4×4; hàng cuối phải là `0 0 0 1`. Chọn **Nhập tay** để thử X, Y, Z và nhập a, b, c, hoặc **Camera realtime** để dùng tọa độ tâm hộp đang nhận diện với Z giả định 655 mm. Chế độ realtime có mặc định a = 60, b = 380, c = 560 mm; có thể sửa, các giá trị này được giữ riêng với chế độ nhập tay. Kết quả là `⁰Tᶜ × [Xc, Yc, Zc, 1]ᵀ`; khi camera dừng hoặc mất hộp, kết quả realtime được xóa. Các giá trị chỉ giữ trong lúc ứng dụng đang chạy. Tọa độ camera là ước lượng, ảnh RGB/depth và phép biến đổi cần được hiệu chuẩn.

Ba ma trận được ký hiệu **A × B = C**: A là ma trận camera → robot, B là điểm camera và C là điểm robot. Chọn **Tính B từ A và C** để nhập C và tính ngược B; A phải khả nghịch. Chế độ này dùng A đang hiển thị và không sử dụng tọa độ camera realtime.

Chọn **Tính a, b, c từ B và C** để tính phần tịnh tiến `t = C − R × B` từ phần xoay R của A và tọa độ cùng một điểm trong hai hệ. B có thể nhập tay hoặc lấy realtime; C nhập tay. Kiểm tra kết quả rồi bấm **Dùng a, b, c vừa tính** để áp dụng cho nguồn đang chọn. Kết quả phụ thuộc vào độ chính xác của R và B, C; nên kiểm tra tại nhiều điểm trước khi dùng với robot.

### Gửi vị trí tới PLC qua DB19

DB19 phải tắt **Optimized block access**, PLC bật PUT/GET. Dành riêng byte 0–12 cho PC ghi:

| Địa chỉ | Kiểu | Nội dung |
|---|---|---|
| DB19.DBD0 | REAL | X hệ robot (mm) |
| DB19.DBD4 | REAL | Y hệ robot (mm) |
| DB19.DBD8 | REAL | Góc sau calib (độ) |
| DB19.DBX12.0 | BOOL | Trigger |

Mở camera, bật zone, mở sheet ma trận và chọn **Tính C = A × B / Camera realtime**, kiểm tra hiệu chuẩn rồi bấm **Bật gửi DB19** và xác nhận liên động và hàng đợi PLC trống. Sau khi zone trống liên tục 1 giây, chương trình chờ đúng một hộp nằm gọn trong zone, ổn định liên tục 10 giây (mọi cặp vị trí lệch tối đa 20 mm và góc lệch tối đa 10°; khoảng cách giữa hai khung không quá 1 giây). Sau đó ghi ba REAL rồi bật trigger; Python yêu cầu hạ bit sau 500 ms. Chương trình chờ zone trống 1 giây trước khi xét vật tiếp theo, dừng sau 20 lần gửi và yêu cầu người vận hành xác nhận hàng đợi trống để đặt lại. Bộ đếm chỉ tồn tại trong phiên chạy; sau khởi động lại bắt buộc xác nhận hàng đợi PLC trống trước khi bật.

PLC phải bắt **cạnh lên**, tự tạo xung 0,5 giây, có watchdog xử lý bit kẹt và liên động, giới hạn vùng làm việc độc lập. Ba REAL giữ giá trị cũ sau khi gửi; PLC chỉ được lấy mẫu khi có cạnh lên hợp lệ. Python không đảm bảo thời gian hạ bit khi máy bận, treo hoặc mất kết nối. Không có tín hiệu xác nhận/hàng đợi đầy từ PLC: người vận hành phải kiểm tra hàng đợi trước khi bật hoặc đặt lại. Sau lỗi ghi, trạng thái PLC có thể không rõ; kiểm tra PLC trước khi gửi lại. Nhận diện trống không chứng minh vật cũ đã rời đi nếu bị che hoặc mất nhận diện; cần kiểm tra hệ thống thực tế và bố trí an toàn trước khi cho robot chạy. X/Y dùng Z giả định nên có thể sai lệch; phải hiệu chuẩn và kiểm tra trước khi vận hành.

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

Chuyển đổi từ hệ camera sang hệ robot cần hiệu chuẩn; sheet ma trận cho phép nhập và kiểm tra phép chuyển đổi, không tự đọc file hiệu chuẩn. Điểm đã học lưu trong `config/learned_points.example.json`.

## 5. Tác giả

Hoang Nha - https://github.com/hoangnha999
