"""Điều phối: danh mục + cắt file + mã hoá + backend lưu trữ."""
from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path

from . import chunking
from .backend import Progress, StorageBackend
from .catalog import Catalog, FileEntry
from .crypto import WrongPassword, decrypt_file, encrypt_file

log = logging.getLogger(__name__)

CATALOG_CAPTION = "#tgdrive-catalog"
FILE_CAPTION = "#tgdrive-file"


class IntegrityError(Exception):
    """Dữ liệu tải về không khớp mã băm SHA-256 đã lưu."""


class DriveService:
    def __init__(self, catalog: Catalog, backend: StorageBackend, tmp_dir: Path):
        self.catalog = catalog
        self.backend = backend
        self.tmp_dir = Path(tmp_dir)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)

    def _tmp(self) -> Path:
        return self.tmp_dir / uuid.uuid4().hex

    # ---- upload --------------------------------------------------------
    async def upload(self, src: Path, folder_id: int | None, name: str, password: str | None,
                     progress: Progress | None = None) -> FileEntry:
        src = Path(src)
        size = src.stat().st_size
        sha = chunking.sha256_file(src)
        enc: Path | None = None
        try:
            if password:
                enc = self._tmp()
                encrypt_file(src, enc, password)
            payload = enc or src
            total = payload.stat().st_size
            entry = self.catalog.create_file(folder_id, name, size, sha, bool(password))
            parts = chunking.plan_parts(total)
            done = 0
            try:
                for idx, (off, length) in enumerate(parts):
                    fname = entry.name + (".tgdl" if password else "")
                    if len(parts) > 1:
                        fname += f".part{idx + 1:03d}"
                    cb = (lambda d, _t, base=done: progress(base + d, total)) if progress else None
                    mid = await self.backend.upload_part(
                        payload, off, length, fname, f"{FILE_CAPTION} {entry.id}/{idx}", cb)
                    self.catalog.add_part(entry.id, idx, mid, length)
                    done += length
            except BaseException:
                await self._discard(entry.id)
                raise
            self.catalog.mark_ready(entry.id)
            if progress:
                progress(total, total)
            return self.catalog.get_file(entry.id)
        finally:
            if enc:
                enc.unlink(missing_ok=True)

    async def _discard(self, file_id: int) -> None:
        """Bỏ một file chưa hoàn tất. Nếu xoá trên Telegram thất bại, bản ghi
        'uploading' vẫn còn để cleanup_stale thử lại lần sau."""
        try:
            msgs = [p.message_id for p in self.catalog.get_parts(file_id)]
            await self.backend.delete_messages(msgs)
            self.catalog.delete_file(file_id)
        except Exception:  # noqa: BLE001
            log.warning("Không dọn được file dở dang %s, sẽ thử lại khi khởi động", file_id, exc_info=True)

    async def cleanup_stale(self) -> None:
        for f in self.catalog.stale_uploads():
            await self._discard(f.id)

    # ---- download ------------------------------------------------------
    async def download(self, file_id: int, dest: Path, password: str | None,
                       progress: Progress | None = None) -> None:
        dest = Path(dest)
        entry = self.catalog.get_file(file_id)
        if entry.encrypted and not password:
            raise WrongPassword("File này được mã hoá, cần mật khẩu")
        parts = self.catalog.get_parts(file_id)
        total = sum(p.size for p in parts)
        raw, plain = self._tmp(), self._tmp()
        try:
            raw.touch()
            done = 0
            for p in parts:
                cb = (lambda d, _t, base=done: progress(base + d, total)) if progress else None
                await self.backend.download_part(p.message_id, raw, cb)
                done += p.size
            if raw.stat().st_size != total:
                raise IntegrityError("Kích thước tải về không khớp")
            if entry.encrypted:
                decrypt_file(raw, plain, password or "")
            else:
                os.replace(raw, plain)
            if chunking.sha256_file(plain) != entry.sha256:
                raise IntegrityError("Dữ liệu tải về bị hỏng (SHA-256 không khớp)")
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(plain, dest)
        finally:
            raw.unlink(missing_ok=True)
            plain.unlink(missing_ok=True)

    # ---- delete --------------------------------------------------------
    async def delete_file(self, file_id: int) -> None:
        await self.backend.delete_messages(self.catalog.delete_file(file_id))

    async def delete_folder(self, folder_id: int) -> None:
        await self.backend.delete_messages(self.catalog.delete_folder(folder_id))

    # ---- catalog backup ------------------------------------------------
    async def backup_catalog(self) -> int:
        snap = self._tmp()
        try:
            self.catalog.backup_to(snap)
            mid = await self.backend.upload_part(
                snap, 0, snap.stat().st_size, "tgdrive-catalog.db", CATALOG_CAPTION)
        finally:
            snap.unlink(missing_ok=True)
        old = self.catalog.get_meta("backup_msg_id")
        self.catalog.set_meta("backup_msg_id", str(mid), notify=False)
        if old and int(old) != mid:
            try:
                await self.backend.delete_messages([int(old)])
            except Exception:  # noqa: BLE001
                log.warning("Không xoá được bản sao lưu cũ %s", old, exc_info=True)
        return mid


async def restore_catalog_if_missing(backend: StorageBackend, db_path: Path) -> bool:
    """Nếu máy chưa có danh mục, tải bản sao lưu mới nhất từ Telegram về db_path."""
    db_path = Path(db_path)
    if db_path.exists():
        return False
    mid = await backend.find_latest_by_caption(CATALOG_CAPTION)
    if mid is None:
        return False
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_name(db_path.name + ".restore")
    tmp.unlink(missing_ok=True)
    await backend.download_part(mid, tmp)
    os.replace(tmp, db_path)
    cat = Catalog(db_path)
    try:
        cat.set_meta("backup_msg_id", str(mid), notify=False)
    finally:
        cat.close()
    return True
