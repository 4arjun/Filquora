FROM python:3.11.18-slim-bookworm@sha256:a83ba18aef0f865b1a4a611c2cf460fe446f2795673bbb9fe43be570439e3b39
ENV PYTHONDONTWRITEBYTECODE=1 UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /work
RUN python -m pip install --no-cache-dir uv==0.12.10
COPY pyproject.toml uv.lock .python-version ./
COPY packages/visual_ocr/pyproject.toml packages/visual_ocr/
COPY packages/ingestion/pyproject.toml packages/ingestion/
COPY packages/contracts/pyproject.toml packages/contracts/
COPY packages/geometry/pyproject.toml packages/geometry/
COPY packages/pdf_core/pyproject.toml packages/pdf_core/
COPY packages/financial_types/pyproject.toml packages/financial_types/
COPY packages/evaluation/pyproject.toml packages/evaluation/
COPY apps/worker/pyproject.toml apps/worker/
COPY apps/api/pyproject.toml apps/api/
RUN uv sync --locked --all-packages --group dev --no-install-workspace
COPY . .
RUN uv sync --locked --all-packages --group dev --no-build-isolation && uv build --all-packages --no-build-isolation
ENV PATH="/work/.venv/bin:${PATH}" UV_OFFLINE=1
CMD ["sh","scripts/verify/gates.sh"]
