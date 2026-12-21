"""Giao diện trừu tượng cho nơi lưu các phần file (Telegram thật hoặc bản giả)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Callable, Protocol

Progress = Callable[[int, int], None]  # (đã xong, tổng) của phần hiện tại


@dataclass
class RemoteFile:
    """Một tin nhắn có file trong kênh."""
    message_id: int
    name: str | None  # None nếu Telegram không có tên file (ảnh, ghi âm…)
    ext: str          # phần mở rộng đoán từ loại file, ví dụ ".jpg"
    size: int
    caption: str
    media_id: int | None = None  # document/photo id: giống nhau nếu cùng một file được chuyển tiếp lại


class StorageBackend(Protocol):
    async def upload_part(self, path: Path, offset: int, length: int, filename: str,
                          caption: str = "", progress: Progress | None = None) -> int:
        """Gửi byte [offset, offset+length) của path thành một tin nhắn, trả về message_id."""

    async def download_part(self, message_id: int, dest: Path, progress: Progress | None = None) -> None:
        """Tải nội dung tin nhắn và GHI NỐI TIẾP vào dest."""

    async def delete_messages(self, ids: list[int]) -> None: ...

    async def read_head(self, message_id: int, n: int) -> bytes:
        """Đọc tối đa n byte đầu của file trong tin nhắn."""

    async def find_by_caption_prefix(self, prefix: str) -> list[int]:
        """message_id của mọi tin nhắn có caption bắt đầu bằng prefix."""

    async def find_latest_by_caption(self, caption: str) -> int | None: ...

    def read_range(self, message_id: int, offset: int, length: int) -> AsyncIterator[bytes]:
        """Đọc length byte của file trong tin nhắn, bắt đầu từ offset (dùng để phát video)."""

    async def get_thumb(self, message_id: int) -> bytes | None:
        """Ảnh thu nhỏ Telegram đã tạo sẵn cho tin nhắn (nếu có)."""

    async def list_files(self, min_id: int) -> list[RemoteFile]:
        """Các tin nhắn có file với message_id > min_id, theo thứ tự tăng dần."""
