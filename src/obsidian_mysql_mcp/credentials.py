"""Read and write the MySQL password without keeping it in a config file.

On Windows the password lives in Credential Manager as a generic credential,
so MCP child processes started by an editor can resolve it without the parent
shell exporting an environment variable. Other platforms fall back to the
``OBSIDIAN_MYSQL_PASSWORD`` environment variable only.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

TARGET_NAME = "obsidian-mysql-mcp:mysql-password"
USER_NAME = "mysql"

_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168


class CredentialError(RuntimeError):
    """Raised when Credential Manager rejects a write."""


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wintypes.DWORD),
        ("dwHighDateTime", wintypes.DWORD),
    ]


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", _FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


_PCREDENTIALW = ctypes.POINTER(_CREDENTIALW)


def _advapi32():
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    api.CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_PCREDENTIALW),
    ]
    api.CredReadW.restype = wintypes.BOOL
    api.CredWriteW.argtypes = [_PCREDENTIALW, wintypes.DWORD]
    api.CredWriteW.restype = wintypes.BOOL
    api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    api.CredDeleteW.restype = wintypes.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    return api


def available() -> bool:
    return sys.platform == "win32"


def read_password(target: str = TARGET_NAME) -> str | None:
    """Return the stored password, or None when it is absent or unreadable."""
    if not available():
        return None
    try:
        api = _advapi32()
        pointer = _PCREDENTIALW()
        if not api.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
            return None
        try:
            credential = pointer.contents
            size = int(credential.CredentialBlobSize)
            if size <= 0:
                return None
            raw = ctypes.string_at(credential.CredentialBlob, size)
            return raw.decode("utf-16-le")
        finally:
            api.CredFree(pointer)
    except Exception:
        return None


def write_password(password: str, target: str = TARGET_NAME) -> None:
    if not available():
        raise CredentialError("Credential Manager is only available on Windows")
    if not password:
        raise CredentialError("password must not be empty")
    api = _advapi32()
    blob = password.encode("utf-16-le")
    buffer = ctypes.create_string_buffer(blob, len(blob))
    credential = _CREDENTIALW()
    credential.Type = _CRED_TYPE_GENERIC
    credential.TargetName = target
    credential.Comment = "obsidian-mysql-mcp MySQL password"
    credential.CredentialBlobSize = len(blob)
    credential.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))
    credential.Persist = _CRED_PERSIST_LOCAL_MACHINE
    credential.UserName = USER_NAME
    if not api.CredWriteW(ctypes.byref(credential), 0):
        error = ctypes.get_last_error()
        raise CredentialError(
            f"CredWriteW failed with Windows error {error}"
        )


def delete_password(target: str = TARGET_NAME) -> bool:
    """Remove the stored password. Returns False when nothing was stored."""
    if not available():
        return False
    api = _advapi32()
    if api.CredDeleteW(target, _CRED_TYPE_GENERIC, 0):
        return True
    error = ctypes.get_last_error()
    if error == _ERROR_NOT_FOUND:
        return False
    raise CredentialError(f"CredDeleteW failed with Windows error {error}")
