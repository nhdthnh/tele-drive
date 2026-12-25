
import pytest

from tgdrive import config, lan
from tgdrive.__main__ import server_settings


def _logged_in(tmp_path):
    (tmp_path / ".env").write_text("TG_API_ID=1\nTG_API_HASH=x\n")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "tgdrive.session").write_text("s")


def test_prepare_requires_local_login(tmp_path):
    env, problem = lan.prepare(tmp_path / ".env", tmp_path / "data", lambda: "x" * 12)
    assert env == {} and "đăng nhập" in problem.lower()


def test_prepare_asks_once_and_saves(tmp_path):
    _logged_in(tmp_path)
    asked = []
    env, problem = lan.prepare(tmp_path / ".env", tmp_path / "data", lambda: asked.append(1) or "mat-khau-dai-12")
    assert problem is None and env["TGDRIVE_PASSWORD"] == "mat-khau-dai-12" and len(env["TGDRIVE_SECRET"]) >= 32
    saved = config.read_env(tmp_path / ".env")
    assert saved["TG_API_HASH"] == "x"  # giữ nguyên khoá cũ
    assert saved["TGDRIVE_SECRET"] == env["TGDRIVE_SECRET"]
    env2, _ = lan.prepare(tmp_path / ".env", tmp_path / "data", lambda: pytest.fail("không được hỏi lại"))
    assert env2 == env and asked == [1]


def test_prepare_rejects_short_password(tmp_path):
    _logged_in(tmp_path)
    env, problem = lan.prepare(tmp_path / ".env", tmp_path / "data", lambda: "ngan")
    assert env == {} and "10" in problem
    assert "TGDRIVE_PASSWORD" not in config.read_env(tmp_path / ".env")


def test_allowed_hosts():
    hosts = lan.allowed_hosts(["192.168.1.5", "100.64.0.7"], "MyPC")
    assert {"192.168.1.5", "100.64.0.7", "mypc", "mypc.local", "*.ts.net"} == set(hosts)


def test_local_addresses_excludes_loopback():
    assert all(not ip.startswith("127.") for ip in lan.local_addresses())


def test_plain_run_stays_local():
    assert server_settings({}) == ("127.0.0.1", 8765, True)
