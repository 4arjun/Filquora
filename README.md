# Filquora · financial document intelligence

Part 1 provides an offline document workbench. It preserves original PDF identities, records reversible source coordinates, generates annotated synthetic filings and measures a native-text baseline. All financial numbers in the synthetic samples are fictional.

Part 2 adds authenticated uploads, immutable originals and a page-by-page PDF inspection manifest. The [ingestion walkthrough](docs/ingestion.md) includes a local stack, the four-spread Jubilant example, API routes and recovery procedures.

Part 3 adds native glyph observations, page renders and region crops to completed uploads. See the [structural analysis walkthrough](docs/structural-analysis.md) for a sample run, interpretation and coverage.

## Install and run

Use CPython 3.11.18 and uv 0.12.10. The first sync needs access to the package index. From the repository root:

```sh
python3.11 -m venv /tmp/filquora-uv
/tmp/filquora-uv/bin/python -m pip install uv==0.12.10
export PATH="/tmp/filquora-uv/bin:$PATH"
uv sync --locked --all-packages --group dev
uv build --all-packages
uv run --locked --offline filquora schemas export
uv run --locked --offline filquora fixtures generate
uv run --locked --offline filquora verify
uv run --locked --offline filquora benchmark run
```

The fixture and benchmark paths default to this repository. The CLI accepts `--root DIRECTORY` before its subcommand. Fixture and benchmark commands accept `--output DIRECTORY`. Use a separate directory for modified fixture recipes. See [fixture recipes](scripts/fixtures/README.md).

To evaluate already aligned financial slots against a different reviewed reference:

```sh
uv run --locked --offline filquora benchmark score \
  --reference benchmarks/manifests/control-reference.json \
  --predictions benchmarks/manifests/control-prediction.json \
  --output .local/scored
```

## Verification

```sh
uv run --locked ruff check .
uv run --locked mypy
uv run --locked pytest
sh scripts/verify/gates.sh
docker build --platform linux/amd64 -f infra/docker/Dockerfile -t filquora-part1 .
docker run --rm --platform linux/amd64 --network none --memory 2g filquora-part1
```

To reproduce the clean-run comparison:

```sh
for run in first second; do
  docker run --rm --platform linux/amd64 --network none --memory 2g filquora-part1 \
    python scripts/verify/reproduce.py > "/tmp/filquora-$run.txt"
done
diff -u /tmp/filquora-first.txt /tmp/filquora-second.txt
```

## Repository tree

```text
apps/
  api/                JSON Schema export interface
  worker/             CLI, synthetic authoring, verification and benchmark orchestration
packages/
  contracts/          v1 records, evidence and extraction revision validation
  evaluation/         text and financial-slot scorers
  financial_types/    reporting states, exact amounts and periods
  geometry/           page spaces, polygons and homogeneous transforms
  pdf_core/           local artifact store, isolated PDF jobs and revision capture
tests/
  unit/               geometry, types, linkage, scoring and integrity invariants
  integration/        real PDF renders, limits, provenance and CLI acceptance
  synthetic/          reproducible PDFs, annotated scenes, previews and lineage
benchmarks/
  manifests/          India corpus metadata, independent transcript and scorer controls
  reports/            quality, machine observations and acceptance results
docs/
  architecture/       package boundaries, geometry, contract schemas and full file inventory
  decisions/          eleven architecture decisions
  edge_cases/         machine-readable registry and required-case coverage map
  licenses/           releases, weight metadata, font notice and platform evidence
scripts/
  fixtures/           generator usage and recipe controls
  verify/             offline gates, clean-run fingerprints and binary inventory
infra/docker/         Linux reference image
.github/workflows/    Linux offline and macOS compatibility gates
```

[Architecture and data flow](docs/architecture/design.md) · [Geometry specification](docs/architecture/geometry.md) · [Complete file inventory](docs/architecture/inventory.txt) · [Acceptance results](benchmarks/reports/acceptance.md)

## Inspect the deliverables

- Open [the rotated table](tests/synthetic/rotated.pdf), [its ground truth](tests/synthetic/rotated.truth.json) and [the source-coordinate overlay](tests/synthetic/rotated-overlay.png). Inspect [the lineage manifest](tests/synthetic/lineage.json) for parent and output hashes.
- Compare [the native-text benchmark](benchmarks/reports/quality.md) with [machine-readable counts](benchmarks/reports/quality.json). Host-specific latency and memory observations are recorded separately in [observations.json](benchmarks/reports/observations.json).
- Read [the India manifest](benchmarks/manifests/india-v1.json) for the three verified public filings. They have no reviewed financial annotations. No public filing bytes are included. The [edge-case registry](docs/edge_cases/registry.json) distinguishes executable fixture coverage from planned regressions.
- Review [the dependency inventory](docs/licenses/dependencies.json) before selecting additional engines. The publisher checksums are recorded separately from local binary inspection. Model acquisition and external inference require separate approval.

## NOT IMPLEMENTED

General financial extraction or publication, OCR and visual-language inference, layout and table recognition, independent real-world financial annotations, automatic entity/concept resolution, automated PDF repair, non-planar dewarping, GriTS and other advanced structure metrics, XBRL ingestion and reconciliation, review UI, Excel export, hosted services, production tenant authentication, PostgreSQL and S3 adapters. The local native-text baseline does not supply glyph-level evidence or infer facts. A positive synthetic score establishes behavior only on its stated population.
