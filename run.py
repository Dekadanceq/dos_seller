from __future__ import annotations

import os

from backend.server import run


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000


def resolve_host() -> str:
    configured_host = (os.environ.get("HOST") or os.environ.get("APP_HOST") or "").strip()
    if configured_host:
        return configured_host
    if (os.environ.get("PORT") or "").strip():
        return "0.0.0.0"
    return DEFAULT_HOST


def resolve_port() -> int:
    configured_port = (os.environ.get("PORT") or os.environ.get("APP_PORT") or "").strip()
    if not configured_port:
        return DEFAULT_PORT
    try:
        port = int(configured_port)
    except ValueError as exc:
        raise SystemExit("PORT must be an integer.") from exc
    if port <= 0 or port > 65535:
        raise SystemExit("PORT must be between 1 and 65535.")
    return port


if __name__ == "__main__":
    run(resolve_host(), resolve_port())
