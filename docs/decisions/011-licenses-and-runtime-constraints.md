# 011 · Licenses and runtime constraints

## Context

A permissive Python wrapper may carry a native binary, separate model weights, fonts and external executables.

## Options considered

Approve by repository badge, review at release time, or inventory each deployable artifact before activation.

## Decision

Pin required packages and binaries. Inventory model revisions, weight hashes, license sources, enabled extras and platform support. Require separate approval to acquire weights.

## Tradeoffs

Some capable engines remain excluded until commercial obligations and operating constraints are resolved.

## Reconsideration

A revised artifact, deployment model or commercial license changes the recorded decision.
