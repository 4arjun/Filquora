"""Optional CPU adapters, initialized once per isolated attempt."""

import csv
import hashlib
import io
import json
import os
import subprocess
from importlib.metadata import version
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from PIL import Image

ENG_SHA = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode(image: Image.Image) -> bytes:
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


class Recognizer(Protocol):
    name: str
    identity: dict[str, object]

    def read(
        self, image: Image.Image, seconds: float
    ) -> tuple[str, float | None, dict[str, object]]: ...


class Detector(Protocol):
    def detect(self, image: Image.Image) -> dict[str, Any]: ...


class Paddle:
    name = "paddle"

    def __init__(self, root: Path, manifest: Path) -> None:
        from paddleocr import TextDetection, TextRecognition

        models = json.loads(manifest.read_bytes())
        for model, meta in models.items():
            for file, digest in meta["files"].items():
                if sha((root / model / file).read_bytes()) != digest:
                    raise ValueError("MODEL_INTEGRITY")
        packages = {
            p: version(p)
            for p in (
                "paddlepaddle",
                "paddleocr",
                "paddlex",
                "numpy",
                "opencv-contrib-python",
                "pillow",
            )
        }
        required = ("3.3.1", "3.7.0", "3.7.2", "1.26.4", "4.10.0.84", "13.0.0")
        if tuple(packages.values()) != required:
            raise ValueError("RUNTIME_IDENTITY")
        self.identity: dict[str, object] = {
            "adapter": "paddle.v1",
            "packages": packages,
            "models": models,
            "device": "cpu",
            "threads": 2,
            "mkldnn": False,
        }
        det, rec = "PP-OCRv5_mobile_det", "en_PP-OCRv5_mobile_rec"
        self.detector = TextDetection(
            model_name=det,
            model_dir=str(root / det),
            device="cpu",
            cpu_threads=2,
            enable_mkldnn=False,
        )
        self.recognizer = TextRecognition(
            model_name=rec,
            model_dir=str(root / rec),
            device="cpu",
            cpu_threads=2,
            enable_mkldnn=False,
        )

    def detect(self, image: Image.Image) -> dict[str, Any]:
        result: dict[str, Any] = self.detector.predict(np.array(image)[:, :, ::-1].copy())[0].json[
            "res"
        ]
        return result

    def read(
        self, image: Image.Image, seconds: float
    ) -> tuple[str, float | None, dict[str, object]]:
        result: dict[str, Any] = self.recognizer.predict(np.array(image)[:, :, ::-1].copy())[
            0
        ].json["res"]
        return result["rec_text"], result["rec_score"], result


class Tesseract:
    name = "tesseract"

    def __init__(self, root: Path) -> None:
        if sha((root / "eng.traineddata").read_bytes()) != ENG_SHA:
            raise ValueError("MODEL_INTEGRITY")
        self.root = root
        versions = subprocess.check_output(
            ["tesseract", "--version"], text=True, timeout=5
        ).splitlines()
        if versions[0] != "tesseract 5.5.5":
            raise ValueError("RUNTIME_IDENTITY")
        self.identity: dict[str, object] = {
            "adapter": "tesseract.v1",
            "versions": versions,
            "traineddata_sha256": ENG_SHA,
            "language": "eng",
            "psm": 7,
        }

    def read(
        self, image: Image.Image, seconds: float
    ) -> tuple[str, float | None, dict[str, object]]:
        proc = subprocess.run(
            [
                "tesseract",
                "stdin",
                "stdout",
                "--tessdata-dir",
                str(self.root),
                "-l",
                "eng",
                "--psm",
                "7",
                "-c",
                "tessedit_create_tsv=1",
            ],
            input=encode(image),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=seconds,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
        if len(proc.stdout) > 65536:
            raise ValueError("ENGINE_OUTPUT_LIMIT")
        raw = proc.stdout.decode()
        words = [
            r
            for r in csv.DictReader(io.StringIO(raw), delimiter="\t", quoting=csv.QUOTE_NONE)
            if r["level"] == "5"
        ]
        return " ".join(w["text"] for w in words), None, {"tsv": raw}
