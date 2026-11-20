from pathlib import Path

from filquora_contracts.v1 import PageRender, Revision
from filquora_pdf_core.jobs import LocalPDF
from filquora_pdf_core.provenance import capture_original
from filquora_pdf_core.store import LocalArtifacts
from filquora_worker.fixtures import request


def test_capture_render_revision(tmp_path: Path) -> None:
    source = Path("tests/synthetic/rotated.pdf")
    result, images = LocalPDF().render(source, request(source, "render"))
    store = LocalArtifacts(tmp_path)
    revision = capture_original(store, source, result, images, "fixture-layout-v1")
    assert Revision.model_validate_json(revision.model_dump_json()) == revision
    assert capture_original(store, source, result, images, "fixture-layout-v1") == revision
    renders = [r.parse() for r in revision.records if r.kind == "PageRender"]
    assert len(renders) == 1 and isinstance(renders[0], PageRender)
    assert store.read("synthetic", renders[0].sha256, limit=10**7) == images[0]
