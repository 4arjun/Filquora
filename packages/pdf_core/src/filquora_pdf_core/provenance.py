"""Publish a completed local job's original and renders, then validate its revision.
Artifact publication is content addressed. Repeating a partially completed capture is safe.
"""

from io import BytesIO
from pathlib import Path

from filquora_contracts.v1 import Document, DocumentVersion, Envelope, Revision

from .jobs import Result
from .store import ArtifactStoreV1


def capture_original(
    store: ArtifactStoreV1,
    source: Path,
    result: Result,
    images: tuple[bytes, ...],
    revision_id: str,
) -> Revision:
    req = result.request
    if len(images) != sum(p.render_sha256 is not None for p in result.pages):
        raise ValueError("render count mismatch")
    with source.open("rb") as handle:
        original = store.put(
            req.tenant_id, handle, limit=req.budget.input_bytes, expected=req.sha256
        )
    document = Document(tenant_id=req.tenant_id, id=req.document_id)
    version = DocumentVersion(
        tenant_id=req.tenant_id,
        id=req.version_id,
        document_id=req.document_id,
        sha256=original,
        original_sha256=original,
        derivation=None,
    )
    records: list[Envelope] = []

    def add(kind: str, identifier: str, **values: object) -> None:
        records.append(
            Envelope(
                kind=kind,
                data={
                    "id": identifier,
                    "tenant_id": req.tenant_id,
                    "document_version_id": version.id,
                    "revision_id": revision_id,
                    **values,
                },
            )
        )

    add(
        "EngineExecution",
        "execution",
        engine=result.engine,
        engine_version=result.engine_version,
        method=req.operation,
        trace_id=req.trace_id,
        stage_id=req.stage_id,
        outcome=result.outcome,
    )
    rendered = iter(images)
    for p in result.pages:
        page = f"page/{p.index}"
        space = page + "/physical"
        add("Page", page, physical_index=p.index, label=p.label, canonical_id=space)
        add(
            "PageCoordinateSystem",
            space,
            page_id=page,
            media_box=list(p.media),
            crop_box=list(p.crop),
            user_unit=p.unit,
            rotation=p.rotation,
        )
        if p.render_sha256:
            if p.render_size is None or p.canonical_to_pixel is None:
                raise ValueError("render geometry unavailable")
            output_id = page + "/render"
            sha = store.put(
                req.tenant_id,
                BytesIO(next(rendered)),
                limit=req.budget.temp_bytes,
                expected=p.render_sha256,
            )
            transform = page + "/display"
            add(
                "GeometricTransform",
                transform,
                page_id=page,
                mapping={
                    "source": space,
                    "target": output_id,
                    "matrix": list(p.canonical_to_pixel),
                },
            )
            add(
                "PageRender",
                output_id,
                page_id=page,
                sha256=sha,
                width=p.render_size[0],
                height=p.render_size[1],
                dpi=req.dpi,
                execution_id="execution",
                transform_ids=[transform],
            )
    for index, code in enumerate(result.issues):
        add("ExtractionIssue", f"issue/{index}", code=code, candidate_id=None, severity="error")
    return Revision(document=document, version=version, id=revision_id, records=tuple(records))
