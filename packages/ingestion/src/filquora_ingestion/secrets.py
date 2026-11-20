"""Short-lived, one-use password handoff over a private Unix socket."""

import asyncio
import json
import os
import socket
import time
from pathlib import Path
from typing import Any
from uuid import UUID

from .contracts import Failure


class Vault:
    def __init__(self) -> None:
        self.entries: dict[tuple[UUID, ...], tuple[float, str]] = {}

    def process(self, m: dict[str, Any], now: float) -> str | None:
        self.entries = {k: v for k, v in self.entries.items() if v[0] > now}
        key = tuple(UUID(m[k]) for k in ("tenant", "version", "handle"))
        if m["op"] == "put":
            if len(self.entries) >= 256 or key in self.entries:
                raise Failure("PASSWORD_CAPACITY", 429)
            pwd = m["password"]
            if not isinstance(pwd, str) or not 1 <= len(pwd.encode()) <= 1024:
                raise ValueError("password size")
            self.entries[key] = (now + 300, pwd)
            return "STORED"
        if m["op"] != "take":
            raise ValueError("operation")
        return self.entries.pop(key, (0, None))[1] if key in self.entries else None


def exchange(op: str, t: UUID, v: UUID, handle: UUID, password: str | None = None) -> str | None:
    msg = json.dumps(
        {"op": op, "tenant": str(t), "version": str(v), "handle": str(handle), "password": password}
    )
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(3)
        s.connect(os.environ["FQ_VAULT_SOCKET"])
        s.sendall(msg.encode() + b"\n")
        with s.makefile("rb") as stream:
            reply = json.loads(stream.readline(8192))
    if reply["ok"] is not True:
        raise Failure("PASSWORD_CHANNEL_UNAVAILABLE", 503, True)
    value: str | None = reply["value"]
    return value


async def serve(path: Path) -> None:
    vault = Vault()

    async def handle(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(2):
                result = vault.process(json.loads(await r.readline()), time.monotonic())
                w.write(json.dumps({"ok": True, "value": result}).encode() + b"\n")
        except Exception:
            w.write(b'{"ok":false}\n')
        finally:
            await w.drain()
            w.close()

    path.unlink(missing_ok=True)
    server = await asyncio.start_unix_server(handle, str(path), limit=8192)
    path.chmod(0o600)
    async with server:
        while True:
            await asyncio.sleep(1)
            now = time.monotonic()
            vault.entries = {k: v for k, v in vault.entries.items() if v[0] > now}


if __name__ == "__main__":
    asyncio.run(serve(Path(os.environ["FQ_VAULT_SOCKET"])))
