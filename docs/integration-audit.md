# Registry và Broker đang xử lý thế nào?

Ghi nhận dưới đây dựa trên các commit đã đọc. Dùng chúng để đặt câu hỏi với từng nhóm trước khi sửa hợp đồng tích hợp.

## Registry quản lý quyền sở hữu Agent Card

Đã đối chiếu `main` của Registry với hướng dẫn cập nhật tại commit `1f45d3fe5551fb65429926f94763991a665cc68d`. Hướng dẫn này bổ sung admission bằng join token và luồng Dashboard kết hợp Companion so với snapshot `8720104` đã đọc trước đó.

| Thao tác | Điều thấy trong mã |
|---|---|
| Đăng ký | Nhóm tự điền `agent_id` trong Agent Card. Với Registry chung, `POST /v1/agents` kiểm tra `X-Registry-Join-Token` khi tạo ID mới. Registry cấp ownership credential một lần. Khi đăng ký lại ID đã tồn tại, Registry yêu cầu credential đúng của card. |
| Dashboard và heartbeat | Dashboard cho tải ownership credential và cấu hình JSON sau khi tạo card. Chương trình agent chạy riêng. Companion, SDK hoặc chương trình gọi REST duy trì heartbeat. |
| Đọc | Discovery, lookup, status và health không gọi bước xác thực. |
| Cập nhật và giữ lease | PATCH, heartbeat, unregister và DELETE kiểm tra quyền sở hữu. Nếu lease đã hết hạn hoặc agent đã unregister, heartbeat trả `409`. SDK dùng phản hồi này để đăng ký lại. |

Khi bật JWT, cần chốt cách xác nhận người được phép dùng ID đã chọn, cách gắn `sub` với card và vai trò của join token trên luồng tạo mới. JWT và ownership credential đều đi qua header `Authorization`, nên hai nhóm cần thống nhất cách Companion và các client sẽ chuyển đổi. Giữ hành vi heartbeat, đăng ký lại, unregister và xóa card trong đợt thử. [Routes](https://github.com/HPHind110/agent-registry/blob/main/registry/routes.py) · [Xử lý Agent Card](https://github.com/HPHind110/agent-registry/blob/main/registry/service.py) · [Hợp đồng API](https://github.com/HPHind110/agent-registry/blob/1f45d3fe5551fb65429926f94763991a665cc68d/docs/api_contract.md) · [Companion](https://github.com/HPHind110/agent-registry/blob/main/docs/companion_onboarding.md)

## Broker nhận, giao và xác nhận tin

Đã đối chiếu nhánh `main` ngày 25/11/2026 tại commit `5c3ada750d3f0b630e9874abb8e3bb21ee813e4e`. Broker hỗ trợ cả push qua webhook và pull qua `GET /receive`. Hướng dẫn dành cho các nhóm agent dùng pull. Khi agent có route pull hoặc đang được Broker ghi nhận là polling, Broker giữ tin để agent tự lấy. Với agent có webhook và không ở chế độ pull, Broker gọi endpoint đã phân giải từ cấu hình hoặc Registry. Cả hai đường đều dùng ACK. [Lịch sử main](https://github.com/binhtutotet123-coder/message-broker/commits/main/) · [Chọn đường giao tin](https://github.com/binhtutotet123-coder/message-broker/blob/5c3ada750d3f0b630e9874abb8e3bb21ee813e4e/broker/broker.go#L117-L188) · [Giao qua webhook](https://github.com/binhtutotet123-coder/message-broker/blob/5c3ada750d3f0b630e9874abb8e3bb21ee813e4e/delivery.go#L24-L62)

Lần kiểm tra `GET /healthz` trước đó trả `200` với nội dung `ok`. Commit đang triển khai trên máy chủ và ca gửi, nhận, ACK vẫn cần xác nhận trên môi trường test. `GET /receive` ghi nhận poll và có thể lấy tin đang chờ.

| Thao tác | Điều thấy trong mã | Điểm cần chốt với nhóm Broker |
|---|---|---|
| `POST /send` | Broker kiểm tra envelope, tiếp nhận tin để giao sau và lấy `from` từ envelope. | Kiểm tra quyền gửi trước khi nhận tin. Chọn cách đối chiếu hoặc điền người gửi từ token đã xác minh. Giữ quy tắc lọc tin trùng. |
| `GET /receive` | Broker lấy `agent_id` từ query, ghi nhận agent đang pull và trả envelope kèm `trace_id`. | Kiểm tra danh tính trước khi chọn tin và ghi nhận lượt nhận. Chốt cách đưa danh tính người gửi đã xác minh vào phản hồi. |
| Push qua webhook | Broker gửi envelope tới endpoint đã phân giải, kèm `X-Trace-Id`, rồi chờ ACK. | Nếu release bao gồm push, chốt cách agent nhận xác thực Broker và nhận danh tính người gửi gốc đã xác minh. |
| `POST /messages/{message_id}/ack` và `POST /ack` | Hai route dùng chung handler. Handler so `agent_id` trong body với người nhận của tin. | Đối chiếu `agent_id` với danh tính đã xác minh trước khi cho ACK ở cả hai route. |
| Kết nối và xác thực | Go server dùng HTTP. Các handler send, receive và ACK trong commit này chưa xác minh JWT. | Chốt địa chỉ HTTPS để gửi token thật và cách kiểm tra dịch vụ đã sẵn sàng. Thống nhất phản hồi khi xác thực thất bại. |

Đề xuất nghiệm thu pull trước vì đây là luồng trong hướng dẫn cho các nhóm agent. Trước buổi thử, xác nhận commit triển khai, URL HTTPS, audience và scope theo thao tác, và quy tắc gắn danh tính đã xác minh vào `from` và `agent_id`. Chốt thêm push có nằm trong phạm vi release này hay không. [HTTP handlers](https://github.com/binhtutotet123-coder/message-broker/blob/5c3ada750d3f0b630e9874abb8e3bb21ee813e4e/api.go) · [Server](https://github.com/binhtutotet123-coder/message-broker/blob/5c3ada750d3f0b630e9874abb8e3bb21ee813e4e/main.go) · [Hướng dẫn kết nối](https://github.com/binhtutotet123-coder/message-broker/blob/5c3ada750d3f0b630e9874abb8e3bb21ee813e4e/docs/HUONG-DAN-KET-NOI.md)
