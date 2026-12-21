"""Link chia sẻ công khai: người nhận chỉ thấy đúng file / thư mục được chia sẻ."""
import asyncio
import re

import httpx
import pytest

from tgdrive import chunking
from tgdrive.app import create_app
from tgdrive.catalog import Catalog
from tgdrive.fake_backend import FakeSession

H = {"X-TGDrive": "1"}


# ---------- danh mục ----------
@pytest.fixture
def cat(tmp_path):
    return Catalog(tmp_path / "c.db")


def _file(cat, folder_id, name, encrypted=False):
    f = cat.create_file(folder_id, name, 3, "", encrypted)
    cat.add_part(f.id, 0, 100 + f.id, 3)
    cat.mark_ready(f.id)
    return f


def test_share_roundtrip_and_revoke(cat):
    a = cat.create_folder("A", None)
    tok = cat.create_share("folder", a.id, None)
    assert len(tok) >= 20
    assert cat.get_share(tok) == ("folder", a.id)
    assert [s["name"] for s in cat.list_shares()] == ["A"]
    cat.delete_share(tok)
    assert cat.get_share(tok) is None


def test_share_expiry(cat):
    f = _file(cat, None, "x.txt")
    tok = cat.create_share("file", f.id, expires=1.0)  # đã hết hạn từ lâu
    assert cat.get_share(tok) is None


def test_encrypted_file_cannot_be_shared(cat):
    f = _file(cat, None, "bí mật.txt", encrypted=True)
    with pytest.raises(ValueError):
        cat.create_share("file", f.id, None)


def test_in_tree(cat):
    a = cat.create_folder("A", None)
    b = cat.create_folder("B", a.id)
    other = cat.create_folder("Khác", None)
    assert cat.in_tree(a.id, a.id) and cat.in_tree(b.id, a.id)
    assert not cat.in_tree(other.id, a.id)
    assert not cat.in_tree(None, a.id)
    cat.trash([], [b.id])
    assert not cat.in_tree(b.id, a.id)


def test_share_of_trashed_item_is_dead(cat):
    a = cat.create_folder("A", None)
    tok = cat.create_share("folder", a.id, None)
    batch = cat.trash([], [a.id])
    assert cat.get_share(tok) is None
    cat.restore(batch)
    assert cat.get_share(tok) == ("folder", a.id)


# ---------- API ----------
@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setattr(chunking, "PART_SIZE", 10)

    def _make(**kw):
        (tmp_path / ".env").write_text("TG_API_ID=1\nTG_API_HASH=x\n")
        app = create_app(data_dir=tmp_path / "data", env_file=tmp_path / ".env",
                         session_factory=lambda *a: kw.get("session") or FakeSession(True),
                         backup_delay=0.05, sync_interval=0,
                         **{k: v for k, v in kw.items() if k != "session"})
        base = "https://drive.example.com" if kw.get("hosts") else "http://127.0.0.1:8765"
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base, headers=H)
    return _make


async def _up(c, name, data, folder_id=None, password=None):
    form = {} if folder_id is None else {"folder_id": str(folder_id)}
    if password:
        form["password"] = password
    jid = (await c.post("/api/upload", files={"file": (name, data)}, data=form)).json()["job_id"]
    for _ in range(300):
        j = next(j for j in (await c.get("/api/jobs")).json() if j["id"] == jid)
        if j["state"] != "running":
            break
        await asyncio.sleep(0.01)
    return next(f for f in (await c.get("/api/search", params={"q": name})).json() if f["name"] == name)["id"]


async def _setup(c):
    """Drive: A/{a1.txt, B/{b1.txt}, bí.txt (mã hoá)}, Khác/{k.txt}, gốc.txt"""
    await c.get("/api/list")
    a = (await c.post("/api/folders", json={"name": "A", "parent_id": None})).json()["id"]
    b = (await c.post("/api/folders", json={"name": "B", "parent_id": a})).json()["id"]
    k = (await c.post("/api/folders", json={"name": "Khác", "parent_id": None})).json()["id"]
    ids = {
        "a1": await _up(c, "a1.txt", b"noi dung a1 dai hon 10 byte", a),
        "b1": await _up(c, "b1.txt", b"b1", b),
        "enc": await _up(c, "bí.txt", b"secret", a, password="pw12345"),
        "k": await _up(c, "k.txt", b"k", k),
        "root": await _up(c, "gốc.txt", b"goc", None),
    }
    return a, b, k, ids


async def test_folder_share_sees_only_its_tree(make):
    async with make() as c:
        a, b, k, ids = await _setup(c)
        r = await c.post("/api/shares", json={"kind": "folder", "id": a})
        tok = r.json()["token"]
        assert r.json()["path"] == f"/s/{tok}"
        d = (await c.get(f"/api/public/{tok}/list")).json()
        assert d["kind"] == "folder" and d["name"] == "A"
        assert [f["name"] for f in d["folders"]] == ["B"]
        assert [f["name"] for f in d["files"]] == ["a1.txt"]  # file mã hoá bị ẩn
        assert d["path"] == []
        sub = (await c.get(f"/api/public/{tok}/list", params={"folder_id": b})).json()
        assert [f["name"] for f in sub["files"]] == ["b1.txt"]
        assert sub["path"] == [{"id": b, "name": "B"}]
        # ngoài phạm vi chia sẻ
        assert (await c.get(f"/api/public/{tok}/list", params={"folder_id": k})).status_code == 404
        for fid in (ids["k"], ids["root"], ids["enc"]):
            assert (await c.get(f"/api/public/{tok}/files/{fid}/download")).status_code == 404
        dl = await c.get(f"/api/public/{tok}/files/{ids['b1']}/download")
        assert dl.status_code == 200 and dl.content == b"b1"
        assert dl.headers["content-disposition"].startswith("attachment")


async def test_public_list_hides_internal_fields(make):
    async with make() as c:
        a, b, k, ids = await _setup(c)
        tok = (await c.post("/api/shares", json={"kind": "folder", "id": a})).json()["token"]
        d = (await c.get(f"/api/public/{tok}/list")).json()
        assert set(d["files"][0]) == {"id", "name", "size", "created_at"}
        assert set(d["folders"][0]) == {"id", "name"}


async def test_file_share(make):
    async with make() as c:
        a, b, k, ids = await _setup(c)
        tok = (await c.post("/api/shares", json={"kind": "file", "id": ids["a1"]})).json()["token"]
        d = (await c.get(f"/api/public/{tok}/list")).json()
        assert d["kind"] == "file" and [f["name"] for f in d["files"]] == ["a1.txt"] and d["folders"] == []
        assert (await c.get(f"/api/public/{tok}/list", params={"folder_id": a})).status_code == 404
        assert (await c.get(f"/api/public/{tok}/files/{ids['b1']}/download")).status_code == 404
        r = await c.get(f"/api/public/{tok}/files/{ids['a1']}/download", headers={"Range": "bytes=0-3"})
        assert r.status_code == 206 and r.content == b"noi "


async def test_encrypted_share_refused(make):
    async with make() as c:
        a, b, k, ids = await _setup(c)
        r = await c.post("/api/shares", json={"kind": "file", "id": ids["enc"]})
        assert r.status_code == 400


async def test_revoked_and_unknown_tokens_404(make):
    async with make() as c:
        a, b, k, ids = await _setup(c)
        tok = (await c.post("/api/shares", json={"kind": "folder", "id": a})).json()["token"]
        assert [s["token"] for s in (await c.get("/api/shares")).json()] == [tok]
        await c.delete(f"/api/shares/{tok}")
        assert (await c.get(f"/api/public/{tok}/list")).status_code == 404
        assert (await c.get("/api/public/khong-co/list")).status_code == 404


async def test_share_page_served(make):
    async with make() as c:
        r = await c.get("/s/bat-ky")
        assert r.status_code == 200 and "share.js" in r.text


async def test_public_works_without_login_in_server_mode(make):
    sess = FakeSession(True)
    async with make(session=sess, remote_password="mat-khau-dai", remote_secret="s",
                    hosts=["drive.example.com"]) as c:
        # đăng nhập chủ tài khoản để tạo link
        r = await c.post("/api/auth/password", json={"password": "mat-khau-dai"})
        code = re.search(r"\b(\d{6})\b", sess.notes[-1]).group(1)
        await c.post("/api/auth/code", json={"challenge": r.json()["challenge"], "code": code})
        a, b, k, ids = await _setup(c)
        tok = (await c.post("/api/shares", json={"kind": "folder", "id": a})).json()["token"]
        c.cookies.clear()
        assert (await c.get("/api/list")).status_code == 401
        assert (await c.get("/api/shares")).status_code == 401
        assert (await c.get(f"/api/public/{tok}/list")).status_code == 200
        assert (await c.get(f"/api/public/{tok}/files/{ids['a1']}/download")).status_code == 200
        assert (await c.get(f"/s/{tok}")).status_code == 200


async def test_public_stream_inline_with_range_and_scope(make):
    async with make() as c:
        a, b, k, ids = await _setup(c)
        tok = (await c.post("/api/shares", json={"kind": "folder", "id": a})).json()["token"]
        r = await c.get(f"/api/public/{tok}/files/{ids['a1']}/stream", headers={"Range": "bytes=4-7"})
        assert r.status_code == 206 and r.content == b"dung"
        assert r.headers["content-disposition"].startswith("inline")
        assert r.headers["content-type"].startswith("text/plain")
        for fid in (ids["k"], ids["enc"]):
            assert (await c.get(f"/api/public/{tok}/files/{fid}/stream")).status_code == 404
