import hashlib
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from filquora_pdf_core.store import IntegrityError, LocalArtifacts


def test_concurrent_isolated_and_verified(tmp_path: Path) -> None:
    s = LocalArtifacts(tmp_path)

    def put(_: int) -> str:
        return s.put("alpha", io.BytesIO(b"original"), limit=100)

    with ThreadPoolExecutor(4) as pool:
        ids = list(pool.map(put, range(12)))
    key = hashlib.sha256(b"original").hexdigest()
    assert set(ids) == {key}
    assert s.read("alpha", key, limit=100) == b"original"
    with pytest.raises(FileNotFoundError):
        s.read("beta", key, limit=100)
    assert s.put("beta", io.BytesIO(b"original"), limit=100) == key
    (tmp_path / "alpha" / key).write_bytes(b"tampered")
    with pytest.raises(IntegrityError):
        s.read("alpha", key, limit=100)
    assert s.read("beta", key, limit=100) == b"original"


def test_failed_write_cleanup(tmp_path: Path) -> None:
    s = LocalArtifacts(tmp_path)
    with pytest.raises(ValueError):
        s.put("acme", io.BytesIO(b"size"), limit=1)
    with pytest.raises(IntegrityError):
        s.put("acme", io.BytesIO(b"change"), limit=100, expected="f" * 64)
    assert list((tmp_path / "acme").iterdir()) == []
    with pytest.raises(ValueError):
        s.put("../tenant", io.BytesIO(), limit=9)
