"""Trusted host broker. The only process in ingestion that can invoke the container engine."""

import asyncio
import json
import os
import re
from pathlib import Path
from uuid import uuid4

from filquora_contracts.ingestion import Task


def command(image: str, name: str) -> list[str]:
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise ValueError("fixed local sandbox image ID required")
    return [
        "docker",
        "run",
        "--pull=never",
        "--rm",
        "-i",
        "--name",
        name,
        "--network=none",
        "--read-only",
        "--user=65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=24",
        "--memory=768m",
        "--memory-swap=768m",
        "--cpus=1",
        "--ulimit",
        "core=0:0",
        "--ulimit",
        "cpu=80:85",
        "--ulimit",
        "nofile=64:64",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=272m,mode=1777",
        "--log-driver=none",
        "--entrypoint",
        "/work/.venv/bin/python",
        image,
        "-I",
        "-m",
        "filquora_pdf_core.sandbox_entry",
    ]


async def serve(path: Path, image: str) -> None:
    slots = asyncio.Semaphore(2)

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        proc = None
        name = "fq-inspect-" + uuid4().hex
        try:
            async with asyncio.timeout(100):
                if slots.locked():
                    return
                async with slots:
                    header = await reader.readline()
                    if len(header) > 4096:
                        return
                    message = json.loads(header)
                    probe = message == {"probe": True}
                    task = None if probe else Task.model_validate(message["task"])
                    proc = await asyncio.create_subprocess_exec(
                        *command(image, name),
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    assert proc.stdin and proc.stdout
                    if await proc.stdout.readline() != b"READY\n":
                        return
                    if probe:
                        writer.write(b"READY\n")
                        await writer.drain()
                        return
                    assert task
                    proc.stdin.write(header)
                    remaining = task.size
                    while remaining:
                        block = await reader.read(min(remaining, 131072))
                        if not block:
                            return
                        proc.stdin.write(block)
                        await proc.stdin.drain()
                        remaining -= len(block)
                    proc.stdin.close()
                    total = 0
                    while block := await proc.stdout.read(65536):
                        total += len(block)
                        if total > 16 << 20:
                            return
                        writer.write(block)
                        await writer.drain()
                    if await proc.wait() == 0:
                        writer.write(b"END\n")
                        await writer.drain()
        except (TimeoutError, ConnectionError, ValueError, KeyError, OSError):
            pass
        finally:
            if proc:
                if proc.returncode is None:
                    # Killing the client alone can leave the container running.
                    killer = await asyncio.create_subprocess_exec(
                        "docker",
                        "rm",
                        "-f",
                        name,
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    await killer.wait()
                    await proc.wait()
            writer.close()

    path.unlink(missing_ok=True)
    server = await asyncio.start_unix_server(handle, str(path), limit=8192, backlog=4)
    os.chown(path, -1, 10001)
    path.chmod(0o660)
    async with server:
        await server.serve_forever()


def main() -> None:
    asyncio.run(serve(Path(os.environ["FQ_LAUNCHER_SOCKET"]), os.environ["FQ_SANDBOX_IMAGE"]))


if __name__ == "__main__":
    main()
