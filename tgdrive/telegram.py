"""Kết nối Telegram thật qua Telethon (MTProto): đăng nhập và lưu file vào kênh riêng tư."""
from __future__ import annotations

import asyncio
import io
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal, TypeVar

from telethon import TelegramClient
from telethon.errors import FloodWaitError, SessionPasswordNeededError
from telethon.tl.functions.channels import CreateChannelRequest
from telethon.tl.types import DocumentAttributeFilename, PeerChannel

from .backend import Progress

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


class TelegramSession:
    def __init__(self, api_id: int, api_hash: str, session_path: Path):
        Path(session_path).parent.mkdir(parents=True, exist_ok=True)
        self.client = TelegramClient(str(session_path), api_id, api_hash)
        self._phone: str | None = None

    async def connect(self) -> None:
        if not self.client.is_connected():
            await self.client.connect()

    async def disconnect(self) -> None:
        await self.client.disconnect()

    async def is_authorized(self) -> bool:
        await self.connect()
        return await self.client.is_user_authorized()

    async def send_code(self, phone: str) -> None:
        await self.connect()
        self._phone = phone.strip()
        await self.client.send_code_request(self._phone)

    async def sign_in_code(self, code: str) -> Literal["ok", "password_needed"]:
        if not self._phone:
            raise ValueError("Chưa gửi mã")
        try:
            await self.client.sign_in(self._phone, code.strip())
        except SessionPasswordNeededError:
            return "password_needed"
        return "ok"

    async def sign_in_password(self, password: str) -> None:
        await self.client.sign_in(password=password)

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
