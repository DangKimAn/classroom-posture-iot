# Dashboard (TV3)

Dashboard HTML/CSS/JavaScript thuần gọi backend API; không kết nối trực tiếp tới PostgreSQL và không cần cài package frontend.

Pure JavaScript history-filter regression tests run with `node tests/test_dashboard_utils.cjs` from the repository root.

## Chạy

Từ thư mục gốc repo: `docker compose up --build api dashboard`, sau đó mở `http://localhost:8080` hoặc cổng `WEB_PORT` trong `.env`. Service `dashboard` chạy `web/app_web.py` bằng Python chuẩn thư viện: phục vụ file tĩnh trong `web/` và proxy các request `/api/...` sang backend cùng origin. Compose dùng cùng `WEB_PORT` cho cổng listen trong container và cổng host; `BACKEND_URL` trong Compose là `http://api:8000`. Dashboard dùng GET cho dữ liệu và POST cho lệnh điều khiển Vision.

Có thể chạy server cục bộ từ thư mục gốc mà không cài thêm package:

```powershell
$env:BACKEND_URL = "http://localhost:8000"
$env:PORT = "8080"
python web/app_web.py
```

Lệnh này chỉ bind loopback. Mở `http://localhost:8080`. `BACKEND_URL` phải trỏ tới địa chỉ backend có thể truy cập từ tiến trình dashboard. API và dashboard dùng cùng `VISION_CONTROL_TOKEN`; dashboard server tự đọc riêng biến này từ file `.env` ở thư mục gốc nếu biến chưa có trong environment. Nếu thiếu token, nút điều khiển báo lỗi và không giả vờ đã khởi động/dừng Vision.

Với toàn bộ stack Docker Compose (gồm MQTT subscriber), chạy `docker compose up --build`; mở `http://localhost:8080`.

## Hành vi

History hiển thị 10 log mỗi trang trên tập tối đa 100 event gần nhất đã tải. Bộ lọc tư thế được áp dụng trên tập này, không tìm trên toàn bộ lịch sử DB. Freshness có ngưỡng 10 giây, dựa trên heartbeat Vision và danh sách seat được quan sát trong frame gần nhất; heartbeat không tạo posture log và không chứng minh danh tính.

Hiển thị event mới nhất theo seat, phân bố nhãn bằng thanh tỷ lệ, lịch sử tối đa 100 event, bộ lọc thời gian/seat/tư thế và trạng thái phản hồi API. Bộ lọc nhập theo giờ Việt Nam (Asia/Ho_Chi_Minh, GMT+7) rồi đổi sang UTC khi gọi API, không phụ thuộc timezone của máy đang mở dashboard. Thời gian hiển thị theo giờ Việt Nam; tooltip giữ ISO-8601 UTC. Danh sách ghế gợi ý theo thứ tự tự nhiên. API hiện không có offset/page, nên pagination 10 event mỗi trang chỉ áp dụng lên tối đa 100 event gần đây đã tải, không đại diện toàn bộ lịch sử trong database.

Khu vực camera chỉ hỗ trợ ESP32-CAM: nhập URL MJPEG, bấm bắt đầu để yêu cầu Vision mở nguồn đã cấu hình, rồi xem luồng trong trình duyệt. Nút dừng gửi lệnh để Vision đóng capture, dừng inference và ngừng gửi event/heartbeat; nút này không tắt nguồn phần cứng ESP32-CAM. API 202 xác nhận lệnh đã được publish lên broker, không xác nhận Vision đã áp dụng. Lệnh không được lưu khi Vision offline. Trình duyệt không nhận token điều khiển; `web/app_web.py` chuyển tiếp same-origin tới API và thêm `VISION_CONTROL_TOKEN` phía server. Chỉ bật trong môi trường test/demo được phép; không hướng camera vào sinh viên khi chưa có chấp thuận phù hợp. URL chỉ nhận HTTP, hostname hợp lệ và không chứa thông tin đăng nhập. Font giao diện dùng system font cục bộ, không tải từ dịch vụ ngoài.

Giao diện polling tối đa mỗi 2 giây, không gửi request chồng lấn và tạm dừng khi tab bị ẩn. Ngưỡng freshness 10 giây theo D-04 dựa trên heartbeat riêng; seat chỉ fresh khi có tên trong `active_seat_ids`. Đây là trạng thái quan sát gần đây, không xác nhận danh tính hay khẳng định chắc chắn có người ngồi. Log tư thế cũ vẫn hiển thị mờ nhưng không tham gia phân bố nhãn hiện tại. Lỗi API tách biệt với freshness; HTTP 503 là server đã phản hồi nhưng dữ liệu không lấy được. Dữ liệu thành công gần nhất được giữ trên giao diện khi endpoint còn lại lỗi, kèm thời điểm nhận.
