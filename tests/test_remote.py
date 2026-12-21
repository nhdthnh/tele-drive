"""Chế độ máy chủ (Render): đăng nhập trang web bằng mật khẩu + mã gửi vào Saved Messages Telegram."""
import re

import httpx
import pytest

from tgdrive import chunking
from tgdrive.app import create_app
from tgdrive.fake_backend import FakeSession
from tgdrive.remote import AuthError, RemoteAuth

H = {"X-TGDrive": "1"}


# ---------- RemoteAuth ----------
class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _auth(clock=None):
    sent = []

    async def notify(text):
        sent.append(text)
    a = RemoteAuth("mat-khau-dai", b"s" * 32, notify, clock=clock or Clock())
    return a, sent


def _code(sent):
    return re.search(r"\b(\d{6})\b", sent[-1]).group(1)


async def test_full_login_gives_valid_token():
    a, sent = _auth()
    cid = await a.start("mat-khau-dai", "1.2.3.4")
    token = await a.verify(cid, _code(sent), "1.2.3.4")
    assert a.check(token)
    assert not a.check(token + "x")
    assert not a.check("rác")
    assert "Đăng nhập" in sent[-1]  # báo đăng nhập mới


async def test_wrong_password_sends_nothing():
    a, sent = _auth()
    with pytest.raises(AuthError):
        await a.start("sai", "1.2.3.4")
    assert sent == []


async def test_password_lockout_per_ip():
    a, sent = _auth()
    for _ in range(5):
        with pytest.raises(AuthError):
            await a.start("sai", "9.9.9.9")
    with pytest.raises(AuthError, match="thử lại sau"):
        await a.start("mat-khau-dai", "9.9.9.9")  # đúng cũng bị chặn khi đang khoá
    await a.start("mat-khau-dai", "1.1.1.1")  # IP khác vẫn được


async def test_lockout_expires():
    clock = Clock()
    a, sent = _auth(clock)
    for _ in range(5):
        with pytest.raises(AuthError):
            await a.start("sai", "9.9.9.9")
    clock.t += 16 * 60
    await a.start("mat-khau-dai", "9.9.9.9")


async def test_code_wrong_attempts_burn_challenge():
    a, sent = _auth()
    cid = await a.start("mat-khau-dai", "1.2.3.4")
    good = _code(sent)
    for _ in range(5):
        with pytest.raises(AuthError):
            await a.verify(cid, "000000" if good != "000000" else "111111", "1.2.3.4")
    with pytest.raises(AuthError):
        await a.verify(cid, good, "1.2.3.4")


async def test_code_expires_and_is_single_use():
    clock = Clock()
    a, sent = _auth(clock)
    cid = await a.start("mat-khau-dai", "1.2.3.4")
    code = _code(sent)
    clock.t += 6 * 60
    with pytest.raises(AuthError):
        await a.verify(cid, code, "1.2.3.4")
    cid = await a.start("mat-khau-dai", "1.2.3.4")
    code = _code(sent)
    await a.verify(cid, code, "1.2.3.4")
    with pytest.raises(AuthError):
        await a.verify(cid, code, "1.2.3.4")


async def test_token_expires_and_survives_restart():
    clock = Clock()
    a, sent = _auth(clock)
    cid = await a.start("mat-khau-dai", "1.2.3.4")
    token = await a.verify(cid, _code(sent), "1.2.3.4")
    b, _ = _auth(clock)  # khởi động lại: cùng bí mật -> phiên vẫn còn
    assert b.check(token)
    clock.t += 31 * 24 * 3600
    assert not b.check(token)


async def test_token_invalid_after_password_change():
    a, sent = _auth()
    cid = await a.start("mat-khau-dai", "1.2.3.4")
    token = await a.verify(cid, _code(sent), "1.2.3.4")
    c = RemoteAuth("mat-khau-moi", b"s" * 32, sent.append)
    assert not c.check(token)


def test_short_password_rejected():
    with pytest.raises(ValueError):
        RemoteAuth("ngan", b"s" * 32, None)


# ---------- tích hợp vào app ----------
@pytest.fixture
def remote_client(tmp_path, monkeypatch):
    monkeypatch.setattr(chunking, "PART_SIZE", 10)
    sess = FakeSession(True)
    (tmp_path / ".env").write_text("TG_API_ID=1\nTG_API_HASH=x\n")
    app = create_app(data_dir=tmp_path / "data", env_file=tmp_path / ".env",
                     session_factory=lambda *a: sess, backup_delay=0.05, sync_interval=0,
                     remote_password="mat-khau-dai", remote_secret="bi-mat", hosts=["drive.example.com"])
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://drive.example.com",
                          headers=H)
    c.sess = sess
    return c


async def _login(c):
    r = await c.post("/api/auth/password", json={"password": "mat-khau-dai"})
    assert r.status_code == 200, r.text
    code = re.search(r"\b(\d{6})\b", c.sess.notes[-1]).group(1)
    r = await c.post("/api/auth/code", json={"challenge": r.json()["challenge"], "code": code})
    assert r.status_code == 200, r.text
    return r


async def test_remote_api_requires_login(remote_client):
    async with remote_client as c:
        assert (await c.get("/api/auth/status")).json() == {"remote": True, "logged_in": False}
        assert (await c.get("/api/list")).status_code == 401
        assert (await c.get("/api/status")).status_code == 401
        assert (await c.get("/api/files/1/stream")).status_code == 401
        assert (await c.get("/")).status_code == 200  # trang giao diện vẫn tải được


async def test_remote_login_flow_and_cookie(remote_client):
    async with remote_client as c:
        r = await _login(c)
        cookie = r.headers["set-cookie"].lower()
        assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
        assert (await c.get("/api/auth/status")).json() == {"remote": True, "logged_in": True}
        assert (await c.get("/api/list")).status_code == 200
        await c.post("/api/auth/logout")
        assert (await c.get("/api/list")).status_code == 401


async def test_remote_telegram_login_endpoints_disabled(remote_client):
    async with remote_client as c:
        await _login(c)
        assert (await c.post("/api/config", json={"api_id": 1, "api_hash": "x"})).status_code == 403
        assert (await c.post("/api/login/send-code", json={"phone": "+1"})).status_code == 403


async def test_remote_wrong_password_401(remote_client):
    async with remote_client as c:
        r = await c.post("/api/auth/password", json={"password": "sai"})
        assert r.status_code == 401
        assert c.sess.notes == []


async def test_remote_unknown_host_rejected(remote_client):
    async with remote_client as c:
        r = await c.get("/api/auth/status", headers={"host": "evil.example.net"})
        assert r.status_code == 400


async def test_local_mode_has_no_auth(tmp_path):
    (tmp_path / ".env").write_text("TG_API_ID=1\nTG_API_HASH=x\n")
    app = create_app(data_dir=tmp_path / "data", env_file=tmp_path / ".env",
                     session_factory=lambda *a: FakeSession(True), backup_delay=0.05, sync_interval=0)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765",
                                 headers=H) as c:
        assert (await c.get("/api/auth/status")).json() == {"remote": False, "logged_in": True}
        assert (await c.get("/api/list")).status_code == 200
