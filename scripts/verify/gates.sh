#!/bin/sh
set -eu
uv run --locked --offline ruff check .
uv run --locked --offline mypy
uv run --locked --offline pytest
uv run --locked --offline filquora verify
uv run --locked --offline filquora benchmark run
