import base64
import hashlib
import os
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, BinaryIO, Protocol
from uuid import UUID

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from .contracts import Failure

CHUNK = 128 * 1024


class StreamingStoreV1(Protocol):
    def chunks(self, bucket: str, key: UUID, version: str) -> Iterator[bytes]: ...


@dataclass(frozen=True)
class Object:
    version: str
    size: int


def s3client(endpoint: str | None = None) -> Any:
    return boto3.client(
        "s3",
        endpoint_url=endpoint or os.environ.get("FQ_S3_ENDPOINT"),
        region_name=os.getenv("AWS_REGION", "us-east-1"),
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=3,
            read_timeout=30,
            retries={"max_attempts": 2},
        ),
    )


class Storage:
    def __init__(self) -> None:
        self.client = s3client()
        self.staging = os.environ["FQ_STAGING_BUCKET"]
        self.original = os.environ["FQ_ORIGINAL_BUCKET"]
        # Capability issuance requires a separately provisioned, attested staging endpoint.
        self.direct = os.getenv("FQ_DIRECT_VERIFIED") == "1"
        self.signer = s3client(os.getenv("FQ_PUBLIC_S3_ENDPOINT")) if self.direct else None

    def check(self) -> None:
        for bucket in (self.staging, self.original):
            if self.client.get_bucket_versioning(Bucket=bucket).get("Status") != "Enabled":
                raise RuntimeError("object versioning required")

    def head(self, bucket: str, key: UUID) -> Object:
        try:
            h = self.client.head_object(Bucket=bucket, Key=str(key))
        except ClientError as e:
            if e.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
                raise Failure("CONTENT_MISSING") from None
            raise
        version = h.get("VersionId")
        if not version or version == "null":
            raise Failure("UNVERSIONED_STORAGE", 503)
        return Object(version, h["ContentLength"])

    def put(self, bucket: str, key: UUID, source: BinaryIO, size: int, sha: str) -> Object:
        source.seek(0)
        try:
            self.client.put_object(
                Bucket=bucket,
                Key=str(key),
                Body=source,
                ContentLength=size,
                ChecksumSHA256=base64.b64encode(bytes.fromhex(sha)).decode(),
                IfNoneMatch="*",
            )
        except ClientError as e:
            if e.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                raise
        return self.head(bucket, key)

    def chunks(self, bucket: str, key: UUID, version: str) -> Iterator[bytes]:
        stream = self.client.get_object(Bucket=bucket, Key=str(key), VersionId=version)["Body"]
        try:
            while block := stream.read(CHUNK):
                yield bytes(block)
        finally:
            stream.close()

    def copy_verified(
        self, bucket: str, key: UUID, version: str, maximum: int, out: BinaryIO | None = None
    ) -> tuple[int, str]:
        digest = hashlib.sha256()
        total = 0
        for block in self.chunks(bucket, key, version):
            total += len(block)
            if total > maximum:
                raise Failure("DOCUMENT_LIMIT", 413)
            digest.update(block)
            if out is not None:
                out.write(block)
        return total, digest.hexdigest()

    def capability(self, key: UUID, size: int, sha: str, ttl: int) -> dict[str, Any]:
        if not self.signer:
            raise Failure("DIRECT_UNAVAILABLE", 422)
        checksum = base64.b64encode(bytes.fromhex(sha)).decode()
        params = {
            "Bucket": self.staging,
            "Key": str(key),
            "ContentLength": size,
            "ChecksumSHA256": checksum,
            "IfNoneMatch": "*",
        }
        url = self.signer.generate_presigned_url("put_object", Params=params, ExpiresIn=ttl)
        return {
            "url": url,
            "headers": {
                "Content-Length": str(size),
                "If-None-Match": "*",
                "x-amz-checksum-sha256": checksum,
            },
        }
