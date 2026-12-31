"""One local dashboard password. Sessions are valid only for the current hash."""
import getpass
import hashlib
import hmac
import os
import secrets
import sys
import tempfile
import threading
import time
from http.cookies import CookieError, SimpleCookie
from pathlib import Path

PASSWORD = Path.home() / ".local/state/lab-board/dashboard.scrypt"
TTL = 12 * 3600


def derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3,
                          maxmem=64 * 1024**2, dklen=32)


def save(password):
    if not 12 <= len(password) <= 256:
        raise ValueError("Use 12 to 256 characters.")
    salt = secrets.token_bytes(16)
    PASSWORD.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=PASSWORD.parent, delete=False) as f:
        f.write(salt + derive(password, salt))
    os.replace(f.name, PASSWORD)


def version():
    try:
        data = PASSWORD.read_bytes()
        return data if len(data) == 48 else None
    except OSError:
        return None


class Sessions:
    def __init__(self):
        self.lock = threading.Lock()
        self.tokens = {}
        self.attempts = {}

    def login(self, password, ip):
        now = time.monotonic()
        with self.lock:
            self.attempts = {k: v for k, v in self.attempts.items() if v[0] > now}
            end, count = self.attempts.get(ip, (now + 60, 0))
            if count >= 8:
                raise TimeoutError
            self.attempts[ip] = end, count + 1
            key = version()
            if not key or not hmac.compare_digest(derive(password, key[:16]), key[16:]):
                return None
            self.attempts.pop(ip)
            token = secrets.token_urlsafe(32)
            self.tokens = {k: v for k, v in self.tokens.items() if v[0] > now and v[1] == key}
            self.tokens[token] = now + TTL, key
            return token

    def valid(self, token):
        with self.lock:
            end, key = self.tokens.get(token, (0, None))
        return end > time.monotonic() and key == version()

    def logout(self, token):
        with self.lock:
            self.tokens.pop(token, None)


def cookie(headers):
    try:
        item = SimpleCookie(headers.get("Cookie", "")).get("swarm_session")
        return item.value if item else None
    except CookieError:
        return None


if __name__ == "__main__":
    if sys.argv[1:] == ["setup"] and version():
        sys.exit(0)
    if sys.argv[1:] not in (["setup"], ["update-password"]):
        sys.exit("Usage: swarm-board update-password")
    if not sys.stdin.isatty():
        if sys.argv[1:] == ["setup"]:
            print("Dashboard locked. Run swarm-board update-password in a terminal.")
            sys.exit(0)
        sys.exit("Run this command in an interactive terminal.")
    while True:
        password = getpass.getpass("New dashboard password (12–256 characters): ")
        if password != getpass.getpass("Confirm password: "):
            print("Passwords differ. Try again.")
            continue
        try:
            save(password)
            print("Dashboard password updated. Sign in again.")
            break
        except ValueError as exc:
            print(exc)
