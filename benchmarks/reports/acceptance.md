# Part 1 acceptance · 20 November 2026

| Gate | Observed result |
|---|---|
| Locked installation and build | CPython 3.11.18 and uv 0.12.10. All seven packages produced a wheel and source distribution. |
| Ruff and strict mypy | Both passed on macOS arm64 and Linux x86-64. Mypy checked 30 Python source files. |
| macOS test suite | 56 passed, one skipped in 7.43 seconds. The skipped test exercises the Linux process address-space limit. |
| Linux test suite | 57 passed in 33.73 seconds, including the address-space gate. The disposable container ran with networking disabled and a 2 GiB memory limit under Docker Desktop x86-64 emulation on Apple Silicon. |
| Contract and coverage verification | 26 v1 domain schemas plus the revision envelope exported and checked. The registry has 129 required cases and 12 additions. Twelve entries have executable synthetic-fixture coverage. The remaining 129 reserve future regression fixtures. |
| Geometry and visual checks | Property tests passed. Independent centroids passed the one-pixel tolerance at all four rotations with a displaced CropBox and UserUnit 2. The fractional-scale raster check passed. The flagship page was also rendered with Poppler and visually inspected alongside its PDFium evidence overlay. |
| Fixture reproducibility | Two fresh Linux containers generated identical SHA-256 fingerprints for all 25 outputs. The fingerprint file SHA-256 is a11962f984726202ba85e05850d99abf21b128b92a03055dbd002b248a5d21c5. All 11 PDFs and their 11 annotation files also matched across macOS and Linux. The two platform PNG encodings differ, as do the corresponding preview hashes in lineage.json. Their decoded RGB pixels match exactly. |
| Native benchmark | One attempted synthetic document completed. Zero character edits in 49 reference characters and zero word edits in six words. Quality output was deterministic across repeated runs. |
| Independent scorer control | Numeric exact match 1/3, digit sequence 2/3, sign 1/3, period 1/3, missing fact 1/3 and correct abstention 1/1. These counts match the independently specified errors. |
| Corpus | Three India-only filing identities, hashes and page counts recorded. Real-filing accuracy awaits reviewed annotations. |
| Hosted CI | Workflow defined. Both platform gates were exercised locally. No Git remote was configured and no hosted Actions run was triggered. |

The test durations above are observations from these runs. The [benchmark timing and child peak memory](observations.json) pertain to one synthetic native-text job on macOS. Production throughput, real-world extraction quality and model calibration remain unmeasured.

## Reproduction evidence

[Reference fingerprints](linux-fixture-sha256.txt) · [Quality counts](quality.json) · [Installed binary inventory](../../docs/licenses/README.md) · [Commands and repository tree](../../README.md)
