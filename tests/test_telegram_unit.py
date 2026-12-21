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
