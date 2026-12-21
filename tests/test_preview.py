"""Xem trước: đọc theo đoạn (cho video) và ảnh thu nhỏ."""
import io

import pytest
from PIL import Image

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


async def _collect(agen):
    return b"".join([c async for c in agen])


def _jpeg(w=800, h=600, color=(200, 30, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG")
    return buf.getvalue()


async def _up(svc, tmp, data, name, password=None):
    p = tmp / ("src_" + name)
    p.write_bytes(data)
    return await svc.upload(p, None, name, password)


@pytest.mark.parametrize("start,end", [(0, 24), (0, 0), (3, 17), (9, 10), (10, 19), (24, 24), (12, 30)])
async def test_read_range_across_parts(env, start, end):
    cat, be, svc, tmp = env
    data = bytes(range(25))
    f = await _up(svc, tmp, data, "v.mp4")
    got = await _collect(svc.read_range(f.id, start, end))
    assert got == data[start:min(end, 24) + 1]


async def test_read_range_rejects_encrypted(env):
    cat, be, svc, tmp = env
    f = await _up(svc, tmp, b"x" * 5, "v.mp4", password="pw")
    with pytest.raises(ValueError):
        await _collect(svc.read_range(f.id, 0, 4))


async def test_thumbnail_from_image_upload(env, monkeypatch):
    cat, be, svc, tmp = env
    monkeypatch.setattr(chunking, "PART_SIZE", 1_000_000)
    f = await _up(svc, tmp, _jpeg(), "ảnh.jpg")
    thumb = await svc.thumbnail(f.id)
    img = Image.open(io.BytesIO(thumb))
    assert img.format == "JPEG" and max(img.size) <= 320
    # lần hai lấy từ cache, không tải lại từ Telegram
    be.downloads = 0
    be.range_reads = 0
    assert await svc.thumbnail(f.id) == thumb
    assert be.range_reads == 0


async def test_thumbnail_from_telegram_thumb(env):
    cat, be, svc, tmp = env
    be.add_external(b"not really a video", "clip.mp4", thumb=_jpeg(90, 160))
    await svc.sync_from_channel()
    f = cat.search("clip")[0]
    img = Image.open(io.BytesIO(await svc.thumbnail(f.id)))
    assert img.size == (90, 160)


async def test_no_thumbnail_for_encrypted_or_unknown(env):
    cat, be, svc, tmp = env
    enc = await _up(svc, tmp, _jpeg(), "secret.jpg", password="pw")
    doc = await _up(svc, tmp, b"hello", "a.bin")
    assert await svc.thumbnail(enc.id) is None
    assert await svc.thumbnail(doc.id) is None


async def test_broken_image_gives_no_thumbnail(env):
    cat, be, svc, tmp = env
    f = await _up(svc, tmp, b"not a jpeg", "bad.jpg")
    assert await svc.thumbnail(f.id) is None


async def test_thumbnail_cache_removed_on_delete(env, monkeypatch):
    cat, be, svc, tmp = env
    monkeypatch.setattr(chunking, "PART_SIZE", 1_000_000)
    f = await _up(svc, tmp, _jpeg(), "a.jpg")
    await svc.thumbnail(f.id)
    assert list(svc.thumb_dir.iterdir())
    await svc.delete_file(f.id)
    assert list(svc.thumb_dir.iterdir()) == []
