"""Chạy: python -m tgdrive  (thêm TGDRIVE_FAKE=1 để thử giao diện với Telegram giả).

python -m tgdrive new-session : đăng nhập Telegram trong cửa sổ lệnh và in ra chuỗi phiên
                                (TG_SESSION) để dán vào máy chủ như Render.
python -m tgdrive serve-lan   : chạy trên máy nhà, mở cho điện thoại / laptop của bạn qua Tailscale
                                hoặc mạng LAN (bắt buộc mật khẩu + mã gửi vào Telegram).
"""
from __future__ import annotations

import logging
import os
import socket
import sys
import threading
import time
import webbrowser

import uvicorn

from . import config
from .app import create_app

REQUIRED_ON_SERVER = ("TGDRIVE_PASSWORD", "TGDRIVE_SECRET", "TG_API_ID", "TG_API_HASH", "TG_SESSION")


def server_settings(env) -> tuple[str, int, bool]:
    """(host, port, chạy trên máy cá nhân?). Trên Render (có biến RENDER) tự mở 0.0.0.0 và cổng PORT."""
    host = env.get("TGDRIVE_HOST") or ("0.0.0.0" if env.get("RENDER") else "127.0.0.1")
    port = int(env.get("PORT") or env.get("TGDRIVE_PORT") or 8765)
    return host, port, host in ("127.0.0.1", "localhost")


def server_problem(env, local: bool) -> str | None:
    """Mở ra Internet mà thiếu mật khẩu = ai cũng vào được Telegram của bạn: không cho chạy."""
    if local:
        return None
    missing = [k for k in REQUIRED_ON_SERVER if not env.get(k, "").strip()]
    if missing:
        return ("Chạy trên máy chủ nhưng thiếu biến môi trường: " + ", ".join(missing) +
                ". Thêm chúng ở mục Environment trên Render rồi deploy lại.")
    return None


HOST, PORT, LOCAL = server_settings(os.environ)


def new_session() -> None:
    """Tạo một phiên Telegram MỚI, riêng cho máy chủ. Không dùng chung phiên với app trên máy
    bạn: Telegram huỷ phiên nếu cùng một phiên chạy đồng thời từ hai địa chỉ IP."""
    import asyncio
    from getpass import getpass

    from telethon import TelegramClient
    from telethon.sessions import StringSession

    api = config.load_api()
    if api is None:
        api_id = int(input("api_id: ").strip())
        api_hash = input("api_hash: ").strip()
    else:
        api_id, api_hash = api

    async def run() -> str:
        client = TelegramClient(StringSession(), api_id, api_hash)
        await client.start(phone=lambda: input("Số điện thoại (kèm mã quốc gia, ví dụ +84…): ").strip(),
                           code_callback=lambda: input("Mã Telegram vừa gửi vào ứng dụng Telegram: ").strip(),
                           password=lambda: getpass("Mật khẩu 2 lớp (gõ không hiện chữ): "))
        s = StringSession.save(client.session)
        await client.disconnect()
        return s

    s = asyncio.run(run())
    print("\nChuỗi phiên TG_SESSION (GIỮ BÍ MẬT: ai có chuỗi này là vào được Telegram của bạn):\n")
    print(s)
    print("\nDán chuỗi trên vào biến môi trường TG_SESSION trên Render. Muốn thu hồi: Telegram → Cài đặt"
          " → Thiết bị → kết thúc phiên tương ứng.")


def port_in_use(host: str, port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def fake_app(authorized: bool, hosts: list[str] | None = None):
    """App với Telegram giả (chỉ để thử giao diện): dữ liệu file nằm trong bộ nhớ, danh mục ở data/fake."""
    from .fake_backend import FakeSession
    data = config.DATA_DIR / "fake"
    data.mkdir(parents=True, exist_ok=True)
    env = data / "fake.env"
    env.write_text("TG_API_ID=1\nTG_API_HASH=fake\n", encoding="utf-8")
    session = FakeSession(authorized=authorized, needs_password=True)
    # kênh giả nằm trong bộ nhớ: đánh số tin nhắn theo thời gian để không trùng với số mà danh mục
    # trên đĩa còn nhớ từ lần chạy trước (Telegram thật không bao giờ dùng lại số tin nhắn)
    session.backend._next = int(time.time() * 1000) % 2_000_000_000
    return create_app(data_dir=data, env_file=env, session_factory=lambda *a: session, hosts=hosts)


FAKE_LAN_PASSWORD = "tgdrive-test"


def serve_lan() -> None:
    import secrets
    from getpass import getpass

    from . import lan

    fake = os.environ.get("TGDRIVE_FAKE") == "1"

    def ask() -> str:
        print("Đặt mật khẩu đăng nhập trang web khi mở từ thiết bị khác (ít nhất 10 ký tự,"
              " đừng dùng lại mật khẩu khác). Mật khẩu được lưu trong file .env trên máy này.")
        p1 = getpass("Mật khẩu (gõ không hiện chữ): ")
        if getpass("Nhập lại: ") != p1:
            print("Hai mật khẩu không khớp.", file=sys.stderr)
            return ""
        return p1

    if fake:  # thử giao diện: mật khẩu cố định, không đụng tới .env thật
        env = {"TGDRIVE_PASSWORD": os.environ.get("TGDRIVE_PASSWORD") or FAKE_LAN_PASSWORD,
               "TGDRIVE_SECRET": secrets.token_urlsafe(32)}
        problem = None
    else:
        env, problem = lan.prepare(config.ENV_FILE, config.DATA_DIR, ask)
    if problem:
        print(problem, file=sys.stderr, flush=True)
        sys.exit(1)
    os.environ.update(env)
    addrs = lan.local_addresses()
    extra = [h.strip() for h in os.environ.get("TGDRIVE_HOSTS", "").split(",") if h.strip()]
    host, port = os.environ.get("TGDRIVE_HOST") or "0.0.0.0", int(os.environ.get("TGDRIVE_PORT") or 8765)
    if port_in_use("127.0.0.1", port):
        print(f"Cổng {port} đang bận (app đang chạy ở cửa sổ khác?). Tắt bản đó rồi chạy lại.", file=sys.stderr)
        sys.exit(1)
    if fake:
        app = fake_app(authorized=True, hosts=lan.allowed_hosts(addrs) + extra)
        print("*** CHẾ ĐỘ GIẢ (thử giao diện): không kết nối Telegram, file chỉ nằm trong bộ nhớ ***")
    else:
        app = create_app(hosts=lan.allowed_hosts(addrs) + extra,
                         backup_delay=float(os.environ.get("TGDRIVE_BACKUP_DELAY", "30")))
    print("TGDrive đang mở cho thiết bị khác. Vào một trong các địa chỉ sau:", flush=True)
    for ip in addrs:
        note = "  (Tailscale)" if ip.startswith("100.") else ""
        print(f"  http://{ip}:{port}{note}")
    print(f"  http://127.0.0.1:{port}  (ngay trên máy này)")
    if fake:
        print(f"Đăng nhập bằng mật khẩu: {env['TGDRIVE_PASSWORD']}  — mã 6 số được in ngay trong cửa sổ này"
              " (dòng [Saved Messages giả]). Ctrl+C để tắt.", flush=True)
    else:
        print("Đăng nhập bằng mật khẩu vừa đặt + mã 6 số gửi vào Tin nhắn đã lưu (Telegram). Ctrl+C để tắt.",
              flush=True)
    # Không có proxy phía trước: không tin X-Forwarded-For, IP thật dùng cho giới hạn đoán mật khẩu.
    uvicorn.run(app, host=host, port=port, log_level="warning", proxy_headers=False)


def _utf8_console() -> None:
    # Windows dùng cp1252 khi đầu ra bị chuyển hướng (Task Scheduler, file log…): in tiếng Việt sẽ lỗi.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass


def main() -> None:
    _utf8_console()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if sys.argv[1:2] == ["new-session"]:
        return new_session()
    if sys.argv[1:2] == ["serve-lan"]:
        return serve_lan()
    # Kiểm tra trước khi khởi tạo: bản thứ hai không được đụng vào data/tmp của bản đang chạy.
    problem = None if os.environ.get("TGDRIVE_FAKE") == "1" else server_problem(os.environ, LOCAL)
    if problem:
        print(problem, file=sys.stderr, flush=True)
        sys.exit(1)
    if LOCAL and port_in_use(HOST, PORT):
        print(f"TGDrive đang chạy sẵn ở http://{HOST}:{PORT} (có thể là bản cũ ở một cửa sổ Terminal khác).\n"
              "Hãy tắt bản đó (Ctrl+C trong cửa sổ của nó) rồi chạy lại.", file=sys.stderr)
        sys.exit(1)
    if os.environ.get("TGDRIVE_FAKE") == "1":
        # chế độ máy chủ giả (có TGDRIVE_PASSWORD): coi như Telegram đã đăng nhập sẵn
        app = fake_app(authorized=bool(os.environ.get("TGDRIVE_PASSWORD")))
    else:
        app = create_app(backup_delay=float(os.environ.get("TGDRIVE_BACKUP_DELAY", "30")))
    if LOCAL and os.environ.get("TGDRIVE_NO_BROWSER") != "1":
        threading.Timer(1.5, lambda: webbrowser.open(f"http://{HOST}:{PORT}/")).start()
    if not LOCAL:
        print(f"TGDrive đang chạy ở cổng {PORT}", flush=True)
    # Sau proxy của Render: tin header X-Forwarded-* để biết IP thật và https.
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning",
                proxy_headers=not LOCAL, forwarded_allow_ips="*" if not LOCAL else None)


if __name__ == "__main__":
    main()
