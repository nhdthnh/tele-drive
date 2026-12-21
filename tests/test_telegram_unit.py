import pytest
from telethon.errors import FloodWaitError

from tgdrive import telegram
from tgdrive.telegram import FileSlice, retry


def test_file_slice_reads_only_range(tmp_path):
    p = tmp_path / "f"
    p.write_bytes(b"0123456789")
    with FileSlice(p, 3, 4, "x.bin") as s:
        assert s.size == 4 and s.name == "x.bin"
        assert s.read(2) == b"34"
        assert s.read() == b"56"
        assert s.read(5) == b""
        s.seek(0)
        assert s.tell() == 0
        assert s.read(10) == b"3456"
        s.seek(1)
        assert s.read(-1) == b"456"


async def test_retry_waits_on_flood(monkeypatch):
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr(telegram.asyncio, "sleep", fake_sleep)
    calls = 0

    async def op():
        nonlocal calls
        calls += 1
        if calls < 3:
            raise FloodWaitError(request=None, capture=7)
        return "ok"

    assert await retry(op) == "ok"
    assert slept == [8, 8]


async def test_retry_gives_up(monkeypatch):
    async def fake_sleep(s):
        pass

    monkeypatch.setattr(telegram.asyncio, "sleep", fake_sleep)

    async def op():
        raise FloodWaitError(request=None, capture=1)

    with pytest.raises(FloodWaitError):
        await retry(op)


# ---- luồng đăng nhập ----
from telethon.errors import (PasswordHashInvalidError, PhoneCodeInvalidError,
                             SendCodeUnavailableError, SessionPasswordNeededError)

from tgdrive.telegram import LoginError, TelegramSession


class FakeClient:
    def __init__(self):
        self.sent = []
        self.sign_in_error = None
        self.authorized = False

    def is_connected(self):
        return True

    async def is_user_authorized(self):
        return self.authorized

    async def send_code_request(self, phone):
        self.sent.append(phone)
        if len(self.sent) > 1:
            raise SendCodeUnavailableError(request=None)

    async def sign_in(self, phone=None, code=None, password=None):
        if self.sign_in_error:
            err, self.sign_in_error = self.sign_in_error, None
            raise err
        self.authorized = True


def _session():
    client = FakeClient()
    return TelegramSession(1, "x", None, client=client), client


async def test_send_code_twice_does_not_resend():
    s, c = _session()
    assert s.login_stage() == "phone"
    await s.send_code("+84 123")
    await s.send_code("+84 123")
    assert c.sent == ["+84 123"]
    assert s.login_stage() == "code"


async def test_force_resend_maps_error_to_vietnamese():
    s, c = _session()
    await s.send_code("+84123")
    with pytest.raises(LoginError, match="Đã gửi mã"):
        await s.send_code("+84123", force=True)


async def test_password_stage_survives_wrong_password():
    s, c = _session()
    await s.send_code("+84123")
    c.sign_in_error = SessionPasswordNeededError(request=None)
    assert await s.sign_in_code("12345") == "password_needed"
    assert s.login_stage() == "password"
    c.sign_in_error = PasswordHashInvalidError(request=None)
    with pytest.raises(LoginError, match="Mật khẩu 2 lớp không đúng"):
        await s.sign_in_password("sai")
    assert s.login_stage() == "password"
    await s.sign_in_password("dung")
    assert s.login_stage() == "done"


async def test_wrong_code_message():
    s, c = _session()
    await s.send_code("+84123")
    c.sign_in_error = PhoneCodeInvalidError(request=None)
    with pytest.raises(LoginError, match="Mã không đúng"):
        await s.sign_in_code("1")
    assert s.login_stage() == "code"


async def test_password_flood_message():
    from telethon.errors import PhonePasswordFloodError
    s, c = _session()
    c.send_code_request = None

    async def boom(phone):
        raise PhonePasswordFloodError(request=None)
    c.send_code_request = boom
    with pytest.raises(LoginError, match="tạm khoá đăng nhập"):
        await s.send_code("+84123")
