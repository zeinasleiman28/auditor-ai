"""Unit tests for the host guard: where a URL points, decided without resolving anything."""

import socket

import pytest

from auditor_ai.netguard import host_kind

CASES = [
    ("http://localhost:11434/v1", "loopback"),
    ("http://LOCALHOST/v1", "loopback"),
    ("http://127.0.0.1:11434/v1", "loopback"),
    ("http://127.4.5.6/v1", "loopback"),
    ("http://[::1]:11434/v1", "loopback"),
    ("http://192.168.1.20:11434/v1", "private"),
    ("http://10.0.0.5:8000/v1", "private"),
    ("http://172.16.0.1/v1", "private"),
    ("http://172.31.255.254/v1", "private"),
    ("http://[fc00::1]:11434/v1", "private"),
    ("http://[fd12:3456::1]/v1", "private"),
    ("http://8.8.8.8/v1", "public"),
    ("http://172.32.0.1/v1", "public"),
    ("http://169.254.1.1/v1", "public"),
    ("http://[2001:db8::1]/v1", "public"),
    ("https://api.openai.com/v1", "name"),
    ("http://ollama.example.com/v1", "name"),
    ("http://ollama/v1", "name"),
    ("not a url", "invalid"),
    ("", "invalid"),
    ("file:///etc/passwd", "invalid"),
    ("ftp://127.0.0.1/v1", "invalid"),
    ("http://", "invalid"),
    ("http://[::1", "invalid"),
    ("http://127.0.0.1:notaport/v1", "invalid"),
]


@pytest.mark.parametrize(("url", "kind"), CASES)
def test_host_kind(url: str, kind: str) -> None:
    assert host_kind(url) == kind


def test_host_kind_never_resolves_a_name(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*args: object, **kwargs: object) -> object:
        raise AssertionError("name resolution attempted")

    monkeypatch.setattr(socket, "getaddrinfo", explode)
    monkeypatch.setattr(socket, "gethostbyname", explode)
    assert host_kind("http://ollama.example.com/v1") == "name"
    assert host_kind("http://localhost/v1") == "loopback"
