# 001 · Engine selection

## Context

Scans, plotted glyphs, and clean native text expose different observations. A selectable transcript can also be stale.

## Options considered

Use a single OCR default, take native text whenever available, or compare independent observations.

## Decision

Expose engine capabilities and execution identity. Preserve competing candidates and adjudicate against evidence.

## Tradeoffs

Multiple engines cost CPU and complicate reconciliation. The native baseline supplies text only.

## Reconsideration

A reviewed corpus establishes one engine meets every required stratum, including disagreement and abstention.
