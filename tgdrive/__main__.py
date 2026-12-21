"""Chạy: python -m tgdrive  (thêm TGDRIVE_FAKE=1 để thử giao diện với Telegram giả).

python -m tgdrive new-session : đăng nhập Telegram trong cửa sổ lệnh và in ra chuỗi phiên
                                (TG_SESSION) để dán vào máy chủ như Render.
"""
from __future__ import annotations

import logging
import os
import socket
import sys
import threading
import webbrowser

import uvicorn

from . import config
from .app import create_app

# Trên máy chủ (Render…): TGDRIVE_HOST=0.0.0.0, cổng lấy từ biến PORT mà Render cấp.
HOST = os.environ.get("TGDRIVE_HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT") or os.environ.get("TGDRIVE_PORT", "8765"))
LOCAL = HOST in ("127.0.0.1", "localhost")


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


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if sys.argv[1:2] == ["new-session"]:
        return new_session()
    # Kiểm tra trước khi khởi tạo: bản thứ hai không được đụng vào data/tmp của bản đang chạy.
    if LOCAL and port_in_use(HOST, PORT):
        print(f"TGDrive đang chạy sẵn ở http://{HOST}:{PORT} (có thể là bản cũ ở một cửa sổ Terminal khác).\n"
              "Hãy tắt bản đó (Ctrl+C trong cửa sổ của nó) rồi chạy lại.", file=sys.stderr)
        sys.exit(1)
    if os.environ.get("TGDRIVE_FAKE") == "1":
        from .fake_backend import FakeSession
        data = config.DATA_DIR / "fake"
        data.mkdir(parents=True, exist_ok=True)
        env = data / "fake.env"
        env.write_text("TG_API_ID=1\nTG_API_HASH=fake\n", encoding="utf-8")
        # chế độ máy chủ giả (có TGDRIVE_PASSWORD): coi như Telegram đã đăng nhập sẵn
        session = FakeSession(authorized=bool(os.environ.get("TGDRIVE_PASSWORD")), needs_password=True)
        app = create_app(data_dir=data, env_file=env, session_factory=lambda *a: session)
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
