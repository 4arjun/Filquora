# Part 4 visual OCR pilot

The current branch contains an executable OCR pilot and tenant-scoped service integration. The recorded synthetic pilot gates pass. Full release verification is tracked separately below. The machine-readable synthetic verdict is in `benchmarks/reports/ocr-acceptance.json`. The numerical thresholds in `benchmarks/manifests/ocr-pilot-v1.json` were fixed before the held-out inference run.

## Revised implementation requirements

The initial tranche budgets are configurable through `FQ_OCR_TRANCHE_PAGES` and `FQ_OCR_TRANCHE_SECONDS`, defaulting to 100 pages and 1,800 seconds. Each scheduled unit reserves 555 wall seconds for three possible 185-second attempts. A resume request schedules another tranche after current jobs finish. Page status includes every physical page, with explicit unprocessed entries. Region cursors retain deferred detection work. Failed and cancelled jobs use the existing authorized retry operation.

Every component of the synthetic spread has a coverage denominator. Tables have separate exact-number and direction scores. The evaluator matches geometry one-to-one before comparing strings. Extra groups contribute to character and word errors. Successful model execution leaves page coverage unverified. A deliberately empty detector over visible ink is an executable omission control.

Routing uses local raster regions and native mapping or invisible-text findings. Broad page issue labels do not escalate an entire document. Routing false positives and false negatives are measured in `ocr-routing.json`. Automatic OCR enqueue after ingestion is disabled. A tenant explicitly requests the pilot through the resume endpoint.

The evidence ZIP contains the original input raster, crops, orientation hypotheses, preprocessing variants, raw detector and recognizer records, model identities, and transforms to the original page. Competing readings remain present. Cross-crop disagreement retains all members. No financial facts are created.

## Implementation

`packages/contracts/.../visual.py` defines versioned requests, stages, readings and results. `packages/visual_ocr` supplies independent detector/recognizer ports, Paddle and Tesseract adapters, perspective rectification, local quarter-turn hypotheses, contrast alternatives, residual-ink checks and geometric reconciliation.

The detector produces line quadrilaterals. Each line is rectified independently. Geometry chooses an initial horizontal or vertical axis, followed by opposing direction hypotheses. Within-engine recognition differences and nearby independently detected lines contribute to direction selection. Nearby support indices remain recorded. Sparse or conflicting cases retain ambiguous direction. Scores from different engines are preserved independently.

Migration 0007 adds forced-RLS OCR plans, regions and attempts. The queue worker obtains verified Part 3 rasters and calls the restricted launcher. It stores results only with a live fencing token, checks tenant quota, and advances the cursor transactionally. Originals and page analysis retain their existing interfaces. OCR evidence currently uses PostgreSQL bytea and has a 32 MiB per-attempt ceiling.

The launcher uses a fixed image ID, network denial, non-root identity, a read-only root, dropped capabilities, no-new-privileges, seccomp, 64 PIDs, 1.5 GiB memory, one CPU and a 185-second outer deadline. Each sandbox initializes its models once per attempt. Only the trusted launcher accesses the container engine.

## Running the pilot

Run from the repository root.

```sh
uv sync --locked --all-packages --group dev
uv run --locked --offline ruff check .
uv run --locked --offline mypy
uv run --locked --offline pytest
uv run --locked --offline filquora verify
uv run --locked --offline filquora benchmark run
```

Provisioning needs the approved network and disk allowance. The optional inference environment is independent of the application environment.

```sh
uv venv --python 3.11.18 .local/ocr-env
uv pip sync --python .local/ocr-env/bin/python --require-hashes infra/ocr/macos.lock
python3 scripts/ocr/provision.py .local/ocr-models
uv run --offline python scripts/ocr/fixtures.py .local/ocr-pilot
sh scripts/ocr/local.sh scripts/ocr/local_run.py   .local/ocr-pilot/financial-4903.pdf .local/ocr-pilot/local_orientation
uv run --offline python scripts/ocr/score.py   .local/ocr-pilot/financial-4903.truth.json   .local/ocr-pilot/local_orientation benchmarks/reports/ocr-local_orientation.json
uv run --offline python scripts/ocr/acceptance.py
```

The acceptance command reports synthetic_pilot_accepted and exits 1 while any measured pilot gate fails. It certifies the declared synthetic population only. Optional inference scripts operate on trusted local benchmark files. Production processing uses Part 3's canonical mapping and the restricted sandbox.

Linux builds include pinned Tesseract source and English traineddata. macOS Tesseract was built from the same source revision against local Leptonica 1.87.0. Linux used Leptonica 1.82.0. Both native identities are recorded in engine results.

```sh
docker build --platform linux/amd64   --build-context ocrmodels=.local/ocr-models   -f infra/docker/Ocr.Dockerfile -t filquora-ocr:part4 .
uv run --offline python scripts/ocr/sandbox_check.py
uv run --offline python scripts/ocr/confinement.py
export FQ_OCR_IMAGE="$(docker image inspect --format '{{.Id}}' filquora-ocr:part4)"
sh scripts/ingestion/dev.sh up
uv run --offline python -m scripts.ocr.service_check
```

The service operations are POST `/v1/documents/{doc}/versions/{version}/ocr/resume`, GET `.../ocr`, and GET `.../ocr/attempts/{job}/evidence`. Status supports `start` and `region_offset` pagination. Upload permission authorizes scheduling and read permission authorizes status and evidence. Foreign identifiers return 404.

## Observed results and outstanding work

The held-out local-orientation configuration matched 106/108 synthetic numeric strings and 123/123 annotated lines. After visible-ink measurement and label-fragment hypotheses, the latest run recorded 16 edits over 1,181 reference characters (1.35%). Two numeric readings remain disputed after retaining conflicting clipped fragments. Fragment readings remain stored with their complete overlapping observation. This result applies to the synthetic pilot population.

Routing now detects five of five intended OCR cases with zero false positives across three clean cases. The PDF sandbox checks for multiple source character codes mapping to the same decimal digit. It requests local visual verification on affected lines. Alternate glyphs can legitimately share a character, so this signal is retained as a risk observation. It does not identify the correct reading. This small synthetic population does not establish real-report routing accuracy.

All four Jubilant screenshot spreads were processed. The private evidence and overlays are under `.local/ocr-pilot/jubilant`. Their accuracy has no independently reviewed full-page denominator. The three previously reviewed Tata windows matched the heading and left both borrowing values unresolved. The report records one exact match among those three windows. Approximate review windows do not certify exact polygon boundaries.

Real-inference controls preserve financial character confusions and test model-hash mismatch, corrupt raster rejection, detector omissions, and continuation after a one-line budget. One independently located landmark was tested after perspective rectification and four rotations, with approximately 0.217 pixel error. It does not establish polygon accuracy throughout every real page.

The service test verified scheduling, three foreign-tenant denials, original document identity, and hashes of every image inside the returned archive. The sandbox probe verified network denial, read-only root and models, non-root execution, capabilities, seccomp, absence of storage/database credentials, memory and PID limits.

Remaining scope includes broader omission controls, real-report routing calibration, automatic resolution escalation, and additional degradation fixtures. GPU inference and GPU out-of-memory recovery are unmeasured. The enabled recognizer is English. Curved-page correction, handwriting, multilingual routing and document VLM fallback remain unsupported. The edge catalog distinguishes planned cases from executed controls.

Part 4 is not ready for release or merge while these acceptance and verification gaps remain.

The local macOS regression run after the routing fix passed 110 tests with one Linux-only skip. The Linux reference container passed 104 tests before the additional crop-fragment test was added. That fragment test also passed locally. Ruff and strict mypy passed. Hosted Linux, macOS, ingestion and OCR verification passed at commit 49853386c7cc892d3a12ef78d66fac3956f9cb8e. Later changes require their own hosted result.

Additional local failure controls verified memory exhaustion (exit 137), container cleanup, successful fresh-attempt startup, cross-tenant cancellation denial, rejection of a cancelled publication lease and retry exhaustion. Run scripts/ocr/failure_checks.py and scripts/ocr/queue_checks.py in the documented environment.

The original Part 1 rotated-table fixture is evaluated by scripts/ocr/flagship.py using scene transcripts and independently obtained native ink boxes. It recovered 20/20 annotated lines, 7/7 numbers and all three independently oriented headers. Character edit count was 2/248, from spacing. The geometry correction records a visible-ink outline while preserving raw detection quadrilaterals and image crops. Adjacent alphabetic label fragments may form explicit line hypotheses, with all source observations retained. Digits and financial symbols prevent this joining.

Seven deterministic degradation probes are recorded in benchmarks/reports/ocr-degradation.json. Six recovered both reference lines. Partial scan loss recovered one of two, with coverage remaining UNVERIFIED. These probes are measured cases with explicit denominators, and do not certify arbitrary degraded pages.
