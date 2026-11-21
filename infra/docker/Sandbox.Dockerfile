FROM filquora-service:dev AS build
ENV UV_PROJECT_ENVIRONMENT=/opt/sandbox
RUN uv sync --locked --offline --package filquora-pdf-core --no-dev --no-editable
FROM python:3.11.18-slim-bookworm@sha256:a83ba18aef0f865b1a4a611c2cf460fe446f2795673bbb9fe43be570439e3b39
COPY --from=build /opt/sandbox /opt/sandbox
ENV PYTHONDONTWRITEBYTECODE=1
USER 65534:65534
WORKDIR /tmp
ENTRYPOINT ["/opt/sandbox/bin/python","-I","-m","filquora_pdf_core.sandbox_entry"]
