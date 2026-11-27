# Structural analysis

A completed Part 2 inspection creates one fenced structural job per physical page. The parser runs inside the existing Linux sandbox with the hash-verified original. A failed page leaves successful sibling results accessible. Documents inspected before these migrations require a fresh upload for automatic analysis.

## Try it locally

From the repository root, after installing the locked workspace, run the following commands.

```sh
sh scripts/ingestion/dev.sh up
python3 scripts/ingestion/smoke.py tests/synthetic/raster-control.pdf
python3 -m scripts.ingestion.structural_checks
uv run --locked --offline filquora benchmark structural
```

The smoke command uploads an image-only PDF through both transports and checks each PNG digest, the OCR routing recommendation and cross-tenant denial. It prints each version URL. To try the four-spread Jubilant PDF on the original development machine, substitute `.local/jubilant-check/screenshot-pages.pdf`. The screenshot PDF and issuer originals are private local inputs. The structural checks command uses a native-text fixture, requests a 300-DPI object crop twice, and checks job identity and cache isolation.

Append `/analysis` to the version URL and GET it under `/v1` with the same tenant API key used for that upload. Follow each page job to `DONE`, or inspect its error. The analysis response lists up to 50 page jobs and supplies the next cursor. GET `/analysis/pages/0` for the first observation and GET `/analysis/pages/0/render.png` for its image. POST to `/analysis/pages/0/crops/{source_object}` using an object listed under `regions`. GET the same URL for status and append `/render.png` for the finished crop. The service returns a pending response while the raster is being produced. For password-protected versions, each page has a dedicated password submission route and uses the Part 2 single-use vault. Encrypted crop jobs are unsupported.

## Evidence and storage

The independently versioned schema is [structural.v1](architecture/schemas/structural.v1.json). The task identifies the tenant, version, original hash, job and attempt. Array indices identify objects and glyphs within a page. Objects retain their Form parent and local transform. Regions have source polygons and a canonical-to-local transform. Glyph array order follows PDFium text-page enumeration. Candidate lines and orientation-specific reading orders carry hypotheses. Physical highlighting uses the Part 1 top-left coordinate system and the raster-specific canonical-to-pixel matrix.

PDFium provides rendering, character positions and object observations. Pypdf provides an independent page-box interpretation. Pillow generates PNGs and projection profiles. The dependency set and binary licenses are inherited from Parts 1 and 2. PaddleOCR and Docling adapters can consume a raster plus its inverse transform to return observations in original-page coordinates. Neither adapter runs in this release.

Migrations 0003 through 0006 add page observations, crops and tenant-scoped cache indices with integrity digests. Images and observations are stored transactionally in PostgreSQL under forced row-level security. Cache identity covers the source hash, page, requested region and sandbox image. Reuse avoids a render, while each version still consumes storage quota. A lease fence protects publication. Rendering defaults to 150 DPI and can reduce resolution to meet the page budget. Crop requests target 300 DPI and reject oversized regions. The per-page limits include 20,000 characters, 10,000 objects and eight levels of Form traversal.

## Interpretation and verification

A PNG can contain an entire financial statement with zero native glyphs. On all four Jubilant spreads, the inspector recommended OCR. Table rows, amounts, periods and signs in those images require a later extraction stage. With a native PDF, compare the glyph bounds with the rendered page before using a value. Visibility checks can withhold characters on crowded pages, clipped objects or potential overlays. A plausible but incorrect Unicode mapping can survive these checks.

The [synthetic report](../benchmarks/reports/structural-synthetic.json) compares four fixtures at 72, 150 and 300 DPI. The baseline character denominator excludes whitespace. Regional orientation evidence comes from glyph geometry and coarse raster projection profiles. Graphics and ruling lines also influence those profiles. Object regions can correspond to portions of lines or images. Region semantics, reading order and orientation on real reports still need independent review.

The [Indian corpus report](../benchmarks/reports/structural-india.json) records page-level resource use and observation counts on six pages across three hash-verified filings. Run `uv run --locked python scripts/verify/structural_corpus.py` after building the stack and placing the three manifest originals at `.local/part3-india-{0,1,2}.pdf` in manifest order. Review renders are saved under `.local/structural-review/`. A reviewer confirmed three visible strings on physical page index 10 of the Tata Motors presentation. Using approximate windows around those strings, the evaluator recovered the heading exactly and returned zero visible native characters for both borrowings amounts. That gives one exact match in three windows and four edits in 23 nonspace characters. Box-edge accuracy and accuracy across the full filing remain unmeasured. See the [review scope](../benchmarks/manifests/structural-review.json).

For regression checks run `sh scripts/verify/gates.sh`. The [structural case registry](edge_cases/structural-v1.json) records Part 3 scenarios and executable oracles where available. Detailed clipping paths, mask semantics, signature appearance semantics, calibrated orientation confidence and distinguishing visually incorrect but plausible digits remain unsupported or unverified. Synthetic render timing and sandbox parse timing exclude upload and queue latency.

## Failure and geometry controls

The three-page mixed-budget fixture places clipped text, a rotated image, a hidden text layer, duplicate text objects, a caption and very small glyphs on the first page. The second page exceeds the glyph budget. The final page contains two vector strokes and shares its printed label with the other pages. See [the reproducible recipe](../scripts/fixtures/structural_cases.py) and [the independent geometry assertions](../tests/integration/test_structural.py).

The service test verifies that both eligible sibling pages publish, that the rejected page retains its budget error, and that racing retries admit one transition. It also injects missing PNG bytes and damaged cache metadata on records created by the test. A digest failure blocks access to a damaged PNG. A cache hit with damaged metadata triggers a fresh sandbox run. Native-crash, timeout, memory-error and interrupted-output unit controls inject responses at the launcher protocol boundary. Those tests measure failure handling at that boundary. The Linux stack runs the confinement, lease recovery and resource-limit checks separately.

The visual-axis warning compares oriented glyphs with local horizontal or vertical projection evidence. An image containing ruled lines can produce the same warning as a rotated text layer. Interpret it as a reason to inspect the image. Native text visibility and the cause of a withheld character remain uncertain without additional evidence.
