# 007 · Validated financial context

## Context

A correct amount attached to the wrong year, entity or unit is an incorrect fact.

## Options considered

Store a scalar with optional labels, infer a universal reporting convention, or validate structured context before publication.

## Decision

Bind the original token and exact Decimal to context, validation and source links. Represent instant and duration periods explicitly.

## Tradeoffs

Some candidates remain unresolved even when all digits are legible. A financial concept may remain unknown.

## Reconsideration

A new asset class needs additional dimensions or a versioned mapping with equivalent evidence.
