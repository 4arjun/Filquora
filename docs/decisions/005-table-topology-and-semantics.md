# 005 · Table topology and semantics

## Context

A header spanning two columns conveys structure. The meaning of an EPS exception requires financial context beyond the grid.

## Options considered

Predict facts directly from pixels or retain structural observations before interpretation.

## Decision

Model rows, columns, spans, header links and continuation independently. Interpret each source label and number against a context.

## Tradeoffs

Two stages introduce alignment dependencies but let structural errors be scored separately.

## Reconsideration

A replacement preserves independently inspectable structural evidence and equivalent topology evaluation.
