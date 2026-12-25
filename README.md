# Robot SCARA Parallel 4DOF

Ứng dụng hiển thị camera, nhận diện hộp và giao tiếp với PLC Siemens S7-1200.

## 1. Chuẩn bị

- Windows và kết nối Internet.
- [Python 3.12](https://www.python.org/downloads/) **64-bit**, có Tkinter và pip. Khi cài, chọn Python Launcher hoặc **Add Python to PATH**.
- Git nếu tải dự án bằng `git clone`.

## 2. Tải dự án

Mở PowerShell và chạy:

```powershell
git clone https://github.com/hoangnha999/Robot_Scara_Parallel_4DOF.git
cd Robot_Scara_Parallel_4DOF
```

Hoặc chọn **Code → Download ZIP** trên GitHub, giải nén và mở PowerShell trong thư mục chứa `install.bat`.

## 3. Cài thư viện

```powershell
.\install.bat
```

Script tạo môi trường `.venv` và cài các thư viện trong `requirements.txt`. Chỉ cần cài một lần; chạy lại lệnh nếu cần cài bổ sung.

Nếu báo lỗi:

- Kiểm tra Python 3.12 64-bit và kết nối Internet.
- Nếu `.venv` đã tồn tại nhưng bị lỗi hoặc không dùng Python 3.12 64-bit, sửa hoặc đổi tên thư mục đó rồi chạy lại lệnh.
- Đọc thông báo lỗi trong PowerShell; không cần kích hoạt `.venv`.

## 4. Chạy ứng dụng

```powershell
.\.venv\Scripts\python.exe run.py
```

Trong giao diện:

1. Chọn nguồn camera và mở camera, hoặc chọn **Mở ảnh test** để thử với ảnh có sẵn.
2. Bật **Dùng YOLO** để nhận diện `fomex` bằng model OBB `vision\models\best.pt`; bỏ chọn để dùng xử lý ảnh truyền thống.
3. Nếu dùng PLC, mở **☰ → Kết nối phần cứng (PLC + camera)**, nhập IP, rack, slot và DB tương ứng rồi bấm kết nối.
4. Nhập **Z chiều sâu (mm)** ngay dưới bộ đếm Fomex trong cửa sổ phần cứng rồi bấm **Lưu Z**. Giá trị được lưu ở `giaodien/config/camera_z_config.json`, dùng làm Z camera giả định để tính tọa độ và chiều dài, chiều rộng của vật; mặc định là 655 mm. Để kích thước đúng, Z phải là khoảng cách từ camera đến mặt trên của vật; nên đối chiếu với thước.

Model YOLO được nạp và chạy thử ở luồng nền ngay khi mở phần mềm; chờ log **YOLO đã sẵn sàng** rồi mở camera là nhận diện được ngay. Nếu mở camera sớm hơn, giao diện hiển thị khung hình trước và báo đang khởi động; chưa nhận diện hoặc cho phép gửi DB19 đến khi YOLO sẵn sàng. Thời gian mở camera và đọc khung đầu vẫn phụ thuộc thiết bị.

Trong Terminal, biểu tượng **⏸/▶** dừng hoặc tiếp tục tự cuộn nhưng vẫn ghi thông báo; **🗑** chỉ xóa nội dung đang hiển thị.

Giao diện mặc định hiển thị toàn bộ ảnh màu theo tỉ lệ camera; dùng **Đổi khung RGB/Depth** để chuyển giữa ảnh màu và depth. Dữ liệu depth vẫn được dùng để đo khi đang xem ảnh màu, nhưng không có số đo depth ở phần ảnh màu nằm ngoài vùng depth. Cần hiệu chuẩn sự tương ứng RGB/depth trước khi dùng số đo thực tế.

Khung tọa độ camera hiển thị số Fomex đã dừng băng tải và lấy đủ 5 mẫu ổn định (tối đa 20 tấm); kích thước RGB gốc và RGB xử lý không còn hiển thị tại đây. Các tọa độ pixel của vật dùng hệ tọa độ ảnh xử lý.

Khi bật vùng canh chỉnh và YOLO, model nhận toàn bộ ảnh để giữ bối cảnh; giao diện chỉ giữ các vật chạm hoặc nằm trong vùng. Vật chạm biên không đủ điều kiện gửi DB19.

Khung **Tọa độ robot C = A × B** trên màn hình chính hiển thị X, Y (mm) của hộp đang thấy, với A là ma trận camera realtime. Khung hiện `-` khi không thấy hộp hoặc ma trận không hợp lệ.

Trong **Ma trận camera → robot**, nhập a, b, c và bấm **Lưu** để áp dụng cho cả nhập tay và camera realtime; giá trị được giữ khi mở lại ứng dụng. Sửa trực tiếp cột cuối của ma trận chỉ thay đổi chế độ hiện tại và không tự lưu. Khi lưu, DB19 sẽ dừng để kiểm tra lại.

Tùy chọn **CLAHE (YOLO)** cân bằng tương phản cục bộ trên ảnh đầu vào YOLO và mặc định tắt. Đây là chế độ thử nghiệm: có thể cải thiện hoặc làm giảm độ chính xác tùy ánh sáng và dữ liệu model; cần so sánh với ảnh thật trước khi sử dụng. Việc này không thay đổi ảnh gốc hoặc tọa độ hình học. Không có thuật toán đảm bảo nhận diện chính xác trong mọi điều kiện sáng. Nếu đổi tùy chọn khi đang gửi DB19, chức năng gửi sẽ dừng để kiểm tra lại.

**☰ → Ảnh chụp (lưu và xem)** hiển thị bảng các lần chụp, mỗi hộp một dòng: thời gian, conf YOLO, tọa độ robot, tọa độ camera, góc và kích thước. Lần chụp mới nhất nằm trên cùng và được tô màu cam. Nháy đúp (hoặc Enter) vào một dòng để xem ảnh. Tọa độ robot được lưu theo ma trận A tại lúc chụp; ảnh chụp từ phiên bản cũ hiện `-`.

Mã dự án nằm trong hai thư mục chính: `giaodien` (giao diện, PLC, cấu hình, ảnh chụp và kiểm thử) và `vision` (camera, xử lý ảnh và model). Các lệnh cài đặt và chạy vẫn ở gốc dự án.

Khi cập nhật từ cấu trúc cũ, ứng dụng tự chuyển a, b, c đã lưu, thư mục ảnh chụp và OpenNI2 cục bộ sang vị trí mới. Nếu dữ liệu tồn tại ở cả hai vị trí, ứng dụng sẽ dừng và yêu cầu kiểm tra, hợp nhất thủ công; không tự ghi đè.

## 5. Camera Astra Pro và PLC

- Để dùng **depth Astra Pro**, cài driver Orbbec và OpenNI2 riêng. Script đã cài Python binding `openni`. Đặt biến môi trường `OPENNI2_REDIST` trỏ đến thư mục `Redist` nếu OpenNI2 không nằm trong `C:\Program Files\OpenNI2\Redist` hoặc `vision\OpenNI2\Redist`.
- OpenNI2 chạy trong tiến trình riêng để giảm xung đột với camera màu OpenCV. Nếu tiến trình depth dừng hoặc không phản hồi khi đang chạy, ứng dụng dừng camera và ngừng gửi DB19.
- Nếu OpenNI2 không hoạt động, ứng dụng có thể chuyển sang camera màu OpenCV; khi đó không có depth thực.
- Với PLC, bật quyền truy cập **PUT/GET** và tắt **Optimized block access** cho DB trao đổi dữ liệu.

Theo [datasheet Astra Pro của Orbbec](https://cdn-reichelt.de/documents/datenblatt/C300/ORBBEC_ASTRA_PRO_FINAL.pdf), camera hỗ trợ RGB 1280×720 và depth 640×480 cùng ở 30 FPS. Tốc độ thực tế phụ thuộc thiết bị và chế độ kết nối; FPS hiển thị và nhận diện còn phụ thuộc máy tính và thời gian xử lý. Chương trình hiện đợi 100 ms giữa các lần cập nhật camera.

Ví dụ đặt đường dẫn OpenNI2 trong PowerShell trước khi chạy ứng dụng:

```powershell
$env:OPENNI2_REDIST = "C:\duong-dan\OpenNI2\Redist"
.\.venv\Scripts\python.exe run.py
```

Chức năng gửi DB19 phải được chủ động bật trong **☰ → Kết nối phần cứng (PLC + camera)**, nơi cũng có nút dừng, đặt lại bộ đếm và trạng thái gửi. Đóng cửa sổ này không dừng việc gửi. DB19 dùng `DBD0` cho X, `DBD4` cho Y, `DBD8` cho góc và `DBX12.0` cho trigger. PLC phải bắt cạnh lên và xử lý trigger; chương trình không có xác nhận hàng đợi từ PLC.

**An toàn:** Model mới cần được kiểm tra với vật thật trước khi dùng cho robot; góc được tính theo cạnh dài của khung xoay. Trước khi điều khiển robot hoặc bật gửi DB19, kiểm tra hiệu chuẩn, cấu hình PLC, hàng đợi và liên động an toàn. Tọa độ X/Y sử dụng Z giả định theo cấu hình, không phải Z đo thực. PLC cần tự xử lý watchdog, giới hạn vùng làm việc và bit trigger; không dựa vào Python làm liên động an toàn.

## 6. GPU NVIDIA (tùy chọn)

PyTorch được cài cùng Ultralytics nhưng không đảm bảo hỗ trợ CUDA. Nếu GPU và driver tương thích với CUDA 12.6, cài bản CUDA bằng:

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade --force-reinstall torch torchvision --index-url https://download.pytorch.org/whl/cu126
```

Kiểm tra GPU:

```powershell
.\.venv\Scripts\python.exe -c "import torch; print(torch.cuda.is_available())"
```

`True` nghĩa là PyTorch nhận GPU.

## 7. Kiểm thử (tùy chọn)

```powershell
.\.venv\Scripts\python.exe -m pytest giaodien\tests
```

## 8. Nếu mở camera bị lỗi

- Dừng gửi DB19 và kiểm tra an toàn robot trước khi thử.
- Đóng ứng dụng khác đang dùng camera, sau đó thử lại. Thử bỏ chọn **Dùng depth Astra (OpenNI2)** và **Dùng YOLO** riêng từng mục để xác định phần gây lỗi.
- Để xem thông tin lỗi khi chương trình tự tắt, chạy từ PowerShell và giữ lại thông báo:

```powershell
.\.venv\Scripts\python.exe -X faulthandler run.py
```

Ứng dụng cũng ghi các bước mở camera và thông tin lỗi native có thể thu thập được vào `giaodien\Log\camera_diagnostic.log`. Nếu cửa sổ tự đóng, gửi phần cuối file này để kiểm tra; một số lỗi hệ thống có thể không tạo được dấu vết.
Nếu tiến trình OpenNI bị dừng, kiểm tra thêm `vision\Log\depth_diagnostic.log`.

Việc mở, đọc camera và nhận diện YOLO sau khi khởi động vẫn chạy trên luồng giao diện, nên có thể gây đơ khi camera hoặc máy xử lý chậm.
