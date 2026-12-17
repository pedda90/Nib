"""Password and sign-in for using Nib from other devices in the network (server.py --lan).

The password is never stored, only a salted hash (access.json). A signed-in browser gets a cookie
that this file's secret signs, so it survives a restart of Nib. Setting a new password replaces
the secret and thereby signs out every device.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import threading
import time

COOKIE = "nib_session"
MAX_AGE = 90 * 24 * 3600     # s a device stays signed in
MIN_LENGTH = 8
ROUNDS = 300_000
TRIES, LOCK_TIME = 5, 60     # wrong passwords per device before it has to wait (s)

_lock = threading.Lock()
_fails: dict = {}            # address -> [wrong passwords in a row, time of the last one]


def load(path):
    """The stored hash and secret, or None if no password has been set."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if all(isinstance(d.get(k), str) and d[k] for k in ("salt", "hash", "secret")) else None
    except (OSError, ValueError, AttributeError):
        return None


def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ROUNDS).hex()


def set_password(path, password):
    if len(password) < MIN_LENGTH:
        raise ValueError(f"The password needs at least {MIN_LENGTH} characters.")
    salt = secrets.token_hex(16)
    data = {"salt": salt, "hash": _hash(password, salt), "secret": secrets.token_hex(32)}
    tmp = path + ".tmp"
    # readable for this user only (no effect on Windows)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def check_password(data, password, addr):
    """"ok", "wrong" or "wait" (too many wrong passwords from this address)."""
    with _lock:                  # one at a time: guessing can't keep the processor busy during a plot
        now = time.time()
        for a in [a for a, (_, t) in _fails.items() if now - t > LOCK_TIME]:
            del _fails[a]
        if _fails.get(addr, (0, 0))[0] >= TRIES:
            return "wait"
        if hmac.compare_digest(_hash(password, data["salt"]), data["hash"]):
            _fails.pop(addr, None)
            return "ok"
        _fails[addr] = [_fails.get(addr, (0, 0))[0] + 1, now]
        return "wrong"


def _sign(data, expires):
    return hmac.new(data["secret"].encode(), str(expires).encode(), hashlib.sha256).hexdigest()


def new_cookie(data):
    expires = int(time.time()) + MAX_AGE
    return (f"{COOKIE}={expires}.{_sign(data, expires)}; Path=/; Max-Age={MAX_AGE}; "
            "HttpOnly; SameSite=Lax")


def signed_in(data, cookie_header):
    for part in (cookie_header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name != COOKIE:
            continue
        expires, _, sig = value.partition(".")
        if (expires.isascii() and expires.isdigit() and len(expires) < 12 and int(expires) > time.time()
                and hmac.compare_digest(sig.encode(), _sign(data, expires).encode())):
            return True
    return False


def _ip(addr):
    ip = ipaddress.ip_address(addr.split("%")[0])
    return getattr(ip, "ipv4_mapped", None) or ip


def is_this_computer(addr):
    return _ip(addr).is_loopback


def is_internet(addr):
    """A public IPv4 address: the router forwards a port to Nib, which is never intended.
    (IPv6 says nothing here: devices at home have public addresses too.) 100.64.0.0/10 is
    used by VPNs such as Tailscale."""
    ip = _ip(addr)
    return ip.version == 4 and ip.is_global and ip not in ipaddress.ip_network("100.64.0.0/10")
