# 010 · Quality and resource measurements

## Context

A quick empty result can look successful. Latency and RSS also vary under emulation, cache state and host load.

## Options considered

Use one combined score, compare only end-to-end speed, or report quality and resource observations separately.

## Decision

Use counts with denominators against scoped ground truth. Store elapsed time and child RSS separately from deterministic quality outputs.

## Tradeoffs

Readers must inspect two files. A single synthetic case establishes little about production throughput.

## Reconsideration

Representative data and service objectives justify a supplementary operational dashboard.
