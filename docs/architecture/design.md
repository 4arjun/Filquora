# Part 1 architecture

## Package ownership

Financial types and geometry are leaves. Contracts compose both. The PDF adapter depends on the contracts and geometry. Evaluation consumes versioned annotations and predictions and depends on financial types. The worker composes adapters, fixture tooling and evaluation. The API distribution exports v1 JSON Schemas. Each workspace member builds its own wheel. The local worker runs trusted commands against files owned by its caller.

## Original and derivative identity

The trusted composition root supplies a tenant namespace. Original bytes are streamed into a private temporary file, hashed, synced and atomically linked into that namespace. Concurrent retries validate the existing object. Reads rehash the opened file. The trusted operating-system account owns the root and all parent directories. Authentication and access-control enforcement for external users belong to a future service. A digest establishes byte identity only.

LocalPDF takes a versioned Request plus an input file. The child copies the file into its private directory and verifies the request hash on those bytes before parsing. Inspection returns each physical page's metadata. Native text is an untrusted string. Rendering returns PNG bytes and a canonical-to-pixel matrix. capture_original publishes the original and renders and constructs a validated Revision containing page, coordinate-space, engine and transformation links. This adapter accepts original documents. Source locators on repaired documents require explicit verified correspondence.

Engine IDs, version IDs, artifact digests, revision IDs and trace IDs serve distinct purposes. Execution logs expose the trusted caller's opaque IDs and stage outcomes. Library diagnostics stay in the child. Treat the local administrator and the workspace as trusted. Production authentication, OS sandbox profiles, encrypted storage, durable job leases and scratch cleanup after host failure require separate implementation.

## Execution and limits

Budget fields independently control input bytes, total pages, per-page pixels, cumulative render pixels, wall time, Linux virtual-memory bytes and temporary storage. A request may address one page or the whole input. The parser may need to materialize the PDF page tree to determine the page count, so Linux applies a child address-space limit before opening the document. A parent timer bounds the whole job. With default budgets the PDF limit is 64 MiB, the page limit 2,000, the pixel limits 20M and 80M, and the timeout 60 seconds. The caller can select lower or higher budgets.

Numeric page limits apply to document admission, including targeted page requests. Rendering proceeds one page at a time, reserving temporary space for the current output. Completed output is bounded by the per-job temporary budget. Results distinguish invalid input, encryption, unsupported capability, timeout, crash, limits, partial progress and complete execution. A partial result identifies its failure cause and completed pages. Parent timeout or unexpected child exit discards unpublished outputs. The parent removes the job directory on return. The Linux reference container adds a 2 GiB memory boundary and runs without networking. macOS uses process isolation and the non-memory budgets.

## Supported integration points

Use the v1 ArtifactStore, PageInspector, PageRenderer and ExtractionEngine protocols for replacement components. The local store and PDF process adapter implement these ports. A future S3-compatible adapter must preserve atomic visibility, original integrity and tenant scoping. A future PostgreSQL adapter must commit validated revisions atomically with references to existing objects. Future OCR engines must identify model revisions, input coordinates, outputs and capability gaps. Region OCR requires its complete transform chain. An engine returning an unavailable capability produces an explicit issue.

The worker never gives a PDF string executable authority. Label text, native numbers, and visible images are observations. Interpretation lives in the candidate and financial context contracts. Review and validation are separate records. A disagreement keeps both candidate identities available.

## Benchmark populations

The native baseline reads only its PDF and request. The evaluator separately opens an independently authored transcript. CER and WER use Levenshtein edits against reference length. Normalize CRLF and final line endings, retain interior character spacing and case, and tokenize words by whitespace. A zero denominator makes a score unavailable. Error rates can exceed one.

The second population is a scorer control in a manually aligned synthetic grid. The slot is an independently supplied page/row/column address. It does not include the financial value, period or entity. Each annotated material slot admits at most one prediction. Duplicates lose numeric credit and are separately counted. Missing or abstained predictions at known numeric slots lose credit. Only annotated context fields enter attribution denominators. Unresolved annotated slots enter the abstention denominator. Correct sign, digit-sequence and exact Decimal match are separate measures. Unreviewed scopes never enter denominators. Full geometric prediction alignment and advanced table scoring require a future compatible engine.

Reference filenames in benchmarks/manifests are intentionally outside the engine input. The real corpus manifest provides a checkable identity and a coverage target for each source. All three filings await human annotation. Expand with a half-year report and a scanned filing, stratify the next batch by layout and context difficulty, record exactly which pages and fields are exhaustively reviewed, and keep evaluation and tuning documents distinct.
