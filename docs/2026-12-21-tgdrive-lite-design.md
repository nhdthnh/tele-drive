# TGDrive Lite — Thiết kế

Ngày: 2026-12-21

## Mục đích
Dùng tài khoản Telegram cá nhân làm kho lưu trữ cloud miễn phí, theo ý tưởng của
[Telegram-Drive](https://github.com/caamer20/Telegram-Drive), nhưng là bản gọn tự viết,
dễ đọc, dễ sửa. Chạy trên máy của bạn, dùng qua trình duyệt.

## Mục tiêu (bản đầu)
- Đăng nhập Telegram ngay trên trang web: số điện thoại → mã OTP → mật khẩu 2 lớp (nếu có).
- Tải file lên (kéo thả, nhiều file cùng lúc, có thanh tiến độ), tải về, xoá, đổi tên.
- Thư mục: tạo, đổi tên, xoá, di chuyển file giữa các thư mục. Có tìm file theo tên.
- File lớn hơn giới hạn của Telegram thì tự cắt thành nhiều phần khi tải lên và tự ghép lại khi tải về.
- Tuỳ chọn mã hoá từng file bằng mật khẩu, mã hoá trước khi gửi lên Telegram.
- Tự sao lưu danh mục file lên Telegram. Khi chuyển sang máy mới, đăng nhập là khôi phục được.

## Không làm (ở bản đầu)
App điện thoại, phát video trực tiếp, đồng bộ thư mục tự động, link chia sẻ, WebDAV,
nhiều người dùng.

## Điều phải tránh
- Lộ dữ liệu ra ngoài: server chỉ nghe trên `127.0.0.1`, không mở ra mạng.
- Mất file âm thầm: một file chỉ được đánh dấu "đã lưu" sau khi mọi phần đã lên Telegram thành công.
  Khi tải về thì kiểm tra lại mã băm SHA-256.
- Lưu mật khẩu mã hoá ở bất kỳ đâu.

## Các hướng đã cân nhắc
1. **Bản gọn tự viết bằng Python (đã chọn):** nhỏ, dễ sửa, làm nhanh, nhưng ít tính năng hơn.
2. **Cài luôn Telegram-Drive:** đủ tính năng ngay, nhưng muốn tuỳ biến phải sửa code Rust/React của một dự án hơn 600 file.
3. **Bot API thay vì tài khoản người dùng:** dễ thiết lập hơn, nhưng mỗi file chỉ gửi được 50 MB và tải về được 20 MB. Loại vì quá nhỏ.

## Cách làm (do mình chọn, bạn có thể sửa)
- **Công nghệ:** Python 3.11+, FastAPI + uvicorn, Telethon (MTProto), SQLite. Giao diện là một trang HTML/JS thuần, không cần build.
- **Nơi lưu:** một kênh riêng tư tên "TGDrive Storage", tự tạo lần đầu.
  Thư mục chỉ tồn tại trong danh mục SQLite, nên di chuyển hay đổi tên không phải tải lại file lên Telegram.
  Đây là điểm khác so với thiết kế mình nêu trước đó ("mỗi thư mục là một kênh").
- **Cắt file:** mỗi phần tối đa 1.900.000.000 byte, mỗi phần là một tin nhắn.
- **Mã hoá:** AES-256-GCM theo từng khối 4 MiB, khoá sinh từ mật khẩu bằng scrypt (có salt riêng cho mỗi file).
- **Danh mục:** SQLite gồm hai bảng: `folders`, và `files` kèm danh sách phần (message id, kích thước, sha256).
  Sau mỗi thay đổi (gộp lại trong 30 giây), một bản sao danh mục được tải lên kênh, bản cũ bị xoá.
  Khi máy chưa có danh mục, chương trình tìm bản sao lưu mới nhất trong kênh để khôi phục.
- **Cấu hình:** `api_id` và `api_hash` lấy từ my.telegram.org, nhập ở lần chạy đầu, lưu trong `.env`.
  File phiên đăng nhập nằm trên máy và không được commit.
- **Kiểm thử:** pytest cho phần cắt/ghép file, mã hoá và danh mục.
  Phần gọi Telegram tách thành một lớp riêng, có bản giả dùng khi test. Test với Telegram thật thì làm tay.

## Để người làm tự quyết
Bố cục giao diện chi tiết, số lượt tải song song, cách xử lý giới hạn tốc độ (FloodWait: chờ rồi thử lại).
