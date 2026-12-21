import hashlib
import os

import pytest

from tgdrive import crypto
from tgdrive.chunking import PART_SIZE, plan_parts, sha256_file


def test_part_size_constant():
    assert PART_SIZE == 1_900_000_000


def test_plan_parts():
    assert plan_parts(0) == []
    assert plan_parts(10, 4) == [(0, 4), (4, 4), (8, 2)]
    assert plan_parts(8, 4) == [(0, 4), (4, 4)]
    assert plan_parts(5) == [(0, 5)]


def test_sha256_file(tmp_path):
    p = tmp_path / "a"
    p.write_bytes(b"hello")
    assert sha256_file(p) == hashlib.sha256(b"hello").hexdigest()


@pytest.mark.parametrize("size", [0, 1, crypto.BLOCK, crypto.BLOCK * 2 + 5])
def test_roundtrip(tmp_path, size):
    data = os.urandom(size)
    src, enc, out = tmp_path / "s", tmp_path / "e", tmp_path / "o"
    src.write_bytes(data)
    crypto.encrypt_file(src, enc, "mật khẩu")
    assert enc.read_bytes() != data or size == 0
    crypto.decrypt_file(enc, out, "mật khẩu")
    assert out.read_bytes() == data


def test_wrong_password_raises_and_no_output(tmp_path):
    src, enc, out = tmp_path / "s", tmp_path / "e", tmp_path / "o"
    src.write_bytes(b"secret")
    crypto.encrypt_file(src, enc, "right")
    with pytest.raises(crypto.WrongPassword):
        crypto.decrypt_file(enc, out, "wrong")
    assert not out.exists()


def test_truncated_ciphertext_rejected(tmp_path):
    src, enc, out = tmp_path / "s", tmp_path / "e", tmp_path / "o"
    src.write_bytes(os.urandom(crypto.BLOCK * 2 + 5))
    crypto.encrypt_file(src, enc, "pw")
    raw = enc.read_bytes()
    # drop the last block (5 bytes plaintext + 16 tag)
    enc.write_bytes(raw[: len(raw) - 21])
    with pytest.raises(crypto.WrongPassword):
        crypto.decrypt_file(enc, out, "pw")
    assert not out.exists()


def test_not_an_encrypted_file(tmp_path):
    enc, out = tmp_path / "e", tmp_path / "o"
    enc.write_bytes(b"plain text, not ours")
    with pytest.raises(crypto.WrongPassword):
        crypto.decrypt_file(enc, out, "pw")


def test_same_input_different_ciphertext(tmp_path):
    src = tmp_path / "s"
    src.write_bytes(b"same")
    crypto.encrypt_file(src, tmp_path / "e1", "pw")
    crypto.encrypt_file(src, tmp_path / "e2", "pw")
    assert (tmp_path / "e1").read_bytes() != (tmp_path / "e2").read_bytes()
