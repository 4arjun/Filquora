"""Inventory shipped notice paths and native binaries using installed wheel RECORD hashes."""

import json
import platform
from importlib.metadata import distribution
from typing import Any

NAMES = (
    "fastapi",
    "uvicorn",
    "sqlalchemy",
    "alembic",
    "psycopg",
    "psycopg-binary",
    "boto3",
    "botocore",
    "cryptography",
    "httpx",
    "anyio",
    "annotated-doc",
    "certifi",
    "cffi",
    "click",
    "h11",
    "httpcore",
    "idna",
    "jmespath",
    "mako",
    "markupsafe",
    "opentelemetry-api",
    "pycparser",
    "python-dateutil",
    "s3transfer",
    "six",
    "starlette",
    "urllib3",
)


def inventory() -> dict[str, Any]:
    packages = []
    for name in NAMES:
        dist = distribution(name)
        meta = dist.metadata
        files = {
            str(p): f"{p.hash.mode}={p.hash.value}" if p.hash else None
            for p in dist.files or []
            if "license" in str(p).lower()
            or "sbom" in str(p).lower()
            or "copying" in str(p).lower()
            or "notice" in str(p).lower()
            or ".so" in p.name
            or p.suffix == ".dylib"
        }
        short = (meta.get_all("License-Expression", []) or meta.get_all("License", []) or [""])[0]
        packages.append(
            {
                "distribution": name,
                "version": dist.version,
                "license_metadata": short.splitlines()[0][:150] if short else None,
                "classifiers": [
                    v for v in meta.get_all("Classifier", []) if v.startswith("License ::")
                ],
                "project_urls": meta.get_all("Project-URL", []),
                "wheel_record": files,
            }
        )
    return {"platform": platform.system(), "architecture": platform.machine(), "packages": packages}


if __name__ == "__main__":
    print(json.dumps(inventory(), sort_keys=True, indent=2))
