# Quyết định và điểm còn mở

Quy tắc cho agent: mục `OPEN` **không do agent tự chốt**. Dùng giá trị mặc định đề xuất (nếu có), ghi "giả định" trong báo cáo bàn giao, và hỏi con người. Khi con người chốt, cập nhật trạng thái thành `DECIDED` kèm ngày và người chốt, rồi cập nhật hợp đồng tương ứng.

## Điểm mở

| ID | Vấn đề | Mặc định đề xuất | Trạng thái |
| --- | --- | --- | --- |
| D-01 | Enum nhãn tư thế | `upright \| slouching \| leaning \| unknown` | OPEN (chốt ở mốc A) |
| D-02 | Suy luận tư thế khi hông bị che khuất | Ở góc `front` cần đủ cặp hông tin cậy mới dùng hình học thân (nếu chỉ còn một hông chập chờn thì xử lý như mất hông để tránh nhảy nhãn đột ngột); góc `side`/`oblique` có thể dùng một hông cùng bên nếu hình học đạt chất lượng. Khi mất cả hai hông ở `front`, chỉ fallback `leaning` khi vai nghiêng rõ hoặc vai nghiêng vừa kèm đường nối hai tai nghiêng cùng chiều; fallback này phát `angles.trunk = null`. Không suy luận `upright` hoặc `slouching` chỉ từ đầu/vai: live H1/H2/H3 có tín hiệu chồng lấp và ngưỡng gục sâu báo sai H3 (6/6), đồng thời bỏ sót H4 mất hông (0/21); các ca còn lại trả `unknown`. Tạm tắt fallback `slouching` cho đến khi bố trí camera thấy ít nhất một hông hoặc có tín hiệu mới được kiểm chứng. Ngưỡng `S`, `ear_tilt`, `nose_off` và confidence còn là ngưỡng thử nghiệm. | OPEN |
| D-03 | Cách gán `seat_id` | Vùng ghế định nghĩa trong `config.yaml`, gán theo trung điểm hông/vai | OPEN |
| D-04 | Tín hiệu "mất kết nối" cho dashboard | Topic heartbeat riêng `classroom/posture/heartbeat`; payload có timestamp và các seat được quan sát trong cửa sổ 10 giây; stale sau 10 giây | DECIDED (2026-12-21, người dùng chọn) |
| D-05 | Cổng và đường dẫn của stream (ví dụ cổng 81 `/stream`) | Ghi theo firmware thực tế vào `docs/stream_contract.md` | OPEN |
| D-06 | Polling hay WebSocket cho MVP | Polling (đơn giản hơn) | OPEN |
| D-07 | Stack backend và CSDL | PostgreSQL; backend Python kết nối qua Psycopg 3 | DECIDED (2026-11-09, người dùng chọn) |
| D-08 | Độ dài báo cáo (khoảng 40–60 trang theo ghi chú ảnh) | Xác nhận với giảng viên | OPEN |
| D-09 | Độ phân giải/FPS mặc định | Chốt sau đo ở tuần 3 | OPEN |
| D-10 | QoS, retain của MQTT; chu kỳ gửi hay gửi khi nhãn đổi | QoS 1, không retain; cấu hình được | OPEN |
| D-11 | Độ dài tối thiểu của `MQTT_PASSWORD` cho broker | Tối thiểu 12 ký tự; tiếp tục từ chối placeholder | DECIDED (2026-11-19, người dùng chọn) |
| D-12 | Điều khiển chạy/dừng Vision từ dashboard | `POST /api/vision/control` qua same-origin proxy có token server-side; MQTT `classroom/posture/control`, QoS 1, không retain; lệnh UUID `start/stop` | DECIDED (2026-12-21, người dùng xác nhận đã duyệt) |

## Đã chốt (từ tài liệu phân công)
- Ba khối module và cấu trúc thư mục như `ARCHITECTURE.md`.
- Topic mẫu `classroom/posture/events`; JSON mẫu; UTC; góc độ; không gửi ảnh/video.
- Không lưu video thô mặc định; dùng `seat_id`; thu dữ liệu có đồng ý.
- Mọi thay đổi qua PR nhỏ; hợp đồng chung đổi cần cả nhóm duyệt.
- Báo cáo 4 chương, tài liệu tham khảo IEEE.

## Nhật ký quyết định (ADR ngắn)
Thêm dòng mới ở cuối theo mẫu:
`YYYY-MM-DD | ID | Quyết định | Lý do | Người chốt`

2026-11-09 | D-07 | Chọn PostgreSQL làm CSDL backend | Người dùng chọn PostgreSQL; phù hợp lưu event tập trung khi tích hợp | Người dùng (TV3)
2026-11-19 | D-11 | MQTT_PASSWORD tối thiểu 12 ký tự và không chấp nhận placeholder | Tăng an toàn thông tin cấu hình broker | Người dùng
2026-12-21 | D-04 | Dùng heartbeat Vision riêng kèm active_seat_ids; dashboard stale sau 10 giây nếu heartbeat mất hoặc seat không được quan sát | Ngừng posture event lặp mà vẫn tách freshness khỏi lịch sử tư thế | Người dùng
2026-12-21 | D-12 | Điều khiển pipeline Vision qua API được token bảo vệ và topic MQTT riêng, QoS 1 không retain | Nút dashboard cần dừng capture, inference và publish mà không lộ MQTT credentials/token cho browser | Người dùng xác nhận đã duyệt
