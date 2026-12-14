"""Secrets (bot tokens, robot addresses, login sessions, OAuth tokens) in the system's credential store, never in a
plain file of the data folder.

- Windows: Credential Manager, generic credentials named "kol-mail:<scope>:<name>" (protected by Windows for this
  user, like the mail passwords mcp-email-server keeps there).
- macOS: the login Keychain, service "kol-mail:<scope>", account <name>, through /usr/bin/security in interactive
  mode, so a value never appears on a command line.
- Elsewhere, or with KOL_SECRET_STORE=file (tests): data/secrets/<name>, readable by this user only.

<scope> is "main" for the installed app; a copy run with its own data folder (KOL_MAIL_DATA: tests, a test copy)
gets a short hash of that folder instead, so it never meets the real one's secrets. Moving the app folder keeps them.

Command line, for the installers (the value comes on stdin, never as an argument, and is never printed):
    python secretstore.py set <name>      value from stdin (one line; empty = delete)
    python secretstore.py has <name>      prints yes or no
    python secretstore.py delete <name>
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

NAME = re.compile(r"[a-z][a-z0-9_]{0,40}")
CHUNK = 1200  # characters per Windows credential (its blob holds 2560 bytes; UTF-16 doubles them)
MAX_CHUNKS = 16


class SecretStoreError(Exception):
    """The credential store could not be used."""


def data_dir() -> Path:
    base = Path(__file__).resolve().parent
    return Path(os.environ.get("KOL_MAIL_DATA", base / "data"))


def scope() -> str:
    if not os.environ.get("KOL_MAIL_DATA"):
        return "main"
    return hashlib.sha256(str(data_dir().resolve()).lower().encode("utf-8")).hexdigest()[:8]


CHUNKS = re.compile(r"chunks:(\d{1,2})")


def _chunk_count(first: str | None) -> int:
    """How many pieces a stored header names (0: the value itself is stored there)."""
    m = CHUNKS.fullmatch(first or "")
    return min(int(m.group(1)), MAX_CHUNKS) if m else 0


def backend() -> str:
    forced = os.environ.get("KOL_SECRET_STORE", "")
    if forced in ("file", "windows", "keychain"):
        return forced
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin" and Path("/usr/bin/security").exists():
        return "keychain"
    return "file"


def _check(name: str) -> str:
    if not NAME.fullmatch(name or ""):
        raise ValueError(f"bad secret name: {name!r}")
    return name


# ---------------------------------------------------------------- Windows Credential Manager

def _win():
    import ctypes
    from ctypes import wintypes

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                    ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                    ("UserName", wintypes.LPWSTR)]

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
    advapi.CredWriteW.restype = wintypes.BOOL
    advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                 ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
    advapi.CredReadW.restype = wintypes.BOOL
    advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    advapi.CredDeleteW.restype = wintypes.BOOL
    advapi.CredFree.argtypes = [ctypes.c_void_p]
    return ctypes, CREDENTIAL, advapi


CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168


def _win_target(name: str, part: int) -> str:
    return f"kol-mail:{scope()}:{name}" + (f"#{part}" if part else "")


def _win_read(target: str) -> str | None:
    ctypes, CREDENTIAL, advapi = _win()
    ptr = ctypes.POINTER(CREDENTIAL)()
    if not advapi.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(ptr)):
        err = ctypes.get_last_error()
        if err == ERROR_NOT_FOUND:
            return None
        raise SecretStoreError(f"Credential Manager read failed ({err})")
    try:
        cred = ptr.contents
        raw = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
        return raw.decode("utf-16-le")
    finally:
        advapi.CredFree(ptr)


def _win_write(target: str, value: str) -> None:
    ctypes, CREDENTIAL, advapi = _win()
    blob = value.encode("utf-16-le")
    buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob) if blob else (ctypes.c_ubyte * 1)()
    cred = CREDENTIAL()
    cred.Type = CRED_TYPE_GENERIC
    cred.TargetName = target
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    cred.Persist = CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = "kol-mail"
    if not advapi.CredWriteW(ctypes.byref(cred), 0):
        raise SecretStoreError(f"Credential Manager write failed ({ctypes.get_last_error()})")


def _win_delete(target: str) -> None:
    ctypes, _, advapi = _win()
    if not advapi.CredDeleteW(target, CRED_TYPE_GENERIC, 0):
        err = ctypes.get_last_error()
        if err != ERROR_NOT_FOUND:
            raise SecretStoreError(f"Credential Manager delete failed ({err})")


# ---------------------------------------------------------------- macOS Keychain

SECURITY = "/usr/bin/security"


def _kc_service() -> str:
    return f"kol-mail:{scope()}"


def _kc_read(name: str) -> str | None:
    r = subprocess.run([SECURITY, "find-generic-password", "-s", _kc_service(), "-a", name, "-w"],
                       capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        if r.returncode == 44 or "could not be found" in (r.stderr or ""):
            return None
        raise SecretStoreError(f"Keychain read failed ({r.returncode})")
    import base64
    try:
        return base64.b64decode(r.stdout.strip()).decode("utf-8")
    except ValueError as e:
        raise SecretStoreError("Keychain entry is not readable") from e


def _kc_write(name: str, value: str) -> None:
    import base64
    b64 = base64.b64encode(value.encode("utf-8")).decode("ascii")  # nothing to quote
    command = f'add-generic-password -U -s "{_kc_service()}" -a "{name}" -l "KOL Mail" -w "{b64}"\n'
    r = subprocess.run([SECURITY, "-i"], input=command, capture_output=True, text=True, timeout=30)
    if r.returncode != 0 or "error" in (r.stderr or "").lower():
        raise SecretStoreError(f"Keychain write failed ({r.returncode})")


def _kc_delete(name: str) -> None:
    r = subprocess.run([SECURITY, "delete-generic-password", "-s", _kc_service(), "-a", name],
                       capture_output=True, text=True, timeout=30)
    if r.returncode not in (0, 44) and "could not be found" not in (r.stderr or ""):
        raise SecretStoreError(f"Keychain delete failed ({r.returncode})")


# ---------------------------------------------------------------- file (tests, Linux)

def _file(name: str) -> Path:
    return data_dir() / "secrets" / name


def _file_read(name: str) -> str | None:
    try:
        with open(_file(name), encoding="utf-8", newline="") as f:  # as written: a CRLF value stays CRLF
            return f.read()
    except FileNotFoundError:
        return None


def _file_write(name: str, value: str) -> None:
    p = _file(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(p.parent, 0o700)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(value)
    os.replace(tmp, p)


def _file_delete(name: str) -> None:
    try:
        _file(name).unlink()
    except FileNotFoundError:
        pass


# ---------------------------------------------------------------- the API

def get(name: str) -> str:
    """The secret, or "" when there is none. SecretStoreError when the store cannot be read."""
    _check(name)
    kind = backend()
    if kind == "keychain":
        return _kc_read(name) or ""
    if kind == "file":
        return _file_read(name) or ""
    first = _win_read(_win_target(name, 0))
    if first is None:
        return ""
    count = _chunk_count(first)
    if not count:
        return first
    parts = []
    for i in range(1, count + 1):
        part = _win_read(_win_target(name, i))
        if part is None:
            raise SecretStoreError(f"secret {name} is incomplete")
        parts.append(part)
    return "".join(parts)


def put(name: str, value: str) -> None:
    """Store the secret (an empty value deletes it), then read it back: SecretStoreError when it did not stick."""
    _check(name)
    value = value or ""
    if not value:
        delete(name)
        return
    kind = backend()
    if kind == "keychain":
        _kc_write(name, value)
    elif kind == "file":
        _file_write(name, value)
    else:
        # overwritten in place, never deleted first: a write that fails must not lose the value stored before
        first = _win_read(_win_target(name, 0))
        old_parts = _chunk_count(first)
        parts = [value[i:i + CHUNK] for i in range(0, len(value), CHUNK)] if len(value) > CHUNK else []
        if len(parts) > MAX_CHUNKS:
            raise SecretStoreError(f"secret {name} is too long")
        for i, part in enumerate(parts, 1):
            _win_write(_win_target(name, i), part)
        _win_write(_win_target(name, 0), f"chunks:{len(parts)}" if parts else value)
        for i in range(len(parts) + 1, old_parts + 1):  # pieces of a longer value stored before
            _win_delete(_win_target(name, i))
    if get(name) != value:
        raise SecretStoreError(f"secret {name} did not stick")


def delete(name: str) -> None:
    _check(name)
    kind = backend()
    if kind == "keychain":
        _kc_delete(name)
        return
    if kind == "file":
        _file_delete(name)
        return
    first = _win_read(_win_target(name, 0))
    for i in range(1, _chunk_count(first) + 1):
        _win_delete(_win_target(name, i))
    _win_delete(_win_target(name, 0))


def has(name: str) -> bool:
    try:
        return bool(get(name))
    except SecretStoreError:
        return False


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("set", "has", "delete"):
        print(__doc__.split("Command line", 1)[1], file=sys.stderr)
        return 2
    cmd, name = argv
    try:
        if cmd == "set":
            value = sys.stdin.buffer.readline().decode("utf-8-sig").rstrip("\r\n")
            put(name, value)
            print("ok")
        elif cmd == "has":
            print("yes" if has(name) else "no")
        else:
            delete(name)
            print("ok")
    except (SecretStoreError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
