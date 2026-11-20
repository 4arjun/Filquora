import socket
from collections.abc import Iterator

import pytest
from hypothesis import settings

settings.register_profile("filquora", derandomize=True, deadline=None, max_examples=60)
settings.load_profile("filquora")


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    def denied(*args: object, **kwargs: object) -> None:
        raise AssertionError("outbound network disabled in tests")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)
    yield
