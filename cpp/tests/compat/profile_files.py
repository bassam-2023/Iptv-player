"""Profile folders kept as committed files, for checks that need %APPDATA%\\IPTVPlayer laid out as a real install leaves it.

A frozen folder is a JSON object {relative path: file text}. Text that changes from run to run is a token: a server's address
(any token the caller names, such as @@PANEL@@) and every DPAPI-protected password, which is tied to this Windows user and so
can't be committed. A password is kept as @@DPAPI:<base64 of its UTF-8 text>@@ and protected again, for whoever runs the check,
when the folder is written out. The protection is the app's own: user-scope DPAPI with the app's entropy, stored as "dpapi:"
and base64 (config.cpp).

Files written by the earlier Python app were recorded this way before it was removed (the Python app's last state is the git
tag python-final), so the C++ app's reading of them stays checked.
"""
import base64
import ctypes
import json
import os
import re
from ctypes import wintypes

PREFIX = "dpapi:"
ENTROPY = b"IPTVPlayer/profiles/v1"
_UI_FORBIDDEN = 0x1
_TOKEN = re.compile(r"@@DPAPI:([A-Za-z0-9+/=]*)@@")
_STORED = re.compile(r"dpapi:([A-Za-z0-9+/=]+)")


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _blob(data):
    buf = (ctypes.c_ubyte * max(1, len(data))).from_buffer_copy(data or b"\0")
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))), buf


def _dpapi(data, protect):
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    fn.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
                   ctypes.POINTER(_Blob)]
    fn.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    blob_in, _keep_in = _blob(data)
    entropy, _keep_ent = _blob(ENTROPY)
    out = _Blob()
    if not fn(ctypes.byref(blob_in), None, ctypes.byref(entropy), None, None, _UI_FORBIDDEN, ctypes.byref(out)):
        raise OSError(ctypes.get_last_error(), "DPAPI call failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def protect(text):
    return PREFIX + base64.b64encode(_dpapi(text.encode("utf-8"), True)).decode("ascii")


def unprotect(stored):
    """The password in a "dpapi:" value, or None if it isn't one this user can open."""
    if not stored.startswith(PREFIX):
        return None
    try:
        return _dpapi(base64.b64decode(stored[len(PREFIX):], validate=True), False).decode("utf-8")
    except (OSError, ValueError):
        return None


def _password_token(match):
    plain = unprotect(match.group(0))
    return "@@DPAPI-UNREADABLE@@" if plain is None else "@@DPAPI:" + base64.b64encode(plain.encode("utf-8")).decode("ascii") + "@@"


def normalize(text, tokens=None):
    """File text with its passwords and the given values (token -> value) replaced by tokens. Longer values go first, so an
    address isn't half replaced by one it contains."""
    text = _STORED.sub(_password_token, text)
    for token, value in sorted((tokens or {}).items(), key=lambda kv: -len(kv[1])):
        text = text.replace(value, token)
    return text


def fill(text, tokens=None):
    """The reverse of normalize: values back in, and each password protected afresh for this user."""
    for token, value in (tokens or {}).items():
        text = text.replace(token, value)
    return _TOKEN.sub(lambda m: protect(base64.b64decode(m.group(1)).decode("utf-8")), text)


def read_folder(root, tokens=None, skip=(".tmp",)):
    """Every file under root as {relative path with forward slashes: normalized text}."""
    out = {}
    for base, _dirs, files in os.walk(root):
        for name in sorted(files):
            if name.endswith(skip):
                continue
            path = os.path.join(base, name)
            with open(path, encoding="utf-8", newline="") as f:
                out[os.path.relpath(path, root).replace(os.sep, "/")] = normalize(f.read(), tokens)
    return dict(sorted(out.items()))


def write_folder(files, root, tokens=None):
    for rel, text in files.items():
        path = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(fill(text, tokens))


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
