"""API keys added from the GUI.

Saved outside the program folder. On Windows they are encrypted with DPAPI (only this account on this PC can read
them). On macOS and Linux they are in a file only your user account can open; it is scrambled, not encrypted.
Keys set as GEMINI_API_KEY / GEMINI_API_KEY_<n> environment variables keep working as before.
"""
import base64
import ctypes
import json
import os

from appdir import WINDOWS, data_home

STORE = data_home() / "api_keys.json"


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    if not WINDOWS:
        return data  # base64 below, plus owner-only file permissions
    buf = ctypes.create_string_buffer(data, len(data))
    src = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("Windows could not encrypt/decrypt the key")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(out.data)


def saved_keys():
    """Keys saved from the GUI, in the order added. Unreadable entries are skipped."""
    try:
        blobs = json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    keys = []
    for blob in blobs:
        try:
            keys.append(_dpapi(base64.b64decode(blob), False).decode("utf-8"))
        except (OSError, ValueError):
            continue
    return keys


def _write(keys):
    STORE.parent.mkdir(parents=True, exist_ok=True)
    blobs = [base64.b64encode(_dpapi(k.encode("utf-8"), True)).decode("ascii") for k in keys]
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text("", encoding="utf-8")
    os.chmod(tmp, 0o600)  # before the keys go in
    tmp.write_text(json.dumps(blobs), encoding="utf-8")
    os.replace(tmp, STORE)


def add_key(raw: str):
    """Returns an error message, or None when saved."""
    key = (raw or "").strip().strip("\"'").strip()
    if len(key) < 20 or any(c.isspace() for c in key):
        return "That does not look like an API key."
    keys = saved_keys()
    if key in keys or key in env_keys():
        return "That key is already added."
    _write(keys + [key])
    return None


def remove_key(key: str):
    _write([k for k in saved_keys() if k != key])


def env_keys():
    found = []
    for name, val in os.environ.items():
        upper = name.upper()
        if upper == "GEMINI_API_KEY" and val:
            found.append((1, val))
        elif upper.startswith("GEMINI_API_KEY_") and upper[15:].isdigit() and val:
            found.append((int(upper[15:]), val))
    return [k for _, k in sorted(found, key=lambda t: t[0])]


def all_keys():
    keys = []
    for k in env_keys() + saved_keys():
        if k not in keys:
            keys.append(k)
    return keys


def mask(key: str) -> str:
    return "•••• " + key[-4:]
