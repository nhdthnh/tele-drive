"""Đường dẫn dữ liệu cục bộ và cấu hình api_id/api_hash (.env)."""
from __future__ import annotations

import os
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


def save_api(api_id: int, api_hash: str, env_file: Path = ENV_FILE) -> None:
    env = _read_env(env_file)
    env["TG_API_ID"] = str(int(api_id))
    env["TG_API_HASH"] = api_hash.strip()
    env_file.write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8")
