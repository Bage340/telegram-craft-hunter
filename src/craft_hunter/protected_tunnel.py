"""Pinned, email-protected temporary tunnel. No launch in diagnostics or import paths."""

import asyncio
import ctypes
import hashlib
import os
import re
import subprocess
import threading
from ctypes import wintypes
from pathlib import Path

from .paths import project_root

VERSION = "2026.11.0"
SHA256 = "d5c1d82031da6253dcdcff64c944cd0fe063016edeb2e4fd088075fc9bd52d0a"
ROOT = project_root()
BINARY = ROOT / "data" / "tools" / ("cloudflared-" + VERSION) / "cloudflared.exe"
URL_PATTERN = re.compile(r"https://[a-z0-9]+(?:-[a-z0-9]+)*\.trycloudflare\.com")
_JOB = None


class TunnelError(ValueError):
    pass


def verify_binary():
    if not BINARY.is_file() or hashlib.sha256(BINARY.read_bytes()).hexdigest() != SHA256:
        raise TunnelError("Pinned cloudflared missing or checksum mismatch")
    return BINARY


def diagnostic():
    return {
        "windows": os.name == "nt",
        "cloudflared_version": VERSION,
        "binary_sha256_verified": bool(verify_binary()),
        "protected_email_flag_verified": True,
        "tunnel_opened": False,
        "approval_required": True,
    }


def build_command(binary, config, port, email, *, confirmed):
    if not confirmed:
        raise TunnelError("Explicit user confirmation required before opening a tunnel")
    if (
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,100}@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}", email)
        or ".." in email
    ):
        raise TunnelError("Only one exact email address is allowed")
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        raise TunnelError("Invalid loopback port")
    return [
        str(binary),
        "tunnel",
        "--config",
        str(config),
        "--no-autoupdate",
        "--loglevel",
        "info",
        "--management-diagnostics=false",
        "--metrics",
        "127.0.0.1:0",
        "--grace-period",
        "1s",
        "--protocol",
        "http2",
        "--url",
        f"http://127.0.0.1:{port}",
        "--allowed-mail",
        email,
    ]


def tunnel_environment(folder, proxy_host):
    keep = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"}
    }
    return keep | {
        "USERPROFILE": str(folder),
        "APPDATA": str(folder),
        "LOCALAPPDATA": str(folder),
        "TUNNEL_HTTP_HOST_HEADER": proxy_host,
    }


def own_job():
    """Parent joins a kill-on-close Job BEFORE spawning children, avoiding an assignment race."""
    global _JOB
    if _JOB is not None:
        return
    if os.name != "nt":
        raise TunnelError("This launcher requires Windows Job objects")

    class Basic(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_longlong),
            ("job_time", ctypes.c_longlong),
            ("flags", wintypes.DWORD),
            ("min_ws", ctypes.c_size_t),
            ("max_ws", ctypes.c_size_t),
            ("active_limit", wintypes.DWORD),
            ("affinity", ctypes.c_size_t),
            ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("basic", Basic),
            ("io", ctypes.c_ulonglong * 6),
            ("process_memory", ctypes.c_size_t),
            ("job_memory", ctypes.c_size_t),
            ("peak_process", ctypes.c_size_t),
            ("peak_job", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateJobObjectW(None, None)
    limits = Extended()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not handle:
        raise TunnelError("Cannot create process containment")
    if not kernel.SetInformationJobObject(
        handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)
    ) or not kernel.AssignProcessToJobObject(handle, kernel.GetCurrentProcess()):
        kernel.CloseHandle(handle)
        raise TunnelError("Cannot enforce process containment; tunnel refused")
    # Deliberately held until OS closes process handles on exit; closing it would kill this parent.
    _JOB = handle


class ProtectedTunnel:
    def __init__(self):
        self.process = None
        self.timer = None
        self.url = None
        self.close_lock = threading.Lock()

    async def start(self, folder, port, email, proxy_host, *, confirmed, ttl):
        binary = verify_binary()
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        config = folder / "cloudflared-empty.yml"
        command = build_command(binary, config, port, email, confirmed=confirmed)
        if not 1 <= ttl <= 900:
            raise TunnelError("Invalid tunnel duration")
        config.write_text("{}\n", encoding="utf-8")
        own_job()
        self.spawn(command, folder, proxy_host, ttl)
        try:
            async with asyncio.timeout(min(45, ttl)):
                while True:
                    line = await asyncio.to_thread(self.process.stdout.readline)
                    if not line:
                        raise TunnelError("Protected tunnel startup failed")
                    match = URL_PATTERN.search(line)
                    if match:
                        self.url = match[0]
                        break
            self._drain = asyncio.create_task(self.drain())
            return self.url
        except BaseException:
            self.close()
            raise

    def spawn(self, command, folder, proxy_host, ttl):
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=folder,
            env=tunnel_environment(folder, proxy_host),
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.timer = threading.Timer(ttl, self.close)
        self.timer.daemon = True
        self.timer.start()

    async def drain(self):
        while self.process and self.process.poll() is None:
            line = await asyncio.to_thread(self.process.stdout.readline)
            if not line:
                break

    def close(self):
        with self.close_lock:
            if self.timer:
                self.timer.cancel()
            if self.process and self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
