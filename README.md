# TGDrive Lite

Dùng tài khoản Telegram của bạn làm kho lưu trữ cloud cá nhân. Ý tưởng lấy từ
[Telegram-Drive](https://github.com/caamer20/Telegram-Drive), đây là bản gọn tự viết bằng Python.

- Trang web chạy trên máy bạn (`http://127.0.0.1:8765`): kéo thả để tải lên, có thư mục, đổi tên, di chuyển, xoá, tìm kiếm.
- File được lưu trong một **kênh Telegram riêng tư** tên `TGDrive Storage`, tự tạo ở lần đầu.
- File lớn hơn 1,9 GB được tự cắt thành nhiều phần và tự ghép lại khi tải về.
- Mỗi lần tải về đều kiểm tra lại SHA-256 để chắc chắn file còn nguyên vẹn.
- Có thể **mã hoá** từng file bằng mật khẩu (AES-256-GCM, khoá sinh bằng scrypt) trước khi gửi lên Telegram.
- Danh mục file (SQLite) tự được **sao lưu lên kênh**. Sang máy mới chỉ cần đăng nhập là khôi phục được.

## Chọn nhiều file, sao chép / cắt / xoá hàng loạt

- **Bấm** một mục để chọn, **bấm đúp** để mở. **Ctrl + bấm** thêm/bỏ từng mục, **Shift + bấm** chọn cả dải,
  **kéo chuột trên vùng trống** để quét khung chọn (giữ Ctrl để cộng thêm). Điện thoại: nhấn giữ để chọn.
- Thanh thao tác hiện khi có mục được chọn: Sao chép, Cắt, Dán, Di chuyển tới…, Tải về, Xoá.
- Phím tắt: `Ctrl+A` chọn hết, `Ctrl+C` / `Ctrl+X` rồi mở thư mục đích và `Ctrl+V`, `Delete` xoá,
  `F2` đổi tên, `Enter` mở, `Esc` bỏ chọn, `Ctrl+Z` hoàn tác.
- **Sao chép** không tải lên lại: bản sao dùng chung dữ liệu trên Telegram, không tốn thêm dung lượng.
  Dữ liệu trên Telegram chỉ bị xoá khi không còn bản nào dùng tới.
- **Hoàn tác trong 10 giây** cho xoá, di chuyển, dán, đổi tên. File bị xoá chỉ thực sự xoá khỏi Telegram
  sau 10 giây; nếu tắt app trong lúc đó thì lần mở sau sẽ xoá nốt.

## Chia sẻ link công khai

- Bấm 🔗 trên một file hoặc thư mục (hoặc chọn 1 mục rồi bấm **🔗 Chia sẻ**), chọn thời hạn
  (không hết hạn / 1 / 7 / 30 ngày) → **Tạo link** → **Chép link**.
- Người nhận mở link `…/s/<mã>` mà **không cần đăng nhập** và chỉ thấy đúng mục được chia sẻ: tên file,
  ảnh thu nhỏ, nút **Tải xuống**, đổi kiểu xem lưới / danh sách, và các thư mục con nếu chia sẻ thư mục.
  Bấm vào file để **xem trước** toàn màn hình (ảnh, video, nhạc, PDF, văn bản) như trong app, có `←` `→`,
  trình chiếu ảnh và nút tải xuống.
  Không thấy gì khác trong Drive, không sửa / xoá / tải lên được.
- File mã hoá bằng mật khẩu không chia sẻ được, và bị ẩn khi nằm trong thư mục được chia sẻ.
- Quản lý và **thu hồi** link ở nút **🔗 Đã chia sẻ** trên thanh công cụ. Xoá file / thư mục thì link
  cũng hết hiệu lực.
- Link chỉ dùng được cho người khác khi app chạy trên máy chủ (Render); bản trên máy chỉ mở được ở máy đó.

## Xem trước

- Nút **▦ Lưới / ☰ Danh sách** đổi kiểu hiển thị. Chế độ lưới có ảnh thu nhỏ cho ảnh và video
  (ảnh thu nhỏ được lưu trong `data/thumbs`; file mã hoá không có ảnh thu nhỏ).
- Bấm vào file để mở trình xem toàn màn hình: ảnh (bấm để xem kích thước thật, cuộn chuột để zoom,
  **▶ Trình chiếu**), video (phát ngay, tua được, không cần tải hết), nhạc, PDF, văn bản (1 MB đầu).
- Phím tắt: `←` `→` chuyển file, `Esc` đóng, `I` thông tin, `S` trình chiếu. Trên điện thoại vuốt ngang để chuyển.
- File mã hoá: nhập mật khẩu, app giải mã ra file tạm để xem và xoá khi bạn chuyển file hoặc đóng.
- Video MKV chỉ phát được nếu bên trong là H.264/VP9 với âm thanh AAC/Opus; ảnh HEIC chưa xem được.
  Những file đó vẫn tải về được bình thường.

## Gửi file thẳng từ ứng dụng Telegram

Bạn có thể gửi file trực tiếp vào kênh `TGDrive Storage` bằng ứng dụng Telegram (điện thoại hoặc máy tính).
App tự quét kênh mỗi 60 giây (hoặc bấm **⟳ Đồng bộ**) và thêm các file đó vào thư mục **"Từ Telegram"**.
Sau đó bạn đổi tên, di chuyển, tải về như file bình thường; xoá trên web cũng xoá tin nhắn trong kênh.

Giới hạn: file gửi từ Telegram không có mã băm gốc nên không kiểm tra được toàn vẹn khi tải về,
không được mã hoá, và nếu xoá tin nhắn trực tiếp trong kênh thì web chưa tự gỡ file đó.

## Cài đặt

Cần Python 3.11 trở lên.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e .
```

> Nếu lệnh `venv` báo lỗi `ensurepip` (thường do đường dẫn thư mục quá dài trên Windows),
> hãy tạo venv ở một đường dẫn ngắn hơn, ví dụ `C:\venvs\tgdrive`.

## Lấy api_id và api_hash

1. Đăng nhập [my.telegram.org](https://my.telegram.org) bằng số điện thoại Telegram của bạn.
2. Mở **API development tools**, tạo một ứng dụng (tên tuỳ ý).
3. Chép `api_id` và `api_hash`. Ở lần chạy đầu, trang web sẽ hỏi hai giá trị này và lưu vào file `.env`.

## Chạy

```powershell
.venv\Scripts\python -m tgdrive
```

Trình duyệt sẽ tự mở `http://127.0.0.1:8765`. Lần đầu bạn nhập `api_id`/`api_hash`,
rồi số điện thoại, mã Telegram gửi về, và mật khẩu 2 lớp nếu có.

Muốn thử giao diện mà không đụng tới Telegram thật thì chạy chế độ giả.
Ở chế độ này mã đăng nhập là `12345`, mật khẩu 2 lớp là `pw`, và dữ liệu chỉ nằm trong bộ nhớ:

```powershell
$env:TGDRIVE_FAKE = "1"; .venv\Scripts\python -m tgdrive
```

## Đưa lên mạng bằng Render (miễn phí)

Chạy app trên [Render](https://render.com) để dùng từ bất kỳ đâu mà không cần bật máy. Trang web có
đăng nhập riêng: **mật khẩu của app + mã 6 số gửi vào Tin nhắn đã lưu (Saved Messages) Telegram** của bạn.
Trên máy chủ không có trang đăng nhập Telegram: phiên Telegram được tạo trên máy bạn rồi dán vào Render.

1. **Tạo phiên Telegram riêng cho máy chủ** (trên máy bạn, trong PowerShell):

   ```powershell
   C:\venvs\tgdrive\Scripts\python -m tgdrive new-session
   ```

   Nhập số điện thoại, mã Telegram và mật khẩu 2 lớp **ngay trong cửa sổ lệnh**. Lệnh in ra một chuỗi dài:
   đó là `TG_SESSION`. **Giữ bí mật**: ai có chuỗi này là vào được Telegram của bạn.
   Đây là phiên mới, tách khỏi phiên của app trên máy (Telegram huỷ phiên nếu một phiên chạy cùng lúc ở hai nơi).
   Thu hồi bất cứ lúc nào: Telegram → Cài đặt → Thiết bị.

2. **Render** → *New* → *Blueprint* → kết nối GitHub và chọn repo này. Render đọc `render.yaml` và hỏi:
   - `TG_API_ID`, `TG_API_HASH`: như trong file `.env` trên máy bạn.
   - `TG_SESSION`: chuỗi ở bước 1.
   - `TGDRIVE_PASSWORD`: mật khẩu đăng nhập trang web, **ít nhất 10 ký tự**, đừng dùng lại mật khẩu khác.

3. Mở địa chỉ Render cấp, dạng `https://tele-drive-xxxx.onrender.com`. Nhập mật khẩu → mở Telegram,
   vào **Tin nhắn đã lưu** lấy mã 6 số → đăng nhập. Trang nhớ đăng nhập 30 ngày trên thiết bị đó.
   Mỗi lần có người đăng nhập thành công, Telegram của bạn nhận một tin báo.

Lưu ý khi chạy trên Render miễn phí:
- App **ngủ sau 15 phút** không ai dùng; lần mở sau chờ khoảng 30–60 giây. File gửi thẳng vào kênh được
  đồng bộ khi app thức.
- Ổ đĩa bị xoá mỗi lần app ngủ: danh mục được sao lưu lên kênh Telegram sau mỗi thay đổi và tự khôi phục
  khi khởi động. Dữ liệu file luôn nằm trên Telegram.
- **Dùng một nơi tại một thời điểm**: nếu vừa dùng Render vừa dùng app trên máy, hai bên có danh mục riêng
  và có thể ghi đè nhau. Khi đã chuyển sang Render, hãy tắt app trên máy.
- Cấu hình miễn phí yếu (512 MB RAM): tải lên/tải về file lớn và mã hoá bằng mật khẩu sẽ chậm hơn trên máy.
- Đổi `TGDRIVE_PASSWORD` (hoặc `TGDRIVE_SECRET`) trên Render là mọi thiết bị đang đăng nhập bị đăng xuất.

## Dữ liệu nằm ở đâu

| Ở đâu | Nội dung |
| --- | --- |
| Kênh Telegram `TGDrive Storage` | Nội dung file và bản sao lưu danh mục (`#tgdrive-catalog`) |
| `data/catalog.db` | Danh mục thư mục và file |
| `data/tgdrive.session` | Phiên đăng nhập Telegram. **Giữ bí mật như mật khẩu.** |
| `.env` | `TG_API_ID`, `TG_API_HASH` |

## Giới hạn và lưu ý

- **Đừng xoá hay sửa tin nhắn trong kênh `TGDrive Storage`**, và đừng đổi tên kênh. Nếu đổi tên, ở máy mới app sẽ không tìm thấy kênh cũ.
- Telegram không cam kết giữ dữ liệu mãi mãi, và tài khoản bị khoá là mất hết.
  **Với file quan trọng, hãy giữ thêm một bản sao lưu ở nơi khác.**
- Quên mật khẩu mã hoá là mất file. Mật khẩu không được lưu ở bất kỳ đâu.
- Gói `cryptg` (cài sẵn theo dự án) giúp truyền file nhanh hơn rất nhiều. Nếu log báo
  `cryptg module not installed` thì chạy lại lệnh cài đặt.
- Tốc độ tải phụ thuộc vào giới hạn của Telegram. Khi Telegram yêu cầu chờ (FloodWait), app tự chờ rồi thử lại.
- Khi tải lên, file được chép vào `data/tmp` trước, và với file mã hoá thì có thêm một bản đã mã hoá.
  Ổ đĩa cần còn trống khoảng 2–3 lần dung lượng file.
- Server chỉ nghe trên `127.0.0.1` nên máy khác trong mạng không truy cập được.
- Chưa có: app điện thoại, phát video trực tiếp, đồng bộ thư mục, link chia sẻ.

## Phát triển

```powershell
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest -q
```

Cấu trúc:

| File | Vai trò |
| --- | --- |
| `tgdrive/catalog.py` | Danh mục SQLite |
| `tgdrive/chunking.py`, `tgdrive/crypto.py` | Cắt file, mã hoá |
| `tgdrive/service.py` | Tải lên, tải về, xoá, sao lưu |
| `tgdrive/telegram.py` | Telethon: đăng nhập và kênh lưu trữ |
| `tgdrive/app.py`, `tgdrive/static/` | Server web và giao diện |
