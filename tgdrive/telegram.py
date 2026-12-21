"""Kết nối Telegram thật qua Telethon (MTProto): đăng nhập và lưu file vào kênh riêng tư."""
from __future__ import annotations

import asyncio
import io
import logging
import time
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Literal, TypeVar

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import FileReferenceExpiredError, FloodWaitError, SessionPasswordNeededError
from telethon.tl.functions.channels import CreateChannelRequest
from telethon.tl.types import DocumentAttributeFilename, PeerChannel

from .backend import Progress, RemoteFile

log = logging.getLogger(__name__)

CHANNEL_TITLE = "TGDrive Storage"
MAX_RETRIES = 5
T = TypeVar("T")


async def retry(op: Callable[[], Awaitable[T]]) -> T:
    """Chạy op; gặp FloodWait thì chờ đúng thời gian Telegram yêu cầu rồi thử lại."""
    for attempt in range(MAX_RETRIES + 1):
        try:
            return await op()
        except FloodWaitError as e:
            if attempt == MAX_RETRIES:
                raise
            log.warning("Telegram yêu cầu chờ %ss", e.seconds)
            await asyncio.sleep(e.seconds + 1)
    raise AssertionError("unreachable")


class FileSlice(io.RawIOBase):
    """File-like chỉ đọc đoạn [offset, offset+length) của một file trên đĩa."""

    def __init__(self, path: Path, offset: int, length: int, name: str):
        super().__init__()
        self._f = open(path, "rb")
        self._start, self.size, self.name = offset, length, name
        self._pos = 0
        self._f.seek(offset)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def read(self, n: int = -1) -> bytes:
        remaining = self.size - self._pos
        if n is None or n < 0 or n > remaining:
            n = remaining
        data = self._f.read(n)
        self._pos += len(data)
        return data

    def readinto(self, b: Any) -> int:
        data = self.read(len(b))
        b[: len(data)] = data
        return len(data)

    def seek(self, pos: int, whence: int = 0) -> int:
        base = {0: 0, 1: self._pos, 2: self.size}[whence]
        self._pos = max(0, min(self.size, base + pos))
        self._f.seek(self._start + self._pos)
        return self._pos

    def tell(self) -> int:
        return self._pos

    def close(self) -> None:
        self._f.close()
        super().close()


class TelethonBackend:
    def __init__(self, client: TelegramClient, channel: Any):
        self.client = client
        self.channel = channel
        self.channel_id: int = channel.id
        self._msg_cache: dict[int, Any] = {}

    async def _message(self, message_id: int, refresh: bool = False) -> Any:
        if refresh or message_id not in self._msg_cache:
            msg = await retry(lambda: self.client.get_messages(self.channel, ids=message_id))
            if msg is None or msg.file is None:
                raise FileNotFoundError(f"Tin nhắn {message_id} không còn trên Telegram")
            if len(self._msg_cache) > 500:
                self._msg_cache.clear()
            self._msg_cache[message_id] = msg
        return self._msg_cache[message_id]

    async def upload_part(self, path: Path, offset: int, length: int, filename: str,
                          caption: str = "", progress: Progress | None = None) -> int:
        async def op() -> int:
            with FileSlice(path, offset, length, filename) as fs:
                handle = await self.client.upload_file(
                    fs, file_size=length, file_name=filename, progress_callback=progress)
            msg = await self.client.send_file(
                self.channel, handle, caption=caption, parse_mode=None, force_document=True,
                attributes=[DocumentAttributeFilename(filename)])
            return msg.id
        return await retry(op)

    async def download_part(self, message_id: int, dest: Path, progress: Progress | None = None) -> None:
        msg = await retry(lambda: self.client.get_messages(self.channel, ids=message_id))
        if msg is None or msg.media is None:
            raise FileNotFoundError(f"Tin nhắn {message_id} không còn trên Telegram")
        start = Path(dest).stat().st_size if Path(dest).exists() else 0

        async def op() -> None:
            with open(dest, "r+b" if Path(dest).exists() else "wb") as f:
                f.seek(start)
                f.truncate()  # nếu thử lại sau FloodWait thì ghi đè phần dở
                await self.client.download_media(msg, file=f, progress_callback=progress)
        await retry(op)

    async def read_head(self, message_id: int, n: int) -> bytes:
        msg = await retry(lambda: self.client.get_messages(self.channel, ids=message_id))
        if msg is None or msg.document is None:
            raise FileNotFoundError(f"Tin nhắn {message_id} không còn trên Telegram")

        async def op() -> bytes:
            buf = bytearray()
            async for chunk in self.client.iter_download(msg.document, request_size=512 * 1024):
                buf += chunk
                if len(buf) >= n:
                    break
            return bytes(buf[:n])
        return await retry(op)

    async def read_range(self, message_id: int, offset: int, length: int) -> AsyncIterator[bytes]:
        # Telegram yêu cầu offset chia hết cho kích thước mỗi lần đọc: căn xuống rồi bỏ phần thừa.
        req = 512 * 1024
        aligned = offset - offset % req
        skip, remaining = offset - aligned, length
        for attempt in range(2):
            msg = await self._message(message_id, refresh=attempt > 0)
            media = msg.document or msg.photo
            try:
                async for chunk in self.client.iter_download(media, offset=aligned, request_size=req,
                                                             file_size=msg.file.size):
                    if skip:
                        chunk, skip = chunk[skip:], 0
                    if len(chunk) >= remaining:
                        yield bytes(chunk[:remaining])
                        return
                    yield bytes(chunk)
                    remaining -= len(chunk)
                    aligned += req
                return
            except FileReferenceExpiredError:
                if attempt:
                    raise
                skip = offset - aligned if remaining == length else 0

    async def get_thumb(self, message_id: int) -> bytes | None:
        msg = await self._message(message_id)
        if msg.photo is None and not getattr(msg.document, "thumbs", None):
            return None
        try:
            data = await retry(lambda: self.client.download_media(msg, bytes, thumb=-1))
        except Exception:  # noqa: BLE001
            log.debug("Không lấy được ảnh thu nhỏ cho %s", message_id, exc_info=True)
            return None
        return data or None

    async def find_by_caption_prefix(self, prefix: str) -> list[int]:
        async def op() -> list[int]:
            found = set()
            async for m in self.client.iter_messages(self.channel, search=prefix, limit=200):
                if (m.message or "").startswith(prefix):
                    found.add(m.id)
            # dự phòng nếu tìm kiếm của Telegram chưa kịp đánh chỉ mục tin nhắn mới
            async for m in self.client.iter_messages(self.channel, limit=200):
                if (m.message or "").startswith(prefix):
                    found.add(m.id)
            return sorted(found)
        return await retry(op)

    async def list_files(self, min_id: int) -> list[RemoteFile]:
        async def op() -> list[RemoteFile]:
            out = []
            async for m in self.client.iter_messages(self.channel, min_id=min_id, reverse=True):
                f = m.file
                if f is None or not f.size:
                    continue
                media = m.document or m.photo
                out.append(RemoteFile(m.id, f.name, f.ext or "", f.size, m.message or "",
                                      getattr(media, "id", None)))
            return out
        return await retry(op)

    async def delete_messages(self, ids: list[int]) -> None:
        if ids:
            await retry(lambda: self.client.delete_messages(self.channel, ids))

    async def find_latest_by_caption(self, caption: str) -> int | None:
        async def op() -> int | None:
            async for m in self.client.iter_messages(self.channel, search=caption, limit=50):
                if m.message == caption and m.document:
                    return m.id
            # dự phòng nếu tìm kiếm của Telegram chưa đánh chỉ mục
            async for m in self.client.iter_messages(self.channel, limit=500):
                if m.message == caption and m.document:
                    return m.id
            return None
        return await retry(op)


class LoginError(Exception):
    """Lỗi đăng nhập, thông báo đã dịch sang tiếng Việt."""


def _login_message(e: Exception) -> str:
    from telethon import errors as E
    table = [
        (E.SendCodeUnavailableError, "Đã gửi mã quá nhiều lần cho số này. Hãy dùng mã đã nhận trong ứng dụng "
                                     "Telegram (tin nhắn từ tài khoản \"Telegram\"), hoặc chờ vài giờ rồi thử lại."),
        (E.PhoneNumberInvalidError, "Số điện thoại không hợp lệ. Nhập kèm mã quốc gia, ví dụ +84…"),
        (E.PhoneNumberBannedError, "Số điện thoại này đã bị Telegram khoá."),
        (E.PhoneNumberFloodError, "Telegram tạm chặn vì xin mã quá nhiều lần. Hãy chờ vài giờ rồi thử lại."),
        (E.PhonePasswordFloodError, "Telegram tạm khoá đăng nhập cho số này vì thử quá nhiều lần. "
                                    "Hãy chờ vài giờ (có thể đến 24 giờ) rồi thử lại, đừng bấm thêm."),
        (E.PhoneCodeInvalidError, "Mã không đúng. Kiểm tra lại mã trong ứng dụng Telegram."),
        (E.PhoneCodeEmptyError, "Chưa nhập mã."),
        (E.PhoneCodeExpiredError, "Mã đã hết hạn. Bấm \"Gửi lại mã\" để nhận mã mới."),
        (E.PasswordHashInvalidError, "Mật khẩu 2 lớp không đúng. Kiểm tra Caps Lock và tắt bộ gõ tiếng Việt "
                                     "(Unikey/EVKey) rồi nhập lại."),
    ]
    if isinstance(e, E.FloodWaitError):
        return f"Telegram yêu cầu chờ {e.seconds} giây rồi thử lại."
    for cls, msg in table:
        if isinstance(e, cls):
            return msg
    return str(e)


CODE_REUSE_SECONDS = 600


class TelegramSession:
    def __init__(self, api_id: int, api_hash: str, session_path: Path | None, client: Any = None,
                 session_string: str | None = None):
        if client is None and session_string:
            client = TelegramClient(StringSession(session_string), api_id, api_hash)
        if client is None:
            Path(session_path).parent.mkdir(parents=True, exist_ok=True)  # type: ignore[arg-type]
            client = TelegramClient(str(session_path), api_id, api_hash)
        self.client = client
        self._phone: str | None = None
        self._code_sent_at = 0.0
        self._stage = "phone"  # phone -> code -> (password) -> done

    def login_stage(self) -> str:
        return self._stage

    async def connect(self) -> None:
        if not self.client.is_connected():
            await self.client.connect()

    async def disconnect(self) -> None:
        await self.client.disconnect()

    async def is_authorized(self) -> bool:
        await self.connect()
        ok = await self.client.is_user_authorized()
        if ok:
            self._stage = "done"
        return ok

    async def send_code(self, phone: str, force: bool = False) -> None:
        """Gửi mã đăng nhập. Gọi lại với cùng số (ví dụ sau khi tải lại trang) sẽ KHÔNG
        gửi lại, vì mỗi lần gửi lại Telegram chuyển sang kênh khác (SMS, gọi điện…) và
        đến lúc hết kênh thì từ chối (SendCodeUnavailable)."""
        phone = phone.strip()
        fresh = time.time() - self._code_sent_at < CODE_REUSE_SECONDS
        if not force and phone == self._phone and fresh and self._stage == "code":
            return
        await self.connect()
        try:
            await self.client.send_code_request(phone)
        except Exception as e:  # noqa: BLE001
            raise LoginError(_login_message(e)) from e
        self._phone, self._code_sent_at, self._stage = phone, time.time(), "code"

    async def sign_in_code(self, code: str) -> Literal["ok", "password_needed"]:
        if not self._phone:
            raise LoginError("Chưa gửi mã. Nhập số điện thoại trước.")
        try:
            await self.client.sign_in(self._phone, code.strip())
        except SessionPasswordNeededError:
            self._stage = "password"
            return "password_needed"
        except Exception as e:  # noqa: BLE001
            raise LoginError(_login_message(e)) from e
        self._stage = "done"
        return "ok"

    async def sign_in_password(self, password: str) -> None:
        try:
            await self.client.sign_in(password=password)
        except Exception as e:  # noqa: BLE001
            raise LoginError(_login_message(e)) from e
        self._stage = "done"

    async def notify(self, text: str) -> None:
        """Gửi tin nhắn vào Saved Messages (Tin nhắn đã lưu) của chính bạn."""
        await self.connect()
        await retry(lambda: self.client.send_message("me", text))

    async def log_out(self) -> None:
        await self.client.log_out()

    async def storage(self, channel_id: int | None) -> TelethonBackend:
        """Mở kênh lưu trữ: theo id đã lưu, hoặc tìm kênh 'TGDrive Storage' do
        mình tạo, hoặc tạo mới nếu chưa có."""
        await self.connect()
        if channel_id is not None:
            try:
                ch = await self.client.get_entity(PeerChannel(channel_id))
                return TelethonBackend(self.client, ch)
            except (ValueError, TypeError):
                log.warning("Không tìm thấy kênh %s, sẽ tìm theo tên", channel_id)
        async for d in self.client.iter_dialogs():
            ent = d.entity
            if d.is_channel and getattr(ent, "title", None) == CHANNEL_TITLE and getattr(ent, "creator", False):
                return TelethonBackend(self.client, ent)
        res = await self.client(CreateChannelRequest(
            title=CHANNEL_TITLE, about="Kho lưu trữ của TGDrive Lite. Đừng xoá tin nhắn ở đây.",
            broadcast=True))
        return TelethonBackend(self.client, res.chats[0])
