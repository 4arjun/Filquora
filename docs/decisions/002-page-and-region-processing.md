# 002 · Page and region processing

## Context

A filing can place a sideways schedule between upright paragraphs, or rotate one header again.

## Options considered

Rotate the document globally, orient each page, or retain nested regions.

## Decision

Identify physical pages and regions separately. Attach local reading directions, parent regions and ordered transform chains.

## Tradeoffs

Smaller regions may have too few glyphs to infer an orientation. Use the parent as evidence and allow an unresolved hypothesis.

## Reconsideration

A restricted intake contract guarantees a single orientation and verifies it for every accepted page.
