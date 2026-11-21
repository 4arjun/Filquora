# 013 · Frozen input, recoverable publication and fenced processing

## Context

The database and object service have independent failure boundaries. Workers can lose a lease while their process is still running.

## Decision

Reserve quota and allocate a random publication destination before accepting bytes. Persist each stream attempt's staging key before writing it. Finalization freezes an immutable staging version and enqueues verification in one transaction. A verifier hashes a bounded stream, conditionally creates the destination and reads back the exact version. It commits the authoritative metadata, retained-byte charge and inspection job together under its current lease. A unique tenant/session/kind constraint prevents duplicate work.

The dispatcher uses SKIP LOCKED and a per-tenant transaction lock. A heartbeat extends the current token. Final writes check token, state and time against the database clock. A losing process may finish computing. The active lease controls publication. Page rows and the summary become visible together.

## Alternatives and tradeoffs

An in-memory queue loses work on restart. Accepting a client checksum would omit independent verification. Two-phase commit would require object-store participation. Stable publication intents require reconciliation, storage versioning and temporary overlap between staging and original bytes. Tenant-level locks favor correctness over throughput.

## Revisit when

Measure lock contention and tenant scheduling fairness under representative load. Add partitioning and a dedicated queue implementation only when it preserves the same failure and fencing tests.
