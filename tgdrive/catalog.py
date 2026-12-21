"""Danh mục file/thư mục lưu trong SQLite trên máy."""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Callable

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  parent_id INTEGER REFERENCES folders(id)
);
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  folder_id INTEGER REFERENCES folders(id),
  name TEXT NOT NULL,
  size INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  encrypted INTEGER NOT NULL,
  status TEXT NOT NULL,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS parts (
  file_id INTEGER NOT NULL REFERENCES files(id),
  idx INTEGER NOT NULL,
  message_id INTEGER NOT NULL,
  size INTEGER NOT NULL,
  media_id INTEGER,  -- mã nội dung Telegram (document/photo id), giữ nguyên khi chuyển tiếp
  PRIMARY KEY (file_id, idx)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@dataclass
class Folder:
    id: int
    name: str
    parent_id: int | None


@dataclass
class FileEntry:
    id: int
    folder_id: int | None
    name: str
    size: int
    sha256: str
    encrypted: bool
    status: str
    created_at: float


@dataclass
class Part:
    file_id: int
    idx: int
    message_id: int
    size: int


class NotFound(KeyError):
    pass


def _clean_name(name: str) -> str:
    name = name.replace("/", "_").replace("\\", "_").strip()
    if not name or name in (".", ".."):
        raise ValueError("Tên không hợp lệ")
    return name


class Catalog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._lock = threading.RLock()
        self._db.executescript(SCHEMA)
        self._migrate()
        self.on_change: Callable[[], None] | None = None

    def _migrate(self) -> None:
        cols = [r[1] for r in self._q("PRAGMA table_info(parts)")]
        if "media_id" not in cols:
            self._w("ALTER TABLE parts ADD COLUMN media_id INTEGER")
            # quét lại toàn bộ kênh ở lần đồng bộ sau để ghi bổ sung mã nội dung
            self._w("INSERT OR REPLACE INTO meta(key, value) VALUES ('sync_last_id', '0')")

    def close(self) -> None:
        self._db.close()

    # ---- helpers -------------------------------------------------------
    def _q(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _w(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._db.execute(sql, args)
        return cur

    def _changed(self) -> None:
        if self.on_change:
            self.on_change()

    @staticmethod
    def _file(row: tuple) -> FileEntry:
        return FileEntry(row[0], row[1], row[2], row[3], row[4], bool(row[5]), row[6], row[7])

    _FCOLS = "id, folder_id, name, size, sha256, encrypted, status, created_at"

    # ---- meta ----------------------------------------------------------
    def get_meta(self, key: str) -> str | None:
        rows = self._q("SELECT value FROM meta WHERE key=?", (key,))
        return rows[0][0] if rows else None

    def set_meta(self, key: str, value: str, notify: bool = True) -> None:
        self._w("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))
        if notify:
            self._changed()

    # ---- folders -------------------------------------------------------
    def get_folder(self, folder_id: int) -> Folder:
        rows = self._q("SELECT id, name, parent_id FROM folders WHERE id=?", (folder_id,))
        if not rows:
            raise NotFound(folder_id)
        return Folder(*rows[0])

    def _check_parent(self, parent_id: int | None) -> None:
        if parent_id is not None:
            self.get_folder(parent_id)

    def _folder_name_taken(self, name: str, parent_id: int | None, exclude: int | None = None) -> bool:
        rows = self._q(
            "SELECT id FROM folders WHERE name=? AND parent_id IS ? AND id IS NOT ?",
            (name, parent_id, exclude),
        )
        return bool(rows)

    def create_folder(self, name: str, parent_id: int | None) -> Folder:
        name = _clean_name(name)
        with self._lock:
            self._check_parent(parent_id)
            if self._folder_name_taken(name, parent_id):
                raise ValueError("Thư mục đã tồn tại")
            cur = self._w("INSERT INTO folders(name, parent_id) VALUES (?, ?)", (name, parent_id))
        self._changed()
        return Folder(cur.lastrowid, name, parent_id)

    def rename_folder(self, folder_id: int, name: str) -> None:
        name = _clean_name(name)
        with self._lock:
            f = self.get_folder(folder_id)
            if self._folder_name_taken(name, f.parent_id, exclude=folder_id):
                raise ValueError("Thư mục đã tồn tại")
            self._w("UPDATE folders SET name=? WHERE id=?", (name, folder_id))
        self._changed()

    def folder_path(self, folder_id: int | None) -> list[Folder]:
        out: list[Folder] = []
        while folder_id is not None:
            f = self.get_folder(folder_id)
            out.append(f)
            folder_id = f.parent_id
        return list(reversed(out))

    def move_folder(self, folder_id: int, new_parent_id: int | None) -> None:
        with self._lock:
            f = self.get_folder(folder_id)
            if any(p.id == folder_id for p in self.folder_path(new_parent_id)):
                raise ValueError("Không thể chuyển thư mục vào chính nó hoặc thư mục con")
            if self._folder_name_taken(f.name, new_parent_id, exclude=folder_id):
                raise ValueError("Thư mục đích đã có thư mục cùng tên")
            self._w("UPDATE folders SET parent_id=? WHERE id=?", (new_parent_id, folder_id))
        self._changed()

    def _subtree(self, folder_id: int) -> list[int]:
        ids, stack = [], [folder_id]
        while stack:
            fid = stack.pop()
            ids.append(fid)
            stack.extend(r[0] for r in self._q("SELECT id FROM folders WHERE parent_id=?", (fid,)))
        return ids

    def file_ids_in_tree(self, folder_id: int) -> list[int]:
        folder_ids = self._subtree(folder_id)
        marks = ",".join("?" * len(folder_ids))
        return [r[0] for r in self._q(f"SELECT id FROM files WHERE folder_id IN ({marks})", tuple(folder_ids))]

    def delete_folder(self, folder_id: int) -> list[int]:
        with self._lock:
            self.get_folder(folder_id)
            folder_ids = self._subtree(folder_id)
            marks = ",".join("?" * len(folder_ids))
            file_ids = [r[0] for r in self._q(f"SELECT id FROM files WHERE folder_id IN ({marks})", tuple(folder_ids))]
            msgs: list[int] = []
            for fid in file_ids:
                msgs += self._delete_file_rows(fid)
            self._w(f"DELETE FROM folders WHERE id IN ({marks})", tuple(folder_ids))
        self._changed()
        return msgs

    def list_folder(self, folder_id: int | None) -> tuple[list[Folder], list[FileEntry]]:
        if folder_id is not None:
            self.get_folder(folder_id)
        folders = [Folder(*r) for r in self._q(
            "SELECT id, name, parent_id FROM folders WHERE parent_id IS ? ORDER BY name", (folder_id,))]
        files = [self._file(r) for r in self._q(
            f"SELECT {self._FCOLS} FROM files WHERE folder_id IS ? AND status='ready' ORDER BY name",
            (folder_id,))]
        return folders, files

    # ---- files ---------------------------------------------------------
    def _unique_file_name(self, folder_id: int | None, name: str, exclude: int | None = None) -> str:
        taken = {r[0] for r in self._q(
            "SELECT name FROM files WHERE folder_id IS ? AND id IS NOT ?", (folder_id, exclude))}
        if name not in taken:
            return name
        p = PurePath(name)
        stem, suffix = (p.stem, p.suffix) if p.stem else (name, "")
        n = 1
        while f"{stem} ({n}){suffix}" in taken:
            n += 1
        return f"{stem} ({n}){suffix}"

    def create_file(self, folder_id: int | None, name: str, size: int, sha256: str, encrypted: bool) -> FileEntry:
        name = _clean_name(name)
        with self._lock:
            self._check_parent(folder_id)
            name = self._unique_file_name(folder_id, name)
            now = time.time()
            cur = self._w(
                "INSERT INTO files(folder_id, name, size, sha256, encrypted, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'uploading', ?)",
                (folder_id, name, size, sha256, int(encrypted), now),
            )
        return FileEntry(cur.lastrowid, folder_id, name, size, sha256, encrypted, "uploading", now)

    def file_exists(self, file_id: int) -> bool:
        return bool(self._q("SELECT 1 FROM files WHERE id=?", (file_id,)))

    def add_part(self, file_id: int, idx: int, message_id: int, size: int, media_id: int | None = None) -> None:
        """Ghi một phần đã gửi; raise NotFound nếu file đã bị xoá trong lúc tải lên."""
        with self._lock:
            if not self.file_exists(file_id):
                raise NotFound(file_id)
            self._w("INSERT INTO parts(file_id, idx, message_id, size, media_id) VALUES (?, ?, ?, ?, ?)",
                    (file_id, idx, message_id, size, media_id))

    def mark_ready(self, file_id: int) -> None:
        self._w("UPDATE files SET status='ready' WHERE id=?", (file_id,))
        self._changed()

    def get_file(self, file_id: int) -> FileEntry:
        rows = self._q(f"SELECT {self._FCOLS} FROM files WHERE id=?", (file_id,))
        if not rows:
            raise NotFound(file_id)
        return self._file(rows[0])

    def message_known(self, message_id: int) -> bool:
        return bool(self._q("SELECT 1 FROM parts WHERE message_id=?", (message_id,)))

    def media_known(self, media_id: int) -> bool:
        return bool(self._q("SELECT 1 FROM parts WHERE media_id=?", (media_id,)))

    def set_part_media_id(self, message_id: int, media_id: int) -> None:
        self._w("UPDATE parts SET media_id=? WHERE message_id=? AND media_id IS NULL", (media_id, message_id))

    def folder_by_name(self, name: str, parent_id: int | None) -> Folder | None:
        rows = self._q("SELECT id, name, parent_id FROM folders WHERE name=? AND parent_id IS ?", (name, parent_id))
        return Folder(*rows[0]) if rows else None

    def get_parts(self, file_id: int) -> list[Part]:
        return [Part(*r) for r in self._q(
            "SELECT file_id, idx, message_id, size FROM parts WHERE file_id=? ORDER BY idx", (file_id,))]

    def rename_file(self, file_id: int, name: str) -> FileEntry:
        name = _clean_name(name)
        with self._lock:
            f = self.get_file(file_id)
            name = self._unique_file_name(f.folder_id, name, exclude=file_id)
            self._w("UPDATE files SET name=? WHERE id=?", (name, file_id))
        self._changed()
        return self.get_file(file_id)

    def move_file(self, file_id: int, folder_id: int | None) -> FileEntry:
        with self._lock:
            f = self.get_file(file_id)
            self._check_parent(folder_id)
            name = self._unique_file_name(folder_id, f.name, exclude=file_id)
            self._w("UPDATE files SET folder_id=?, name=? WHERE id=?", (folder_id, name, file_id))
        self._changed()
        return self.get_file(file_id)

    def _delete_file_rows(self, file_id: int) -> list[int]:
        msgs = [p.message_id for p in self.get_parts(file_id)]
        self._w("DELETE FROM parts WHERE file_id=?", (file_id,))
        self._w("DELETE FROM files WHERE id=?", (file_id,))
        return msgs

    def delete_file(self, file_id: int) -> list[int]:
        with self._lock:
            self.get_file(file_id)
            msgs = self._delete_file_rows(file_id)
        self._changed()
        return msgs

    def search(self, q: str) -> list[FileEntry]:
        needle = q.casefold().strip()
        rows = self._q(f"SELECT {self._FCOLS} FROM files WHERE status='ready' ORDER BY name")
        return [self._file(r) for r in rows if needle and needle in r[2].casefold()]

    def stale_uploads(self) -> list[FileEntry]:
        return [self._file(r) for r in self._q(f"SELECT {self._FCOLS} FROM files WHERE status='uploading'")]

    def backup_to(self, dest: Path) -> None:
        dest = Path(dest)
        if dest.exists():
            dest.unlink()
        target = sqlite3.connect(dest)
        try:
            with self._lock:
                self._db.backup(target)
        finally:
            target.close()
