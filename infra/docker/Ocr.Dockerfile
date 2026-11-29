FROM python:3.11.18-slim-bookworm@sha256:a83ba18aef0f865b1a4a611c2cf460fe446f2795673bbb9fe43be570439e3b39 AS native
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl cmake g++ make pkg-config libleptonica-dev && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:39c4bf5a786227d60177b5d347621ca8ba9939adcfa748346bbcc87239fbb22a https://codeload.github.com/tesseract-ocr/tesseract/tar.gz/4292f6890aa86ef64eba32090358f40f69dd6d28 /tmp/source.tgz
RUN mkdir /src && tar xzf /tmp/source.tgz -C /src --strip-components=1 && cmake -S /src -B /build -DBUILD_TRAINING_TOOLS=OFF -DDISABLE_ARCHIVE=ON -DDISABLE_CURL=ON -DOPENMP_BUILD=OFF -DBUILD_SHARED_LIBS=OFF -DCMAKE_BUILD_TYPE=Release && cmake --build /build -j2 --target tesseract && install /build/bin/tesseract /usr/local/bin/tesseract
FROM python:3.11.18-slim-bookworm@sha256:a83ba18aef0f865b1a4a611c2cf460fe446f2795673bbb9fe43be570439e3b39
RUN apt-get update && apt-get install -y --no-install-recommends liblept5 libgomp1 libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
COPY infra/ocr/linux.lock /opt/ocr/runtime.lock
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r /opt/ocr/runtime.lock
COPY --from=native /usr/local/bin/tesseract /usr/local/bin/
COPY --from=ocrmodels . /opt/ocr/models/
COPY infra/ocr/models.json /opt/ocr/manifest.json
COPY packages/visual_ocr/src/ /opt/ocr/lib/
COPY packages/contracts/src/ /opt/ocr/lib/
COPY packages/geometry/src/ /opt/ocr/lib/
COPY packages/financial_types/src/ /opt/ocr/lib/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/opt/ocr/lib HOME=/tmp PADDLE_PDX_CACHE_HOME=/tmp/paddlex PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 FQ_OCR_MODELS=/opt/ocr/models FQ_OCR_MANIFEST=/opt/ocr/manifest.json
WORKDIR /tmp
USER 65534:65534
ENTRYPOINT ["python","-m","filquora_visual_ocr.sandbox"]
