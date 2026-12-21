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
