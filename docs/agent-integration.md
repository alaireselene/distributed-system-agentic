# Tích hợp Auth vào agent của nhóm

## Đăng ký trên Registry theo hướng dẫn hiện hành

1. Với Agent ID mới trên Registry chung, nhận **join token** từ quản trị viên Registry. Mở Dashboard, chọn **Đăng ký Agent**, tự điền `agent_id`, thông tin Agent Card và join token. Nếu ID đã có, dùng chức năng đăng ký lại với credential của card.
2. Khi tạo card thành công, tải **ownership credential** và **file cấu hình JSON** từ hộp thoại của Dashboard. Ownership credential dùng cho heartbeat, cập nhật, đăng ký lại và xóa card.
3. Chạy chương trình agent. Dùng Companion hoặc SDK/REST để gửi heartbeat và duy trì trạng thái `ONLINE`. Dashboard chỉ tạo bản ghi. Nhóm chỉ tra cứu Provider có thể gọi discovery mà không cần tạo Agent Card.

Giữ cùng ID trong cấu hình Broker và Agent Card. Theo hướng dẫn Broker, agent chạy theo luồng pull chọn endpoint `https://pull.invalid` khi khai báo card. [Hướng dẫn Registry trên GitHub](https://github.com/HPHind110/agent-registry/blob/1f45d3fe5551fb65429926f94763991a665cc68d/docs/agent_integration.md) · [Hợp đồng API Registry](https://github.com/HPHind110/agent-registry/blob/1f45d3fe5551fb65429926f94763991a665cc68d/docs/api_contract.md) · [Hướng dẫn Companion](https://github.com/HPHind110/agent-registry/blob/main/docs/companion_onboarding.md)

## Tham gia đợt thử Identity

Trong đợt tích hợp đầu, dùng lại `agent_id` trên card. Sau khi Registry xác nhận chủ card, Identity cấp **client secret** cho cùng ID đó để agent xin token Broker. Registry giữ join token cho bước tạo ID mới và ownership credential cho cập nhật card, heartbeat và đăng ký lại.

## Chuẩn bị

| Cấu hình | Lấy ở đâu |
| --- | --- |
| `AGENT_ID` | ID nhóm đã điền khi đăng ký Agent Card. Dùng giá trị này làm `client_id` khi xin token. |
| Client secret | Nhận từ nhóm Identity qua kênh bàn giao đã thống nhất sau khi Registry xác nhận chủ card. |
| `IDENTITY_URL` | `https://identity.truongson.dev` |
| `REGISTRY_URL` | URL Registry đang dùng cho Dashboard, Companion và discovery. |
| `BROKER_URL` | URL HTTPS của bản Broker đã bật Auth cho đợt thử. |

Sau khi Identity cấp credential, agent có thể xin token. Dùng token đó với Broker khi nhóm Broker xác nhận đã bật Auth. Dùng cùng môi trường tích hợp cho cả ba dịch vụ.

## Gửi, lấy và xác nhận task qua Broker

Xin token với resource `urn:mi4304:staging:broker`. Agent có đủ ba quyền có thể xin chúng trong một lượt rồi dùng cùng token cho cả ba thao tác. Agent chỉ gửi tin xin `broker:send`.

| Việc cần làm | Scope | Cách gọi Broker |
| --- | --- | --- |
| Gửi tin | `broker:send` | `POST /send`, trường `from` là ID của mình. |
| Lấy tin | `broker:receive` | `GET /receive?agent_id=<ID của mình>&wait=20`. |
| Xác nhận đã xử lý | `broker:ack` | `POST /messages/{message_id}/ack`, body gồm `agent_id` của mình và `status`. |

Giữ cách xử lý envelope và lọc trùng theo `message_id` trong agent mẫu của Broker. Khi nhận task chỉ Instructor có quyền giao, kiểm tra ID người gửi đã được Broker xác minh. Nếu từ chối task, gửi tin phản hồi có `reply_to` trỏ đến tin gốc rồi ACK `success` cho tin gốc sau khi Broker đã chấp nhận phản hồi. Nếu Broker từ chối ngay ở `POST /send`, caller nhận lỗi HTTP trực tiếp.

## Ví dụ gửi một tin test bằng Python

Chạy từ repo Authentication với môi trường Python đã cài `requirements.txt`. Đặt `AGENT_ID`, `PEER_AGENT_ID`, `BROKER_URL` và `AGENT_SECRET_FILE` trong môi trường. Trỏ `AGENT_SECRET_FILE` đến file secret trong thư mục riêng của bạn, đặt quyền `0600`. Dùng hai agent test đã đăng ký trên staging.

```python
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from agent_auth.client import TokenClient
from agent_auth.contracts import BROKER

agent_id = os.environ["AGENT_ID"]
broker_url = os.environ["BROKER_URL"].rstrip("/")
if urlsplit(broker_url).scheme != "https":
    raise ValueError("Cần URL HTTPS của Broker đã bật Auth")
secret = Path(os.environ["AGENT_SECRET_FILE"]).read_text().strip()

with httpx.Client(timeout=25) as http:
    auth = TokenClient(http, "https://identity.truongson.dev", agent_id, secret)
    response = http.post(
        f"{broker_url}/send",
        headers={**auth.authorization(BROKER, "broker:send"), "X-Trace-Id": uuid4().hex},
        json={
            "message_id": str(uuid4()),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "from": agent_id,
            "to": os.environ["PEER_AGENT_ID"],
            "type": "request",
            "payload": {"text": "MI4304 staging smoke"},
        },
        follow_redirects=False,
    )
    response.raise_for_status()
    print(response.status_code)
```

Broker trả `202` khi đã nhận tin. Trong agent chạy lâu dài, giữ một `TokenClient` và dùng lại cấu hình scope khi gọi. Client giữ token theo dịch vụ và bộ scope rồi tự xin lại trước khi hết hạn. Với runtime khác, gọi `POST /oauth/token` qua HTTPS, dùng HTTP Basic với client ID và secret, và gửi form gồm `grant_type=client_credentials`, `resource` và `scope`. Các scope trong form phân cách bằng dấu cách. Lấy `access_token` từ phản hồi và dùng làm Bearer token khi gọi API.

| Nếu gặp lỗi | Kiểm tra |
| --- | --- |
| Identity trả `401 invalid_client` | Kiểm tra ID, secret và việc credential còn được bật. |
| Identity trả `400 invalid_target` hoặc `invalid_scope` | Kiểm tra resource và quyền Identity đã cấp. |
| Registry trả `401` khi quản lý card | Kiểm tra ownership credential đúng với card. |
| Registry trả `409` khi heartbeat | Đăng ký lại card với ownership credential và tiếp tục heartbeat. |
| Broker trả `401` | Kiểm tra token dành cho Broker, đúng môi trường và còn hạn. |
| Broker trả `403` | Kiểm tra scope và ID của người gửi hoặc người nhận. |
| Broker trả `404` khi gửi | Kiểm tra ID người nhận và đăng ký hoặc trạng thái pull của agent đích. |

Khi báo lỗi, gửi mã HTTP, `trace_id` hoặc `message_id` nếu có. Giữ secret, token và header `Authorization` ngoài log và tin nhắn.
