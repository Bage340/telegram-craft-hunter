"""Windows current-user DPAPI storage. No plaintext session files or login factors."""

import ctypes
import json
import os
import re
import uuid
from ctypes import wintypes
from datetime import UTC, datetime
from pathlib import Path

from telethon import types
from telethon.sessions import StringSession


class VaultError(ValueError):
    pass


def windows_libraries():
    if os.name != "nt":
        raise VaultError("Protected remote login requires Windows DPAPI")
    return (
        ctypes.WinDLL("kernel32", use_last_error=True),
        ctypes.WinDLL("advapi32", use_last_error=True),
    )


def restrict_directory(path):
    """Set a protected DACL on this application-owned directory only."""
    path = Path(path).resolve()
    path.mkdir(parents=True, exist_ok=True)
    kernel, advapi = windows_libraries()
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    ]
    advapi.SetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    token, sid_text, descriptor = wintypes.HANDLE(), wintypes.LPWSTR(), ctypes.c_void_p()
    try:
        if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(token)):
            raise VaultError("Cannot read current Windows user")
        size = wintypes.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
        data = ctypes.create_string_buffer(size.value)
        if not advapi.GetTokenInformation(token, 1, data, size, ctypes.byref(size)):
            raise VaultError("Cannot identify vault owner")
        sid = ctypes.cast(data, ctypes.POINTER(ctypes.c_void_p))[0]
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(sid_text)):
            raise VaultError("Cannot identify vault owner")
        sddl = f"D:P(A;OICI;FA;;;{sid_text.value})(A;OICI;FA;;;SY)"
        if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(descriptor), None
        ):
            raise VaultError("Cannot construct vault permissions")
        if not advapi.SetFileSecurityW(str(path), 0x80000004, descriptor):
            raise VaultError("Cannot enforce vault permissions")
    finally:
        if descriptor:
            kernel.LocalFree(descriptor)
        if sid_text:
            kernel.LocalFree(ctypes.cast(sid_text, ctypes.c_void_p))
        if token:
            kernel.CloseHandle(token)


def dpapi(data: bytes, *, decrypt=False):
    kernel, _ = windows_libraries()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    source_buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output = Blob()
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    operation.argtypes = [
        ctypes.POINTER(Blob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(Blob),
    ]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    try:
        # UI_FORBIDDEN, deliberately NOT CRYPTPROTECT_LOCAL_MACHINE.
        if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
            raise VaultError("DPAPI operation refused; no plaintext fallback")
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.memset(source_buffer, 0, len(source_buffer))
        if output.data:
            ctypes.memset(output.data, 0, output.size)
            kernel.LocalFree(output.data)


def save_vault(path, payload):
    path = Path(path)
    restrict_directory(path.parent)
    encrypted = dpapi(json.dumps(payload, separators=(",", ":")).encode())
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("xb") as output:
            output.write(encrypted)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def load_vault(path):
    try:
        return json.loads(dpapi(Path(path).read_bytes(), decrypt=True))
    except (OSError, ValueError, UnicodeError):
        raise VaultError("Protected vault unavailable or invalid; no fallback") from None


class ProtectedSession(StringSession):
    def __init__(self, path, api_id, api_hash, session_string=""):
        self.path = Path(path)
        self.api_id, self.api_hash = api_id, api_hash
        self._persist_enabled = False
        super().__init__(session_string)

    @classmethod
    def from_vault(cls, path):
        payload = load_vault(path)
        try:
            if (
                payload["version"] != 1
                or int(payload["api_id"]) <= 0
                or not re.fullmatch(r"[0-9a-fA-F]{32}", payload["api_hash"])
            ):
                raise ValueError
            session = cls(path, int(payload["api_id"]), payload["api_hash"], payload["session"])
            if not session.auth_key:
                raise ValueError
            for row in payload["update_states"]:
                session.set_update_state(
                    row["entity_id"],
                    types.updates.State(
                        pts=row["pts"],
                        qts=row["qts"],
                        date=datetime.fromtimestamp(row["date"], UTC),
                        seq=row["seq"],
                        unread_count=row["unread_count"],
                    ),
                )
            session._persist_enabled = True
            return session
        except (KeyError, TypeError, ValueError):
            raise VaultError("Invalid protected session; no fallback") from None

    def enable_persistence(self):
        if not self.auth_key:
            raise VaultError("Cannot persist incomplete authorization")
        self._persist_enabled = True
        try:
            self.save()
        except BaseException:
            self._persist_enabled = False
            raise

    def save(self):
        encoded = StringSession.save(self)
        if encoded and self._persist_enabled:
            states = [
                {
                    "entity_id": peer,
                    "pts": state.pts,
                    "qts": state.qts,
                    "date": state.date.timestamp(),
                    "seq": state.seq,
                    "unread_count": state.unread_count,
                }
                for peer, state in self.get_update_states()
            ]
            save_vault(
                self.path,
                {
                    "version": 1,
                    "api_id": self.api_id,
                    "api_hash": self.api_hash,
                    "session": encoded,
                    "update_states": states,
                },
            )
        return encoded
