# 004 · Canonical geometry

## Context

Crop offsets, UserUnit scaling and rotation can move a citation even when matrix round trips pass.

## Options considered

Persist device pixels, use raw PDF operand space, or define a physical source-page space.

## Decision

Use unrotated physical MediaBox points from the top left. Record all derived mappings and check against independent rendered landmarks.

## Tradeoffs

Conversions need box inheritance and pixel-edge conventions. Curved warps may lack an invertible planar mapping.

## Reconsideration

Another convention demonstrably preserves original evidence across all supported engines and migrations.
