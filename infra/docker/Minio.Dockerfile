FROM golang:1.24.8-bookworm@sha256:4ed690d6649d63c312b99a6120025ec79ce3b542968a37da53d6236c7c61a848 AS build
ENV GOTOOLCHAIN=local CGO_ENABLED=0
WORKDIR /src
RUN git init && git remote add origin https://github.com/minio/minio && git fetch --depth 1 origin 9e49d5e7a648f00e26f2246f4dc28e6b07f8c84a && git checkout --detach FETCH_HEAD
RUN go mod download && go mod verify && go build -p 2 -trimpath -ldflags="-s -w" -o /minio .
FROM scratch
COPY --from=build /minio /minio
ENTRYPOINT ["/minio"]
CMD ["server","/data"]
