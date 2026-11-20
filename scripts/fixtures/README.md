# Reproduce the synthetic scenes

Run `uv run --locked --offline filquora fixtures generate` at the repository root. Use `--output DIRECTORY` for an independent run. `--seed INTEGER` controls seeded image noise. `--raster-config FILE` accepts a JSON object with dpi, blur, contrast, noise_points and overlay. The implementation ships in the worker wheel so the CLI and test suite call the same generator.

The upright paragraph and two tables in rotated.pdf are accompanied by a clean PNG, an overlay and a ground-truth sidecar. ReportLab draws each cell from a local table frame. Text direction in fixture metadata is counterclockwise in the source PDF frame. The independently authored acceptance landmarks use the physical top-left convention. Raw fixture numbers are fictional.

The vector Unicode pair shares the same visible page and differs in one embedded ToUnicode mapping. The raster control and stale-layer derivative share the same image and differ in their selectable text. The hybrid control and compound Unicode derivative combine a blurred borderless raster with a genuine mapping change. Check the visible pixels and the native transcript independently. The split fixture carries a continuation onto a second page. The formats fixture changes widths, wraps labels and includes competing period and unit labels.

Each truth file identifies its source by SHA-256. For a derived scene it also identifies the parent and recipe. Only self-authored synthetic PDFs are distributed in this repository.
