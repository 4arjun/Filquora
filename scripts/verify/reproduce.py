"""Independent clean-run fingerprint, suitable for diff across two containers."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

from filquora_worker.fixtures import generate

if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        generate(root)
        for path in sorted(root.iterdir()):
            print(hashlib.sha256(path.read_bytes()).hexdigest(), path.name)
