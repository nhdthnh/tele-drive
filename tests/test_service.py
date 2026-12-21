import pytest

from tgdrive import chunking
from tgdrive.catalog import Catalog
from tgdrive.crypto import WrongPassword
from tgdrive.fake_backend import FakeBackend
from tgdrive.service import CATALOG_CAPTION, DriveService, IntegrityError, restore_catalog_if_missing


@pytest.fixture
def small_parts(monkeypatch):
    monkeypatch.setattr(chunking, "PART_SIZE", 10)


@pytest.fixture
def env(tmp_path, small_parts):
    cat = Catalog(tmp_path / "catalog.db")
    be = FakeBackend()
    svc = DriveService(cat, be, tmp_path / "tmp")
    return cat, be, svc, tmp_path


def _src(tmp_path, data, name="src.bin"):
    p = tmp_path / name
    p.write_bytes(data)
    return p


async def test_upload_download_roundtrip_multi_part(env):
    cat, be, svc, tmp = env
    data = bytes(range(25))
    seen = []
    entry = await svc.upload(_src(tmp, data), None, "a.bin", None, progress=lambda d, t: seen.append((d, t)))
    assert cat.get_file(entry.id).status == "ready"
    assert len(cat.get_parts(entry.id)) == 3
    assert seen[-1] == (25, 25)
    out = tmp / "out.bin"
    await svc.download(entry.id, out, None)
    assert out.read_bytes() == data


async def test_encrypted_roundtrip(env):
    cat, be, svc, tmp = env
    data = b"bi mat " * 10
    entry = await svc.upload(_src(tmp, data), None, "a.txt", "pw")
    assert entry.encrypted and entry.size == len(data)
    assert all(data not in m.data for m in be.messages.values())
    out = tmp / "out"
    await svc.download(entry.id, out, "pw")
    assert out.read_bytes() == data
    assert list((tmp / "tmp").iterdir()) == []


async def test_wrong_password(env):
    cat, be, svc, tmp = env
    entry = await svc.upload(_src(tmp, b"x" * 30), None, "a", "pw")
    out = tmp / "out"
    with pytest.raises(WrongPassword):
        await svc.download(entry.id, out, "sai")
    with pytest.raises(WrongPassword):
        await svc.download(entry.id, out, None)
    assert not out.exists()
    assert list((tmp / "tmp").iterdir()) == []


async def test_empty_file(env):
    cat, be, svc, tmp = env
    entry = await svc.upload(_src(tmp, b""), None, "empty", None)
    assert cat.get_parts(entry.id) == []
    out = tmp / "out"
    await svc.download(entry.id, out, None)
    assert out.read_bytes() == b""


async def test_failed_upload_left_uploading_then_cleanup(env):
    cat, be, svc, tmp = env
    be.fail_after = 1
    with pytest.raises(ConnectionError):
        await svc.upload(_src(tmp, b"y" * 25), None, "a", None)
    assert cat.list_folder(None) == ([], [])
    be.fail_after = None
    await svc.cleanup_stale()
    assert be.messages == {}
    assert cat.stale_uploads() == []


async def test_crash_mid_upload_cleanup(env):
    """Giả lập app bị tắt: còn bản ghi 'uploading' với một phần đã gửi."""
    cat, be, svc, tmp = env
    f = cat.create_file(None, "dở.bin", 20, "x", False)
    mid = await be.upload_part(_src(tmp, b"z" * 10), 0, 10, "dở.bin")
    cat.add_part(f.id, 0, mid, 10)
    await svc.cleanup_stale()
    assert be.messages == {}
    assert cat.stale_uploads() == []


async def test_corrupted_part_detected(env):
    cat, be, svc, tmp = env
    entry = await svc.upload(_src(tmp, b"a" * 25), None, "a", None)
    mid = cat.get_parts(entry.id)[1].message_id
    msg = be.messages[mid]
    msg.data = b"b" + msg.data[1:]
    out = tmp / "out"
    with pytest.raises(IntegrityError):
        await svc.download(entry.id, out, None)
    assert not out.exists()


async def test_delete_file_removes_messages(env):
    cat, be, svc, tmp = env
    entry = await svc.upload(_src(tmp, b"a" * 25), None, "a", None)
    await svc.delete_file(entry.id)
    assert be.messages == {}


async def test_delete_folder_removes_messages(env):
    cat, be, svc, tmp = env
    folder = cat.create_folder("A", None)
    await svc.upload(_src(tmp, b"a" * 25), folder.id, "a", None)
    await svc.delete_folder(folder.id)
    assert be.messages == {}


async def test_backup_replaces_previous_and_restores(env):
    cat, be, svc, tmp = env
    cat.create_folder("Ảnh", None)
    await svc.backup_catalog()
    await svc.backup_catalog()
    backups = [i for i, m in be.messages.items() if m.caption == CATALOG_CAPTION]
    assert len(backups) == 1

    new_db = tmp / "elsewhere" / "catalog.db"
    assert await restore_catalog_if_missing(be, new_db) is True
    restored = Catalog(new_db)
    assert [f.name for f in restored.list_folder(None)[0]] == ["Ảnh"]
    assert restored.get_meta("backup_msg_id") == str(backups[0])
    assert await restore_catalog_if_missing(be, new_db) is False


async def test_restore_without_backup(tmp_path):
    assert await restore_catalog_if_missing(FakeBackend(), tmp_path / "c.db") is False
