# Part 2 dependency inventory

The lockfile records release artifacts and hashes. The macOS arm64 and Linux x86-64 ingestion inventories record wheel metadata, notice and SBOM paths, and RECORD digests for bundled libraries. Generate an inventory from the installed environment with `python scripts/verify/ingestion_notices.py`. Part 1's binary and font notices still apply.

| Component | Release | Distribution terms and use |
|---|---|---|
| FastAPI / Uvicorn | 0.165.0 / 0.54.0 | MIT / BSD-3-Clause. Authenticated HTTP service. |
| SQLAlchemy / Alembic | 2.1.9 / 1.20.1 | MIT. Transaction scopes and PostgreSQL migrations. |
| psycopg / psycopg-binary | 3.3.9 | LGPL-3.0-only. The binary wheel bundles libpq and platform-dependent libraries, including OpenSSL; keep wheel notices and review redistribution of the actual native payload. |
| boto3 / botocore | 1.44.7 | Apache-2.0. SigV4, versioned S3 operations and conditional PUT. |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause. AES PDF encryption support through pypdf. Wheel contains separate component SBOMs. |
| HTTPX | 0.28.1 | BSD-3-Clause. Development dependency. |
| PostgreSQL | 18 Bookworm | PostgreSQL License. The deployment image has additional OS component terms. The immutable index digest is in Compose. |
| MinIO server / mc | Source commits 9e49d5e7 / 7394ce0d | AGPL-3.0 family. Source-built development and CI services. The pinned Go builder, source revisions and Go module checksums are in the two development Dockerfiles and upstream go.sum files. |
| Docker CLI and Engine | CLI image pinned by digest | Apache-2.0 upstream code. The launcher image contains the Docker CLI. Docker Desktop use has separate product terms. |

The minimal parser image installs the locked PDF core and its dependencies. Service and development images include additional packages; keep their installed notices. Production object-storage provider terms, operating-system distributions, static native dependencies, and LGPL/AGPL redistribution obligations require review for the intended distribution. The archived MinIO source is used for the private test backend. No production MinIO deployment or model weights are included.
