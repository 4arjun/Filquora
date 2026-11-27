import fcntl
import hashlib
import json
import logging
import os
import resource
import signal
import sys
import time
from pathlib import Path

from filquora_contracts.ingestion import Task

from .preflight import inspect


def main() -> None:
    if sys.platform != "linux":
        raise RuntimeError("Linux sandbox required")
    logging.disable(logging.CRITICAL)
    # Enforce the mandatory runtime properties before accepting any bytes.
    signal.alarm(90)
    status = Path("/proc/self/status").read_text()
    flags = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    if (
        os.getuid() == 0
        or int(flags["CapEff"], 16)
        or int(flags["NoNewPrivs"]) != 1
        or int(flags["Seccomp"]) != 2
        or any(
            int(f.read_text(), 16) & 1
            for f in Path("/sys/class/net").glob("*/flags")
            if f.parent.name != "lo"
        )
        or int(Path("/sys/fs/cgroup/memory.max").read_text()) > 768 << 20
        or int(Path("/sys/fs/cgroup/pids.max").read_text()) > 24
        or not os.statvfs("/").f_flag & os.ST_RDONLY
    ):
        raise RuntimeError("sandbox profile unavailable")
    print("READY", flush=True)
    header = json.loads(sys.stdin.buffer.readline(4096))
    task = Task.model_validate(header["task"])
    # A sealed memfd cannot be rewritten or resized, even by its owner.
    with os.fdopen(os.memfd_create("original", os.MFD_ALLOW_SEALING), "w+b") as original:
        path = Path(f"/proc/self/fd/{original.fileno()}")
        sha = hashlib.sha256()
        remaining = task.size
        while remaining:
            block = sys.stdin.buffer.read(min(131072, remaining))
            if not block:
                raise ValueError("incomplete")
            original.write(block)
            sha.update(block)
            remaining -= len(block)
        original.flush()
        if sha.hexdigest() != task.sha256:
            raise ValueError("integrity")
        fcntl.fcntl(
            original,
            fcntl.F_ADD_SEALS,
            fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL,
        )
        original.seek(0)
        if "structural_page" in header:
            from .structural import StructuralLimit, analyze

            start = time.monotonic()
            try:
                page, png = analyze(
                    path,
                    task,
                    int(header["structural_page"]),
                    header.get("password"),
                    300 if header.get("region") is not None else 150,
                    header.get("region"),
                )
            except MemoryError:
                print("MEMORY_LIMIT", flush=True)
                return
            except StructuralLimit:
                print("LIMIT", flush=True)
                return
            page.analysis_seconds = time.monotonic() - start
            page.peak_rss_bytes = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
            for blob in (page.model_dump_json().encode(), png):
                sys.stdout.buffer.write(f"BLOB {len(blob)}\n".encode() + blob)
            sys.stdout.buffer.flush()
            return
        summary = inspect(
            path, task, header.get("password"), lambda p: print(p.model_dump_json(), flush=True)
        )
        print(summary.model_dump_json(), flush=True)


if __name__ == "__main__":
    main()
