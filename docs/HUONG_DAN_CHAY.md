# Hướng dẫn cài đặt và chạy hệ thống (Windows PowerShell)

Tài liệu này hướng dẫn cách cấu hình và khởi chạy đầy đủ hệ thống **Phát hiện tư thế ngồi của sinh viên trong lớp học** (ESP32-CAM / Webcam → Vision AI → MQTT → Backend/PostgreSQL hoặc Supabase → Web Dashboard).

---

## 1. Yêu cầu trước khi chạy

- **Python** (đã cài các gói trong `backend/requirements.txt` và `vision/requirements.txt`).
- **Docker Desktop** đang mở (để chạy `mqtt-broker` Mosquitto, và chạy `postgres` nếu dùng DB local).
- **ESP32-CAM** đã nạp `firmware/firmware.ino` và kết nối cùng mạng Wi-Fi LAN (hoặc dùng webcam laptop để thử nhanh).

---

## 2. Cấu hình file `.env`

Tạo file `.env` ở thư mục gốc dự án (copy từ `.env.example`, **không commit `.env` lên Git**):

```env
# Camera ESP32-CAM (thay bằng IP thực tế trên Serial Monitor)
CAM_STREAM_URL=http://192.168.0.190/stream

# MQTT Broker (bắt buộc mật khẩu >= 12 ký tự, không dùng giá trị mẫu)
MQTT_HOST=localhost
MQTT_PORT=1883
MQTT_TOPIC=classroom/posture/events
MQTT_HEARTBEAT_TOPIC=classroom/posture/heartbeat
MQTT_CONTROL_TOPIC=classroom/posture/control
MQTT_USERNAME=posture_app
MQTT_PASSWORD=<MAT_KHAU_MQTT_IT_NHAT_12_KY_TU>

# Token điều khiển chạy/dừng Vision từ Dashboard (bắt buộc >= 32 ký tự ngẫu nhiên)
VISION_CONTROL_TOKEN=<CHUOI_HEX_NGAU_NHIEN_64_KY_TU>

# PostgreSQL Local (dùng khi chạy Docker local)
DB_HOST=localhost
DB_PORT=5433
DB_NAME=posture_db
DB_USER=posture_app
DB_PASSWORD=<MAT_KHAU_DB_LOCAL>
POSTGRES_PORT=5433
PORT=8000

# Supabase (tùy chọn — nếu điền DB_URL, backend sẽ ưu tiên kết nối Supabase thay cho DB local)
# Chọn Connection String -> Method: Session pooler (cổng 5432, hỗ trợ IPv4)
DB_URL=postgresql://postgres.<PROJECT_REF>:<MAT_KHAU_SUPABASE>@aws-1-ap-northeast-1.pooler.supabase.com:5432/postgres?sslmode=require
```

### Sinh nhanh `VISION_CONTROL_TOKEN` ngẫu nhiên (64 ký tự)
```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

---

## 3. Cách 1: Chạy lưu dữ liệu lên Supabase (Khuyến nghị khi muốn xem DB online)

Đảm bảo các container cũ không chiếm cổng `8000` / `8080`:
```powershell
docker compose down
```

Mở **4 terminal PowerShell** tại thư mục gốc `classroom-posture-iot` và chạy lần lượt:

### Terminal 1 — MQTT Broker + Backend API
```powershell
docker compose up -d mqtt-broker
python -m backend.api
```
*(Chờ hiện `[api] listening on 127.0.0.1:8000; database=PostgreSQL`.)*

### Terminal 2 — MQTT Subscriber (nhận event & heartbeat, lưu lên Supabase)
```powershell
python -m backend.mqtt_subscriber
```
*(Chờ hiện `[mqtt] ready; subscribed topic=classroom/posture/events`.)*

### Terminal 3 — Web Dashboard
```powershell
$env:BACKEND_URL="http://127.0.0.1:8000"; python -m web.app_web
```
*(Chờ hiện `Dashboard server listening on 127.0.0.1:8080`.)*

### Terminal 4 — Vision AI + MJPEG Streamer
*(Vision tự động nạp các biến Camera/MQTT từ `.env` nếu chưa đặt trong shell.)*
```powershell
python -m vision.main --stream --stream-host 127.0.0.1
```

> **Mẹo:**
> - Dùng `--stream-host 127.0.0.1` để bật đủ cả 2 preset trên Dashboard: **AI Vision (Khung xương)** và **ESP32-CAM (Gốc)**.
> - Muốn test nhanh bằng webcam laptop thay cho ESP32-CAM, thêm `--source 0`:
>   ```powershell
>   python -m vision.main --source 0 --stream --stream-host 127.0.0.1
>   ```

Mở trình duyệt tại: **`http://127.0.0.1:8080`**

---

## 4. Cách 2: Chạy bằng Docker Compose

- **Lưu vào PostgreSQL local (mặc định của `docker-compose.yml`):**
  ```powershell
  docker compose up -d --build
  ```
- **Lưu lên Supabase qua Docker Compose (dùng file override `docker-compose.supabase.yml`, không bật container `postgres` local):**
  ```powershell
  docker compose -f docker-compose.yml -f docker-compose.supabase.yml up -d --build mqtt-broker api subscriber dashboard
  ```

Sau đó mở thêm 1 terminal chạy Vision (`python -m vision.main --stream --stream-host 127.0.0.1`), rồi truy cập `http://127.0.0.1:8080`.

---

## 5. Cấu hình 1 lần trên Supabase (Bảo mật & Hiển thị giờ Việt Nam)

Sau khi `backend.api` chạy lần đầu và tự tạo xong các bảng, mở **Supabase → SQL Editor** chạy 2 đoạn SQL sau:

### 5.1. Bật Row Level Security (chặn truy cập công khai qua REST API của Supabase)
```sql
ALTER TABLE public.posture_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.vision_heartbeats ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.schema_migrations ENABLE ROW LEVEL SECURITY;
```

### 5.2. Thêm cột giờ Việt Nam (UTC+7) tự động trong bảng `posture_events`
*(Cột `ts` giữ chuẩn UTC theo hợp đồng; cột `ts_vn` tự tính để dễ đọc trực tiếp trong Table Editor.)*
```sql
ALTER TABLE public.posture_events
  ADD COLUMN IF NOT EXISTS ts_vn TIMESTAMP
  GENERATED ALWAYS AS (ts AT TIME ZONE 'Asia/Ho_Chi_Minh') STORED;
```

Xem dữ liệu tại: **Supabase → Table Editor → `posture_events`**.

---

## 6. Xử lý lỗi thường gặp

| Triệu chứng | Nguyên nhân | Cách khắc phục |
| --- | --- | --- |
| `PermissionError: [WinError 10013]` ở cổng `8000` hoặc `8080` | Container Docker cũ đang chiếm cổng | Chạy `docker compose down` rồi bật riêng `docker compose up -d mqtt-broker` |
| Dashboard báo `lỗi mạng` / `502 Bad Gateway` | Chạy `web.app_web` trên Windows nhưng chưa đặt `BACKEND_URL` (mặc định trỏ `http://api:8000`) | Chạy lại Terminal 3 với `$env:BACKEND_URL="http://127.0.0.1:8000"; python -m web.app_web` |
| Bấm **Kết nối / Dừng camera** báo lỗi `503` | Thiếu `VISION_CONTROL_TOKEN` (≥ 32 ký tự) trong `.env` hoặc chưa restart API/Web | Thêm `VISION_CONTROL_TOKEN` vào `.env` và khởi động lại Terminal 1 & 3 |
| `vision.capture` báo timeout tới `192.168.1.10` | Terminal 4 chưa nạp `.env` trước khi chạy `vision.main` | Chạy dòng `Get-Content .env ...` ở Terminal 4 trước khi chạy `python -m vision.main` |
| `Video stream stale for >15s; reconnecting` | Có tab khác đang mở trực tiếp `http://<ESP32_IP>/stream`, hoặc ESP32-CAM treo | Đóng mọi tab mở trực tiếp `/stream` (chỉ xem qua `localhost:8081/video`), bấm nút **RST** trên ESP32-CAM |
| Ngồi thẳng nhưng báo `SLOUCHING` | `nominal_trunk_ratio` trong `vision/config.yaml` cao hơn tỉ lệ `R` thực tế của góc camera | Hạ `nominal_trunk_ratio` trong `vision/config.yaml` (ví dụ `1.20` hoặc theo giá trị `R` hiển thị trên video khi ngồi thẳng) rồi chạy lại Terminal 4 |

---

## 7. Chạy kiểm thử tự động

```powershell
# Kiểm tra JavaScript và bộ lọc Dashboard
node --check web/dashboard_utils.js
node --check web/app.js
node tests/test_dashboard_utils.cjs

# Chạy toàn bộ test Python
python -m pytest -q
```
