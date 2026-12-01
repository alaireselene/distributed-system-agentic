# Vận hành Identity trên IRIS

Issuer của môi trường tích hợp là `https://identity.truongson.dev`. Cloudflare Tunnel IRIS chuyển hostname này đến `http://127.0.0.1:8011`. Rule `mi4304_identity_https` chuyển HTTP sang HTTPS riêng cho hostname Identity. Dịch vụ triển khai qua SSH `opsadmin@iris` và chạy dưới user `opsadmin` trong systemd.

| Thành phần | Đường dẫn |
| --- | --- |
| Unit | `mi4304-identity.service` |
| Phiên bản đang chạy | `/opt/mi4304-identity/current` |
| Các phiên bản đã cài | `/opt/mi4304-identity/releases` |
| Cấu hình issuer | `/etc/mi4304-identity.env` |
| Database chứa quyền, giá trị băm secret và khóa ký | `/var/lib/mi4304-identity/identity.sqlite3`, mode `0600` |

## Deploy và kiểm tra

Chạy `bash scripts/deploy-identity-iris.sh` từ repo sau khi đăng nhập SSH. Script cài một release mới, giữ database hiện có, kiểm tra health và metadata trên loopback, và quay lại release trước nếu kiểm tra thất bại. Sau deploy, kiểm tra ba URL từ một máy bên ngoài IRIS.

```bash
curl -fsS https://identity.truongson.dev/healthz
curl -fsS https://identity.truongson.dev/.well-known/oauth-authorization-server
curl -fsS https://identity.truongson.dev/.well-known/jwks.json
```

Khi cần quay lại sau một lỗi ứng dụng, trỏ symlink `current` về release đã xác nhận, khởi động lại unit và kiểm tra ba URL. Giữ database, issuer và tunnel đã cấu hình giữa các lần deploy. Database và bản sao lưu cần quyền truy cập tương đương vì chứa khóa ký.

## Cấp tài khoản

Với luồng tự động qua Registry (`POST /clients`), cấp một tài khoản dịch vụ cho backend Registry (chỉ làm một lần):

```bash
cd /opt/mi4304-identity/current
export AGENT_AUTH_DB=/var/lib/mi4304-identity/identity.sqlite3
install -d -m 0700 "$HOME/.local/state/mi4304-onboarding"
.venv/bin/python -m agent_auth.service add-client registry \
  --identity-scope identity:provision \
  --secret-file "$HOME/.local/state/mi4304-onboarding/registry.secret"
```

Khi cần cấp thủ công hoặc cấp quyền đặc biệt cho một agent cụ thể qua SSH bằng `opsadmin`, chọn ID đã được Registry xác nhận và file đích còn trống:

```bash
cd /opt/mi4304-identity/current
export AGENT_AUTH_DB=/var/lib/mi4304-identity/identity.sqlite3
install -d -m 0700 "$HOME/.local/state/mi4304-onboarding"
.venv/bin/python -m agent_auth.service add-client team_00_pilot \
  --broker-scope broker:send --broker-scope broker:receive --broker-scope broker:ack \
  --secret-file "$HOME/.local/state/mi4304-onboarding/team_00_pilot.secret"
```

Dùng `set-grants` với toàn bộ quyền cần giữ khi đổi quyền. Dùng `rotate-secret` với một file đích mới để thay secret. Secret cũ ngừng xin được token ngay sau khi lệnh thành công. Dùng `disable-client` để dừng cấp token cho agent. Token đã cấp có thể còn dùng đến khi hết hạn, tối đa 5 phút tính từ lúc cấp.

Để xoay khóa ký, chạy `publish-key` và kiểm tra `kid` mới xuất hiện trong JWKS qua HTTPS. Chờ ít nhất 65 giây kể từ lúc công bố rồi chạy `activate-key <kid>`. JWKS tiếp tục công bố khóa cũ cho đến khi các token đã cấp bằng khóa đó hết hạn. Chỉ dùng lệnh CLI từ SSH, giữ khóa riêng và secret ngoài repo, log và chat.
