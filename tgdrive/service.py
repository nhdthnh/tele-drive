"""Điều phối: danh mục + cắt file + mã hoá + backend lưu trữ."""
from __future__ import annotations

import asyncio
import io
import logging
import os
import uuid
from pathlib import Path, PurePath
from typing import AsyncIterator

from . import chunking
from .backend import Progress, StorageBackend
from .catalog import Catalog, FileEntry, NotFound
from .crypto import WrongPassword, check_password, decrypt_file, encrypt_file, head_size

log = logging.getLogger(__name__)

CATALOG_CAPTION = "#tgdrive-catalog"
FILE_CAPTION = "#tgdrive-file"
OWN_CAPTION_PREFIX = "#tgdrive-"
IMPORT_FOLDER = "Từ Telegram"


THUMB_MAX = 320
THUMB_SOURCE_LIMIT = 40 * 1024 * 1024  # không tải ảnh lớn hơn để làm ảnh thu nhỏ
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"}


def make_thumbnail(raw: bytes) -> bytes | None:
    """Thu nhỏ ảnh về tối đa THUMB_MAX px, trả JPEG; None nếu không đọc được ảnh."""
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img = ImageOps.exif_transpose(img)
            img.thumbnail((THUMB_MAX, THUMB_MAX))
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            out = io.BytesIO()
            img.save(out, "JPEG", quality=82)
            return out.getvalue()
    except Exception:  # noqa: BLE001
        return None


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
        self.thumb_dir = self.tmp_dir.parent / "thumbs"
        self.thumb_dir.mkdir(parents=True, exist_ok=True)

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
        self._drop_thumb(file_id)

    async def delete_folder(self, folder_id: int) -> None:
        file_ids = self.catalog.file_ids_in_tree(folder_id)
        await self.backend.delete_messages(self.catalog.delete_folder(folder_id))
        for fid in file_ids:
            self._drop_thumb(fid)

    async def purge_trash(self, older_than: float) -> int:
        """Xoá hẳn (cả trên Telegram) các đợt xoá đã quá thời gian hoàn tác."""
        n, msgs, file_ids = self.catalog.purge(older_than)
        if msgs:
            await self.backend.delete_messages(msgs)
        for fid in file_ids:
            self._drop_thumb(fid)
        return n

    # ---- xem trước ----------------------------------------------------
    async def read_range(self, file_id: int, start: int, end: int) -> AsyncIterator[bytes]:
        """Đọc byte [start, end] (gồm cả end) của file chưa mã hoá, trải qua nhiều phần."""
        entry = self.catalog.get_file(file_id)
        if entry.encrypted:
            raise ValueError("File mã hoá không đọc theo đoạn được")
        end = min(end, entry.size - 1)
        pos = 0
        for p in self.catalog.get_parts(file_id):
            p_end = pos + p.size - 1
            if start > end:
                break
            if p_end >= start and pos <= end:
                s = max(start, pos) - pos
                e = min(end, p_end) - pos
                async for chunk in self.backend.read_range(p.message_id, s, e - s + 1):
                    yield chunk
            pos += p.size

    def _thumb_paths(self, file_id: int) -> tuple[Path, Path]:
        return self.thumb_dir / f"{file_id}.jpg", self.thumb_dir / f"{file_id}.none"

    def _drop_thumb(self, file_id: int) -> None:
        for p in self._thumb_paths(file_id):
            p.unlink(missing_ok=True)

    async def thumbnail(self, file_id: int) -> bytes | None:
        """Ảnh thu nhỏ JPEG (có cache trên đĩa). File mã hoá không bao giờ có ảnh thu nhỏ."""
        hit, miss = self._thumb_paths(file_id)
        if hit.exists():
            return hit.read_bytes()
        if miss.exists():
            return None
        entry = self.catalog.get_file(file_id)
        thumb = None
        if not entry.encrypted and entry.status == "ready":
            parts = self.catalog.get_parts(file_id)
            raw = await self.backend.get_thumb(parts[0].message_id) if len(parts) == 1 else None
            ext = PurePath(entry.name).suffix.lower()
            if raw is None and ext in IMAGE_EXTS and 0 < entry.size <= THUMB_SOURCE_LIMIT:
                raw = b"".join([c async for c in self.read_range(file_id, 0, entry.size - 1)])
            if raw:
                thumb = await asyncio.to_thread(make_thumbnail, raw)
        if thumb:
            hit.write_bytes(thumb)
        else:
            miss.touch()
        return thumb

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
            if r.caption.startswith(OWN_CAPTION_PREFIX):
                continue
            if self.catalog.message_known(r.message_id):
                if r.media_id is not None:  # file nhập từ trước: ghi bổ sung mã nội dung
                    self.catalog.set_part_media_id(r.message_id, r.media_id)
                continue
            if r.media_id is not None and self.catalog.media_known(r.media_id):
                continue  # cùng một file bị gửi / chuyển tiếp lại vào kênh
            if folder_id is None:
                folder = self.catalog.folder_by_name(IMPORT_FOLDER, None) or self.catalog.create_folder(IMPORT_FOLDER, None)
                folder_id = folder.id
            name = r.name or f"telegram_{r.message_id}{r.ext}"
            entry = self.catalog.create_file(folder_id, name, r.size, "", False)
            self.catalog.add_part(entry.id, 0, r.message_id, r.size, r.media_id)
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
