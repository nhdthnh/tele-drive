import httpx
import pytest

from tests.test_api import H, _upload, make_client  # noqa: F401
from tgdrive import chunking, config
from tgdrive.app import create_app
from tgdrive.fake_backend import FakeSession

NEW_HASH = "0123456789abcdef0123456789abcdef"


async def test_get_config_never_returns_hash(make_client, monkeypatch):
    monkeypatch.delenv("TG_API_ID", raising=False)
    monkeypatch.delenv("TG_API_HASH", raising=False)
    async with make_client() as c:
        r = (await c.get("/api/config")).json()
        assert r == {"source": "file", "api_id": 1, "api_hash_hint": "…x"}


async def test_setup_endpoint_refuses_when_logged_in(make_client, monkeypatch):
    monkeypatch.delenv("TG_API_ID", raising=False)
    monkeypatch.delenv("TG_API_HASH", raising=False)
    async with make_client() as c:
        r = await c.post("/api/config", json={"api_id": 5, "api_hash": NEW_HASH})
        assert r.status_code == 409


async def test_change_logs_out_and_keeps_files(monkeypatch, tmp_path):
    monkeypatch.delenv("TG_API_ID", raising=False)
    monkeypatch.delenv("TG_API_HASH", raising=False)
    monkeypatch.setattr(chunking, "PART_SIZE", 10)
    session = FakeSession(True)  # một tài khoản: đăng xuất là phải đăng nhập lại
    (tmp_path / ".env").write_text("TG_API_ID=1\nTG_API_HASH=x\n")
    app = create_app(data_dir=tmp_path / "data", env_file=tmp_path / ".env",
                     session_factory=lambda *a: session, backup_delay=0.05, sync_interval=0)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://127.0.0.1:8765", headers=H) as c:
        await _upload(c, b"hello", name="a.txt")
        (tmp_path / "data" / "tgdrive.session").write_text("old")
        bad = await c.post("/api/config/change", json={"api_id": 5, "api_hash": NEW_HASH})
        assert bad.status_code == 400  # thiếu xác nhận
        bad = await c.post("/api/config/change", json={"api_id": 5, "api_hash": "short", "confirm": True})
        assert bad.status_code == 400
        r = await c.post("/api/config/change", json={"api_id": 5, "api_hash": NEW_HASH.upper(), "confirm": True})
        assert r.status_code == 200, r.text
        assert not (tmp_path / "data" / "tgdrive.session").exists()
        assert config.load_api(tmp_path / ".env") == (5, NEW_HASH)
        assert (await c.get("/api/status")).json()["authorized"] is False
        assert (await c.get("/api/list")).status_code == 401
        # đăng nhập lại: danh mục cũ vẫn còn
        await c.post("/api/login/send-code", json={"phone": "+1"})
        assert (await c.post("/api/login/code", json={"code": "12345"})).json()["result"] == "ok"
        names = [f["name"] for f in (await c.get("/api/list")).json()["files"]]
        assert names == ["a.txt"]


async def test_change_refused_when_keys_come_from_os_env(make_client, monkeypatch):
    monkeypatch.setenv("TG_API_ID", "1")
    monkeypatch.setenv("TG_API_HASH", "x")
    async with make_client() as c:
        r = await c.post("/api/config/change", json={"api_id": 5, "api_hash": NEW_HASH, "confirm": True})
        assert r.status_code == 409
        assert (await c.get("/api/config")).json()["source"] == "env"


@pytest.mark.parametrize("api_id,api_hash", [(0, NEW_HASH), (5, "g" * 32), (5, NEW_HASH + "0")])
def test_validate_api_rejects(api_id, api_hash):
    with pytest.raises(ValueError):
        config.validate_api(api_id, api_hash)
