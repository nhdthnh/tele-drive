"""Giao diện trừu tượng cho nơi lưu các phần file (Telegram thật hoặc bản giả)."""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Protocol

Progress = Callable[[int, int], None]  # (đã xong, tổng) của phần hiện tại


class StorageBackend(Protocol):
    async def upload_part(self, path: Path, offset: int, length: int, filename: str,
                          caption: str = "", progress: Progress | None = None) -> int:
        """Gửi byte [offset, offset+length) của path thành một tin nhắn, trả về message_id."""

    async def download_part(self, message_id: int, dest: Path, progress: Progress | None = None) -> None:
        """Tải nội dung tin nhắn và GHI NỐI TIẾP vào dest."""

    async def delete_messages(self, ids: list[int]) -> None: ...

    async def find_latest_by_caption(self, caption: str) -> int | None: ...
