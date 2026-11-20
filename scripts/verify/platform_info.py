"""Record release identities and binary notices in the current installed environment."""

import hashlib
import importlib.metadata
import json
import platform
from pathlib import Path

import pypdfium2
from filquora_worker.fixtures import FONT_SHA


def inventory() -> dict[str, object]:
    dist = importlib.metadata.distribution("pypdfium2")
    notices = {}
    for name in dist.files or []:
        if "BUILD_LICENSES" in name.parts:
            notices[name.name] = hashlib.sha256(Path(str(name.locate())).read_bytes()).hexdigest()
    return {
        "platform": platform.system(),
        "architecture": platform.machine(),
        "python": platform.python_version(),
        "pdfium": str(pypdfium2.PDFIUM_INFO),
        "pypdfium2": dist.version,
        "binary_notice_hashes": notices,
        "fixture_font_sha256": FONT_SHA,
    }


if __name__ == "__main__":
    print(json.dumps(inventory(), indent=2, sort_keys=True))
