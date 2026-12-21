import asyncio
import os
from urllib.parse import unquote

import httpx
import pytest

from tgdrive import chunking
from tgdrive.app import create_app
from tgdrive.fake_backend import FakeSession

H = {"X-TGDrive": "1"}


@pytest.fixture
def make_client(tmp_path, monkeypatch):
    monkeypatch.setattr(chunking, "PART_SIZE", 10)

    def _make(authorized=True):
        app = create_app(data_dir=tmp_path / "data", env_file=tmp_path / ".env",
                         session_factory=lambda *a: FakeSession(authorized), backup_delay=0.05,
                         sync_interval=0)
        (tmp_path / ".env").write_text("TG_API_ID=1\nTG_API_HASH=x\n")
        transport = httpx.ASGITransport(app=app)
        client = httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765", headers=H)
        client.app = app
        return client
    return _make


async def _wait_job(client, job_id):
    for _ in range(200):
        jobs = (await client.get("/api/jobs")).json()
        job = next(j for j in jobs if j["id"] == job_id)
        if job["state"] != "running":
            return job
        await asyncio.sleep(0.01)
    raise AssertionError("job did not finish")


async def _upload(client, data, name="a.bin", folder_id=None, password=None):
    form = {}
    if folder_id is not None:
        form["folder_id"] = str(folder_id)
    if password:
        form["password"] = password
    r = await client.post("/api/upload", files={"file": (name, data)}, data=form)
    assert r.status_code == 200, r.text
    return await _wait_job(client, r.json()["job_id"])


async def _download(client, file_id, password=None):
    r = await client.post(f"/api/files/{file_id}/prepare", json={"password": password})
    assert r.status_code == 200, r.text
    return await _wait_job(client, r.json()["job_id"])


async def test_status(make_client):
    async with make_client() as c:
        assert (await c.get("/api/status")).json() == {"configured": True, "authorized": True, "stage": "done"}


async def test_requires_login(make_client):
    async with make_client(authorized=False) as c:
        assert (await c.get("/api/list")).status_code == 401


async def test_mutations_require_custom_header(make_client):
    async with make_client() as c:
        r = await c.post("/api/folders", json={"name": "A"}, headers={"X-TGDrive": ""})
        assert r.status_code == 403


async def test_foreign_host_rejected(make_client):
    async with make_client() as c:
        r = await c.get("/api/status", headers={"Host": "evil.example"})
        assert r.status_code == 400


async def test_upload_list_download_vietnamese_name(make_client):
    data = os.urandom(25)
    async with make_client() as c:
        job = await _upload(c, data, name="Ảnh Tết.bin")
        assert job["state"] == "done"
        listing = (await c.get("/api/list")).json()
        assert [f["name"] for f in listing["files"]] == ["Ảnh Tết.bin"]
        fid = listing["files"][0]["id"]
        job = await _download(c, fid)
        assert job["state"] == "done"
        r = await c.get(f"/api/downloads/{job['token']}")
        assert r.status_code == 200
        assert r.content == data
        assert "Ảnh Tết.bin" in unquote(r.headers["content-disposition"])
        # token chỉ dùng một lần
        assert (await c.get(f"/api/downloads/{job['token']}")).status_code == 404


async def test_encrypted_wrong_password(make_client):
    async with make_client() as c:
        await _upload(c, b"secret" * 5, password="pw")
        fid = (await c.get("/api/list")).json()["files"][0]["id"]
        assert (await c.get("/api/list")).json()["files"][0]["encrypted"] is True
        job = await _download(c, fid, "sai")
        assert job["state"] == "error"
        assert job["error"] == "Sai mật khẩu"
        job = await _download(c, fid, "pw")
        assert job["state"] == "done"
        assert (await c.get(f"/api/downloads/{job['token']}")).content == b"secret" * 5


async def test_folders_and_cycle(make_client):
    async with make_client() as c:
        a = (await c.post("/api/folders", json={"name": "A", "parent_id": None})).json()
        b = (await c.post("/api/folders", json={"name": "B", "parent_id": a["id"]})).json()
        r = await c.patch(f"/api/folders/{a['id']}", json={"parent_id": b["id"]})
        assert r.status_code == 400
        assert "thư mục con" in r.json()["detail"]
        listing = (await c.get("/api/list", params={"folder_id": b["id"]})).json()
        assert [p["name"] for p in listing["path"]] == ["A", "B"]
        assert (await c.post("/api/folders", json={"name": "A", "parent_id": None})).status_code == 400
        all_folders = (await c.get("/api/folders/all")).json()
        assert sorted(f["path"] for f in all_folders) == ["A", "A/B"]
        assert (await c.delete(f"/api/folders/{a['id']}")).status_code == 200
        assert (await c.get("/api/list")).json()["folders"] == []


async def test_rename_move_delete_search(make_client):
    async with make_client() as c:
        a = (await c.post("/api/folders", json={"name": "A", "parent_id": None})).json()
        await _upload(c, b"x" * 3, name="cũ.txt")
        fid = (await c.get("/api/list")).json()["files"][0]["id"]
        r = await c.patch(f"/api/files/{fid}", json={"name": "mới.txt", "folder_id": a["id"]})
        assert r.status_code == 200
        assert [f["name"] for f in (await c.get("/api/search", params={"q": "MỚI"})).json()] == ["mới.txt"]
        assert (await c.delete(f"/api/files/{fid}")).status_code == 200
        assert (await c.get("/api/search", params={"q": "mới"})).json() == []
        assert (await c.delete("/api/files/9999")).status_code == 404


async def test_catalog_backed_up_after_change(make_client):
    async with make_client() as c:
        await c.post("/api/folders", json={"name": "A", "parent_id": None})
        rt = c.app.state.rt
        for _ in range(100):
            if rt.catalog.get_meta("backup_msg_id"):
                break
            await asyncio.sleep(0.02)
        assert rt.catalog.get_meta("backup_msg_id")


async def test_status_reports_login_stage(make_client):
    async with make_client(authorized=False) as c:
        assert (await c.get("/api/status")).json()["stage"] == "phone"
        await c.post("/api/login/send-code", json={"phone": "+84123"})
        assert (await c.get("/api/status")).json()["stage"] == "code"


async def test_sync_endpoint(make_client):
    async with make_client() as c:
        rt = c.app.state.rt
        await c.get("/api/list")
        rt.session.backend.add_external(b"hello", "tu-telegram.txt")
        r = await c.post("/api/sync")
        assert r.json() == {"imported": 1}
        assert [f["name"] for f in (await c.get("/api/search", params={"q": "tu-telegram"})).json()] == ["tu-telegram.txt"]


# ---- xem trước ----
async def _uploaded_id(c, data, name, password=None):
    await _upload(c, data, name=name, password=password)
    return next(f["id"] for f in (await c.get("/api/search", params={"q": name})).json())


async def test_stream_full_and_ranges(make_client):
    data = bytes(range(25))
    async with make_client() as c:
        fid = await _uploaded_id(c, data, "clip.mp4")
        r = await c.get(f"/api/files/{fid}/stream")
        assert r.status_code == 200 and r.content == data
        assert r.headers["content-type"] == "video/mp4"
        assert r.headers["accept-ranges"] == "bytes"
        assert r.headers["content-disposition"].startswith("inline")
        r = await c.get(f"/api/files/{fid}/stream", headers={"Range": "bytes=5-14"})
        assert r.status_code == 206 and r.content == data[5:15]
        assert r.headers["content-range"] == "bytes 5-14/25"
        assert r.headers["content-length"] == "10"
        r = await c.get(f"/api/files/{fid}/stream", headers={"Range": "bytes=20-"})
        assert r.content == data[20:]
        r = await c.get(f"/api/files/{fid}/stream", headers={"Range": "bytes=-3"})
        assert r.content == data[-3:]
        r = await c.get(f"/api/files/{fid}/stream", headers={"Range": "bytes=30-40"})
        assert r.status_code == 416


async def test_stream_mkv_served_as_webm(make_client):
    async with make_client() as c:
        fid = await _uploaded_id(c, b"m" * 5, "phim.mkv")
        r = await c.get(f"/api/files/{fid}/stream")
        assert r.headers["content-type"] == "video/webm"


async def test_stream_encrypted_refused(make_client):
    async with make_client() as c:
        fid = await _uploaded_id(c, b"e" * 5, "secret.mp4", password="pw")
        assert (await c.get(f"/api/files/{fid}/stream")).status_code == 400


async def test_thumb_endpoint(make_client):
    async with make_client() as c:
        fid = await _uploaded_id(c, b"no image", "a.bin")
        assert (await c.get(f"/api/files/{fid}/thumb")).status_code == 404


async def test_encrypted_inline_preview_token_reusable(make_client):
    async with make_client() as c:
        fid = await _uploaded_id(c, b"secret video", "s.mp4", password="pw")
        r = await c.post(f"/api/files/{fid}/prepare", json={"password": "pw", "inline": True})
        job = await _wait_job(c, r.json()["job_id"])
        url = f"/api/downloads/{job['token']}?inline=1"
        r1 = await c.get(url, headers={"Range": "bytes=0-5"})
        assert r1.status_code == 206 and r1.content == b"secret"
        assert r1.headers["content-type"] == "video/mp4"
        r2 = await c.get(url)
        assert r2.content == b"secret video"
        assert (await c.delete(f"/api/downloads/{job['token']}")).status_code == 200
        assert (await c.get(url)).status_code == 404


async def test_sync_after_moving_imported_file_no_duplicate(make_client):
    """Đồng bộ -> chuyển file sang thư mục khác (và đổi tên) -> đồng bộ lại: không bị nhân đôi."""
    async with make_client() as c:
        await c.get("/api/list")
        backend = c.app.state.rt.session.backend
        backend.add_external(b"video", "Video.mkv")
        assert (await c.post("/api/sync")).json() == {"imported": 1}
        fid = (await c.get("/api/search", params={"q": "Video"})).json()[0]["id"]
        other = (await c.post("/api/folders", json={"name": "Phim", "parent_id": None})).json()
        await c.patch(f"/api/files/{fid}", json={"folder_id": other["id"], "name": "Phim hay.mkv"})
        assert (await c.post("/api/sync")).json() == {"imported": 0}
        c.app.state.rt.catalog.set_meta("sync_last_id", "0")  # kể cả khi quét lại toàn bộ kênh
        assert (await c.post("/api/sync")).json() == {"imported": 0}
        assert (await c.get("/api/search", params={"q": "Video"})).json() == []
        assert [f["name"] for f in (await c.get("/api/search", params={"q": "mkv"})).json()] == ["Phim hay.mkv"]
