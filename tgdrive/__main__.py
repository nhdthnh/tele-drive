"""Chạy: python -m tgdrive  (thêm TGDRIVE_FAKE=1 để thử giao diện với Telegram giả)."""
from __future__ import annotations

import logging
import os
import threading
import webbrowser

import uvicorn

from . import config
from .app import create_app

HOST, PORT = "127.0.0.1", int(os.environ.get("TGDRIVE_PORT", "8765"))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if os.environ.get("TGDRIVE_FAKE") == "1":
        from .fake_backend import FakeSession
        data = config.DATA_DIR / "fake"
        data.mkdir(parents=True, exist_ok=True)
        env = data / "fake.env"
        env.write_text("TG_API_ID=1\nTG_API_HASH=fake\n", encoding="utf-8")
        session = FakeSession(authorized=False, needs_password=True)
        app = create_app(data_dir=data, env_file=env, session_factory=lambda *a: session)
    else:
        app = create_app()
    if os.environ.get("TGDRIVE_NO_BROWSER") != "1":
        threading.Timer(1.5, lambda: webbrowser.open(f"http://{HOST}:{PORT}/")).start()
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
