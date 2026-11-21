#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
umask 077
work=.local/ingestion
mkdir -p "$work"
compose() { docker compose --env-file "$work/stack.env" -f infra/compose.yaml "$@"; }
if [ "${1:-up}" != up ]; then export FQ_SANDBOX_IMAGE="$(docker image inspect filquora-sandbox:dev --format '{{.Id}}')"; compose "$@"; exit; fi
if [ ! -f "$work/stack.env" ]; then
 for name in ADMIN_DB RUNTIME_DB DISPATCH_DB CLEANUP_DB ADMIN_S3 API_S3 WORKER_S3 CLEANUP_S3; do
   printf 'FQ_%s_SECRET=%s\n' "$name" "$(openssl rand -hex 32)"
 done > "$work/stack.env"
fi
docker build -f infra/docker/Minio.Dockerfile -t filquora-minio:dev .
docker build -f infra/docker/Mc.Dockerfile -t filquora-mc:dev .
docker build -f infra/docker/Dockerfile -t filquora-service:dev .
docker build -f infra/docker/Sandbox.Dockerfile -t filquora-sandbox:dev .
export FQ_SANDBOX_IMAGE="$(docker image inspect filquora-sandbox:dev --format '{{.Id}}')"
docker build -f infra/docker/Launcher.Dockerfile -t filquora-launcher:dev .
compose up -d
tries=0
until curl --noproxy '*' -fsS -o /dev/null --max-time 2 http://127.0.0.1:8108/openapi.json 2>/dev/null; do
 tries=$((tries+1))
 if [ "$tries" -ge 60 ]; then echo "API readiness timeout" >&2; exit 1; fi
 sleep 1
done
for tenant in a b; do
 if [ ! -s "$work/tenant-$tenant.key" ]; then
   compose run --rm --no-deps -T migrate python -m filquora_worker.admin issue > "$work/tenant-$tenant.key"
 fi
done
printf '%s\n' 'Private API listening on http://127.0.0.1:8108. Keys are under .local/ingestion/.'
