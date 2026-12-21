# TGDrive Lite Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Một app web chạy cục bộ, dùng tài khoản Telegram của người dùng (một kênh riêng tư) làm kho lưu file, có thư mục, cắt file lớn, mã hoá tuỳ chọn và sao lưu danh mục.

**Architecture:** FastAPI phục vụ một trang HTML/JS thuần và một REST API trên `127.0.0.1:8765`. `DriveService` điều phối danh mục SQLite (`Catalog`), cắt file (`chunking`), mã hoá (`crypto`) và một `StorageBackend` trừu tượng. Bản thật là Telethon, còn khi test thì dùng bản giả lưu trong bộ nhớ.

**Tech Stack:** Python 3.14 (tương thích từ 3.11), FastAPI, uvicorn, python-multipart, Telethon, cryptography, pytest, pytest-asyncio, httpx.

**Spec:** `docs/2026-12-21-tgdrive-lite-design.md`

## Global Constraints

- Server chỉ bind `127.0.0.1`, không bao giờ bind `0.0.0.0`.
- Kích thước tối đa mỗi phần: `PART_SIZE = 1_900_000_000` byte. Mỗi phần là một tin nhắn trong kênh.
- Kênh lưu trữ tên `"TGDrive Storage"`, là kênh riêng tư, tự tạo lần đầu, id được lưu trong bảng `meta`.
- Mã hoá: AES-256-GCM, khối plaintext 4 MiB (`BLOCK = 4 * 1024 * 1024`), khoá sinh bằng scrypt (n=2**15, r=8, p=1, dklen=32) với salt 16 byte riêng cho mỗi file. Không lưu mật khẩu ở bất kỳ đâu.
- File chỉ ở trạng thái `ready` khi mọi phần đã lên Telegram. Khi tải về phải kiểm tra lại SHA-256 của plaintext.
- Sao lưu danh mục được gộp lại trong 30 giây. Mỗi bản sao lưu có caption `#tgdrive-catalog`, bản cũ bị xoá.
- Dữ liệu cục bộ nằm trong `data/`: `catalog.db`, `tgdrive.session`, `tmp/`. Cả `data/` và `.env` đều nằm trong `.gitignore`.
- `api_id` và `api_hash` lưu trong `.env` dưới hai khoá `TG_API_ID` và `TG_API_HASH`.
- Mọi chuỗi hiển thị trên giao diện đều bằng tiếng Việt.

## Review Focus

1. Nhập sai mật khẩu khi tải file mã hoá: báo lỗi "Sai mật khẩu" (HTTP 400), không tạo ra file hỏng. Test nằm ở Task 3.
2. App bị tắt giữa lúc đang tải lên: lần khởi động sau phải dọn các file đang ở trạng thái `uploading` và xoá các tin nhắn đã gửi một phần. File dở dang không bao giờ hiện trong danh sách. Test ở Task 3.
3. Trùng tên trong cùng thư mục (kể cả tên tiếng Việt có dấu): tự đổi thành `ten (1).ext`. Test ở Task 1.
4. File 0 byte: không có phần nào, tải về ra file rỗng, SHA-256 vẫn khớp. Test ở Task 3.
5. Chuyển một thư mục vào chính nó hoặc vào thư mục con của nó: bị từ chối. Test ở Task 1.

---

### Task 1: Khung dự án và danh mục SQLite

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `tgdrive/__init__.py`, `tgdrive/config.py`, `tgdrive/catalog.py`
- Test: `tests/test_catalog.py`

**Interfaces:**
- Produces:
  - `config.DATA_DIR: Path` (= `./data`), `config.load_api() -> tuple[int, str] | None`, `config.save_api(api_id: int, api_hash: str) -> None`
  - Dataclass `Folder(id: int, name: str, parent_id: int | None)`
  - Dataclass `FileEntry(id: int, folder_id: int | None, name: str, size: int, sha256: str, encrypted: bool, status: str, created_at: float)`
  - Dataclass `Part(file_id: int, idx: int, message_id: int, size: int)`
  - `class Catalog(path: Path)` với các method:
    `get_meta(key) -> str | None`, `set_meta(key, value)`,
    `create_folder(name, parent_id) -> Folder`, `rename_folder(id, name)`, `move_folder(id, new_parent_id)` (raise `ValueError` khi tạo vòng lặp),
    `delete_folder(id) -> list[int]` (xoá đệ quy, trả về message_id của mọi phần thuộc mọi file bên trong),
    `list_folder(folder_id) -> tuple[list[Folder], list[FileEntry]]` (chỉ file `ready`),
    `create_file(folder_id, name, size, sha256, encrypted) -> FileEntry` (status `uploading`, tự đổi tên khi trùng),
    `add_part(file_id, idx, message_id, size)`, `mark_ready(file_id)`, `get_file(id) -> FileEntry`, `get_parts(file_id) -> list[Part]` (theo idx),
    `rename_file(id, name)`, `move_file(id, folder_id)`, `delete_file(id) -> list[int]`,
    `search(q: str) -> list[FileEntry]` (không phân biệt hoa thường, chỉ file `ready`),
    `stale_uploads() -> list[FileEntry]`, `backup_to(dest: Path)` (dùng `sqlite3.Connection.backup`),
    `on_change: Callable[[], None] | None` (gọi sau mỗi thao tác ghi).

- [ ] **Step 1:** `git init`, tạo `pyproject.toml` (dependencies như Tech Stack, `[tool.pytest.ini_options] asyncio_mode="auto"`), `.gitignore` (`data/`, `.env`, `__pycache__/`, `.venv/`), tạo `.venv` và `pip install -e .[dev]`.
- [ ] **Step 2: Write failing tests** trong `tests/test_catalog.py`:
  - `test_duplicate_name_gets_suffix`: tạo `"báo cáo.pdf"` hai lần trong root → tên thứ hai là `"báo cáo (1).pdf"`, lần thứ ba là `"báo cáo (2).pdf"`.
  - `test_list_hides_uploading`: file chưa `mark_ready` không xuất hiện trong `list_folder(None)`, có xuất hiện trong `stale_uploads()`.
  - `test_move_folder_into_descendant_rejected`: A chứa B, `move_folder(A, B)` và `move_folder(A, A)` đều raise `ValueError`.
  - `test_delete_folder_returns_all_message_ids`: A/B có file với các phần message 10, 11 và A có file với phần 12 → `sorted(delete_folder(A)) == [10, 11, 12]`, sau đó `list_folder(None)` rỗng.
  - `test_search_case_insensitive`: `"Ảnh Tết.JPG"` tìm được bằng `"tết"`.
  - `test_on_change_called` và `test_backup_to_roundtrip` (mở bản sao lưu bằng `Catalog`, dữ liệu vẫn còn).
- [ ] **Step 3:** Chạy `pytest tests/test_catalog.py -v`, kỳ vọng FAIL (import error).
- [ ] **Step 4:** Implement `config.py` và `catalog.py`. Schema gồm `folders`, `files`, `parts` (PK `(file_id, idx)`), `meta`. Tìm kiếm không phân biệt hoa thường làm bằng `casefold()` trong Python vì `LOWER` của SQLite không xử lý được tiếng Việt.
- [ ] **Step 5:** Chạy `pytest tests/test_catalog.py -v`, kỳ vọng PASS.
- [ ] **Step 6:** Commit `"catalog: sqlite folders/files/parts"`.

### Task 2: Cắt file và mã hoá

**Files:**
- Create: `tgdrive/chunking.py`, `tgdrive/crypto.py`
- Test: `tests/test_chunking.py`, `tests/test_crypto.py`

**Interfaces:**
- Produces:
  - `chunking.PART_SIZE = 1_900_000_000`
  - `chunking.plan_parts(size: int, part_size: int = PART_SIZE) -> list[tuple[int, int]]` trả về danh sách `(offset, length)`. Với `size == 0` thì trả về `[]`.
  - `chunking.sha256_file(path: Path) -> str`
  - `crypto.encrypt_file(src: Path, dst: Path, password: str) -> None`
  - `crypto.decrypt_file(src: Path, dst: Path, password: str) -> None`, raise `crypto.WrongPassword` khi xác thực thất bại (sai mật khẩu hoặc dữ liệu hỏng). Khi lỗi thì xoá `dst`.

- [ ] **Step 1: Write failing tests:**
  - `test_plan_parts`: `plan_parts(0) == []`; `plan_parts(10, 4) == [(0,4),(4,4),(8,2)]`; `plan_parts(8, 4) == [(0,4),(4,4)]`.
  - `test_roundtrip` với kích thước 0, 1, `BLOCK`, `BLOCK*2+5`: giải mã ra đúng byte ban đầu.
  - `test_wrong_password_raises_and_no_output`: raise `WrongPassword` và `dst` không tồn tại.
  - `test_truncated_ciphertext_rejected`: cắt bỏ khối cuối → raise `WrongPassword`.
  - `test_same_input_different_ciphertext`: mã hoá hai lần ra hai ciphertext khác nhau (salt và nonce ngẫu nhiên).
- [ ] **Step 2:** Chạy test, kỳ vọng FAIL.
- [ ] **Step 3:** Implement. Định dạng: `b"TGDL1"` + salt(16) + nonce_prefix(8), sau đó là các khối `AESGCM.encrypt(nonce_prefix + counter.to_bytes(4,"big"), block, aad)`. `aad = b"last"` cho khối cuối và `b"more"` cho các khối khác. Luôn có ít nhất một khối, kể cả khi plaintext rỗng, để phát hiện việc bị cắt cụt.
- [ ] **Step 4:** Chạy test, kỳ vọng PASS.
- [ ] **Step 5:** Commit `"chunking + AES-GCM file encryption"`.

### Task 3: StorageBackend, bản giả và DriveService

**Files:**
- Create: `tgdrive/backend.py` (Protocol), `tgdrive/service.py`, `tests/fake_backend.py`
- Test: `tests/test_service.py`

**Interfaces:**
- Consumes: `Catalog`, `plan_parts`, `sha256_file`, `encrypt_file`, `decrypt_file`, `WrongPassword` (Task 1, 2)
- Produces:
  - `Progress = Callable[[int, int], None]` (đã xong, tổng)
  - `class StorageBackend(Protocol)` gồm các method async:
    `upload_part(path: Path, offset: int, length: int, filename: str, caption: str = "", progress: Progress | None = None) -> int` (message_id),
    `download_part(message_id: int, dest: Path, progress: Progress | None = None) -> None` (ghi nối tiếp vào `dest`),
    `delete_messages(ids: list[int]) -> None`,
    `find_latest_by_caption(caption: str) -> int | None`
  - `class DriveService(catalog: Catalog, backend: StorageBackend, tmp_dir: Path)`:
    `async upload(src: Path, folder_id: int | None, name: str, password: str | None, progress: Progress | None = None) -> FileEntry`,
    `async download(file_id: int, dest: Path, password: str | None, progress=None) -> None` (raise `WrongPassword`, hoặc `IntegrityError` khi SHA-256 không khớp),
    `async delete_file(file_id)`, `async delete_folder(folder_id)`,
    `async cleanup_stale()`, `async backup_catalog()`, `async restore_catalog_if_missing(db_path: Path) -> bool`
  - `CATALOG_CAPTION = "#tgdrive-catalog"`
  - `FakeBackend` lưu các phần trong `dict[int, bytes]`, có cờ `fail_after: int | None` để giả lập lỗi khi tải lên.

- [ ] **Step 1: Write failing tests** (dùng `FakeBackend` và `PART_SIZE` nhỏ, monkeypatch thành 10):
  - `test_upload_download_roundtrip_multi_part`: file 25 byte → 3 phần, tải về ra đúng nội dung, `status == "ready"`.
  - `test_encrypted_roundtrip` và `test_wrong_password` (raise `WrongPassword`, không tồn tại file `dest`).
  - `test_empty_file`: 0 phần, tải về ra file rỗng.
  - `test_failed_upload_left_uploading_then_cleanup`: `fail_after=1` → `upload` raise, file không hiện trong `list_folder`. Sau `cleanup_stale()` thì các message đã gửi bị xoá khỏi `FakeBackend` và file bị xoá khỏi catalog.
  - `test_corrupted_part_detected`: sửa một byte trong `FakeBackend` → `download` raise `IntegrityError`.
  - `test_delete_file_removes_messages`.
  - `test_backup_replaces_previous`: gọi `backup_catalog()` hai lần → chỉ còn một message mang caption `CATALOG_CAPTION`. `restore_catalog_if_missing` trên đường dẫn mới khôi phục được thư mục.
- [ ] **Step 2:** Chạy test, kỳ vọng FAIL.
- [ ] **Step 3:** Implement. Nếu có mật khẩu thì mã hoá vào `tmp_dir` trước rồi mới cắt phần. SHA-256 và `size` lưu trong catalog là của plaintext. Mọi file tạm được dọn trong `finally`.
- [ ] **Step 4:** Chạy `pytest -v`, kỳ vọng tất cả PASS.
- [ ] **Step 5:** Commit `"drive service with fake backend"`.

### Task 4: Telethon backend và đăng nhập

**Files:**
- Create: `tgdrive/telegram.py`
- Test: `tests/test_telegram_unit.py` (chỉ test phần không cần mạng)

**Interfaces:**
- Consumes: `StorageBackend` (Task 3), `Catalog.get_meta/set_meta`, `config`
- Produces:
  - `class TelegramSession(api_id: int, api_hash: str, session_path: Path)`:
    `async connect()`, `async is_authorized() -> bool`, `async send_code(phone: str)`,
    `async sign_in_code(code: str) -> Literal["ok", "password_needed"]`, `async sign_in_password(password: str)`,
    `async storage(catalog: Catalog) -> TelethonBackend` (tìm kênh qua `meta["channel_id"]`, nếu chưa có thì tạo kênh broadcast riêng tư `"TGDrive Storage"`)
  - `class TelethonBackend(StorageBackend)`
  - `class FileSlice` (file-like chỉ đọc đúng `[offset, offset+length)` của một file, có `name` và `size`, dùng cho `send_file(..., file_size=length, force_document=True)`)

- [ ] **Step 1:** Write failing test `test_file_slice_reads_only_range`: `read()`, `read(n)` và `seek(0)` đúng phạm vi, `size == length`.
- [ ] **Step 2:** Implement. Bọc mọi lệnh gọi Telegram trong `_retry`: gặp `FloodWaitError` thì `asyncio.sleep(e.seconds + 1)` rồi thử lại, tối đa 5 lần.
- [ ] **Step 3:** Chạy `pytest -v`, kỳ vọng PASS.
- [ ] **Step 4:** Commit `"telethon backend + login"`.

### Task 5: FastAPI app

**Files:**
- Create: `tgdrive/app.py`, `tgdrive/jobs.py`, `tgdrive/__main__.py`
- Test: `tests/test_api.py` (dùng `httpx.AsyncClient` với `ASGITransport`, `FakeBackend` và một `FakeSession` đã đăng nhập sẵn)

**Interfaces:**
- Consumes: `DriveService`, `Catalog`, `TelegramSession` (Task 1–4)
- Produces: `create_app(session_factory=None, data_dir: Path = DATA_DIR) -> FastAPI`. `python -m tgdrive` chạy uvicorn trên `127.0.0.1:8765` và mở trình duyệt.
- Các route (JSON):
  - `GET /api/status` → `{configured, authorized}`; `POST /api/config {api_id, api_hash}`;
    `POST /api/login/send-code {phone}`; `POST /api/login/code {code}` → `{result: "ok"|"password_needed"}`; `POST /api/login/password {password}`
  - `GET /api/list?folder_id=` → `{folders: [...], files: [...], path: [{id, name}]}`; `GET /api/search?q=`
  - `POST /api/folders {name, parent_id}`; `PATCH /api/folders/{id} {name?, parent_id?}` (vòng lặp → 400); `DELETE /api/folders/{id}`
  - `POST /api/upload` (multipart: `file`, `folder_id`, `password?`) → `{job_id}`. Server nhận file vào `tmp/`, sau đó tải lên Telegram ở nền. `GET /api/jobs` → danh sách `{id, kind, name, done, total, state: "running"|"done"|"error", error?}`
  - `PATCH /api/files/{id} {name?, folder_id?}`; `DELETE /api/files/{id}`
  - `POST /api/files/{id}/prepare {password?}` → `{token}` (sai mật khẩu → 400 `"Sai mật khẩu"`); `GET /api/downloads/{token}` trả file với `Content-Disposition` đúng tên gốc (RFC 5987), sau khi gửi xong thì xoá file tạm. Mật khẩu không bao giờ nằm trong URL.
  - Khi khởi động: nếu đã đăng nhập thì chạy `restore_catalog_if_missing` rồi `cleanup_stale`, và đăng ký `catalog.on_change` cho việc sao lưu gộp 30 giây.
- [ ] **Step 1: Write failing tests:** upload → job `done` → `list` thấy file; prepare + download ra đúng byte, có tên tiếng Việt trong header; prepare với sai mật khẩu → 400; `PATCH` thư mục tạo vòng lặp → 400; `GET /api/list` khi chưa đăng nhập → 401.
- [ ] **Step 2:** Implement, phục vụ `tgdrive/static/` tại `/`.
- [ ] **Step 3:** Chạy `pytest -v`, kỳ vọng PASS.
- [ ] **Step 4:** Commit `"fastapi app"`.

### Task 6: Giao diện web

**Files:**
- Create: `tgdrive/static/index.html`, `tgdrive/static/app.js`, `tgdrive/static/style.css`

- [ ] **Step 1:** Màn hình thiết lập: nhập `api_id` và `api_hash` kèm link tới my.telegram.org. Màn hình đăng nhập: số điện thoại → mã → mật khẩu 2 lớp.
- [ ] **Step 2:** Màn hình chính:
  - Thanh đường dẫn thư mục, ô tìm kiếm, nút "Thư mục mới" và "Tải lên".
  - Bảng file gồm tên, kích thước, ngày, biểu tượng khoá nếu mã hoá, và các hành động tải về / đổi tên / di chuyển / xoá (xoá có hỏi xác nhận).
  - Vùng kéo thả để tải lên, ô "Mã hoá bằng mật khẩu" tuỳ chọn.
  - Bảng tiến độ đọc `/api/jobs` mỗi giây.
  - Khi tải file đã mã hoá thì hỏi mật khẩu, gọi `prepare`, rồi chuyển trình duyệt tới `/api/downloads/{token}`.
- [ ] **Step 3:** Chạy `python -m tgdrive`, mở trong trình duyệt của app, kiểm tra các màn hình hiển thị đúng và không có lỗi console (dùng `FakeBackend` qua biến môi trường `TGDRIVE_FAKE=1`).
- [ ] **Step 4:** Commit `"web ui"`.

### Task 7: README và chạy thử với Telegram thật

- [ ] **Step 1:** Viết `README.md` (tiếng Việt): cài đặt, lấy `api_id`/`api_hash`, chạy, các giới hạn, cảnh báo nên giữ bản sao lưu riêng cho file quan trọng.
- [ ] **Step 2:** Người dùng tự đăng nhập bằng tài khoản thật (Claude không nhập mã hay mật khẩu). Sau đó kiểm tra: tải lên một file nhỏ, tải về và so sánh, mã hoá và giải mã, khởi động lại app thấy danh mục còn nguyên.
- [ ] **Step 3:** Commit `"readme"`.
