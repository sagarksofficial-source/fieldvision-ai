"""Helpers for publishing canonical SEO URLs only after a public HTTPS URL is configured."""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


def canonical_site_url(value: str) -> str | None:
    candidate = value.strip().rstrip("/")
    if not candidate:
        return None
    try:
        parts = urlsplit(candidate)
        if (
            parts.scheme.lower() != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
        ):
            return None
        _ = parts.port  # Validate malformed ports before publishing a URL.
    except ValueError:
        return None
    return urlunsplit(("https", parts.netloc, "/", "", ""))
