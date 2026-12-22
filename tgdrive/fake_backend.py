"""Backend giả lưu trong bộ nhớ: dùng cho test và chế độ TGDRIVE_FAKE=1."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Callable

from .backend import Progress, RemoteFile


@dataclass
class FakeMessage:
    data: bytes
    filename: str | None
    caption: str
    ext: str = ""
    thumb: bytes | None = None
    media_id: int | None = None


class FakeBackend:
    def __init__(self) -> None:
        self.messages: dict[int, FakeMessage] = {}
        self._next = 1
        self.fail_after: int | None = None
        self.lose_ack_after: int | None = None  # lưu tin nhắn nhưng báo lỗi mạng
        self.after_upload: Callable[[], None] | None = None
        self.uploads = 0
        self.downloads = 0
        self.range_reads = 0

    async def upload_part(self, path: Path, offset: int, length: int, filename: str,
                          caption: str = "", progress: Progress | None = None) -> int:
        if self.fail_after is not None and self.uploads >= self.fail_after:
            raise ConnectionError("giả lập mất mạng")
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read(length)
        assert len(data) == length
        mid = self._next
        self._next += 1
        self.messages[mid] = FakeMessage(data, filename, caption)
        self.uploads += 1
        if self.after_upload:
            self.after_upload()
        if self.lose_ack_after is not None and self.uploads > self.lose_ack_after:
            raise ConnectionError("giả lập mất kết nối sau khi gửi")
        if progress:
            progress(length, length)
        return mid

    async def download_part(self, message_id: int, dest: Path, progress: Progress | None = None) -> None:
        msg = self.messages[message_id]
        self.downloads += 1
        with open(dest, "ab") as f:
            f.write(msg.data)
        if progress:
            progress(len(msg.data), len(msg.data))

    async def delete_messages(self, ids: list[int]) -> None:
        for i in ids:
            self.messages.pop(i, None)

    async def read_head(self, message_id: int, n: int) -> bytes:
        return self.messages[message_id].data[:n]

    async def find_by_caption_prefix(self, prefix: str) -> list[int]:
        return [i for i, m in self.messages.items() if m.caption.startswith(prefix)]

    async def read_range(self, message_id: int, offset: int, length: int) -> AsyncIterator[bytes]:
        self.range_reads += 1
        data = self.messages[message_id].data[offset:offset + length]
        for i in range(0, len(data), 7):  # trả từng mẩu nhỏ như mạng thật
            yield data[i:i + 7]

    async def get_thumb(self, message_id: int) -> bytes | None:
        return self.messages[message_id].thumb

    def add_external(self, data: bytes, filename: str | None, ext: str = "", caption: str = "",
                     thumb: bytes | None = None, media_id: int | None = None) -> int:
        """Giả lập người dùng gửi file thẳng vào kênh bằng ứng dụng Telegram."""
        mid = self._next
        self._next += 1
        self.messages[mid] = FakeMessage(data, filename, caption, ext, thumb, media_id)
        return mid

    async def list_files(self, min_id: int) -> list[RemoteFile]:
        return [RemoteFile(i, m.filename, m.ext, len(m.data), m.caption, m.media_id)
                for i, m in sorted(self.messages.items()) if i > min_id]

    async def find_latest_by_caption(self, caption: str) -> int | None:
        ids = [i for i, m in self.messages.items() if m.caption == caption]
        return max(ids) if ids else None


class FakeSession:
    """Phiên đăng nhập giả: mã OTP là "12345", mật khẩu 2 lớp là "pw" (chỉ dùng khi test)."""

    def __init__(self, authorized: bool = True, needs_password: bool = False) -> None:
        self.authorized = authorized
        self.needs_password = needs_password
        self.backend = FakeBackend()
        self.backend.channel_id = 1  # type: ignore[attr-defined]
        self.stage = "done" if authorized else "phone"
        self.notes: list[str] = []  # tin nhắn gửi vào Saved Messages

    async def notify(self, text: str) -> None:
        self.notes.append(text)
        print("[Saved Messages giả]", text.replace("\n", " | "), flush=True)

    def login_stage(self) -> str:
        return self.stage

    async def is_authorized(self) -> bool:
        return self.authorized

    async def send_code(self, phone: str, force: bool = False) -> None:
        if not phone.strip():
            raise ValueError("Số điện thoại không hợp lệ")
        self.stage = "code"

    async def sign_in_code(self, code: str) -> str:
        if code.strip() != "12345":
            raise ValueError("Mã không đúng")
        if self.needs_password:
            self.stage = "password"
            return "password_needed"
        self.authorized, self.stage = True, "done"
        return "ok"

    async def sign_in_password(self, password: str) -> None:
        if password != "pw":
            raise ValueError("Sai mật khẩu")
        self.authorized, self.stage = True, "done"

    async def log_out(self) -> None:
        self.authorized, self.stage = False, "phone"

    async def storage(self, channel_id: int | None) -> FakeBackend:
        return self.backend

    async def disconnect(self) -> None:
        pass
