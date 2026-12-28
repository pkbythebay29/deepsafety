"""HTTP trust boundary: authentication, request limits, and safe error handling.

Configuration (environment variables, read when the app is created):

DEEPSAFETY_API_KEYS       JSON object of principal name -> SHA-256 hex digest of its token.
DEEPSAFETY_ALLOWED_HOSTS  Comma-separated Host header names, in addition to loopback names.
DEEPSAFETY_CORS_ORIGINS   Comma-separated browser origins. Empty (default) disables CORS.
DEEPSAFETY_MAX_BODY_BYTES Maximum request body size (default 2 MiB).

Run ``deepsafety-keygen NAME`` to generate a token and its digest.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import sys
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Callable

from fastapi import HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.datastructures import Headers, MutableHeaders

logger = logging.getLogger("deepsafety.security")

LOCAL_PRINCIPAL = "local"
LOOPBACK_HOSTS = ("localhost", "127.0.0.1")
DEFAULT_MAX_BODY_BYTES = 2 * 1024 * 1024
DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc"})
# Everything that is not listed here requires authentication, including unknown paths.
PUBLIC_PATHS = frozenset({"/", "/health", "/openapi.json"}) | DOCS_PATHS

_PRINCIPAL_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
_principal: ContextVar[str | None] = ContextVar("deepsafety_principal", default=None)


@dataclass(frozen=True)
class SecuritySettings:
    api_keys: dict[str, str] = field(default_factory=dict, repr=False)
    allowed_hosts: tuple[str, ...] = LOOPBACK_HOSTS
    cors_origins: tuple[str, ...] = ()
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES


def _csv(name: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in os.environ.get(name, "").split(",") if item.strip())


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field.")
    return result


def _load_api_keys() -> dict[str, str]:
    raw = os.environ.get("DEEPSAFETY_API_KEYS", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw, object_pairs_hook=_unique_pairs)
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        raise RuntimeError("DEEPSAFETY_API_KEYS must be a JSON object of name to SHA-256 hex digest.")
    keys: dict[str, str] = {}
    for name, digest in parsed.items():
        # Reserve local for trusted in-process callers.
        if not _PRINCIPAL_NAME.fullmatch(name) or name == LOCAL_PRINCIPAL:
            raise RuntimeError("DEEPSAFETY_API_KEYS contains an invalid or reserved principal name.")
        if not isinstance(digest, str) or not _SHA256_HEX.fullmatch(digest):
            raise RuntimeError("DEEPSAFETY_API_KEYS values must be lowercase SHA-256 hex digests.")
        keys[name] = digest
    if len(set(keys.values())) != len(keys):
        raise RuntimeError("DEEPSAFETY_API_KEYS must not share one token between principals.")
    return keys


def load_settings() -> SecuritySettings:
    origins = _csv("DEEPSAFETY_CORS_ORIGINS")
    if any(not re.fullmatch(r"https?://[^/*\s]+", origin) for origin in origins):
        raise RuntimeError("DEEPSAFETY_CORS_ORIGINS must list exact http(s) origins without wildcards or paths.")
    hosts = _csv("DEEPSAFETY_ALLOWED_HOSTS")
    if any(not re.fullmatch(r"[a-zA-Z0-9.-]+", host) for host in hosts):
        raise RuntimeError("DEEPSAFETY_ALLOWED_HOSTS must list explicit host names.")
    try:
        max_body_bytes = int(os.environ.get("DEEPSAFETY_MAX_BODY_BYTES") or DEFAULT_MAX_BODY_BYTES)
    except ValueError as exc:
        raise RuntimeError("DEEPSAFETY_MAX_BODY_BYTES must be an integer.") from exc
    if max_body_bytes <= 0:
        raise RuntimeError("DEEPSAFETY_MAX_BODY_BYTES must be greater than zero.")
    return SecuritySettings(
        api_keys=_load_api_keys(),
        allowed_hosts=tuple(dict.fromkeys(LOOPBACK_HOSTS + hosts)),
        cors_origins=origins,
        max_body_bytes=max_body_bytes,
    )


def current_principal() -> str:
    """Owner for in-process library use; HTTP requests always carry an explicit principal."""
    return _principal.get() or LOCAL_PRINCIPAL


def require_principal() -> str:
    """Owner for stored records. Fails closed if the auth middleware did not run."""
    principal = _principal.get()
    if principal is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return principal


class AuthenticationMiddleware:
    """Deny by default, before the request body is read."""

    def __init__(self, app: Any, settings: SecuritySettings) -> None:
        self.app = app
        self.settings = settings

    def _authenticate(self, scope: dict[str, Any]) -> str | None:
        auth = Headers(scope=scope).getlist("authorization")
        if len(auth) != 1:
            return None
        scheme, _, token = auth[0].partition(" ")
        if scheme.lower() != "bearer" or not re.fullmatch(r"[a-zA-Z0-9._~+/-]{32,256}={0,2}", token):
            return None
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        matched = None
        for name, expected in self.settings.api_keys.items():
            if hmac.compare_digest(digest, expected):
                matched = name
        return matched

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            raise RuntimeError("Only HTTP connections are supported.")
        principal = self._authenticate(scope)
        if principal is None and scope["path"] not in PUBLIC_PATHS:
            logger.warning("Rejected unauthenticated request")
            response = JSONResponse(
                {"detail": "Authentication required."},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
        context_token = _principal.set(principal)
        try:
            await self.app(scope, receive, send)
        finally:
            _principal.reset(context_token)


class BodyLimitMiddleware:
    def __init__(self, app: Any, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = Headers(scope=scope).get("content-length", "")
        if declared and (not declared.isdecimal() or len(declared) > 20 or int(declared) > self.max_body_bytes):
            await JSONResponse({"detail": "Request body is too large."}, status_code=413)(scope, receive, send)
            return
        received = 0

        async def limited_receive() -> Any:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    raise HTTPException(status_code=413, detail="Request body is too large.")
            return message

        await self.app(scope, limited_receive, send)


class SecurityHeadersMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Cache-Control"] = "no-store"
                if scope["path"] not in DOCS_PATHS:
                    headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
            await send(message)

        await self.app(scope, receive, send_with_headers)


MAX_JSON_DEPTH = 32
MAX_JSON_NODES = 10_000


def bounded_json(value: Any) -> Any:
    """Reject nested documents that are expensive to walk recursively."""
    pending = [(value, 1)]
    nodes = 0
    while pending:
        item, depth = pending.pop()
        nodes += 1
        if depth > MAX_JSON_DEPTH or nodes > MAX_JSON_NODES:
            raise ValueError("Nested value is too deep or too large.")
        if isinstance(item, (int, float)) and not math.isfinite(item):
            raise ValueError("Numbers must be finite.")
        if isinstance(item, str):
            item.encode("utf-8")
            if len(item) > 10_000:
                raise ValueError("Text field too long.")
            try:
                number = float(item)
            except ValueError:
                continue
            if not math.isfinite(number):
                raise ValueError("Numbers must be finite.")
        if isinstance(item, dict):
            if any(len(key) > 256 for key in item):
                raise ValueError("Object key too long.")
            for key in item:
                key.encode("utf-8")
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
    return value


class SafeRoute(APIRoute):
    """Turn malformed calculation input into a 400 instead of an unhandled 500.

    Exception text can contain internals, so only its type is logged and the client
    receives a fixed message. Database and other unexpected errors still return a 500.
    """

    def get_route_handler(self) -> Callable[[Request], Any]:
        handler = super().get_route_handler()

        async def safe_handler(request: Request) -> Response:
            try:
                if request.method in {"POST", "PUT", "PATCH"} and await request.body():
                    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
                    if media_type != "application/json" and not media_type.endswith("+json"):
                        raise HTTPException(status_code=415, detail="A JSON body is required.")
                    data = json.loads(await request.body(), object_pairs_hook=_unique_pairs)
                    if self.path == "/signs/analyze" and isinstance(data, dict) and isinstance(data.get("image_base64"), str):
                        # Large image strings have their own schema and decoded-byte limit.
                        data.pop("image_base64", None)
                    bounded_json(data)
                return await handler(request)
            except (HTTPException, RequestValidationError):
                raise
            except (ArithmeticError, AttributeError, LookupError, RecursionError, TypeError, ValueError) as exc:
                logger.warning("Rejected invalid input on %s (%s)", self.path, type(exc).__name__)
                raise HTTPException(status_code=400, detail="Request contains invalid input values.") from exc
            except Exception:
                logger.error("Request failed on %s", self.path)
                return JSONResponse({"detail": "Internal server error."}, status_code=500)

        return safe_handler


async def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    """Report what is wrong without echoing the submitted values."""
    return JSONResponse({"detail": "Request failed validation."}, status_code=422)


def main() -> None:
    name = sys.argv[1] if len(sys.argv) == 2 else ""
    if not _PRINCIPAL_NAME.fullmatch(name) or name == LOCAL_PRINCIPAL:
        raise SystemExit("Usage: deepsafety-keygen NAME  (letters, digits, '.', '_', '-'; not 'local')")
    if not sys.stdout.isatty():
        raise SystemExit("Use an interactive terminal to generate credentials.")
    token = secrets.token_urlsafe(32)
    print(f"Token for {name} (store it in a secret manager; it is not shown again):\n{token}\n")
    print("Entry for DEEPSAFETY_API_KEYS:")
    print(json.dumps({name: hashlib.sha256(token.encode("utf-8")).hexdigest()}))


if __name__ == "__main__":
    main()
