"""Outbound URL checks shared by the Python client and the MCP server."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import quote, unquote, urlsplit


def validate_base_url(base_url: str, has_token: bool) -> str:
    if re.search(r"[\\\x00-\x20\x7f]", base_url):
        raise ValueError("Invalid base URL.")
    parts = urlsplit(base_url)
    if parts.port == 0:
        raise ValueError("Invalid port.")
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("The API base URL must be an absolute http or https URL.")
    if "@" in parts.netloc or "?" in base_url or "#" in base_url or "%" in parts.netloc:
        raise ValueError("The API base URL must not contain credentials, a query, or a fragment.")
    if has_token and parts.scheme != "https" and not _is_loopback(parts.hostname):
        raise ValueError("An API token may only be sent over https, except to a loopback address.")
    validate_path(parts.path or "/")
    return base_url.rstrip("/")


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_path(path: str) -> str:
    """Accept only an absolute path, so it cannot change the host or escape a prefix."""
    route = unquote(path.split("?", 1)[0])
    if (
        not path.startswith("/")
        or route.startswith("//")
        or "%" in route
        or "?" in route
        or re.search(r"[\\#\x00-\x20\x7f]", path + route)
        or any(segment in {".", ".."} for segment in route.split("/"))
    ):
        raise ValueError("The API path must be an absolute path without traversal segments.")
    return path


def segment(value: object) -> str:
    """Encode one path segment. Dot segments are rejected because clients normalize them."""
    text = str(value)
    if text in {"", ".", ".."} or any(char in text for char in "/\\?#%"):
        raise ValueError("Invalid resource identifier.")
    return quote(text, safe="")
