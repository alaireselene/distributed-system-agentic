# Phương án tích hợp Registry, Identity và Broker

**Đề xuất cho đợt đầu.** Giữ cách đăng ký và quản lý Agent Card hiện có của Registry. Dùng Identity để xác thực agent khi gửi, lấy tin và ACK qua Broker. Chọn luồng pull theo hướng dẫn Broker. Hai agent chạy thử trên staging trước khi mở cho các nhóm còn lại.

## Ba nhóm làm gì?

| Nhóm | Phụ trách trong đợt đầu |
| --- | --- |
| **Registry** | Vận hành Dashboard và API danh bạ. Quản trị viên cấp join token để tạo ID mới. Registry cấp ownership credential và file JSON cho chủ card. Companion, SDK hoặc REST dùng ownership credential để duy trì heartbeat. Đầu mối Registry xác nhận ID và chủ card của các agent tham gia thử cho Identity. |
| **Identity** | Dùng đúng ID đã được xác nhận làm `client_id`. Cấp client secret riêng và quyền Broker cho từng agent. Phát hành JWT, công bố khóa xác minh và xử lý đổi hoặc vô hiệu hóa secret. Issuer đã chạy tại `https://identity.truongson.dev`. |
| **Broker** | Tra người nhận theo cách hiện có. Bổ sung xác minh JWT trên send, receive và cả hai route ACK qua HTTPS. Giữ cơ chế queue, giao lại và ACK. Agent pull nhận envelope với danh tính người gửi đã được Broker xác minh. |

Cả ba dùng chung một giá trị `agent_id` cho cùng agent. Đầu mối Registry và Identity đối chiếu ID với nhóm đứng tên và xác nhận quyền quản lý card qua chức năng của Registry. Thông tin bàn giao giữa hai đầu mối gồm **ID, nhóm sở hữu và xác nhận của Registry**. Join token và ownership credential tiếp tục nằm trong luồng Registry. Credential và JWT của Identity dùng ở luồng Broker. Giữ ID đã cấp cố định cho cùng một nhóm trong đợt thử.

## Một lượt chạy của nhóm agent

1. **Đăng ký Registry.** Nhóm dùng join token do quản trị viên Registry cấp, mở Dashboard và khai Agent Card với ID của nhóm. Nhóm tải ownership credential và JSON, rồi chạy agent và duy trì heartbeat bằng Companion, SDK hoặc REST. Agent đã có card giữ nguyên ID và credential Registry. Với agent pull, hướng dẫn Broker dùng `https://pull.invalid` trong trường Endpoint. [Hướng dẫn Registry](https://github.com/HPHind110/agent-registry/blob/1f45d3fe5551fb65429926f94763991a665cc68d/docs/agent_integration.md) · [Hướng dẫn Companion](https://github.com/HPHind110/agent-registry/blob/main/docs/companion_onboarding.md) · [Hướng dẫn Broker](https://github.com/binhtutotet123-coder/message-broker/blob/5c3ada750d3f0b630e9874abb8e3bb21ee813e4e/docs/HUONG-DAN-KET-NOI.md)
2. **Bật quyền Broker.** Sau khi Registry xác nhận chủ card, Identity cấp client secret và các scope Broker cho agent đó qua cách bàn giao đã thống nhất. Agent dùng ID và client secret để tự xin token khi khởi động hoặc khi token sắp hết hạn.
3. **Tìm và gửi việc.** A tìm B qua Registry theo capability. A gửi việc cho B qua Broker bằng token của A. B tự pull, xử lý, gửi kết quả nếu cần và ACK bằng token của B. Một agent có đủ các scope có thể dùng cùng một token Broker cho nhiều lượt gửi, lấy tin và ACK.

Đăng ký Dashboard tạo bản ghi và credential quản lý card. Identity dùng thông tin chủ card do Registry xác nhận để quyết định cấp tài khoản. Trong lúc gửi và nhận tin, Broker xác minh JWT bằng khóa công khai đã cache từ Identity và tự kiểm tra quyền trên message. [Hướng dẫn dành cho nhóm agent](agent-integration.md)

## Hợp đồng Identity và Broker

Identity cấp token qua `POST /oauth/token` bằng `client_credentials`. Agent gửi client ID và secret bằng HTTP Basic, resource `urn:mi4304:staging:broker` và các scope được cấp. JWT có `sub` bằng `agent_id`, `aud` đúng resource Broker và thời hạn 5 phút. Broker cấu hình issuer, JWKS URL và audience. Kiểm tra chữ ký RS256, kiểu access token, issuer, audience và thời hạn trước khi dùng các claim. Đề xuất cache JWKS 60 giây. Giữ token và secret ngoài log. [Hợp đồng HTTP](architecture.md#hợp-đồng-http-đang-dùng) · [Vận hành Identity](iris-deployment.md)

| Route Broker | Scope | Quy tắc trước khi xử lý |
| --- | --- | --- |
| `POST /send` | `broker:send` | `from` phải trùng `sub` đã xác minh. Lưu danh tính từ token vào envelope. Giữ `202` khi nhận tin. |
| `GET /receive` | `broker:receive` | `agent_id` trong query phải trùng `sub` trước khi ghi nhận poll và lấy tin của ID đó. |
| `POST /messages/{message_id}/ack` và `POST /ack` | `broker:ack` | `agent_id` trong body phải trùng `sub` và người nhận đã lưu cho message. |
| `GET /healthz` | Không cần token | Dùng cho health check. |

Broker trả `401` khi token thiếu, sai, hết hạn hoặc dành cho API khác. Trả `403` khi token hợp lệ nhưng thiếu scope hoặc ID không khớp. Trả `503` nếu cần tải JWKS mà không lấy được khóa. Giữ lỗi nghiệp vụ và định dạng envelope hiện có. Dùng queue riêng cho thử nghiệm để mọi tin nhận đều đi qua kiểm tra danh tính. Giữ `X-Trace-Id`, `trace_id` và `message_id` để đối chiếu. [HTTP handlers Broker](https://github.com/binhtutotet123-coder/message-broker/blob/5c3ada750d3f0b630e9874abb8e3bb21ee813e4e/api.go) · [Bộ ca Auth mô phỏng](../tests/test_issuer_integration.py)

Nếu một loại task chỉ Instructor được giao, agent xử lý task đó kiểm tra danh tính Instructor theo chính sách của task. Broker xác nhận người gửi, còn agent quyết định xử lý hay trả tin từ chối. ACK cho Broker báo tin đã được xử lý.

## Nghiệm thu chung

Chọn hai agent test A và B. Registry xác nhận card và chủ sở hữu, Identity cấp tài khoản, Broker cấp URL HTTPS của bản có Auth. Chạy các ca dưới đây với cùng môi trường và lưu mã HTTP cùng mã đối chiếu.

| Ca | Kết quả cần thấy |
| --- | --- |
| Đăng ký và discovery | A, B có card, heartbeat duy trì trạng thái hoạt động, A tìm được B theo capability. |
| Gửi và nhận | A gửi được tin, B pull được tin và ACK. Envelope cho B biết người gửi đã được xác minh là A. |
| Từ chối theo token và quyền | Broker từ chối token thiếu, hết hạn hoặc sai audience bằng `401`. Token hợp lệ nhưng thiếu scope hoặc ID khai trong yêu cầu lệch danh tính đã xác minh trả `403`. Tin và trạng thái giao tin giữ nguyên. |
| Phục hồi | SDK hoặc Companion xử lý lease theo hành vi Registry hiện có. Broker giao lại tin theo hợp đồng và agent giữ cơ chế lọc trùng. |

Ba nhóm xác nhận đầu mối, hai ID test và mốc chạy chung. Sau khi ca thành công và ca bị từ chối đều đạt, phát hành hướng dẫn cùng URL HTTPS và cấu hình cho các nhóm agent.

## Đợt sau

Registry có thể chuyển thao tác ghi sang JWT với audience riêng `urn:mi4304:staging:registry` sau khi nhóm Registry thống nhất luồng cho Dashboard, Companion, join token và card cũ. Mỗi lần ghi vẫn phải kiểm tra chủ card và giữ hành vi heartbeat, re-register. Push qua webhook cũng cần một đợt riêng để agent đích xác thực Broker và nhận được danh tính gốc đã xác minh. [Đối chiếu hai dịch vụ](integration-audit.md)
