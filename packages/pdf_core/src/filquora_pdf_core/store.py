"""Tenant namespaces are supplied by the trusted caller. Files are local and private."""

import hashlib
import os
import re
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO, Protocol


class ArtifactStoreV1(Protocol):
    def put(
        self, tenant: str, data: BinaryIO, *, limit: int, expected: str | None = None
    ) -> str: ...
    def read(self, tenant: str, digest: str, *, limit: int) -> bytes: ...


class StreamingArtifactStoreV1(ArtifactStoreV1, Protocol):
    def verified(
        self, tenant: str, digest: str, *, limit: int
    ) -> AbstractContextManager[BinaryIO]: ...


class IntegrityError(ValueError):
    pass


def scoped_path(root: Path, tenant: str, digest: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", tenant) or not re.fullmatch(
        "[0-9a-f]{64}", digest
    ):
        raise ValueError("invalid artifact identifier")
    return root / tenant / digest


class LocalArtifacts:
    def __init__(self, root: Path):
        self.root = root

    def put(self, tenant: str, data: BinaryIO, *, limit: int, expected: str | None = None) -> str:
        directory = scoped_path(
            self.root, tenant, expected if expected is not None else "0" * 64
        ).parent
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with NamedTemporaryFile(dir=directory, delete=False) as tmp:
            try:
                h = hashlib.sha256()
                size = 0
                while chunk := data.read(65536):
                    size += len(chunk)
                    if size > limit:
                        raise ValueError("input byte limit")
                    h.update(chunk)
                    tmp.write(chunk)
                digest = h.hexdigest()
                if expected is not None and digest != expected:
                    raise IntegrityError("unexpected digest")
                tmp.flush()
                os.fsync(tmp.fileno())
                dst = scoped_path(self.root, tenant, digest)
                try:
                    os.link(tmp.name, dst)
                except FileExistsError:
                    with self.verified(tenant, digest, limit=limit):
                        pass
                return digest
            finally:
                Path(tmp.name).unlink(missing_ok=True)

    @contextmanager
    def verified(self, tenant: str, digest: str, *, limit: int) -> Iterator[BinaryIO]:
        with scoped_path(self.root, tenant, digest).open("rb") as f:
            if os.fstat(f.fileno()).st_size > limit:
                raise ValueError("input byte limit")
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise IntegrityError("stored bytes changed")
            f.seek(0)
            yield f

    def read(self, tenant: str, digest: str, *, limit: int) -> bytes:
        with self.verified(tenant, digest, limit=limit) as f:
            return f.read()
