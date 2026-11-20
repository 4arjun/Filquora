#!/bin/sh
set -eu
until mc alias set local http://store:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null 2>&1; do sleep 1; done
for b in fq-stage fq-original; do
 mc mb --ignore-existing "local/$b"
 mc version enable "local/$b"
done
for role in api worker cleanup; do
 case "$role" in
 api) secret=$FQ_API_S3_SECRET ;;
 worker) secret=$FQ_WORKER_S3_SECRET ;;
 cleanup) secret=$FQ_CLEANUP_S3_SECRET ;;
 esac
 mc admin policy create local "fq-$role" "/policy/$role.json" >/dev/null
 mc admin user add local "fq-$role" "$secret" >/dev/null
 mc admin policy attach local "fq-$role" --user "fq-$role" >/dev/null
done
