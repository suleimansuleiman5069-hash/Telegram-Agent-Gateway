from __future__ import annotations

from urllib.parse import urlsplit


def _effective_port(scheme: str, port: int | None) -> int | None:
    if port is not None:
        return port
    return {"https": 443, "http": 80}.get(scheme.lower())


def is_same_origin(origin: str | None, expected_origin: str | None) -> bool:
    """Validate a browser Origin against the configured public origin.

    Origins are scheme/host/port tuples, not arbitrary URLs. Reject opaque,
    malformed, credential-bearing, path-bearing, or cross-scheme values.
    Explicit default ports are normalized to their implicit equivalents.
    """
    if not origin or not expected_origin:
        return False
    try:
        candidate = urlsplit(origin)
        expected = urlsplit(expected_origin)
        if candidate.scheme.lower() not in {"http", "https"}:
            return False
        if expected.scheme.lower() not in {"http", "https"}:
            return False
        if candidate.username is not None or candidate.password is not None:
            return False
        if expected.username is not None or expected.password is not None:
            return False
        if candidate.path or candidate.query or candidate.fragment:
            return False
        if expected.path not in {"", "/"} or expected.query or expected.fragment:
            return False
        if not candidate.hostname or not expected.hostname:
            return False
        return (
            candidate.scheme.lower() == expected.scheme.lower()
            and candidate.hostname.lower() == expected.hostname.lower()
            and _effective_port(candidate.scheme, candidate.port)
            == _effective_port(expected.scheme, expected.port)
        )
    except ValueError:
        return False
