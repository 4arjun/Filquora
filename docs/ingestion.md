# Secure PDF ingestion

Part 2 takes a PDF from an authenticated client to a verified original and a page inspection manifest. The manifest describes physical pages, geometry and observed PDF objects. A screenshot PDF with four two-page spreads has four physical pages. Sideways lettering inside the screenshot is part of its pixels. A page rotation of zero is correct if the PDF page itself is upright.

## Run the private development stack

Use Docker with Linux containers, Compose v2 or later, curl, OpenSSL and a POSIX shell. The first build needs internet access and compiles pinned MinIO and mc sources. The integration client uses Python 3.11 or newer. From the repository root run

```sh
sh scripts/ingestion/dev.sh up
python3 scripts/ingestion/smoke.py .local/jubilant-check/screenshot-pages.pdf
```

The sample lives only in the original local workspace. On a new checkout substitute `tests/synthetic/raster-control.pdf`. The smoke test uses two fresh tenant keys, uploads through the API and directly to storage, repeats finalization, verifies SHA-256, checks cross-tenant denials and prints page observations. Each invocation creates new test documents. To stop the stack and retain its volumes use `sh scripts/ingestion/dev.sh down`. Keep the mode-0600 files under `.local/ingestion` with those volumes.

## Inspect one document manually

These commands use bash or zsh, curl and jq. The example chooses the existing four-spread PDF. The development server listens on loopback, and the direct-upload endpoint uses loopback port 8910.

```sh
pdf=.local/jubilant-check/screenshot-pages.pdf
api=http://127.0.0.1:8108/v1
key=$(cat .local/ingestion/tenant-a.key)
sha=$(shasum -a 256 "$pdf" | cut -d' ' -f1)
bytes=$(wc -c < "$pdf" | tr -d ' ')
session=$(curl -fsS "$api/uploads" -H "X-API-Key: $key" \
  -H "Idempotency-Key: $(uuidgen)" -H 'Content-Type: application/json' \
  -d "$(jq -n --arg sha "$sha" --argjson size "$bytes" '{size:$size,sha256:$sha}')" | jq -r .id)
curl -fsS -X PUT "$api/uploads/$session/content" -H "X-API-Key: $key" --data-binary "@$pdf"
curl -fsS -X POST "$api/uploads/$session/finalize" -H "X-API-Key: $key"
while true; do
  upload=$(curl -fsS "$api/uploads/$session" -H "X-API-Key: $key") || break
  [ "$(echo "$upload" | jq -r .state)" = VERIFYING ] || break
  sleep 1
done
echo "$upload" | jq
version="$api/documents/$(echo "$upload" | jq -r .document_id)/versions/$(echo "$upload" | jq -r .version_id)"
curl -fsS "$version/status" -H "X-API-Key: $key" | jq
```

Repeat the status request until it returns `COMPLETE`, then read the manifest.

```sh
curl -fsS "$version/manifest" -H "X-API-Key: $key" | jq '{
  sha256:.manifest.task.sha256, page_count:.manifest.page_count,
  pages:[.pages[] | {index,candidate,pixels_72,text_objects,image_objects}]}'
```

For the local Jubilant sample the expected SHA-256 is `a7903e5f0047c85993a3ef2e3c08de595ce36351cda3b9d45a3424efe3c5c05f`. The byte count is 2,403,084. Expect physical indices 0 through 3 and `SCANNED_CANDIDATE` on each page. At 72 DPI the dimensions are 1820×1306, 1848×1310, 1842×1298 and 1826×1312. The report's printed numbers 8–9, 46–47, 52–53 and 150–151 are visible inside the images. OCR and financial extraction are outside this release.

## API and permissions

The running service exposes OpenAPI at `/openapi.json` and interactive documentation at `/docs`. All operations under `/v1` require `X-API-Key`. The server checks permission before retrieving the resource. Foreign and nonexistent IDs produce the same 404 for an authorized operation. Errors carry a stable code and retry flag. A validation error returns no submitted value.

| Route under /v1 | Permission | Result |
|---|---|---|
| POST /uploads | upload | 201, session ID, expiry and status URL. Supply Idempotency-Key. Optional size, SHA-256, media type and display filename. Direct mode requires size and digest. |
| PUT /uploads/{id}/content | upload | Bounded raw bytes, then READY. Restart an interrupted transfer in an eligible session. |
| POST /uploads/{id}/finalize | upload | 202, durable operation. Retry using the same ID. |
| GET /uploads/{id} | read | Session state, safe error and accepted identifiers. |
| POST /uploads/{id}/cancel | cancel | Idempotent cancellation of an OPEN or READY session. |
| GET /documents | read | Ascending opaque ID pagination using cursor and limit. |
| GET /documents/{id} | read | Document and original-version identities. |
| GET /documents/{id}/versions/{version}/status | read | Original size, digest, job, attempts and processing state. |
| GET /documents/{id}/versions/{version}/manifest | read | Summary and page batch. Read next_cursor until null. Pending publication returns 409. |
| POST /jobs/{id}/cancel or /retry | cancel or retry | State-checked inspection control. Expired tokens cannot complete. |
| POST /documents/{id}/versions/{version}/password | password | 202. Send a JSON object with a password field. Secrets expire in five minutes. |

To issue a key for a tenant, run the following administrative command in a private terminal. Redirect stdout to a private file. The database stores the SHA-256 verifier of a random secret, expiration, permissions and revocation flag. Revoke by passing its verifier to the `revoke` subcommand.

```sh
umask 077
sh scripts/ingestion/dev.sh run --rm --no-deps -T migrate python -m filquora_worker.admin issue \
  --tenant "$(uuidgen)" --permissions read,upload --days 7 > .local/ingestion/example.key
```

## Storage, jobs and recovery

```mermaid
flowchart LR
  A[OPEN] --> B[READY or direct PUT]
  B --> C[VERIFYING]
  C --> D[ACCEPTED original]
  C --> E[REJECTED]
  D --> F[QUEUED inspection]
  F --> G[RUNNING lease]
  G --> H[COMPLETE or PARTIAL]
  G --> I[PASSWORD_REQUIRED]
  I --> F
  G --> J[QUARANTINED or UNSUPPORTED]
  G --> K[Retry with backoff or FAILED]
```

The API and worker share PostgreSQL as a durable authority. Two private versioned buckets separate staging and originals. Each submitted session owns a random destination. Both tenants can submit the same bytes and receive unrelated IDs. Every accepted original is independently hashed on readback. The worker streams the recorded version into a sandbox that verifies the hash again. The service uses create-only PUT. Runtime storage identities cannot delete originals. The cleanup identity has scoped version listing and deletion.

Migration 0001 creates credentials, tenant reservations and publication intents on upload rows, version metadata, jobs, lease tokens, inspection pages and audit events. Migration 0002 records individual transfer destinations so an interrupted PUT can be abandoned safely. Runtime roles do not own these tables. The API and worker are trusted to select tenant context. A compromised runtime database credential is inside that trust boundary. Never issue database credentials to tenants. The dispatcher role can call the claim function. The cleanup discovery role can enumerate tenant IDs.

| Failure or state | Result and recovery |
|---|---|
| Expired session or disconnected body | The reconciler releases stale reservations. The next eligible attempt has its own staging key. |
| Vendor rejects signed length, checksum, verb or create-only semantics during probing | Direct transfer stays disabled. API streaming remains available within its configured ceiling. |
| Lost connection after original PUT | Reuse the persisted destination, read the exact version, verify bytes, then commit metadata. |
| Lost database connection or lease | A 60-second lease expires, a reconciler requeues eligible work, and an expired token cannot publish. Heartbeats run every 15 seconds. |
| Transient failure | Up to three claims, capped exponential backoff and jitter. Review FAILED jobs and their safe reason codes. |
| Password required or wrong | WAITING. API submissions are limited to five per version and twenty per tenant per hour. The job holds a handle. Loss of the vault returns the version to PASSWORD_REQUIRED. |
| Suspicious, unsupported or invalid input | Private retention for seven days, then purge the retained bytes and release the charge. Disposition and observed pages remain. |
| Password awaiting submission | Private retention for thirty days from first disposition. |
| Partial inspection | Only successfully observed indices are published. A terminated process without a validated terminal record cannot publish a complete result. |

To check queue depth, 24-hour event counts, byte totals, measured stage percentiles and quota use, run `python -m filquora_worker.admin metrics TENANT_UUID` with administrative database access. Recovery requires the original database, object versions and service identities. Preserve the development secret file across restarts. Recover a lost production database from a tested backup with matching object versions. Schema downgrade requires restoring a reviewed backup. Production backup and disaster recovery times have yet to be measured.

## Resource and deployment boundaries

The default API body limit is 16 MiB, the document ceiling is 256 MiB, and tenant reservations plus stored logical bytes are limited to 1 GiB. Staging and verification add temporary physical storage. Configure process limits using the `FQ_LIMIT_` names in `policy.py`. Defaults allow ten unfinished sessions, two active transfers and two active jobs per tenant. The broker starts at most two parser containers. A worker process handles one claim at a time. Metadata is bounded to 8 KiB, filenames to 255 UTF-8 bytes, and manifests to 100 page rows per response. The local server caps connections at 32 and uses a bounded DB pool. Idle streams expire at 30 seconds, transfers at ten minutes, sessions at thirty minutes, and direct PUT capabilities at five minutes. In-flight signed requests depend on the object service's own connection deadline.

The fixed parser profile runs as UID 65534 with a sealed input, no credentials, no network, a read-only root, no added mounts, no capabilities, seccomp and no-new-privileges. The image contains the parser and its dependencies. Limits include one CPU, 768 MiB RAM, zero swap, 24 PIDs, 272 MiB scratch, 90 seconds elapsed and 16 MiB output. The scanner caps pages at 2,000, objects at 10,000 per page, form recursion at eight and annotation detail at 256 per page. Findings describe observed features. UNKNOWN means absence has not been established. Text presence does not validate visible digits. Object orientation samples are bounded local angles, including nested objects. Layout reconstruction, repair, malware certification, OCR and model inference are outside this inspector.

The Compose deployment uses private networks and loopback-published ports for development. For production, provision maintained versioned object storage, separate service and migration identities, private socket directories, an isolated rootless Linux launcher host with cgroup v2 and an approved image digest. Supply `FILQUORA_DATABASE_URL`, scoped storage credentials, bucket names, TLS certificate and key (`FQ_TLS_CERT`, `FQ_TLS_KEY`), socket locations and the role-specific connection URLs shown in Compose. Run the Alembic migration with the migration identity. Start the vault and broker, confirm the worker's profile probe, then start the TLS API. Keep development mode disabled. The API rejects plaintext production requests. Configure encrypted connections to storage and PostgreSQL, endpoint access controls, storage-level retention, ingress deadlines and private backups for the chosen provider. Host administrator and engine compromise are outside container isolation.

Implementation decisions and verification records are in [tenant trust boundaries](decisions/012-ingestion-trust-boundaries.md), [durable publication](decisions/013-durable-publication.md), the [ingestion coverage map](edge_cases/ingestion-v1.json) and the [dependency inventory](licenses/ingestion.md).

## Verification

```sh
sh scripts/verify/gates.sh
sh scripts/ingestion/dev.sh exec -T launcher python infra/service_tests/confinement.py
python3 scripts/ingestion/smoke.py tests/synthetic/raster-control.pdf
python3 -m scripts.ingestion.reliability
python3 -m scripts.ingestion.limits
```

Run the last two commands only against the disposable Compose project. They intentionally interrupt development workers, storage and PostgreSQL, exercise lease expiry, and advance retention timestamps on their own records. The offline pytest network guard remains enabled. The hosted Linux reference also runs the offline image with networking disabled and compares two independent fixture generations. The macOS arm64 runner builds the hash-pinned CPython release, verifies SSL, then runs the same offline gates. The ingestion integration job uses native Linux containers.
