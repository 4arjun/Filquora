# 012 · Tenant identity, storage and parser isolation

## Context

A document can identify its submitter, contain secrets and carry executable PDF actions. Native PDF libraries run against attacker-controlled bytes. The application needs independent evidence of which bytes it inspected.

## Decision

A server-issued random key maps to one tenant and a set of permissions. Every protected query runs in a transaction with a server-selected tenant context. PostgreSQL forces row policies on tenant tables. The public API holds staging credentials. The verifier has conditional-write access to originals. A third account removes expired object versions. Clients receive at most a signed single-key PUT.

Only the launcher can access the container engine. It accepts a bounded job header and a byte stream on a private socket. It fixes the command, digest, non-root user, mounts, namespaces and resource profile. The parser rehashes the complete input and seals its Linux file descriptor before opening either parser. It emits bounded observations. The broker frames parser output and independently confirms process exit. A separate memory-only socket service hands off passwords.

## Alternatives and tradeoffs

In-process parsing would share the API's authority. An ordinary subprocess would inherit its host's network and filesystem access. Permanent decrypted derivatives would need a second sensitive-storage lifecycle. Per-attempt containers cost startup time and allow cancellation to discard results while an old attempt runs to its deadline. Server keys require explicit issuance and revocation.

## Revisit when

Add an identity-provider adapter when interactive users or delegated service identities are required. Reassess VM isolation for mutually hostile tenants or deployments with a stricter kernel threat model. Test the chosen production object service, rootless runtime and key-management infrastructure before release.
