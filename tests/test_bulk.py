"""Thao tác hàng loạt: thùng rác tạm (hoàn tác được), sao chép dùng chung dữ liệu, di chuyển."""
import time

import pytest

from tgdrive import chunking
from tgdrive.catalog import Catalog
from tgdrive.fake_backend import FakeBackend
from tgdrive.service import DriveService


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(chunking, "PART_SIZE", 10)
    cat = Catalog(tmp_path / "c.db")
    be = FakeBackend()
    return cat, be, DriveService(cat, be, tmp_path / "tmp"), tmp_path


async def _up(svc, tmp, name, folder_id=None, data=b"x" * 15):
    p = tmp / f"src_{name}"
    p.write_bytes(data)
    return await svc.upload(p, folder_id, name, None)


def _names(cat, folder_id=None):
    folders, files = cat.list_folder(folder_id)
    return sorted([f.name + "/" for f in folders] + [f.name for f in files])


# ---- sao chép ----
async def test_copy_file_shares_messages_and_refcounts(env):
    cat, be, svc, tmp = env
    f = await _up(svc, tmp, "a.txt")
    dest = cat.create_folder("B", None)
    cp = cat.copy_file(f.id, dest.id)
    assert cp.id != f.id and cp.name == "a.txt"
    assert [p.message_id for p in cat.get_parts(cp.id)] == [p.message_id for p in cat.get_parts(f.id)]
    n = len(be.messages)
    await svc.delete_file(f.id)
    assert len(be.messages) == n  # bản sao vẫn dùng
    out = tmp / "out"
    await svc.download(cp.id, out, None)
    assert out.read_bytes() == b"x" * 15
    await svc.delete_file(cp.id)
    assert be.messages == {}


async def test_copy_into_same_folder_renames(env):
    cat, be, svc, tmp = env
    f = await _up(svc, tmp, "a.txt")
    cp = cat.copy_file(f.id, None)
    assert cp.name == "a (1).txt"


async def test_copy_folder_recursive(env):
    cat, be, svc, tmp = env
    a = cat.create_folder("A", None)
    sub = cat.create_folder("Con", a.id)
    await _up(svc, tmp, "x.txt", a.id)
    await _up(svc, tmp, "y.txt", sub.id)
    cp = cat.copy_folder(a.id, None)
    assert cp.name == "A (1)"
    assert _names(cat, cp.id) == ["Con/", "x.txt"]
    con2 = cat.list_folder(cp.id)[0][0]
    assert _names(cat, con2.id) == ["y.txt"]


async def test_copy_folder_into_itself_rejected(env):
    cat, be, svc, tmp = env
    a = cat.create_folder("A", None)
    with pytest.raises(ValueError):
        cat.copy_folder(a.id, a.id)


# ---- thùng rác tạm ----
async def test_trash_hides_then_restore(env):
    cat, be, svc, tmp = env
    a = cat.create_folder("A", None)
    await _up(svc, tmp, "trong A.txt", a.id)
    f = await _up(svc, tmp, "b.txt")
    batch = cat.trash([f.id], [a.id])
    assert _names(cat) == []
    assert cat.search("txt") == []
    cat.restore(batch)
    assert _names(cat) == ["A/", "b.txt"]
    assert [x.name for x in cat.search("trong")] == ["trong A.txt"]


async def test_purge_due_deletes_messages_only_after_delay(env):
    cat, be, svc, tmp = env
    f = await _up(svc, tmp, "b.txt")
    n = len(be.messages)
    cat.trash([f.id], [])
    assert await svc.purge_trash(older_than=10) == 0
    assert len(be.messages) == n
    assert await svc.purge_trash(older_than=0) == 1
    assert be.messages == {}
    with pytest.raises(KeyError):
        cat.get_file(f.id)


async def test_purge_survives_restart(env, tmp_path):
    cat, be, svc, tmp = env
    f = await _up(svc, tmp, "b.txt")
    cat.trash([f.id], [])
    cat.close()
    cat2 = Catalog(tmp_path / "c.db")
    svc2 = DriveService(cat2, be, tmp_path / "tmp")
    assert await svc2.purge_trash(older_than=0) == 1
    assert be.messages == {}


async def test_purge_keeps_messages_used_by_copy(env):
    cat, be, svc, tmp = env
    f = await _up(svc, tmp, "b.txt")
    cat.copy_file(f.id, None)
    cat.trash([f.id], [])
    await svc.purge_trash(older_than=0)
    assert be.messages  # bản sao còn dùng


async def test_trashed_name_is_free_and_restore_renames_on_conflict(env):
    cat, be, svc, tmp = env
    a = cat.create_folder("A", None)
    f = await _up(svc, tmp, "b.txt")
    batch = cat.trash([f.id], [a.id])
    cat.create_folder("A", None)
    await _up(svc, tmp, "b.txt")
    cat.restore(batch)
    assert _names(cat) == ["A (1)/", "A/", "b (1).txt", "b.txt"]


async def test_trashed_messages_not_reimported_by_sync(env):
    cat, be, svc, tmp = env
    be.add_external(b"v", "v.mp4", media_id=3)
    await svc.sync_from_channel()
    f = cat.search("v.mp4")[0]
    cat.trash([f.id], [])
    cat.set_meta("sync_last_id", "0")
    assert await svc.sync_from_channel() == 0


# ---- di chuyển hàng loạt có hoàn tác ----
async def test_move_items_and_undo(env):
    cat, be, svc, tmp = env
    a = cat.create_folder("A", None)
    b = cat.create_folder("B", None)
    f = await _up(svc, tmp, "x.txt")
    await _up(svc, tmp, "x.txt", b.id)  # trùng tên ở đích
    undo = cat.move_items([f.id], [a.id], b.id)
    assert _names(cat, b.id) == ["A/", "x (1).txt", "x.txt"]
    cat.undo_moves(undo)
    assert _names(cat) == ["A/", "B/", "x.txt"]


async def test_move_items_cycle_rejected_atomically(env):
    cat, be, svc, tmp = env
    a = cat.create_folder("A", None)
    sub = cat.create_folder("Con", a.id)
    f = await _up(svc, tmp, "x.txt")
    with pytest.raises(ValueError):
        cat.move_items([f.id], [a.id], sub.id)
    assert _names(cat) == ["A/", "x.txt"]  # không có gì bị di chuyển


def test_old_catalog_gets_trash_columns(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.executescript("""
      CREATE TABLE folders (id INTEGER PRIMARY KEY, name TEXT NOT NULL, parent_id INTEGER);
      CREATE TABLE files (id INTEGER PRIMARY KEY AUTOINCREMENT, folder_id INTEGER, name TEXT NOT NULL,
        size INTEGER NOT NULL, sha256 TEXT NOT NULL, encrypted INTEGER NOT NULL, status TEXT NOT NULL,
        created_at REAL NOT NULL);
      INSERT INTO folders VALUES (1, 'Cũ', NULL);
    """)
    con.close()
    cat = Catalog(db)
    assert _names(cat) == ["Cũ/"]
    batch = cat.trash([], [1])
    assert _names(cat) == []
    cat.restore(batch)
    assert _names(cat) == ["Cũ/"]


# ---- API hàng loạt ----
import asyncio  # noqa: E402

import httpx  # noqa: E402

from tgdrive.app import create_app  # noqa: E402
from tgdrive.fake_backend import FakeSession  # noqa: E402


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(chunking, "PART_SIZE", 10)

    def _make(undo_seconds=0.3, session=None):
        sess = session or FakeSession(True)
        (tmp_path / ".env").write_text("TG_API_ID=1\nTG_API_HASH=x\n")
        app = create_app(data_dir=tmp_path / "data", env_file=tmp_path / ".env",
                         session_factory=lambda *a: sess, backup_delay=0.05,
                         sync_interval=0, undo_seconds=undo_seconds)
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765",
                              headers={"X-TGDrive": "1"})
        c.app = app
        return c
    return _make


async def _api_up(c, name, folder_id=None):
    data = {} if folder_id is None else {"folder_id": str(folder_id)}
    jid = (await c.post("/api/upload", files={"file": (name, b"y" * 15)}, data=data)).json()["job_id"]
    for _ in range(300):
        j = next(j for j in (await c.get("/api/jobs")).json() if j["id"] == jid)
        if j["state"] != "running":
            assert j["state"] == "done", j
            break
        await asyncio.sleep(0.01)
    return (await c.get("/api/search", params={"q": name})).json()[0]["id"]


async def _list(c, folder_id=None):
    params = {} if folder_id is None else {"folder_id": folder_id}
    d = (await c.get("/api/list", params=params)).json()
    return sorted([f["name"] + "/" for f in d["folders"]] + [f["name"] for f in d["files"]])


async def test_api_batch_delete_then_undo(api):
    async with api(undo_seconds=5) as c:
        await c.get("/api/list")
        a = (await c.post("/api/folders", json={"name": "A", "parent_id": None})).json()
        f1 = await _api_up(c, "1.txt")
        await _api_up(c, "2.txt")
        r = (await c.post("/api/batch/delete", json={"files": [f1], "folders": [a["id"]]})).json()
        assert await _list(c) == ["2.txt"]
        assert (await c.post(f"/api/undo/{r['undo_id']}")).status_code == 200
        assert await _list(c) == ["1.txt", "2.txt", "A/"]
        assert (await c.post(f"/api/undo/{r['undo_id']}")).status_code == 410  # chỉ hoàn tác một lần


async def test_api_batch_delete_purges_after_window(api):
    async with api(undo_seconds=0.2) as c:
        await c.get("/api/list")
        f1 = await _api_up(c, "1.txt")
        be = c.app.state.rt.session.backend
        assert be.messages
        r = (await c.post("/api/batch/delete", json={"files": [f1], "folders": []})).json()
        for _ in range(100):
            if not any(not m.caption.startswith("#tgdrive-catalog") for m in be.messages.values()):
                break
            await asyncio.sleep(0.05)
        assert all(m.caption.startswith("#tgdrive-catalog") for m in be.messages.values())
        assert (await c.post(f"/api/undo/{r['undo_id']}")).status_code == 410


async def test_api_batch_move_and_undo(api):
    async with api(undo_seconds=5) as c:
        await c.get("/api/list")
        b = (await c.post("/api/folders", json={"name": "B", "parent_id": None})).json()
        f1 = await _api_up(c, "1.txt")
        r = (await c.post("/api/batch/move", json={"files": [f1], "folders": [], "dest": b["id"]})).json()
        assert await _list(c, b["id"]) == ["1.txt"]
        await c.post(f"/api/undo/{r['undo_id']}")
        assert await _list(c) == ["1.txt", "B/"]


async def test_api_batch_copy_and_undo(api):
    async with api(undo_seconds=5) as c:
        await c.get("/api/list")
        a = (await c.post("/api/folders", json={"name": "A", "parent_id": None})).json()
        await _api_up(c, "x.txt", a["id"])
        f1 = await _api_up(c, "1.txt")
        be = c.app.state.rt.session.backend
        n = be.uploads
        r = (await c.post("/api/batch/copy", json={"files": [f1], "folders": [a["id"]], "dest": None})).json()
        assert await _list(c) == ["1 (1).txt", "1.txt", "A (1)/", "A/"]
        assert be.uploads == n  # không tải lên lại
        await c.post(f"/api/undo/{r['undo_id']}")
        assert await _list(c) == ["1.txt", "A/"]
        assert len((await c.get("/api/search", params={"q": "x.txt"})).json()) == 1


async def test_api_batch_move_into_self_400(api):
    async with api() as c:
        await c.get("/api/list")
        a = (await c.post("/api/folders", json={"name": "A", "parent_id": None})).json()
        r = await c.post("/api/batch/move", json={"files": [], "folders": [a["id"]], "dest": a["id"]})
        assert r.status_code == 400


async def test_api_rename_undo(api):
    async with api(undo_seconds=5) as c:
        await c.get("/api/list")
        f1 = await _api_up(c, "1.txt")
        r = (await c.patch(f"/api/files/{f1}", json={"name": "mới.txt"})).json()
        assert await _list(c) == ["mới.txt"]
        await c.post(f"/api/undo/{r['undo_id']}")
        assert await _list(c) == ["1.txt"]


async def test_api_leftover_trash_purged_on_start(api, tmp_path):
    sess = FakeSession(True)
    be = sess.backend
    async with api(undo_seconds=100, session=sess) as c:
        await c.get("/api/list")
        f1 = await _api_up(c, "1.txt")
        await c.post("/api/batch/delete", json={"files": [f1], "folders": []})
        await c.app.state.rt.shutdown()
    assert any(m.caption.startswith("#tgdrive-file") for m in be.messages.values())
    # khởi động lại: thùng rác cũ bị xoá hẳn
    async with api(undo_seconds=100, session=sess) as c2:
        await c2.get("/api/list")
        assert all(m.caption.startswith("#tgdrive-catalog") for m in be.messages.values())
