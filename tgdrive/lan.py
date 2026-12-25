"""Chạy app trên máy nhà và dùng từ điện thoại / laptop khác qua Tailscale hoặc mạng LAN.

python -m tgdrive serve-lan

Khác với chạy trên máy chủ (Render):
- dùng luôn phiên Telegram đã đăng nhập trên máy (data/tgdrive.session), không cần TG_SESSION;
- mật khẩu web và khoá ký phiên được lưu trong .env (hỏi ở lần đầu, khoá ký tự sinh);
- không đứng sau proxy nên KHÔNG tin header X-Forwarded-For (không ai giả được IP để né giới hạn
  số lần đoán mật khẩu);
- chỉ nhận các tên máy / IP của chính máy này và tên Tailscale (*.ts.net).
"""
from __future__ import annotations

import secrets
import socket
from pathlib import Path
from typing import Callable

from . import config
from .remote import MIN_PASSWORD


def local_addresses() -> list[str]:
    """Các địa chỉ IPv4 của máy này (LAN, Tailscale 100.x…), không gồm 127.x."""
    found: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    for probe in ("192.168.1.1", "100.100.100.100"):  # chỉ để hệ điều hành chọn card mạng, không gửi gói tin
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((probe, 9))
                found.add(s.getsockname()[0])
        except OSError:
            pass
    return sorted(ip for ip in found if not ip.startswith("127.") and ip != "0.0.0.0")


def allowed_hosts(addresses: list[str], hostname: str | None = None) -> list[str]:
    name = (hostname or socket.gethostname()).lower()
    return sorted({*addresses, name, f"{name}.local", "*.ts.net"})


def prepare(env_file: Path, data_dir: Path,
            ask_password: Callable[[], str]) -> tuple[dict[str, str], str | None]:
    """Chuẩn bị biến môi trường cho serve-lan. Trả (biến cần đặt, lỗi nếu không chạy được)."""
    if config.load_api(env_file) is None or not (data_dir / "tgdrive.session").exists():
        return {}, ("Chưa đăng nhập Telegram trên máy này. Chạy  python -m tgdrive  một lần, đăng nhập xong"
                    " thì tắt (Ctrl+C) rồi chạy lại  python -m tgdrive serve-lan")
    env = config.read_env(env_file)
    updates: dict[str, str] = {}
    password = env.get("TGDRIVE_PASSWORD", "")
    if len(password) < MIN_PASSWORD:
        password = ask_password()
        if len(password) < MIN_PASSWORD:
            return {}, f"Mật khẩu phải dài ít nhất {MIN_PASSWORD} ký tự."
        updates["TGDRIVE_PASSWORD"] = password
    secret = env.get("TGDRIVE_SECRET", "")
    if len(secret) < 32:
        secret = secrets.token_urlsafe(32)
        updates["TGDRIVE_SECRET"] = secret
    if updates:
        config.save_env(updates, env_file)
    return {"TGDRIVE_PASSWORD": password, "TGDRIVE_SECRET": secret}, None
