"""Download the pinned portable tool; never opens a tunnel or changes Windows configuration."""

import hashlib
import json
import os
import urllib.request
import uuid

from craft_hunter.protected_tunnel import BINARY, SHA256, VERSION, diagnostic

url = (
    "https://github.com/cloudflare/cloudflared/releases/download/"
    + VERSION
    + "/cloudflared-windows-amd64.exe"
)
if not BINARY.exists():
    BINARY.parent.mkdir(parents=True, exist_ok=True)
    temporary = BINARY.with_name("download-" + uuid.uuid4().hex)
    try:
        with urllib.request.urlopen(url, timeout=30) as response, temporary.open("xb") as output:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
        if hashlib.sha256(temporary.read_bytes()).hexdigest() != SHA256:
            raise SystemExit("Checksum mismatch; downloaded binary must not execute")
        os.replace(temporary, BINARY)
    finally:
        temporary.unlink(missing_ok=True)
print(json.dumps(diagnostic(), indent=2))
