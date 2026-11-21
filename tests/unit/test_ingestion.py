import hashlib
from pathlib import Path
from uuid import uuid4

import pytest
from filquora_contracts.ingestion import PageInspection, Task
from filquora_ingestion.contracts import CreateUpload
from filquora_ingestion.secrets import Vault
from filquora_pdf_core.preflight import LIMITS, inspect
from filquora_worker.launcher import command
from pydantic import ValidationError
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, NumberObject, RectangleObject


def task(path: Path) -> Task:
    with path.open("rb") as stream:
        sha = hashlib.file_digest(stream, "sha256").hexdigest()
    return Task(
        tenant=uuid4(),
        document=uuid4(),
        version=uuid4(),
        attempt=uuid4(),
        size=path.stat().st_size,
        sha256=sha,
    )


@pytest.mark.parametrize(
    "name,candidate",
    [
        ("raster-control", "SCANNED_CANDIDATE"),
        ("baseline", "NATIVE_TEXT_CANDIDATE"),
        ("hybrid-control", "HYBRID_CANDIDATE"),
    ],
)
def test_content_observations(name: str, candidate: str) -> None:
    p = Path("tests/synthetic") / (name + ".pdf")
    pages: list[PageInspection] = []
    s = inspect(p, task(p), None, pages.append)
    assert s.disposition == "VALID" and len(pages) == s.completed_pages == s.page_count == 1
    assert pages[0].candidate == candidate
    assert "Revenue" not in pages[0].model_dump_json()


def test_resolved_geometry(tmp_path: Path) -> None:
    p = tmp_path / "blank.pdf"
    with PdfWriter() as writer:
        page = writer.add_blank_page(200, 100)
        page.mediabox = RectangleObject((-10, -5, 190, 95))
        page.cropbox = RectangleObject((0, 0, 160, 80))
        page[NameObject("/UserUnit")] = NumberObject(2)
        page.rotate(90)
        writer.add_blank_page(100, 200)
        writer.write(p)
    pages: list[PageInspection] = []
    s = inspect(p, task(p), None, pages.append)
    assert s.disposition == "VALID" and s.page_count == 2
    assert pages[0].pixels_72 == (160, 320) and pages[0].pixels_150 == (334, 667)
    assert pages[0].media_points == (400, 200) and pages[1].media_points == (100, 200)
    assert pages[0].candidate == "EMPTY_CANDIDATE"


def test_encryption_and_independent_findings(tmp_path: Path) -> None:
    p = tmp_path / "protected.pdf"
    with PdfWriter() as w:
        w.add_blank_page(20, 30)
        w.add_attachment("sample.txt", b"sample")
        w.root_object[NameObject("/OpenAction")] = DictionaryObject()
        w.encrypt("test password", algorithm="AES-256")
        w.write(p)
    for pwd, want in (
        (None, "PASSWORD_REQUIRED"),
        ("incorrect", "WRONG_PASSWORD"),
        ("test password", "SUSPICIOUS"),
    ):
        s = inspect(p, task(p), pwd, lambda _: None)
        assert s.disposition == want
    assert set(s.findings) == {"ATTACHMENT", "ACTION"}


@pytest.mark.parametrize(
    "data,outcome",
    [(b"", "NON_PDF"), (b"%PDF-1.7\n", "TRUNCATED"), (b"%PDF-1.4\n%%EOF", "MALFORMED")],
)
def test_invalid_content(tmp_path: Path, data: bytes, outcome: str) -> None:
    p = tmp_path / "bad.pdf"
    p.write_bytes(data)
    s = inspect(p, task(p), None, lambda _: None)
    assert s.disposition == outcome and s.completed_pages == 0


def test_page_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(LIMITS, "pages", 1)
    p = Path("tests/synthetic/split.pdf")
    assert inspect(p, task(p), None, lambda _: None).disposition == "OVER_BUDGET"


def test_credentials_expire_and_consume() -> None:
    v = Vault()
    frame = {k: str(uuid4()) for k in ("tenant", "version", "handle")}
    v.process({**frame, "op": "put", "password": "sample"}, 0)
    assert v.process({**frame, "op": "take", "version": str(uuid4())}, 5) is None
    assert v.process({**frame, "op": "take"}, 299) == "sample"
    assert v.process({**frame, "op": "take"}, 299) is None
    v.process({**frame, "op": "put", "password": "sample"}, 300)
    assert v.process({**frame, "op": "take"}, 600) is None


def test_protocol_limits() -> None:
    with pytest.raises(ValidationError):
        CreateUpload(filename="₹" * 86)
    with pytest.raises(ValueError):
        command("moving:latest", "test")
    args = command("sha256:" + "1" * 64, "test")
    assert {"--network=none", "--read-only", "--memory=768m", "--cap-drop=ALL"} <= set(args)
    assert not any(arg.startswith(("--mount", "--volume", "--privileged")) for arg in args)


def test_part1_reference_bytes() -> None:
    import json

    reference = json.loads(Path("benchmarks/manifests/part1-compatibility.json").read_text())
    for name, expected in reference.items():
        assert hashlib.sha256(Path(name).read_bytes()).hexdigest() == expected, name
