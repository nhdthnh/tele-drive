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
