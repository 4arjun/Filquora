"""Controlled resource exhaustion and clean restart under the real OCR profile."""

import json
import os
import subprocess
from pathlib import Path

from filquora_worker.launcher import command


def main() -> None:
    image = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", "filquora-ocr:part4"], text=True
    ).strip()
    name = "fq-ocr-budget-" + str(os.getpid())
    args = command(image, name, visual=True)
    # The probe replaces only the workload, retaining production isolation limits.
    proc = subprocess.run(
        args[:-1] + ["--entrypoint", "python", image, "-c", "x=bytearray(2*1024**3)"],
        capture_output=True,
        timeout=40,
    )
    assert proc.returncode == 137, proc.returncode
    assert not subprocess.check_output(
        ["docker", "ps", "-aq", "--filter", "name=^/" + name + "$"], text=True
    ).strip()
    # A fresh attempt must still start after the killed attempt.
    clean = subprocess.run(
        args[:-1] + ["--entrypoint", "python", image, "-c", "print('READY')"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert clean.returncode == 0 and clean.stdout.strip() == "READY"
    report = {
        "memory_exhaustion_exit": proc.returncode,
        "container_cleanup": True,
        "fresh_attempt_ready": True,
    }
    Path("benchmarks/reports/ocr-resource-failures.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
