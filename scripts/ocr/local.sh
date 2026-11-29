#!/bin/sh
set -eu
export PYTHONPATH=packages/visual_ocr/src:packages/contracts/src:packages/geometry/src:packages/financial_types/src
export PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True PADDLE_PDX_CACHE_HOME="$PWD/.local/paddlex-cache" OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1
export PATH="$PWD/.local/tess-bin:$PATH"
exec .local/ocr-env/bin/python "$@"
