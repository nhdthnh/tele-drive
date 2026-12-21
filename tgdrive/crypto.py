"""Mã hoá file theo khối bằng AES-256-GCM, khoá sinh từ mật khẩu bằng scrypt.

Định dạng: MAGIC(5) | salt(16) | nonce_prefix(8) | khối...
Mỗi khối = AESGCM(key).encrypt(nonce_prefix + counter(4, big-endian), plaintext<=BLOCK, aad)
với aad = b"last" cho khối cuối, b"more" cho các khối khác. Luôn có ít nhất
một khối (kể cả khi plaintext rỗng) để phát hiện file bị cắt cụt.
"""
from __future__ import annotations

import os
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"TGDL1"
BLOCK = 4 * 1024 * 1024
TAG = 16
HEADER = len(MAGIC) + 16 + 8


class WrongPassword(Exception):
    """Sai mật khẩu hoặc dữ liệu đã bị hỏng/sửa đổi."""


def _key(password: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode("utf-8"))


def _nonce(prefix: bytes, counter: int) -> bytes:
    return prefix + counter.to_bytes(4, "big")


def encrypt_file(src: Path, dst: Path, password: str) -> None:
    salt, prefix = os.urandom(16), os.urandom(8)
    aes = AESGCM(_key(password, salt))
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        fout.write(MAGIC + salt + prefix)
        counter = 0
        cur = fin.read(BLOCK)
        while True:
            nxt = fin.read(BLOCK)
            last = not nxt
            fout.write(aes.encrypt(_nonce(prefix, counter), cur, b"last" if last else b"more"))
            if last:
                break
            cur, counter = nxt, counter + 1


def head_size(total: int) -> int:
    """Số byte đầu của file mã hoá (kích thước total) cần để kiểm tra mật khẩu."""
    return min(total, HEADER + BLOCK + TAG)


def check_password(head: bytes, total: int, password: str) -> None:
    """Kiểm tra mật khẩu bằng header + khối đầu tiên, không cần tải cả file."""
    if len(head) < min(total, HEADER + TAG) or not head.startswith(MAGIC):
        raise WrongPassword("Không phải file mã hoá hợp lệ")
    salt, prefix = head[5:21], head[21:29]
    first = head[HEADER:HEADER + BLOCK + TAG]
    last = HEADER + len(first) >= total
    try:
        AESGCM(_key(password, salt)).decrypt(_nonce(prefix, 0), first, b"last" if last else b"more")
    except InvalidTag as e:
        raise WrongPassword("Sai mật khẩu") from e


def decrypt_file(src: Path, dst: Path, password: str) -> None:
    dst = Path(dst)
    tmp = dst.with_name(dst.name + ".part")
    try:
        with open(src, "rb") as fin:
            head = fin.read(HEADER)
            if len(head) != HEADER or not head.startswith(MAGIC):
                raise WrongPassword("Không phải file mã hoá hợp lệ")
            salt, prefix = head[5:21], head[21:29]
            aes = AESGCM(_key(password, salt))
            with open(tmp, "wb") as fout:
                counter = 0
                cur = fin.read(BLOCK + TAG)
                if not cur:
                    raise WrongPassword("File mã hoá bị cắt cụt")
                while True:
                    nxt = fin.read(BLOCK + TAG)
                    last = not nxt
                    try:
                        fout.write(aes.decrypt(_nonce(prefix, counter), cur, b"last" if last else b"more"))
                    except InvalidTag as e:
                        raise WrongPassword("Sai mật khẩu") from e
                    if last:
                        break
                    cur, counter = nxt, counter + 1
        os.replace(tmp, dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        dst.unlink(missing_ok=True)
        raise
