"""Sample identity-checked Indian filings using the production sandbox profile."""

import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

from filquora_contracts.ingestion import Task
from filquora_contracts.structural import StructuralPage
from filquora_worker.launcher import command
from filquora_worker.structural import frame
from filquora_worker.structural_benchmark import window_errors


def main() -> None:
    docs = json.loads(Path("benchmarks/manifests/india-v1.json").read_text())["documents"]
    image = subprocess.check_output(
        ["docker", "image", "inspect", "filquora-sandbox:dev", "--format", "{{.Id}}"], text=True
    ).strip()
    reference = json.loads(Path("benchmarks/manifests/structural-review.json").read_text())
    scores = []
    results = []
    for i, (doc, indices) in enumerate(zip(docs, [(0, 1), (0, 300), (0, 10)], strict=True)):
        with Path(f".local/part3-india-{i}.pdf").open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
            assert digest == doc["sha256"]
            task = Task(
                tenant=uuid4(),
                document=uuid4(),
                version=uuid4(),
                attempt=uuid4(),
                sha256=digest,
                size=source.seek(0, 2),
            )
            for index in indices:
                with tempfile.TemporaryFile() as payload, tempfile.TemporaryFile() as response:
                    payload.write(
                        json.dumps(
                            {"task": task.model_dump(mode="json"), "structural_page": index}
                        ).encode()
                        + b"\n"
                    )
                    source.seek(0)
                    shutil.copyfileobj(source, payload, 131072)
                    payload.seek(0)
                    run = subprocess.run(
                        command(image, "fq-corpus-" + uuid4().hex),
                        stdin=payload,
                        stdout=response,
                        stderr=subprocess.DEVNULL,
                        timeout=105,
                    )
                    result = {
                        "company": doc["company"],
                        "source_sha256": digest,
                        "page_index": index,
                        "exit": run.returncode,
                    }
                    if run.returncode == 0:
                        response.seek(0)
                        assert response.readline(32) == b"READY\n"
                        row = StructuralPage.model_validate_json(frame(response, 8 << 20))
                        png = frame(response, 16 << 20)
                        review = Path(".local/structural-review")
                        review.mkdir(exist_ok=True)
                        (review / f"india-{i}-page-{index}.png").write_bytes(png)
                        if (
                            reference["source_sha256"] == digest
                            and reference["page_index"] == index
                            and reference["review_status"]
                            == "transcripts_and_table_locations_confirmed"
                        ):
                            for item in reference["items"]:
                                errors, denom, observed = window_errors(
                                    row, item["text"], item["box"]
                                )
                                scores.append(
                                    {
                                        "reference": item["text"],
                                        "reference_characters": denom,
                                        "observed_characters": observed,
                                        "edit_distance": errors,
                                        "exact": errors == 0,
                                    }
                                )
                        result.update(
                            routing=row.routing,
                            glyph_count=len(row.glyphs),
                            region_count=len(row.regions),
                            issues=row.issues,
                            analysis_seconds=row.analysis_seconds,
                            peak_rss_bytes=row.peak_rss_bytes,
                            png_bytes=len(png),
                        )
                    results.append(result)
    print(
        json.dumps(
            {
                "image": image,
                "reviewed_windows": scores,
                "reviewed_source": reference["source_sha256"],
                "reviewed_page_index": reference["page_index"],
                "samples": results,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
