"""Điều phối: danh mục + cắt file + mã hoá + backend lưu trữ."""
from __future__ import annotations

import asyncio
import logging
import os
import uuid
from pathlib import Path

from . import chunking
from .backend import Progress, StorageBackend
from .catalog import Catalog, FileEntry, NotFound
from .crypto import WrongPassword, check_password, decrypt_file, encrypt_file, head_size

log = logging.getLogger(__name__)

CATALOG_CAPTION = "#tgdrive-catalog"
FILE_CAPTION = "#tgdrive-file"
OWN_CAPTION_PREFIX = "#tgdrive-"
IMPORT_FOLDER = "Từ Telegram"


class UploadCancelled(Exception):
    """File (hoặc thư mục chứa nó) đã bị xoá trong lúc đang tải lên."""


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
        # Băm / mã hoá chạy trong thread để không chặn server và kết nối Telegram.
        sha = await asyncio.to_thread(chunking.sha256_file, src)
        enc: Path | None = None
        try:
            if password:
                enc = self._tmp()
                await asyncio.to_thread(encrypt_file, src, enc, password)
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
                    if not self.catalog.file_exists(entry.id):
                        raise UploadCancelled("Đã huỷ vì file hoặc thư mục bị xoá")
                    mid = await self.backend.upload_part(
                        payload, off, length, fname, f"{FILE_CAPTION} {entry.id}/{idx}", cb)
                    try:
                        self.catalog.add_part(entry.id, idx, mid, length)
                    except NotFound:
                        await self.backend.delete_messages([mid])
                        raise UploadCancelled("Đã huỷ vì file hoặc thư mục bị xoá") from None
                    done += length
            except BaseException:
                await self._discard(entry.id)
                raise
            if not self.catalog.file_exists(entry.id):
                raise UploadCancelled("Đã huỷ vì file hoặc thư mục bị xoá")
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
            msgs = {p.message_id for p in self.catalog.get_parts(file_id)}
            # cả những tin nhắn đã tới Telegram nhưng app chưa kịp ghi lại
            msgs.update(await self.backend.find_by_caption_prefix(f"{FILE_CAPTION} {file_id}/"))
            await self.backend.delete_messages(sorted(msgs))
            if self.catalog.file_exists(file_id):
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
        if entry.encrypted:
            head = await self._read_prefix(parts, head_size(total))
            await asyncio.to_thread(check_password, head, total, password or "")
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
                await asyncio.to_thread(decrypt_file, raw, plain, password or "")
            else:
                os.replace(raw, plain)
            # File nhập từ Telegram không có mã băm gốc (sha256 rỗng) nên không kiểm tra được.
            if entry.sha256 and await asyncio.to_thread(chunking.sha256_file, plain) != entry.sha256:
                raise IntegrityError("Dữ liệu tải về bị hỏng (SHA-256 không khớp)")
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(plain, dest)
        finally:
            raw.unlink(missing_ok=True)
            plain.unlink(missing_ok=True)

    async def _read_prefix(self, parts: list, n: int) -> bytes:
        buf = b""
        for p in parts:
            if len(buf) >= n:
                break
            buf += await self.backend.read_head(p.message_id, n - len(buf))
        return buf

    # ---- delete --------------------------------------------------------
    async def delete_file(self, file_id: int) -> None:
        await self.backend.delete_messages(self.catalog.delete_file(file_id))

    async def delete_folder(self, folder_id: int) -> None:
        await self.backend.delete_messages(self.catalog.delete_folder(folder_id))

    # ---- đồng bộ file gửi thẳng vào kênh ----------------------------
    async def sync_from_channel(self) -> int:
        """Thêm vào danh mục các file được gửi thẳng vào kênh (không qua app).
        Trả về số file mới."""
        last = int(self.catalog.get_meta("sync_last_id") or 0)
        remote = await self.backend.list_files(last)
        imported = 0
        folder_id: int | None = None
        for r in remote:
            last = max(last, r.message_id)
            if r.caption.startswith(OWN_CAPTION_PREFIX) or self.catalog.message_known(r.message_id):
                continue
            if folder_id is None:
                folder = self.catalog.folder_by_name(IMPORT_FOLDER, None) or self.catalog.create_folder(IMPORT_FOLDER, None)
                folder_id = folder.id
            name = r.name or f"telegram_{r.message_id}{r.ext}"
            entry = self.catalog.create_file(folder_id, name, r.size, "", False)
            self.catalog.add_part(entry.id, 0, r.message_id, r.size)
            self.catalog.mark_ready(entry.id)
            imported += 1
        self.catalog.set_meta("sync_last_id", str(last), notify=imported > 0)
        return imported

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
