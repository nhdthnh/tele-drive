"""Chia file thành các phần vừa giới hạn của Telegram."""
from __future__ import annotations

import hashlib
from pathlib import Path

PART_SIZE = 1_900_000_000


def plan_parts(size: int, part_size: int | None = None) -> list[tuple[int, int]]:
    """Trả về danh sách (offset, length). File rỗng không có phần nào."""
    ps = part_size or PART_SIZE
    return [(off, min(ps, size - off)) for off in range(0, size, ps)]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()
