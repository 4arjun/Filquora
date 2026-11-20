FROM golang:1.24.8-bookworm@sha256:4ed690d6649d63c312b99a6120025ec79ce3b542968a37da53d6236c7c61a848 AS build
ENV GOTOOLCHAIN=local CGO_ENABLED=0
WORKDIR /src
RUN git init && git remote add origin https://github.com/minio/mc && git fetch --depth 1 origin 7394ce0dd2a80935aded936b09fa12cbb3cb8096 && git checkout --detach FETCH_HEAD
RUN go mod download && go mod verify && go build -p 2 -trimpath -o /mc .
FROM python:3.11.18-slim-bookworm@sha256:a83ba18aef0f865b1a4a611c2cf460fe446f2795673bbb9fe43be570439e3b39
COPY --from=build /mc /usr/local/bin/mc
COPY infra/storage /policy
CMD ["sh","/policy/provision.sh"]
