"""Đường dẫn dữ liệu cục bộ và cấu hình api_id/api_hash (.env)."""
from __future__ import annotations

import os
import re
from pathlib import Path

ROOT = Path(os.environ.get("TGDRIVE_HOME", Path.cwd()))
DATA_DIR = ROOT / "data"
ENV_FILE = ROOT / ".env"


def _read_env(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def load_api(env_file: Path = ENV_FILE) -> tuple[int, str] | None:
    """Đọc api_id / api_hash từ file .env, hoặc từ biến môi trường (khi chạy trên máy chủ như Render)."""
    env = {k: v for k in ("TG_API_ID", "TG_API_HASH") if (v := os.environ.get(k, "").strip())}
    env = {**_read_env(env_file), **env}
    try:
        return int(env["TG_API_ID"]), env["TG_API_HASH"]
    except (KeyError, ValueError):
        return None


def api_source(env_file: Path = ENV_FILE) -> str | None:
    """Khoá API đang lấy từ đâu: 'env' (biến môi trường hệ thống / Render), 'file' (.env) hoặc None."""
    if os.environ.get("TG_API_ID", "").strip() or os.environ.get("TG_API_HASH", "").strip():
        return "env"
    return "file" if load_api(env_file) else None


def validate_api(api_id: int, api_hash: str) -> tuple[int, str]:
    """api_id là số dương, api_hash là 32 ký tự hex (đúng định dạng my.telegram.org cấp)."""
    api_hash = api_hash.strip().lower()
    if not 0 < int(api_id) < 2**31:
        raise ValueError("api_id phải là một dãy số dương")
    if not re.fullmatch(r"[0-9a-f]{32}", api_hash):
        raise ValueError("api_hash phải gồm đúng 32 ký tự 0-9, a-f (chép từ my.telegram.org)")
    return int(api_id), api_hash


def read_env(env_file: Path = ENV_FILE) -> dict[str, str]:
    return _read_env(env_file)


def save_env(updates: dict[str, str], env_file: Path = ENV_FILE) -> None:
    """Ghi thêm / sửa các khoá trong .env, giữ nguyên các khoá khác."""
    env = {**_read_env(env_file), **updates}
    tmp = env_file.with_name(env_file.name + ".tmp")
    tmp.write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8")
    _private(tmp)
    os.replace(tmp, env_file)  # ghi nguyên khối: không bao giờ để lại file .env dở dang


def save_api(api_id: int, api_hash: str, env_file: Path = ENV_FILE) -> None:
    api_id, api_hash = validate_api(api_id, api_hash)
    save_env({"TG_API_ID": str(api_id), "TG_API_HASH": api_hash}, env_file)


def _private(path: Path) -> None:
    """Chỉ chủ máy đọc được (Linux/macOS: quyền 600). Windows dùng quyền của thư mục người dùng."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
