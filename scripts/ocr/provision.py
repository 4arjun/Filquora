"""Build-time only. Fetch pinned CPU artifacts with no document data or credentials."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def fetch(url: str, path: Path, digest: str, git_blob: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
    try:
        subprocess.run(
            [
                "curl",
                "-fsSL",
                "--retry",
                "2",
                "--max-time",
                "120",
                "--max-filesize",
                "12000000",
                url,
                "-o",
                str(name),
            ],
            check=True,
        )
        data = name.read_bytes()
        actual = (
            hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
            if git_blob
            else hashlib.sha256(data).hexdigest()
        )
        if actual != digest:
            raise ValueError("model digest mismatch")
        name.chmod(0o444)
        os.replace(name, path)
        print(path.name, hashlib.sha256(data).hexdigest())
    finally:
        name.unlink(missing_ok=True)


def main(directory: Path) -> None:
    manifest = Path("infra/ocr/models.json")
    for model, item in json.loads(manifest.read_text()).items():
        for file, digest in item["files"].items():
            fetch(
                f"https://huggingface.co/PaddlePaddle/{model}/resolve/{item['revision']}/{file}",
                directory / model / file,
                digest,
            )
    fetch(
        "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/87416418657359cb625c412a48b6e1d6d41c29bd/eng.traineddata",
        directory / "eng.traineddata",
        "bbef4675053b5b468cdb477053e28b1c698ba08e",
        True,
    )
    (directory / "models.json").write_bytes(manifest.read_bytes())


if __name__ == "__main__":
    main(Path(sys.argv[1]))
