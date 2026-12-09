"""Encrypt investigate.db for the access-code gate and split it into parts for GitHub Pages.

  ~/.venvs/openprocure/bin/python encrypt.py investigate.db OUT_DIR [CODES_FILE]

- The whole file is one ChaCha20 stream (a new random key and nonce for each build). The browser can decrypt any page of
  it alone: the keystream block of byte offset o is o // 64 (site/chacha.js).
- The key is wrapped once for each access code: AES-256-GCM under PBKDF2-SHA256(code, salt). OUT_DIR/keys.json holds
  the salt, the nonce and the wrapped keys: no code and no label.
- CODES_FILE (default ~/.config/s1d/investigate-codes, mode 600): one 'label code' per line. The labels stay on the box.
  `encrypt.py --new-code LABEL` adds a random code to it and prints the code once.
A code is a secret: never commit it, never paste it into a chat or an issue."""
import base64
import json
import os
import secrets
import sys

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

CODES = os.path.expanduser("~/.config/s1d/investigate-codes")
PART = 32 * 1024 * 1024          # GitHub Pages: 100 MB a file
ITER = 250_000                   # PBKDF2 rounds; the codes are random (100 bits), so this is a second line only
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I


def norm(code):
    """The code as the page reads it: upper case, no spaces or dashes."""
    return "".join(c for c in code.upper() if c.isalnum())


def wrap_key(code, salt):
    return PBKDF2HMAC(hashes.SHA256(), 32, salt, ITER).derive(norm(code).encode())


def new_code(label):
    code = "-".join("".join(secrets.choice(ALPHABET) for _ in range(5)) for _ in range(4))
    os.makedirs(os.path.dirname(CODES), exist_ok=True)
    fd = os.open(CODES, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a") as f:
        f.write(f"{label} {code}\n")
    return code


def read_codes(path):
    with open(path) as f:
        return [ln.split()[-1] for ln in f if ln.strip() and not ln.startswith("#")]


def main(db, out, codes_file=CODES):
    codes = read_codes(codes_file)
    if not codes:
        sys.exit(f"no access code in {codes_file}: run encrypt.py --new-code LABEL")
    key, nonce, salt = secrets.token_bytes(32), secrets.token_bytes(12), secrets.token_bytes(16)
    os.makedirs(out, exist_ok=True)
    # cryptography's ChaCha20 takes a 16-byte nonce: the 32-bit block counter (little-endian, here 0), then the RFC nonce
    enc = Cipher(algorithms.ChaCha20(key, b"\0\0\0\0" + nonce), mode=None).encryptor()
    size, n = os.path.getsize(db), 0
    with open(db, "rb") as f:
        while part := f.read(PART):
            with open(os.path.join(out, f"db.{n:03d}"), "wb") as w:
                w.write(enc.update(part))
            n += 1
    entries = []
    for code in codes:
        iv = secrets.token_bytes(12)
        entries.append(base64.b64encode(iv + AESGCM(wrap_key(code, salt)).encrypt(iv, key, b"s1d-investigate")).decode())
    with open(os.path.join(out, "keys.json"), "w") as f:
        json.dump({"kdf": "PBKDF2-SHA256", "iter": ITER, "salt": base64.b64encode(salt).decode(),
                   "nonce": nonce.hex(), "keys": entries}, f)
    with open(os.path.join(out, "config.json"), "w") as f:
        json.dump({"serverMode": "chunked", "requestChunkSize": 4096, "databaseLengthBytes": size, "serverChunkSize": PART,
                   "urlPrefix": "db.", "suffixLength": 3, "cacheBust": secrets.token_hex(4)}, f)
    print(f"{n} parts, {size / 1e6:.0f} MB, {len(entries)} access codes")
    return key, nonce


if __name__ == "__main__":
    if sys.argv[1:2] == ["--new-code"]:
        print(new_code(sys.argv[2] if len(sys.argv) > 2 else "member"))
    else:
        main(*sys.argv[1:])
