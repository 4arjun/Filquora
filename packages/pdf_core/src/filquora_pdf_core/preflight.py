"""Sandbox-only, non-rendering preflight. Inspect object types without extracting page text."""

import time
from collections.abc import Callable
from contextlib import closing
from importlib.metadata import version
from pathlib import Path

import pypdfium2 as pdfium
from filquora_contracts.ingestion import Disposition, Finding, PageInspection, Summary, Task
from pypdf import PdfReader
from pypdf.errors import DependencyError
from pypdfium2.version import PDFIUM_INFO

from .manifest import LIMITS as LIMITS
from .manifest import inspect_page


def inspect(
    path: Path, task: Task, password: str | None, emit: Callable[[PageInspection], None]
) -> Summary:
    start = time.monotonic()
    findings: set[Finding] = set()
    count = None
    completed = 0

    def done(outcome: Disposition) -> Summary:
        return Summary(
            task=task,
            disposition=outcome,
            findings=sorted(findings),
            features={
                "attachments": "OBSERVED" if "ATTACHMENT" in findings else "UNKNOWN",
                "actions": "OBSERVED" if "ACTION" in findings else "UNKNOWN",
                "external_references": "OBSERVED"
                if "EXTERNAL_REFERENCE" in findings
                else "UNKNOWN",
                "annotations": "OBSERVED" if "ANNOTATION" in findings else "UNKNOWN",
            },
            page_count=count,
            completed_pages=completed,
            pypdf=version("pypdf"),
            binding=version("pypdfium2"),
            pdfium=str(PDFIUM_INFO),
            elapsed_seconds=time.monotonic() - start,
            limits=LIMITS,
        )

    with path.open("rb") as source:
        if not source.read(8).startswith(b"%PDF-"):
            findings.add("HEADER_MISSING")
            return done("NON_PDF")
        source.seek(max(0, task.size - 1024))
        if b"%%EOF" not in source.read(1024):
            findings.add("EOF_MISSING")
            return done("TRUNCATED")
    try:
        with path.open("rb") as stream, closing(PdfReader(stream, strict=True)) as reader:
            if reader.is_encrypted and (password is None or not reader.decrypt(password)):
                if password is None:
                    findings.add("PASSWORD_REQUIRED")
                    return done("PASSWORD_REQUIRED")
                findings.add("WRONG_PASSWORD")
                return done("WRONG_PASSWORD")
            root = reader.root_object
            if "/OpenAction" in root or "/AA" in root:
                findings.add("ACTION")
            names = root.get("/Names")
            if names:
                names = names.get_object()
                if "/EmbeddedFiles" in names:
                    findings.add("ATTACHMENT")
                if "/JavaScript" in names:
                    findings.add("ACTION")
            count = len(reader.pages)
            if not count:
                findings.add("EMPTY_DOCUMENT")
                return done("MALFORMED")
            if count > LIMITS["pages"]:
                findings.add("PAGE_LIMIT")
                return done("OVER_BUDGET")
            with (
                path.open("rb") as source,
                closing(pdfium.PdfDocument(source, password=password)) as doc,
            ):
                if len(doc) != count:
                    findings.add("PARSER_DISAGREEMENT")
                    return done("SUSPICIOUS")
                labels = reader.page_labels if "/PageLabels" in root else None
                for i, p in enumerate(reader.pages):
                    with closing(doc[i]) as page:
                        emit(
                            inspect_page(
                                p, page, task, i, labels[i][:128] if labels else None, findings
                            )
                        )
                    completed += 1
    except (DependencyError, NotImplementedError):
        findings.add("UNSUPPORTED_ENCRYPTION")
        return done("UNSUPPORTED")
    except MemoryError:
        findings.add("MEMORY_LIMIT")
        return done("PARTIAL" if completed else "OVER_BUDGET")
    except Exception:
        if count is None:
            try:
                with (
                    path.open("rb") as source,
                    closing(pdfium.PdfDocument(source, password=password)) as alternate,
                ):
                    if len(alternate) > 0:
                        findings.add("PARSER_DISAGREEMENT")
            except Exception:
                pass
        findings.add("INVALID_STRUCTURE")
        return done("PARTIAL" if completed else "MALFORMED")
    return done(
        "SUSPICIOUS"
        if findings.intersection(
            {"ACTION", "ATTACHMENT", "PARSER_DISAGREEMENT", "EXTERNAL_REFERENCE"}
        )
        else "VALID"
    )
