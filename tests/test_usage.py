from tests.test_api import _upload, make_client  # noqa: F401


async def test_usage_counts_shared_copies_once(make_client):
    async with make_client() as c:
        u = (await c.get("/api/usage")).json()
        assert u["used"] == 0 and u["files"] == 0 and u["quota"] is None and u["percent"] is None
        job = await _upload(c, b"x" * 25)
        assert job["state"] == "done"
        fid = (await c.get("/api/list")).json()["files"][0]["id"]
        r = await c.post("/api/batch/copy", json={"files": [fid], "folders": [], "dest": None})
        assert r.status_code == 200, r.text
        u = (await c.get("/api/usage")).json()
        assert u["files"] == 2 and u["logical"] == 50
        assert u["used"] == 25  # bản sao dùng chung dữ liệu trên Telegram
        assert u["disk_free"] > 0


async def test_quota(make_client, monkeypatch):
    monkeypatch.setenv("TGDRIVE_QUOTA_GB", "1")
    async with make_client() as c:
        await _upload(c, b"y" * 30)
        u = (await c.get("/api/usage")).json()
        assert u["quota"] == 1024 ** 3 and u["remaining"] == 1024 ** 3 - 30
        u = (await c.put("/api/usage/quota", json={"gb": 2})).json()
        assert u["quota"] == 2 * 1024 ** 3 and u["percent"] == 0.0
        u = (await c.put("/api/usage/quota", json={"gb": 0})).json()
        assert u["quota"] is None  # 0 trong app ghi đè biến môi trường = không giới hạn
        assert (await c.put("/api/usage/quota", json={"gb": -1})).status_code == 400


async def test_quota_from_env_file(make_client, monkeypatch, tmp_path):
    monkeypatch.delenv("TGDRIVE_QUOTA_GB", raising=False)
    async with make_client() as c:
        (tmp_path / ".env").write_text("TG_API_ID=1\nTG_API_HASH=x\nTGDRIVE_QUOTA_GB=5\n")
        assert (await c.get("/api/usage")).json()["quota"] == 5 * 1024 ** 3
