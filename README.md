# TGDrive Lite

Dùng tài khoản Telegram của bạn làm **kho lưu trữ cloud cá nhân, không giới hạn dung lượng**, với giao diện web
giống Google Drive. Ý tưởng lấy từ [Telegram-Drive](https://github.com/caamer20/Telegram-Drive); đây là bản gọn
tự viết bằng Python (FastAPI + Telethon).

- Kéo thả để tải lên, có thư mục, đổi tên, di chuyển, sao chép, xoá (hoàn tác trong 10 giây), tìm kiếm.
- **Thanh dung lượng** như Google Drive: đã dùng bao nhiêu GB, bao nhiêu %, còn lại bao nhiêu.
- **Tiến độ tải lên chi tiết**: %, số MB đã gửi, tốc độ, thời gian còn lại, huỷ được.
- **Giao diện sáng / tối** (hoặc tự theo máy).
- Xem trước ảnh / video / nhạc / PDF / văn bản ngay trên web, có ảnh thu nhỏ.
- **Link chia sẻ công khai** cho file hoặc thư mục, có thời hạn và thu hồi được.
- File lớn hơn 1,9 GB tự cắt nhỏ khi tải lên và tự ghép khi tải về; kiểm tra SHA-256 mỗi lần tải về.
- Tuỳ chọn **mã hoá từng file bằng mật khẩu** (AES-256-GCM, khoá sinh bằng scrypt).
- File nằm trong một **kênh Telegram riêng tư** `TGDrive Storage` (tự tạo). Danh mục cũng được sao lưu lên kênh,
  nên sang máy mới chỉ cần đăng nhập là có lại toàn bộ.
- Chạy trên máy của bạn. Muốn dùng từ điện thoại / nơi khác: **chạy tại nhà qua Tailscale** (miễn phí, không giới hạn
  băng thông), hoặc đưa lên Render.

---

## Bắt đầu nhanh (5 phút)

### 1. Cần có

- [Python 3.11 trở lên](https://www.python.org/downloads/) (Windows: tick **Add python.exe to PATH** khi cài).
- [Git](https://git-scm.com/downloads) (hoặc tải ZIP của repo trên GitHub).
- Một tài khoản Telegram.

### 2. Tải mã nguồn và cài đặt

**Windows (PowerShell):**

```powershell
git clone https://github.com/nhdthnh/tele-drive.git
cd tele-drive
python -m venv .venv
.venv\Scripts\python -m pip install -e .
```

**macOS / Linux:**

```bash
git clone https://github.com/nhdthnh/tele-drive.git
cd tele-drive
python3 -m venv .venv
.venv/bin/python -m pip install -e .
```

> Windows báo lỗi `ensurepip` khi tạo venv? Thường do đường dẫn thư mục quá dài. Tạo venv ở chỗ ngắn hơn,
> ví dụ `python -m venv C:\venvs\tgdrive`, rồi dùng `C:\venvs\tgdrive\Scripts\python` thay cho `.venv\Scripts\python`.

### 3. Lấy `api_id` và `api_hash` của Telegram

Mỗi người dùng tự lấy cặp khoá **của riêng mình** (không dùng chung, không đưa cho ai):

1. Đăng nhập [my.telegram.org](https://my.telegram.org) bằng số điện thoại Telegram.
2. Mở **API development tools**, tạo một ứng dụng (tên, mô tả tuỳ ý; Platform chọn *Desktop*).
3. Chép `api_id` (dãy số) và `api_hash` (chuỗi 32 ký tự).

Bạn không cần điền vào file nào: lần chạy đầu trang web sẽ hỏi và tự lưu vào `.env`.
(Nếu muốn điền tay: chép `.env.example` thành `.env` rồi điền.)

### 4. Chạy

```powershell
.venv\Scripts\python -m tgdrive
```

(macOS / Linux: `.venv/bin/python -m tgdrive`)

Trình duyệt tự mở `http://127.0.0.1:8765`. Lần đầu: nhập `api_id` / `api_hash` → số điện thoại (kèm `+84`) →
mã Telegram gửi vào **ứng dụng Telegram** (không phải SMS) → mật khẩu 2 lớp nếu có. Xong.

Lần sau chỉ cần chạy lại lệnh ở bước 4. Muốn cập nhật bản mới:

```powershell
git pull
.venv\Scripts\python -m pip install -e .
```

### Thử giao diện mà không đụng tới Telegram

Chế độ giả: dữ liệu chỉ nằm trong bộ nhớ, mã đăng nhập là `12345`, mật khẩu 2 lớp là `pw`.

```powershell
$env:TGDRIVE_FAKE = "1"; .venv\Scripts\python -m tgdrive
```

Muốn thử bằng **IP** (từ điện thoại, máy khác trong mạng hoặc qua Tailscale), chạy chế độ giả với `serve-lan`:

```powershell
$env:TGDRIVE_FAKE = "1"; .venv\Scripts\python -m tgdrive serve-lan
```

Cửa sổ in ra các địa chỉ (`http://192.168.…:8765`, `http://100.…:8765`). Đăng nhập bằng mật khẩu thử `tgdrive-test`,
còn mã 6 số được in ngay trong cửa sổ lệnh (dòng `[Saved Messages giả]`). Không đụng tới `.env` hay dữ liệu thật.
Tắt bằng `Ctrl+C`, rồi `Remove-Item Env:TGDRIVE_FAKE` để quay lại chạy thật.

---

## Thanh dung lượng

Góc trên bên phải có ô **☁ Bộ nhớ**: thanh tiến độ, phần trăm và dòng *Đã dùng X / Y*.
Bấm vào để xem chi tiết:

| Mục | Ý nghĩa |
| --- | --- |
| Đã dùng trên Telegram | Dung lượng thật nằm trong kênh. Bản sao không tính thêm vì dùng chung dữ liệu. |
| Giới hạn | Mức bạn tự đặt (Telegram **không giới hạn** tổng dung lượng). |
| Phần trăm / Còn lại | Tính theo giới hạn ở trên. Thanh chuyển vàng từ 75%, đỏ từ 90%. |
| Tổng kích thước file | Cộng kích thước mọi file đang thấy, kể cả bản sao. |
| Ổ đĩa máy chạy app còn trống | Ổ chứa thư mục `data/`. Khi tải lên cần trống khoảng 2–3 lần kích thước file. |

Vì Telegram không có "dung lượng tối đa", bạn tự đặt một mức để theo dõi giống Google Drive:

- **Trong app:** bấm ô Bộ nhớ → nhập số GB → **Lưu giới hạn**. Để trống là không giới hạn.
  Giá trị này lưu trong danh mục nên đi theo bạn sang máy khác và lên Render.
- **Hoặc bằng biến môi trường** `TGDRIVE_QUOTA_GB=100` (trong `.env` hoặc mục Environment trên Render).
  Mức đặt trong app được ưu tiên hơn.

Chưa đặt giới hạn thì thanh hiện *Đã dùng X · không giới hạn* với dấu ∞.

---

## Cách dùng

### Theo dõi tiến độ tải lên

Khung **Tiến độ** ở góc dưới bên phải hiện từng file qua 2 bước:

1. **Gửi lên máy chủ**: trình duyệt gửi file tới app. Có %, `1,7 GB / 4,0 GB · 6,4 MB/s`, thời gian còn lại,
   và nút **✕** để huỷ. Chạy trên máy thì bước này gần như tức thì; trên Render nó phụ thuộc mạng của bạn.
2. **Đẩy lên Telegram**: app gửi file vào kênh, cũng có %, tốc độ, thời gian còn lại. Bước này chạy trên máy chủ:
   đóng tab vẫn tiếp tục, mở lại trang vẫn thấy.

Tốc độ là trung bình 5 giây gần nhất nên số liệu không nhảy loạn. Đang có file tải lên mà đóng tab thì trình duyệt sẽ hỏi lại.

### Giao diện sáng / tối

Nút ở góc trên bên phải đổi vòng **◐ Tự động → ☀ Sáng → ☾ Tối**. *Tự động* theo cài đặt của máy.
Lựa chọn được nhớ trong trình duyệt và áp dụng cho cả trang chia sẻ công khai.

### Chọn nhiều, sao chép / cắt / xoá hàng loạt

- **Bấm** để chọn, **bấm đúp** để mở. **Ctrl + bấm** thêm/bỏ từng mục, **Shift + bấm** chọn cả dải,
  **kéo chuột trên vùng trống** để quét khung chọn. Điện thoại: nhấn giữ để chọn.
- Phím tắt: `Ctrl+A` chọn hết, `Ctrl+C` / `Ctrl+X` rồi `Ctrl+V` ở thư mục đích, `Delete` xoá, `F2` đổi tên,
  `Enter` mở, `Esc` bỏ chọn, `Ctrl+Z` hoàn tác.
- **Sao chép không tải lên lại** và không tốn thêm dung lượng. Dữ liệu trên Telegram chỉ bị xoá khi không còn bản nào dùng.
- **Hoàn tác trong 10 giây** cho xoá, di chuyển, dán, đổi tên.

### Xem trước

- **▦ Lưới / ☰ Danh sách** đổi kiểu hiển thị; chế độ lưới có ảnh thu nhỏ cho ảnh và video.
- Bấm vào file để xem toàn màn hình: ảnh (zoom, **▶ Trình chiếu**), video (tua được, không cần tải hết), nhạc, PDF, văn bản.
- Phím tắt: `←` `→` chuyển file, `Esc` đóng, `I` thông tin, `S` trình chiếu. Điện thoại: vuốt ngang.
- File mã hoá: nhập mật khẩu để xem. MKV chỉ phát được nếu là H.264/VP9 + AAC/Opus; HEIC chưa xem được (vẫn tải về được).

### Chia sẻ link công khai

- Bấm 🔗 trên file/thư mục → chọn thời hạn (không hết hạn / 1 / 7 / 30 ngày) → **Tạo link** → **Chép link**.
- Người nhận mở `…/s/<mã>` **không cần đăng nhập**, chỉ xem và tải đúng mục được chia sẻ.
- Quản lý / **thu hồi** ở nút **🔗 Đã chia sẻ**. Xoá file thì link cũng hết hiệu lực.
- File mã hoá không chia sẻ được. Link chỉ mở được từ máy khác khi app chạy trên máy chủ (Render).

### Gửi file thẳng từ ứng dụng Telegram

Gửi file vào kênh `TGDrive Storage` bằng Telegram trên điện thoại / máy tính. App quét kênh mỗi 60 giây
(hoặc bấm **⟳ Đồng bộ**) và đưa chúng vào thư mục **"Từ Telegram"**.
Các file này không được kiểm tra SHA-256, không mã hoá; xoá tin nhắn trong kênh thì web chưa tự gỡ.

---

## Dùng từ điện thoại / nơi khác: chạy tại nhà qua Tailscale (khuyên dùng, miễn phí)

App vẫn chạy trên máy tính ở nhà; [Tailscale](https://tailscale.com) (miễn phí cho cá nhân) nối máy đó với điện thoại,
laptop của bạn thành một mạng riêng được mã hoá, dùng được ở bất kỳ đâu có Internet.
Không ai tính tiền băng thông vì dữ liệu chỉ đi giữa máy bạn, Telegram và thiết bị của bạn; file lớn bao nhiêu cũng được.
App không lộ ra Internet công khai.

1. **Đăng nhập Telegram trên máy nhà một lần** (nếu chưa): chạy `.venv\Scripts\python -m tgdrive`,
   đăng nhập xong thì tắt cửa sổ (Ctrl+C).
2. **Cài Tailscale** trên máy nhà và trên điện thoại / laptop ([tải ở đây](https://tailscale.com/download)),
   đăng nhập **cùng một tài khoản** trên mọi thiết bị.
3. **Chạy ở chế độ mở cho thiết bị khác:**

   ```powershell
   .venv\Scripts\python -m tgdrive serve-lan
   ```

   Lần đầu app hỏi một **mật khẩu web** (ít nhất 10 ký tự), lưu vào `.env` cùng một khoá ký tự sinh.
   Windows có thể hỏi cho phép Python qua tường lửa: chọn **Allow**.
   Cửa sổ in ra các địa chỉ, ví dụ:

   ```
     http://100.75.10.20:8765  (Tailscale)
     http://192.168.1.22:8765
   ```

4. Trên điện thoại (đã bật Tailscale) mở địa chỉ **Tailscale** (`100.…`). Ở cùng mạng Wi-Fi nhà thì dùng được cả địa chỉ `192.168.…`.
   Đăng nhập bằng **mật khẩu web + mã 6 số gửi vào Tin nhắn đã lưu** trong Telegram, giống bản Render.
   Nếu bật MagicDNS của Tailscale, có thể dùng tên máy dạng `http://ten-may.tail-xxxx.ts.net:8765`.

**Tự chạy khi bật máy:** chạy `start-lan.bat` một lần bằng tay (để đặt mật khẩu), rồi nhấn `Win + R`, gõ `shell:startup`,
Enter, và đặt **lối tắt** (shortcut) của `start-lan.bat` vào thư mục vừa mở. Nhớ chỉnh Windows để máy **không tự ngủ**
khi cắm điện (Cài đặt → Hệ thống → Nguồn), nếu không thì máy ngủ là mất kết nối.

Chế độ này an toàn hơn chạy thường ở chỗ:
- **Luôn bắt đăng nhập** (mật khẩu + mã gửi vào Telegram của bạn), cho cả thiết bị trong nhà.
- Chỉ nhận truy cập bằng địa chỉ của chính máy này và tên Tailscale `*.ts.net`; tên miền lạ bị từ chối.
- Sai mật khẩu 5 lần từ một địa chỉ là khoá 15 phút; app dùng IP thật của kết nối nên không giả IP để đoán tiếp được.
- Khoá API không xem / sửa được qua web (đổi bằng ⚙ khi chạy `python -m tgdrive` thường trên chính máy đó).
- Link chia sẻ công khai chỉ mở được với thiết bị trong mạng Tailscale / LAN của bạn.

> Đừng tự mở cổng 8765 trên router (port forwarding) để đưa app ra Internet: dùng Tailscale.
> Muốn đổi mật khẩu web: sửa `TGDRIVE_PASSWORD` trong `.env` rồi chạy lại (mọi thiết bị bị đăng xuất).

## Đưa lên mạng bằng Render

> **Lưu ý băng thông:** gói Hobby của Render chỉ có **5 GB băng thông ra mỗi tháng**. Mỗi file tải lên cũng tốn
> băng thông (máy chủ phải đẩy file sang Telegram), nên chép vài file lớn là bị khoá tới tháng sau hoặc phải trả theo GB.
> Với nhu cầu chép file lớn, hãy dùng cách chạy tại nhà qua Tailscale ở trên.

Để dùng từ điện thoại / máy khác mà không cần bật máy. Trang web có đăng nhập riêng:
**mật khẩu của app + mã 6 số gửi vào Tin nhắn đã lưu (Saved Messages)** của bạn.

1. **Fork** repo này về GitHub của bạn (nút *Fork* góc trên bên phải).
2. **Tạo phiên Telegram riêng cho máy chủ** (trên máy bạn, sau khi đã cài ở phần Bắt đầu nhanh):

   ```powershell
   .venv\Scripts\python -m tgdrive new-session
   ```

   Nhập số điện thoại, mã, mật khẩu 2 lớp ngay trong cửa sổ lệnh. Lệnh in ra một chuỗi dài: đó là `TG_SESSION`.

3. **Render** → *New* → *Blueprint* → chọn repo vừa fork. Render đọc `render.yaml` và hỏi:

   | Biến | Giá trị |
   | --- | --- |
   | `TG_API_ID`, `TG_API_HASH` | Như ở bước 3 phần Bắt đầu nhanh |
   | `TG_SESSION` | Chuỗi ở bước 2 |
   | `TGDRIVE_PASSWORD` | Mật khẩu đăng nhập web, **ít nhất 10 ký tự**, không dùng lại mật khẩu khác / số điện thoại |

   `TGDRIVE_SECRET` Render tự tạo. Muốn có giới hạn dung lượng thì thêm `TGDRIVE_QUOTA_GB` ở mục *Environment*
   (hoặc đặt trong app).

4. Mở địa chỉ Render cấp (`https://tele-drive-xxxx.onrender.com`) → nhập mật khẩu → lấy mã 6 số trong
   **Tin nhắn đã lưu** → đăng nhập. Mỗi lần đăng nhập thành công Telegram báo cho bạn.

Lưu ý với gói miễn phí:
- App **ngủ sau 15 phút** không dùng; lần mở sau chờ 30–60 giây.
- Ổ đĩa bị xoá khi app ngủ: danh mục tự sao lưu lên kênh sau mỗi thay đổi và tự khôi phục khi khởi động.
- **Dùng một nơi tại một thời điểm**: chạy cả Render lẫn app trên máy thì hai danh mục có thể ghi đè nhau.
- 512 MB RAM: file lớn và mã hoá chậm hơn trên máy.
- Đổi `TGDRIVE_PASSWORD` hoặc `TGDRIVE_SECRET` là mọi thiết bị bị đăng xuất.

---

## Đổi api_id / api_hash

**Chạy trên máy:** bấm **⚙** (góc trên bên phải) → nhập `api_id` và `api_hash` mới → tick xác nhận →
**Đổi khoá và đăng nhập lại**. App sẽ:

1. Kiểm tra định dạng (`api_id` là số, `api_hash` đúng 32 ký tự 0-9 a-f), chờ cho xong mọi lượt tải lên / tải về.
2. Sao lưu danh mục lên Telegram.
3. **Đăng xuất và thu hồi phiên Telegram cũ** ngay trên máy chủ Telegram, xoá file phiên trên máy.
4. Ghi khoá mới vào `.env` (ghi nguyên khối; Linux/macOS đặt quyền `600`, chỉ chủ máy đọc được).
5. Đưa bạn về trang đăng nhập: số điện thoại → mã Telegram → mật khẩu 2 lớp. File và thư mục vẫn còn nguyên.

Vì sao làm vậy:
- `api_hash` **không bao giờ được gửi ngược ra trình duyệt**: trang Cài đặt chỉ hiện 4 ký tự cuối để bạn nhận ra khoá nào đang dùng.
- Đổi khoá bắt buộc đăng nhập lại bằng mã gửi vào Telegram của bạn, nên ai đó dùng được trình duyệt của bạn
  cũng không thể âm thầm đổi app sang khoá của họ mà vẫn giữ quyền vào tài khoản.
- Sau lần thiết lập đầu, trang thiết lập không ghi đè khoá được nữa; chỉ đổi qua ⚙ với các bước trên.
- Mọi lệnh ghi đều cần header riêng `X-TGDrive`, nên trang web lạ mở trong cùng trình duyệt không gửi lệnh tới app được.

**Chạy trên Render (máy chủ):** trang web **không đọc và không sửa** khoá API. Đổi ở Render → *Environment*:
`TG_API_ID`, `TG_API_HASH`, và tạo lại `TG_SESSION` bằng `python -m tgdrive new-session` với khoá mới.
Lý do: ổ đĩa Render bị xoá khi ngủ, và để trang web công khai sửa được khoá là mở thêm một đường tấn công.

**Nếu đặt `TG_API_ID` / `TG_API_HASH` bằng biến môi trường hệ thống** thì chúng được ưu tiên hơn `.env`;
⚙ sẽ báo và bạn đổi ở biến môi trường rồi khởi động lại app.

> Không có hệ thống nào an toàn tuyệt đối 100%. Điểm yếu thật sự thường không nằm ở `api_hash`,
> mà ở **file phiên / `TG_SESSION`** (cho vào thẳng tài khoản Telegram) và ở chính máy tính của bạn:
> ai có quyền đọc thư mục `data/` hoặc cài được phần mềm độc hại trên máy thì lấy được phiên.
> Hãy khoá máy, bật mật khẩu 2 lớp cho Telegram, và xem phần dưới đây.

## Bảo mật: đọc kỹ

- **`TG_SESSION`, file `data/tgdrive.session`, `TG_API_HASH`, `TGDRIVE_PASSWORD`, `TGDRIVE_SECRET` là bí mật.**
  Ai có `TG_SESSION` hoặc file session là vào được **toàn bộ Telegram** của bạn.
  Đừng chụp màn hình, dán vào chat, commit lên GitHub hay gửi cho ai.
- Lỡ để lộ: Telegram → **Cài đặt → Thiết bị** → chấm dứt phiên lạ / phiên máy chủ, chạy lại `new-session`,
  rồi đổi `TGDRIVE_PASSWORD` và `TGDRIVE_SECRET` trên Render.
- `.env` và `data/` đã nằm trong `.gitignore`. Đừng xoá hai dòng đó.
- Bật **mật khẩu 2 lớp** (Cài đặt → Quyền riêng tư → Xác minh 2 bước) cho Telegram: lộ mã đăng nhập vẫn chưa vào được.
- Thỉnh thoảng xem Telegram → **Cài đặt → Thiết bị** và chấm dứt phiên bạn không nhận ra.
- `python -m tgdrive` chỉ nghe ở `127.0.0.1`, máy khác không vào được. Muốn mở cho thiết bị khác thì dùng
  `serve-lan` (luôn có mật khẩu). Chạy công khai (`0.0.0.0`) mà thiếu mật khẩu thì app từ chối khởi động.

---

## Biến môi trường

| Biến | Mặc định | Ý nghĩa |
| --- | --- | --- |
| `TG_API_ID`, `TG_API_HASH` | (hỏi trên web, lưu `.env`) | Khoá API Telegram của bạn |
| `TG_SESSION` | | Phiên Telegram dạng chuỗi (máy chủ) |
| `TGDRIVE_PASSWORD`, `TGDRIVE_SECRET` | | Bật đăng nhập web (bắt buộc khi chạy công khai) |
| `TGDRIVE_QUOTA_GB` | không giới hạn | Giới hạn dung lượng cho thanh Bộ nhớ (đọc cả từ `.env`) |
| `TGDRIVE_HOST` / `TGDRIVE_PORT` | `127.0.0.1` / `8765` | Địa chỉ và cổng (Render dùng `PORT`) |
| `TGDRIVE_HOSTS` | | Tên miền được phép, phân cách bằng dấu phẩy |
| `TGDRIVE_HOME` | thư mục hiện tại | Nơi chứa `data/` và `.env` |
| `TGDRIVE_BACKUP_DELAY` | `30` | Số giây chờ trước khi sao lưu danh mục lên Telegram |
| `TGDRIVE_NO_BROWSER` | | `1` = không tự mở trình duyệt |
| `TGDRIVE_FAKE` | | `1` = chế độ giả, không kết nối Telegram |

## Dữ liệu nằm ở đâu

| Ở đâu | Nội dung |
| --- | --- |
| Kênh Telegram `TGDrive Storage` | Nội dung file và bản sao lưu danh mục (`#tgdrive-catalog`) |
| `data/catalog.db` | Danh mục thư mục, file, link chia sẻ, giới hạn dung lượng |
| `data/tgdrive.session` | Phiên đăng nhập Telegram. **Giữ bí mật như mật khẩu.** |
| `data/thumbs`, `data/tmp` | Ảnh thu nhỏ, file tạm khi tải lên / tải về |
| `.env` | `TG_API_ID`, `TG_API_HASH` và các biến tuỳ chọn |

## Giới hạn và lưu ý

- **Đừng xoá, sửa tin nhắn hay đổi tên kênh `TGDrive Storage`.** Đổi tên thì máy mới không tìm thấy kênh cũ.
- Telegram không cam kết giữ dữ liệu mãi mãi; tài khoản bị khoá là mất hết. **File quan trọng hãy có thêm bản sao ở nơi khác.**
- Quên mật khẩu mã hoá là mất file: mật khẩu không được lưu ở đâu cả.
- Tốc độ phụ thuộc giới hạn của Telegram; khi bị yêu cầu chờ (FloodWait) app tự chờ rồi thử lại.
  Log báo `cryptg module not installed` thì chạy lại lệnh cài đặt (cryptg giúp truyền nhanh hơn nhiều).

## Gặp lỗi thường gặp

| Hiện tượng | Cách xử lý |
| --- | --- |
| `python` không được nhận diện | Cài lại Python và tick *Add to PATH*, hoặc dùng `py` thay cho `python` |
| Cổng 8765 đang bận | App đã chạy ở cửa sổ khác, hoặc đặt `TGDRIVE_PORT=8766` |
| Không nhận được mã đăng nhập | Mã gửi vào **ứng dụng Telegram** (tài khoản "Telegram"), không phải SMS |
| Phiên Telegram bị huỷ đột ngột | Cùng một phiên chạy ở hai nơi; mỗi nơi cần phiên riêng (`new-session` cho máy chủ) |

## Phát triển

```powershell
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```

Cấu trúc:

| Thư mục / file | Vai trò |
| --- | --- |
| `tgdrive/app.py` | API FastAPI và các route web |
| `tgdrive/catalog.py` | Danh mục SQLite (thư mục, file, chia sẻ, thống kê dung lượng) |
| `tgdrive/service.py` | Tải lên / tải về, cắt nhỏ, mã hoá, sao lưu danh mục |
| `tgdrive/telegram.py` | Kết nối Telegram (Telethon) |
| `tgdrive/lan.py` | Chế độ `serve-lan` (chạy tại nhà, mở qua Tailscale / LAN) |
| `tgdrive/fake_backend.py` | Telegram giả cho test và `TGDRIVE_FAKE=1` |
| `tgdrive/static/` | Giao diện web (HTML/CSS/JS thuần, không cần build) |
| `tests/` | Bộ test pytest |
