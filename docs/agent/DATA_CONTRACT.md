# Hợp đồng dữ liệu (nguồn sự thật cho agent)

Trạng thái: **hợp đồng đang áp dụng**; đồng bộ với `docs/data_contract.md` và `docs/api_contract.md` trong repo. Nếu các bản hợp đồng lệch nhau, dừng và báo.
Chỉ đổi qua skill `change-contract`.

## 1. Camera → Vision
- ESP32-CAM phát MJPEG qua HTTP trong mạng thử nghiệm.
- Vision đọc URL từ biến môi trường `CAM_STREAM_URL`. Không ghi SSID/mật khẩu Wi-Fi trong mã.
- Cổng và đường dẫn cụ thể (ví dụ `/stream`) là mục `OPEN` D-05; ghi vào `docs/stream_contract.md` khi chốt.
- Độ phân giải/FPS chốt theo năng lực thiết bị (D-09).

## 2. Vision → MQTT
- Topic: `classroom/posture/events`
- Payload (một JSON mỗi sự kiện):

```json
{
  "event_id": "uuid",
  "ts": "2026-11-08T03:12:45Z",
  "seat_id": "S01",
  "label": "leaning",
  "angles": {"trunk": 18.4},
  "confidence": 0.91,
  "model": "yolov8n-pose",
  "occupant_id": "trk-a1b2c3d4e5f6-7"
}
```

| Trường | Kiểu | Quy tắc |
| --- | --- | --- |
| `event_id` | UUID string | Duy nhất; dùng chống trùng |
| `ts` | string ISO-8601 | **UTC** |
| `seat_id` | string | Mã vị trí, không phải tên/MSSV |
| `label` | string enum | Xem bên dưới (D-01) |
| `angles.trunk` | number \| null | **Độ**; có thể là `null` khi không đo được vector thân (ví dụ hông bị bàn che theo D-02), kể cả khi nhãn được phân loại bằng tín hiệu dự phòng hợp lệ (như `leaning` từ nghiêng vai) |
| `confidence` | number | Khoảng 0–1 |
| `model` | string | Tên model/phiên bản |
| `occupant_id` | string \| null | Mã tracking ẩn danh tạm thời, regex `[A-Za-z0-9_-]{1,32}`; nullable và optional để tương thích bản tin cũ. Không đại diện danh tính sinh viên. |

- Enum nhãn đề xuất MVP: `upright | slouching | leaning | unknown` (D-01). Ví dụ gốc dùng `leaning`.
- **Không** gửi ảnh/video/danh tính. Không thêm trường ngoài hợp đồng.
- QoS và retain: chốt trong `docs/data_contract.md`; mặc định đề xuất QoS 1, không retain. Vì QoS 1 có thể giao lặp, backend phải chống trùng.

### Vision heartbeat
- Topic riêng: `classroom/posture/heartbeat`.
- Payload: `{ "source_id": "vision", "ts": "<UTC ISO-8601>", "active_seat_ids": ["S01"] }`.
- `active_seat_ids` là các seat có pose được gán ít nhất một lần trong cửa sổ 10 giây gần nhất. Mảng rỗng nghĩa là không quan sát seat nào trong cửa sổ đó. Heartbeat chỉ chứng minh pipeline xử lý gần đây; seat chỉ được tính là vừa quan sát nếu xuất hiện trong mảng.
- Heartbeat không phải posture event, không ghi vào `posture_events`, không hiển thị trong history và không khẳng định danh tính.
- Publisher gửi tối đa mỗi 2 giây, QoS 1, không retain (giả định theo mặc định D-10; D-10 vẫn OPEN). Backend chỉ nhận timestamp không cũ hơn heartbeat hiện lưu.
- Khi thiếu `occupant_id`, Vision giới hạn cùng nhãn tại cùng seat tối đa một event mỗi 35 giây; Backend áp dụng giới hạn 30 giây để bảo vệ khi nhận publisher khác hoặc bản tin cũ. Đây là fallback chống tràn, không phải xác nhận cùng một người.

### Điều khiển pipeline Vision (D-12)
- Backend chỉ publish lên `classroom/posture/control`, QoS 1, `retain=false`; Vision subscribe QoS 1.
- JSON chỉ có `command_id` (UUID chuẩn) và `action` (`start` hoặc `stop`). Vision bỏ qua ID lệnh trùng trong tiến trình hiện tại.
- `stop` đóng capture nguồn, dừng inference và ngừng posture event/heartbeat. `start` mở lại nguồn đã cấu hình và reset trạng thái tư thế trong bộ nhớ. Lệnh không điều khiển nguồn điện ESP32-CAM.
- Lệnh không retain và không lưu bền; Vision offline sẽ bỏ lỡ lệnh. HTTP 202 xác nhận đã publish, không xác nhận Vision đã áp dụng.

## 3. MQTT → Backend → CSDL
- Backend xác thực schema; loại bỏ bản tin thiếu trường; lưu `event_id` duy nhất để tránh trùng; log bản tin lỗi (không log dữ liệu nhạy cảm).
- Bảng posture: `posture_events(id, event_id, ts, seat_id, label, trunk_angle, confidence, model_version, occupant_id)`; `occupant_id` nullable. Heartbeat lưu riêng trong `vision_heartbeats(source_id, ts, active_seat_ids)`.
- Chỉ mục gợi ý: theo `ts` và theo `(seat_id, ts)`.
- Không lưu khung hình. Bí mật nằm trong `.env` đã gitignore.

## 4. Backend → Web (REST)
- Tối thiểu: `GET /api/events/latest`, `GET /api/events?from=&to=&seat_id=`.
- Mỗi event response có `occupant_id` string hoặc null. Thêm endpoint `GET /api/status/vision` trả `{source_id, ts, active_seat_ids}`; khi chưa có heartbeat trả `ts: null` và mảng rỗng.
- `POST /api/vision/control` chấp nhận đúng `{"action":"start"}` hoặc `{"action":"stop"}`. Dashboard server tự thêm `X-Vision-Control-Token`; browser không nhận token. API trả 202 và `command_id` sau khi publish MQTT thành công.
- Tham số `from/to` là thời gian ISO-8601 UTC; có giới hạn số bản ghi.
- UI chỉ dùng API, không truy cập CSDL.
- Cách cập nhật: polling hoặc WebSocket, chọn một lần (D-06).

## 5. Biến môi trường (chỉ tên biến trong `.env.example`)
`CAM_STREAM_URL`, `MQTT_HOST`, `MQTT_PORT`, `MQTT_USERNAME`, `MQTT_PASSWORD`, `MQTT_TOPIC`, `MQTT_CONTROL_TOPIC`, `VISION_CONTROL_TOKEN`, `DB_URL`, cùng cấu hình vùng ghế/`seat_id` (trong config của `vision/`). Token control chỉ tồn tại trên server dashboard và API; giá trị thật không vào Git.

## 6. Quy ước chung
Thời gian UTC; góc độ; `seat_id` thay danh tính; trường tên `snake_case`; thay đổi tương thích ngược khi có thể (thêm trường tùy chọn thay vì đổi nghĩa trường cũ).
