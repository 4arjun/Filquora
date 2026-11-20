"""Verify signed create-only transfer semantics on the actual endpoint before advertising direct PUT."""

import base64
import hashlib
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from .storage import Storage


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def direct_supported(store: Storage) -> bool:
    payload = b"Filquora storage capability check"
    digest = base64.b64encode(hashlib.sha256(payload).digest()).decode()
    params = {
        "Bucket": store.staging,
        "Key": "probe/" + uuid4().hex,
        "ContentLength": len(payload),
        "IfNoneMatch": "*",
        "ChecksumSHA256": digest,
    }
    url = store.client.generate_presigned_url("put_object", Params=params, ExpiresIn=30)
    signed = set(parse_qs(urlparse(url).query)["X-Amz-SignedHeaders"][0].split(";"))
    if not {"content-length", "host", "if-none-match", "x-amz-checksum-sha256"} <= signed:
        return False
    headers = {"If-None-Match": "*", "x-amz-checksum-sha256": digest}
    opener = build_opener(NoRedirect())

    def send(method: str, body: bytes | None) -> int:
        try:
            with opener.open(
                Request(url, method=method, data=body, headers=headers), timeout=10
            ) as response:
                return int(response.status)
        except HTTPError as e:
            return e.code

    return (
        send("GET", None) in (400, 403)
        and send("DELETE", None) in (400, 403)
        and send("PUT", payload + b"x") in (400, 403)
        and send("PUT", b"x" * len(payload)) in (400, 403)
        and send("PUT", payload) == 200
        and send("PUT", payload) == 412
    )
