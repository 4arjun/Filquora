# 009 · Independent XBRL pipeline

## Context

Taxonomy identifiers, contexts and units have a different source structure from PDF polygons and page labels.

## Options considered

Force XBRL into PDF page evidence, treat it as unquestioned truth, or ingest and reconcile independently.

## Decision

Reserve an XBRL adapter with its own lineage. Reconciliation compares supported concepts, entity, dimensions, period and units.

## Tradeoffs

Taxonomy packages require separate versioning and licenses. Differences can reflect reporting scope or revisions.

## Reconsideration

A regulator supplies authenticated mappings with equivalent scope for the exact filing versions.
