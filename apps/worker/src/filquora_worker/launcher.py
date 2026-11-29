"""Trusted host broker. The only process in ingestion that can invoke the container engine."""

import asyncio
import json
import os
import re
import subprocess
from pathlib import Path
from uuid import uuid4

from filquora_contracts.ingestion import Task


def command(image: str, name: str, *, visual: bool = False) -> list[str]:
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise ValueError("fixed local sandbox image ID required")
    args = [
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
        "--pids-limit=64" if visual else "--pids-limit=24",
        "--memory=1536m" if visual else "--memory=768m",
        "--memory-swap=1536m" if visual else "--memory-swap=768m",
        "--cpus=1",
        "--ulimit",
        "core=0:0",
        "--ulimit",
        "cpu=165:175" if visual else "cpu=80:85",
        "--ulimit",
        "nofile=64:64",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=272m,mode=1777",
        "--log-driver=none",
        "--entrypoint",
        "/opt/sandbox/bin/python",
        image,
        "-I",
        "-m",
        "filquora_pdf_core.sandbox_entry",
    ]

    if visual:
        args = args[: args.index("--entrypoint")] + [image]
    return args


async def serve(path: Path, image: str) -> None:
    slots = asyncio.Semaphore(2)

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        proc = None
        name = "fq-inspect-" + uuid4().hex
        try:
            async with asyncio.timeout(185) as deadline:
                if slots.locked():
                    return
                async with slots:
                    header = await reader.readline()
                    if len(header) > 4096:
                        return
                    message = json.loads(header)
                    probe = message == {"probe": True}
                    visual = message.get("op") == "visual.v1"
                    selected = os.getenv("FQ_OCR_IMAGE", "") if visual else image
                    if not visual:
                        deadline.reschedule(asyncio.get_running_loop().time() + 100)
                    task = None if probe or visual else Task.model_validate(message["task"])
                    remaining = 0
                    if visual:
                        if set(message) != {"op", "request_bytes", "raster_bytes"}:
                            return
                        n, size = message["request_bytes"], message["raster_bytes"]
                        if (
                            type(n) is not int
                            or type(size) is not int
                            or not 0 < n <= 1 << 20
                            or not 0 < size <= 16 << 20
                        ):
                            return
                        remaining = n + size
                    elif task:
                        remaining = task.size
                    proc = await asyncio.create_subprocess_exec(
                        *command(selected, name, visual=visual),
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
                    proc.stdin.write(header)
                    while remaining:
                        block = await reader.read(min(remaining, 131072))
                        if not block:
                            return
                        proc.stdin.write(block)
                        await proc.stdin.drain()
                        remaining -= len(block)
                    proc.stdin.close()
                    if visual or "structural_page" in message:
                        for maximum in (4096, 32 << 20) if visual else (8 << 20, 16 << 20):
                            size_header = await proc.stdout.readline()
                            if not size_header:
                                break
                            if size_header in (b"LIMIT\n", b"MEMORY_LIMIT\n"):
                                writer.write(size_header)
                                await writer.drain()
                                return
                            if not size_header.startswith(b"BLOB ") or len(size_header) > 64:
                                return
                            remaining = int(size_header[5:])
                            if not 0 < remaining <= maximum:
                                return
                            writer.write(f"BLOB {remaining}\n".encode())
                            while remaining:
                                piece = await proc.stdout.readexactly(min(65536, remaining))
                                remaining -= len(piece)
                                writer.write(piece)
                                await writer.drain()
                    total = 0
                    while block := await proc.stdout.readline():
                        total += len(block)
                        if total > 16 << 20 or len(block) > 16384 or not block.endswith(b"\n"):
                            writer.write(b"OUTPUT_LIMIT\n")
                            await writer.drain()
                            return
                        writer.write(b"DATA " + block)
                        await writer.drain()
                    rc = await proc.wait()
                    end = {
                        0: b"END " + selected.encode(),
                        142: b"SANDBOX_TIMEOUT",
                        152: b"CPU_LIMIT",
                        137: b"SANDBOX_KILLED",
                    }.get(rc, b"PARSER_CRASH")
                    writer.write(end + b"\n")
                    await writer.drain()
        except TimeoutError:
            writer.write(b"SANDBOX_TIMEOUT\n")
        except (ConnectionError, asyncio.IncompleteReadError, ValueError, KeyError, OSError):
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
    if os.getenv("FQ_ENV") != "development":
        options = subprocess.check_output(
            ["docker", "info", "--format", "{{json .SecurityOptions}}"], text=True, timeout=10
        )
        if not any("rootless" in v for v in json.loads(options)):
            raise RuntimeError("rootless production engine required")
    asyncio.run(serve(Path(os.environ["FQ_LAUNCHER_SOCKET"]), os.environ["FQ_SANDBOX_IMAGE"]))


if __name__ == "__main__":
    main()
