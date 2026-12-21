"""Đồng bộ file được gửi thẳng vào kênh bằng ứng dụng Telegram."""
import pytest

from tgdrive.catalog import Catalog
from tgdrive.fake_backend import FakeBackend
from tgdrive.service import IMPORT_FOLDER, DriveService


@pytest.fixture
def env(tmp_path):
    cat = Catalog(tmp_path / "c.db")
    be = FakeBackend()
    return cat, be, DriveService(cat, be, tmp_path / "tmp"), tmp_path


def _names(cat, folder_id):
    return [f.name for f in cat.list_folder(folder_id)[1]]


async def test_external_files_imported_into_folder(env):
    cat, be, svc, tmp = env
    be.add_external(b"video", "Video.mkv")
    be.add_external(b"img", None, ext=".jpg")
    assert await svc.sync_from_channel() == 2
    folder = next(f for f in cat.list_folder(None)[0] if f.name == IMPORT_FOLDER)
    names = _names(cat, folder.id)
    assert "Video.mkv" in names
    assert any(n.startswith("telegram_") and n.endswith(".jpg") for n in names)


async def test_own_messages_and_known_files_skipped(env):
    cat, be, svc, tmp = env
    src = tmp / "a"
    src.write_bytes(b"x" * 10)
    await svc.upload(src, None, "mine.txt", None)
    await svc.backup_catalog()
    assert await svc.sync_from_channel() == 0
    be.add_external(b"new", "new.pdf")
    assert await svc.sync_from_channel() == 1
    # chạy lại không nhân đôi
    assert await svc.sync_from_channel() == 0
    assert sum(1 for f in cat.search("new.pdf")) == 1


async def test_imported_file_download_and_delete(env):
    cat, be, svc, tmp = env
    mid = be.add_external(b"noi dung", "ghi chu.txt")
    await svc.sync_from_channel()
    f = cat.search("ghi chu")[0]
    assert f.size == 8 and not f.encrypted
    out = tmp / "out"
    await svc.download(f.id, out, None)
    assert out.read_bytes() == b"noi dung"
    await svc.delete_file(f.id)
    assert mid not in be.messages


async def test_moved_imported_file_not_reimported(env):
    cat, be, svc, tmp = env
    be.add_external(b"a", "a.txt")
    await svc.sync_from_channel()
    f = cat.search("a.txt")[0]
    cat.move_file(f.id, None)
    cat.set_meta("sync_last_id", "0")  # buộc quét lại từ đầu
    assert await svc.sync_from_channel() == 0


# ---- file gửi trùng (chuyển tiếp lại cùng một file) ----
async def test_forwarded_duplicate_skipped(env):
    cat, be, svc, tmp = env
    be.add_external(b"video", "Video.mkv", media_id=555)
    assert await svc.sync_from_channel() == 1
    be.add_external(b"video", "Video.mkv", media_id=555)  # chuyển tiếp lại
    assert await svc.sync_from_channel() == 0
    assert len(cat.search("Video")) == 1


async def test_duplicate_in_same_scan_skipped(env):
    cat, be, svc, tmp = env
    be.add_external(b"a", "a.jpg", media_id=7)
    be.add_external(b"a", "a.jpg", media_id=7)
    assert await svc.sync_from_channel() == 1


async def test_duplicate_of_moved_file_skipped(env):
    cat, be, svc, tmp = env
    be.add_external(b"v", "v.mp4", media_id=9)
    await svc.sync_from_channel()
    f = cat.search("v.mp4")[0]
    cat.move_file(f.id, cat.create_folder("Khác", None).id)
    be.add_external(b"v", "v.mp4", media_id=9)
    assert await svc.sync_from_channel() == 0


async def test_different_files_same_name_both_imported(env):
    cat, be, svc, tmp = env
    be.add_external(b"1", "IMG.jpg", media_id=1)
    be.add_external(b"2", "IMG.jpg", media_id=2)
    assert await svc.sync_from_channel() == 2


async def test_reimport_allowed_after_original_deleted(env):
    cat, be, svc, tmp = env
    be.add_external(b"v", "v.mp4", media_id=9)
    await svc.sync_from_channel()
    await svc.delete_file(cat.search("v.mp4")[0].id)
    be.add_external(b"v", "v.mp4", media_id=9)
    assert await svc.sync_from_channel() == 1


def test_old_catalog_migrated(tmp_path):
    """Danh mục tạo trước khi có cột media_id vẫn mở được, và lần đồng bộ sau quét lại cả kênh."""
    import sqlite3
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.executescript("""
      CREATE TABLE parts (file_id INTEGER NOT NULL, idx INTEGER NOT NULL, message_id INTEGER NOT NULL,
                          size INTEGER NOT NULL, PRIMARY KEY (file_id, idx));
      CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      INSERT INTO meta VALUES ('sync_last_id', '42');
    """)
    con.close()
    cat = Catalog(db)
    assert "media_id" in [r[1] for r in cat._q("PRAGMA table_info(parts)")]
    assert cat.get_meta("sync_last_id") == "0"


async def test_backfill_media_id_on_rescan(env):
    """File nhập trước khi có tính năng này: lần quét lại sẽ ghi bổ sung mã nội dung."""
    cat, be, svc, tmp = env
    mid = be.add_external(b"v", "v.mp4", media_id=9)
    await svc.sync_from_channel()
    cat._w("UPDATE parts SET media_id=NULL")
    cat.set_meta("sync_last_id", "0")
    await svc.sync_from_channel()
    be.add_external(b"v", "v.mp4", media_id=9)
    assert await svc.sync_from_channel() == 0
    assert cat._q("SELECT media_id FROM parts WHERE message_id=?", (mid,)) == [(9,)]
