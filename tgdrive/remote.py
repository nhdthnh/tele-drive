"""Đăng nhập trang web khi chạy trên máy chủ (Render…): mật khẩu của app + mã 6 số gửi vào
Saved Messages (Tin nhắn đã lưu) Telegram của chủ tài khoản.

Phiên đăng nhập là một chuỗi có chữ ký HMAC (không lưu trên đĩa), nên vẫn còn hiệu lực sau khi máy
chủ ngủ / khởi động lại. Đổi mật khẩu hoặc TGDRIVE_SECRET là mọi phiên cũ mất hiệu lực.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

MIN_PASSWORD = 10
CODE_TTL = 5 * 60
CODE_ATTEMPTS = 5
TOKEN_TTL = 30 * 24 * 3600
IP_FAILS, IP_LOCK = 5, 15 * 60          # 5 lần sai mật khẩu từ một IP -> khoá IP đó 15 phút
GLOBAL_FAILS, GLOBAL_WINDOW = 30, 3600  # 30 lần sai trong 1 giờ từ mọi IP -> khoá đăng nhập 1 giờ
MAX_CHALLENGES = 20


class AuthError(Exception):
    def __init__(self, msg: str, status: int = 401):
        super().__init__(msg)
        self.status = status


class RemoteAuth:
    def __init__(self, password: str, secret: bytes, notify: Callable[[str], Awaitable[Any]] | None,
                 clock: Callable[[], float] = time.time):
        if len(password) < MIN_PASSWORD:
            raise ValueError(f"TGDRIVE_PASSWORD phải dài ít nhất {MIN_PASSWORD} ký tự")
        self._password = password.encode()
        # khoá ký phụ thuộc cả mật khẩu: đổi mật khẩu là các phiên cũ hết hiệu lực
        self._key = hashlib.sha256(secret + b"|" + self._password).digest()
        self._notify = notify
        self._now = clock
        self._ip_fails: dict[str, list[float]] = {}   # ip -> [số lần sai, khoá đến]
        self._global_fails: list[float] = []
        self._challenges: dict[str, dict[str, Any]] = {}

    # ---- bước 1: mật khẩu ----
    async def start(self, password: str, ip: str) -> str:
        now = self._now()
        self._global_fails = [t for t in self._global_fails if now - t < GLOBAL_WINDOW]
        if len(self._global_fails) >= GLOBAL_FAILS:
            raise AuthError("Đăng nhập tạm bị khoá do có nhiều lần thử sai. Hãy thử lại sau.", 429)
        rec = self._ip_fails.get(ip)
        if rec and rec[1] > now:
            mins = int((rec[1] - now) // 60) + 1
            raise AuthError(f"Sai mật khẩu nhiều lần. Hãy thử lại sau {mins} phút.", 429)
        if not hmac.compare_digest(password.encode(), self._password):
            rec = self._ip_fails.setdefault(ip, [0, 0.0])
            rec[0] += 1
            self._global_fails.append(now)
            if rec[0] >= IP_FAILS:
                rec[0], rec[1] = 0, now + IP_LOCK
            raise AuthError("Sai mật khẩu")
        self._ip_fails.pop(ip, None)
        self._challenges = {k: v for k, v in self._challenges.items() if v["exp"] > now}
        if len(self._challenges) >= MAX_CHALLENGES:
            raise AuthError("Quá nhiều yêu cầu mã đang chờ. Hãy thử lại sau ít phút.", 429)
        code = f"{secrets.randbelow(10**6):06d}"
        cid = secrets.token_urlsafe(16)
        self._challenges[cid] = {"code": code, "exp": now + CODE_TTL, "tries": 0}
        if self._notify:
            await self._notify(f"🔑 Mã đăng nhập TGDrive: {code}\n"
                               f"Hết hạn sau {CODE_TTL // 60} phút. Yêu cầu từ IP {ip}.\n"
                               "Nếu không phải bạn: có người đã biết mật khẩu TGDrive, hãy đổi TGDRIVE_PASSWORD.")
        return cid

    # ---- bước 2: mã gửi qua Telegram ----
    async def verify(self, challenge: str, code: str, ip: str) -> str:
        now = self._now()
        ch = self._challenges.get(challenge)
        if not ch or ch["exp"] <= now:
            self._challenges.pop(challenge, None)
            raise AuthError("Mã đã hết hạn. Hãy nhập lại mật khẩu để nhận mã mới.")
        if not hmac.compare_digest(code.strip().encode(), ch["code"].encode()):
            ch["tries"] += 1
            if ch["tries"] >= CODE_ATTEMPTS:
                del self._challenges[challenge]
                raise AuthError("Sai mã quá nhiều lần. Hãy nhập lại mật khẩu để nhận mã mới.")
            raise AuthError("Mã không đúng")
        del self._challenges[challenge]
        if self._notify:
            when = datetime.fromtimestamp(now, timezone.utc).strftime("%H:%M %d/%m/%Y UTC")
            try:
                await self._notify(f"✅ Đăng nhập TGDrive mới từ IP {ip} lúc {when}.")
            except Exception:  # noqa: BLE001 - không chặn đăng nhập chỉ vì gửi thông báo lỗi
                pass
        return self._make_token(now + TOKEN_TTL)

    # ---- phiên ----
    def _sign(self, body: str) -> str:
        return hmac.new(self._key, body.encode(), hashlib.sha256).hexdigest()

    def _make_token(self, exp: float) -> str:
        body = f"{int(exp)}.{secrets.token_urlsafe(8)}"
        return f"{body}.{self._sign(body)}"

    def check(self, token: str | None) -> bool:
        if not token or token.count(".") != 2:
            return False
        exp, nonce, sig = token.split(".")
        if not hmac.compare_digest(sig, self._sign(f"{exp}.{nonce}")):
            return False
        try:
            return int(exp) > self._now()
        except ValueError:
            return False
