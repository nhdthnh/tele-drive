import socket

from tgdrive.__main__ import port_in_use


def test_port_in_use_detects_listener():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    port = s.getsockname()[1]
    try:
        assert port_in_use("127.0.0.1", port) is True
    finally:
        s.close()
    assert port_in_use("127.0.0.1", port) is False


from tgdrive.__main__ import server_problem, server_settings  # noqa: E402


def test_local_defaults():
    assert server_settings({}) == ("127.0.0.1", 8765, True)


def test_render_detected_binds_all_interfaces():
    assert server_settings({"RENDER": "true", "PORT": "10000"}) == ("0.0.0.0", 10000, False)


def test_explicit_host_wins():
    assert server_settings({"TGDRIVE_HOST": "0.0.0.0"})[0] == "0.0.0.0"


def test_public_server_without_password_refused():
    env = {"RENDER": "true", "PORT": "10000"}
    msg = server_problem(env, local=False)
    assert msg and "TGDRIVE_PASSWORD" in msg
    full = {**env, "TGDRIVE_PASSWORD": "mat-khau-dai", "TGDRIVE_SECRET": "x" * 40, "TG_API_ID": "1",
            "TG_API_HASH": "h", "TG_SESSION": "s"}
    assert server_problem(full, local=False) is None
    missing = dict(full)
    del missing["TG_SESSION"]
    assert "TG_SESSION" in server_problem(missing, local=False)
    assert server_problem({}, local=True) is None
