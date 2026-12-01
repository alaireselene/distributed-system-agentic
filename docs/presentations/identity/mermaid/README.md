# Sửa sơ đồ trong bài trình bày Identity

Khi sửa một slide, tìm tệp Mermaid của slide đó, xuất lại ảnh rồi thay ảnh trong CHITUP Slides. Giữ tỷ lệ ảnh để chữ và mũi tên không bị kéo dãn.

| Slide | Tệp cần sửa |
|---|---|
| 08 · Agent lấy token ở đâu? | `06-cap-token.mmd` |
| 10 · API kiểm tra token rồi xét quyền | `07-kiem-tra-quyen.mmd` |
| 11 · Ai cấp quyền? Ai kiểm tra quyền? | `08-quan-ly-quyen.mmd` |
| 14 · Token cũ khi quyền thay đổi | `11-quyen-thay-doi.mmd` |
| 16 · Identity ngừng chạy thì sao? | `12-identity-gian-doan.mmd` |
| 17 · Trình tự thay khóa ký | `13-xoay-khoa.mmd` |
| 21 · Kiểm tra JWT ở đâu trong luồng pull? | `10-broker-pull.mmd` |

Các tệp `01` đến `04` thuộc bản 8 slide. Tệp `05-ban-do-he-thong.mmd` lưu sơ đồ của slide 19 bản trước. Slide 19 hiện trình bày luồng liên nhóm bằng chữ trong Chitup. Tệp `09-goi-truc-tiep.mmd` lưu phương án từng dùng để thảo luận về luồng gọi trực tiếp.

## Xuất ảnh

Chạy trong thư mục này với Node.js và Chrome hoặc Chromium mà Mermaid CLI có thể dùng.

```bash
for src in *.mmd; do
  npx --yes --package @mermaid-js/mermaid-cli@11 mmdc \
    -i "$src" -c theme.json -b transparent -s 3 -w 1600 \
    -o "${src%.mmd}.png"
done
```

Dùng PNG khi chèn vào CHITUP Slides. Đổi phần mở rộng đầu ra thành `.svg` nếu công cụ bạn dùng nhận ảnh vector.

## Màu trong sơ đồ

`theme.json` dùng nền `#001514`, chữ trắng, điểm nhấn `#C2D076` và phông SF Pro Text. Cài SF Pro Text trên máy xuất ảnh để chữ trong sơ đồ khớp với slide. Màu hổ phách `#F3C77C` dùng cho chỗ cần giải thích hoặc còn chờ thống nhất. Màu đỏ nhạt `#FF9F9A` dùng cho nhánh từ chối. Bảng màu, icon và ảnh trong bài trình bày lấy từ Dark Minimalist của SlidesCarnival.
