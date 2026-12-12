"""API keys added from the GUI.

Saved outside the program folder. On Windows they are encrypted with DPAPI (only this account on this PC can read
them). On macOS and Linux they are in a file only your user account can open; it is scrambled, not encrypted.
Keys set as GEMINI_API_KEY / GEMINI_API_KEY_<n> environment variables keep working as before. On Windows they are
read from the saved Windows settings each time, so a key removed or changed there is picked up without a restart.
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


def _windows_env():
    """Variables as saved in Windows now. A running program's own copy is from the moment it started."""
    import winreg
    found = {}
    for hive, path in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                       (winreg.HKEY_CURRENT_USER, "Environment")):  # the user's own setting wins
        try:
            with winreg.OpenKey(hive, path) as key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    name, value, _ = winreg.EnumValue(key, i)
                    found[name.upper()] = value
        except OSError:
            continue
    return found


def _from_terminal() -> bool:
    return bool(ctypes.windll.kernel32.GetConsoleWindow())


def env_items():
    """(variable name, key) for every GEMINI_API_KEY[_<n>], in number order."""
    env = {name.upper(): value for name, value in os.environ.items()}
    if WINDOWS:
        saved = _windows_env()
        # Started from a terminal, a variable set just for that window still counts. Started by double-click, only
        # the saved settings count: anything else is a leftover copy of a key that has since been removed.
        env = {**saved, **env} if _from_terminal() else saved
    found = []
    for name, value in env.items():
        if name == "GEMINI_API_KEY" and value:
            found.append((1, name, value))
        elif name.startswith("GEMINI_API_KEY_") and name[15:].isdigit() and value:
            found.append((int(name[15:]), name, value))
    return [(name, value) for _, name, value in sorted(found, key=lambda t: t[0])]


def env_keys():
    return [key for _, key in env_items()]


def all_keys():
    keys = []
    for k in env_keys() + saved_keys():
        if k not in keys:
            keys.append(k)
    return keys


def mask(key: str) -> str:
    return "•••• " + key[-4:]
