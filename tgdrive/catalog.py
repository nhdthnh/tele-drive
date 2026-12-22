"""Danh mục file/thư mục lưu trong SQLite trên máy."""
from __future__ import annotations

import secrets
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Callable, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  parent_id INTEGER REFERENCES folders(id),
  trash TEXT  -- mã đợt xoá: đang trong thùng rác tạm, còn hoàn tác được
);
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  folder_id INTEGER REFERENCES folders(id),
  name TEXT NOT NULL,
  size INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  encrypted INTEGER NOT NULL,
  status TEXT NOT NULL,
  created_at REAL NOT NULL,
  trash TEXT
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
CREATE TABLE IF NOT EXISTS trash_batches (id TEXT PRIMARY KEY, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS shares (
  token TEXT PRIMARY KEY,
  kind TEXT NOT NULL,      -- 'file' | 'folder'
  item_id INTEGER NOT NULL,
  created REAL NOT NULL,
  expires REAL             -- NULL = không hết hạn
);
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
        for table in ("folders", "files"):
            if "trash" not in [r[1] for r in self._q(f"PRAGMA table_info({table})")]:
                self._w(f"ALTER TABLE {table} ADD COLUMN trash TEXT")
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

    @contextmanager
    def _tx(self) -> Iterator[None]:
        """Gom nhiều câu lệnh thành một giao dịch: hoặc tất cả, hoặc không gì cả."""
        with self._lock:
            self._db.execute("BEGIN")
            try:
                yield
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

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
            "SELECT id FROM folders WHERE name=? AND parent_id IS ? AND id IS NOT ? AND trash IS NULL",
            (name, parent_id, exclude),
        )
        return bool(rows)

    def _unique_folder_name(self, parent_id: int | None, name: str, exclude: int | None = None) -> str:
        if not self._folder_name_taken(name, parent_id, exclude):
            return name
        n = 1
        while self._folder_name_taken(f"{name} ({n})", parent_id, exclude):
            n += 1
        return f"{name} ({n})"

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
            msgs = self._unreferenced(msgs)
        self._changed()
        return msgs

    def list_folder(self, folder_id: int | None) -> tuple[list[Folder], list[FileEntry]]:
        if folder_id is not None:
            self.get_folder(folder_id)
        folders = [Folder(*r) for r in self._q(
            "SELECT id, name, parent_id FROM folders WHERE parent_id IS ? AND trash IS NULL ORDER BY name",
            (folder_id,))]
        files = [self._file(r) for r in self._q(
            f"SELECT {self._FCOLS} FROM files WHERE folder_id IS ? AND status='ready' AND trash IS NULL ORDER BY name",
            (folder_id,))]
        return folders, files

    # ---- files ---------------------------------------------------------
    def _unique_file_name(self, folder_id: int | None, name: str, exclude: int | None = None) -> str:
        taken = {r[0] for r in self._q(
            "SELECT name FROM files WHERE folder_id IS ? AND id IS NOT ? AND trash IS NULL", (folder_id, exclude))}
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
        rows = self._q("SELECT id, name, parent_id FROM folders WHERE name=? AND parent_id IS ? AND trash IS NULL",
                       (name, parent_id))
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

    def _unreferenced(self, msgs: list[int]) -> list[int]:
        """Chỉ giữ các tin nhắn không còn bản ghi nào dùng (bản sao dùng chung tin nhắn)."""
        return sorted({m for m in msgs if not self.message_known(m)})

    def delete_file(self, file_id: int) -> list[int]:
        with self._lock:
            self.get_file(file_id)
            msgs = self._unreferenced(self._delete_file_rows(file_id))
        self._changed()
        return msgs

    # ---- sao chép ------------------------------------------------------
    def _copy_file_row(self, file_id: int, dest: int | None) -> FileEntry:
        f = self.get_file(file_id)
        name = self._unique_file_name(dest, f.name)
        now = time.time()
        cur = self._w(
            "INSERT INTO files(folder_id, name, size, sha256, encrypted, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'ready', ?)", (dest, name, f.size, f.sha256, int(f.encrypted), now))
        self._w("INSERT INTO parts(file_id, idx, message_id, size, media_id) "
                "SELECT ?, idx, message_id, size, media_id FROM parts WHERE file_id=?", (cur.lastrowid, file_id))
        return self.get_file(cur.lastrowid)

    def _copy_folder_tree(self, folder_id: int, dest: int | None) -> Folder:
        src = self.get_folder(folder_id)
        sub_folders, files = self.list_folder(folder_id)
        name = self._unique_folder_name(dest, src.name)
        cur = self._w("INSERT INTO folders(name, parent_id) VALUES (?, ?)", (name, dest))
        new_id = cur.lastrowid
        for f in files:
            self._copy_file_row(f.id, new_id)
        for sf in sub_folders:
            self._copy_folder_tree(sf.id, new_id)
        return Folder(new_id, name, dest)

    def copy_file(self, file_id: int, dest: int | None) -> FileEntry:
        """Bản sao trong danh mục, dùng chung tin nhắn trên Telegram (không tải lên lại)."""
        with self._tx():
            self._check_parent(dest)
            out = self._copy_file_row(file_id, dest)
        self._changed()
        return out

    def copy_folder(self, folder_id: int, dest: int | None) -> Folder:
        with self._tx():
            self._check_parent(dest)
            if any(p.id == folder_id for p in self.folder_path(dest)):
                raise ValueError("Không thể sao chép thư mục vào chính nó hoặc thư mục con")
            out = self._copy_folder_tree(folder_id, dest)
        self._changed()
        return out

    # ---- di chuyển hàng loạt ------------------------------------------
    def move_items(self, file_ids: list[int], folder_ids: list[int], dest: int | None) -> list[tuple]:
        """Di chuyển nhiều mục; trùng tên ở đích thì tự đổi tên. Trả dữ liệu để hoàn tác."""
        undo: list[tuple] = []
        with self._tx():
            self._check_parent(dest)
            dest_path = {p.id for p in self.folder_path(dest)}
            for fid in folder_ids:
                self.get_folder(fid)
                if fid in dest_path:
                    raise ValueError("Không thể chuyển thư mục vào chính nó hoặc thư mục con")
            for fid in folder_ids:
                f = self.get_folder(fid)
                if f.parent_id == dest:
                    continue
                name = self._unique_folder_name(dest, f.name, exclude=fid)
                self._w("UPDATE folders SET parent_id=?, name=? WHERE id=?", (dest, name, fid))
                undo.append(("folder", fid, f.parent_id, f.name))
            for fid in file_ids:
                f = self.get_file(fid)
                if f.folder_id == dest:
                    continue
                name = self._unique_file_name(dest, f.name, exclude=fid)
                self._w("UPDATE files SET folder_id=?, name=? WHERE id=?", (dest, name, fid))
                undo.append(("file", fid, f.folder_id, f.name))
        self._changed()
        return undo

    def undo_moves(self, undo: list[tuple]) -> None:
        with self._tx():
            for kind, item_id, parent, name in reversed(undo):
                if kind == "folder":
                    if not self._q("SELECT 1 FROM folders WHERE id=?", (item_id,)):
                        continue
                    name = self._unique_folder_name(parent, name, exclude=item_id)
                    self._w("UPDATE folders SET parent_id=?, name=? WHERE id=?", (parent, name, item_id))
                else:
                    if not self.file_exists(item_id):
                        continue
                    name = self._unique_file_name(parent, name, exclude=item_id)
                    self._w("UPDATE files SET folder_id=?, name=? WHERE id=?", (parent, name, item_id))
        self._changed()

    # ---- thùng rác tạm -------------------------------------------------
    def trash(self, file_ids: list[int], folder_ids: list[int]) -> str:
        """Ẩn các mục (cả cây thư mục) vào một đợt xoá; xoá thật bằng purge, hoàn tác bằng restore."""
        batch = uuid.uuid4().hex
        with self._tx():
            for fid in folder_ids:
                self.get_folder(fid)
                for sub in self._subtree(fid):
                    self._w("UPDATE folders SET trash=? WHERE id=? AND trash IS NULL", (batch, sub))
                    self._w("UPDATE files SET trash=? WHERE folder_id=? AND trash IS NULL", (batch, sub))
            for fid in file_ids:
                self.get_file(fid)
                self._w("UPDATE files SET trash=? WHERE id=? AND trash IS NULL", (batch, fid))
            self._w("INSERT INTO trash_batches(id, created) VALUES (?, ?)", (batch, time.time()))
        self._changed()
        return batch

    def restore(self, batch: str) -> None:
        if not self._q("SELECT 1 FROM trash_batches WHERE id=?", (batch,)):
            raise ValueError("Đã hết thời gian hoàn tác")
        with self._tx():
            in_batch = {r[0] for r in self._q("SELECT id FROM folders WHERE trash=?", (batch,))}
            top_folders = [Folder(*r) for r in self._q(
                "SELECT id, name, parent_id FROM folders WHERE trash=?", (batch,)) if r[2] not in in_batch]
            top_files = [self._file(r) for r in self._q(
                f"SELECT {self._FCOLS} FROM files WHERE trash=?", (batch,)) if r[1] not in in_batch]
            self._w("UPDATE folders SET trash=NULL WHERE trash=?", (batch,))
            self._w("UPDATE files SET trash=NULL WHERE trash=?", (batch,))
            self._w("DELETE FROM trash_batches WHERE id=?", (batch,))
            for f in top_folders:  # tên có thể đã bị mục mới chiếm trong lúc chờ
                name = self._unique_folder_name(f.parent_id, f.name, exclude=f.id)
                self._w("UPDATE folders SET name=? WHERE id=?", (name, f.id))
            for f in top_files:
                name = self._unique_file_name(f.folder_id, f.name, exclude=f.id)
                self._w("UPDATE files SET name=? WHERE id=?", (name, f.id))
        self._changed()

    def purge(self, older_than: float) -> tuple[int, list[int], list[int]]:
        """Xoá hẳn các đợt xoá cũ hơn older_than giây.
        Trả (số đợt, message_id cần xoá trên Telegram, file_id đã xoá)."""
        cutoff = time.time() - older_than
        batches = [r[0] for r in self._q("SELECT id FROM trash_batches WHERE created <= ?", (cutoff,))]
        if not batches:
            return 0, [], []
        msgs: list[int] = []
        file_ids: list[int] = []
        with self._tx():
            for b in batches:
                folder_ids = [r[0] for r in self._q("SELECT id FROM folders WHERE trash=?", (b,))]
                ids = [r[0] for r in self._q("SELECT id FROM files WHERE trash=?", (b,))]
                if folder_ids:  # cả file lọt vào thư mục đã xoá (ví dụ đang tải lên lúc xoá)
                    marks = ",".join("?" * len(folder_ids))
                    ids += [r[0] for r in self._q(
                        f"SELECT id FROM files WHERE folder_id IN ({marks}) AND trash IS NULL", tuple(folder_ids))]
                for fid in ids:
                    msgs += self._delete_file_rows(fid)
                file_ids += ids
                self._w("DELETE FROM folders WHERE trash=?", (b,))
                self._w("DELETE FROM trash_batches WHERE id=?", (b,))
            msgs = self._unreferenced(msgs)
        self._changed()
        return len(batches), msgs, file_ids

    def search(self, q: str) -> list[FileEntry]:
        needle = q.casefold().strip()
        rows = self._q(f"SELECT {self._FCOLS} FROM files WHERE status='ready' AND trash IS NULL ORDER BY name")
        return [self._file(r) for r in rows if needle and needle in r[2].casefold()]

    def usage(self) -> dict:
        """Thống kê dung lượng.
        stored: byte thật nằm trên Telegram (mỗi tin nhắn tính một lần, bản sao không tốn thêm,
        tính cả mục đang chờ xoá hẳn). logical: tổng kích thước các file đang hiển thị."""
        stored = self._q("SELECT COALESCE(SUM(size), 0) FROM "
                         "(SELECT message_id, MAX(size) AS size FROM parts GROUP BY message_id)")[0][0]
        logical, count = self._q("SELECT COALESCE(SUM(size), 0), COUNT(*) FROM files "
                                 "WHERE status='ready' AND trash IS NULL")[0]
        folders = self._q("SELECT COUNT(*) FROM folders WHERE trash IS NULL")[0][0]
        return {"stored": int(stored), "logical": int(logical), "files": int(count), "folders": int(folders)}

    def stale_uploads(self) -> list[FileEntry]:
        return [self._file(r) for r in self._q(f"SELECT {self._FCOLS} FROM files WHERE status='uploading'")]

    # ---- link chia sẻ công khai -----------------------------------------
    def item_alive(self, kind: str, item_id: int) -> bool:
        if kind == "file":
            return bool(self._q("SELECT 1 FROM files WHERE id=? AND status='ready' AND trash IS NULL", (item_id,)))
        return bool(self._q("SELECT 1 FROM folders WHERE id=? AND trash IS NULL", (item_id,)))

    def create_share(self, kind: str, item_id: int, expires: float | None) -> str:
        if kind == "file":
            if self.get_file(item_id).encrypted:
                raise ValueError("File mã hoá bằng mật khẩu không chia sẻ công khai được")
        elif kind == "folder":
            self.get_folder(item_id)
        else:
            raise ValueError("Loại chia sẻ không hợp lệ")
        if not self.item_alive(kind, item_id):
            raise NotFound(item_id)
        token = secrets.token_urlsafe(18)
        self._w("INSERT INTO shares(token, kind, item_id, created, expires) VALUES (?, ?, ?, ?, ?)",
                (token, kind, item_id, time.time(), expires))
        self._changed()
        return token

    def get_share(self, token: str) -> tuple[str, int] | None:
        """(kind, item_id) nếu link còn hiệu lực: chưa thu hồi, chưa hết hạn, mục còn tồn tại."""
        rows = self._q("SELECT kind, item_id, expires FROM shares WHERE token=?", (token,))
        if not rows:
            return None
        kind, item_id, expires = rows[0]
        if expires is not None and expires < time.time():
            return None
        return (kind, item_id) if self.item_alive(kind, item_id) else None

    def list_shares(self) -> list[dict]:
        out = []
        for token, kind, item_id, created, expires in self._q(
                "SELECT token, kind, item_id, created, expires FROM shares ORDER BY created DESC"):
            table = "files" if kind == "file" else "folders"
            row = self._q(f"SELECT name FROM {table} WHERE id=? AND trash IS NULL", (item_id,))
            if row:
                out.append({"token": token, "kind": kind, "id": item_id, "name": row[0][0],
                            "created": created, "expires": expires})
        return out

    def delete_share(self, token: str) -> None:
        self._w("DELETE FROM shares WHERE token=?", (token,))
        self._changed()

    def in_tree(self, folder_id: int | None, root: int) -> bool:
        """folder_id có nằm trong cây thư mục root (kể cả chính root) và không bị xoá không."""
        seen = 0
        while folder_id is not None and seen < 10_000:
            rows = self._q("SELECT parent_id, trash FROM folders WHERE id=?", (folder_id,))
            if not rows or rows[0][1] is not None:
                return False
            if folder_id == root:
                return True
            folder_id, seen = rows[0][0], seen + 1
        return False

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
