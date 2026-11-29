"""Loopback-default server entrypoint enforcing non-loopback TLS & auth bind guard."""

from __future__ import annotations

import argparse
import os
from ipaddress import ip_address
from pathlib import Path


def is_loopback_host(host: str) -> bool:
    """Return True only for literal localhost or loopback IP addresses."""
    normalized = host.strip().strip("[]")
    if normalized == "localhost":
        return True
    try:
        return ip_address(normalized).is_loopback
    except ValueError:
        return False


def validate_bind_config(
    host: str,
    *,
    access_mode: str,
    tls_certfile: str | None = None,
    tls_keyfile: str | None = None,
) -> None:
    """Refuse non-loopback binds unless accounts mode AND readable TLS files are configured."""
    if not host or not host.strip():
        raise ValueError("Server bind host must be a non-empty address")
    if is_loopback_host(host):
        return
    if access_mode != "accounts":
        raise ValueError(
            "Refusing non-loopback bind without CLASHBOLT_ACCESS_MODE=accounts"
        )
    if not tls_certfile or not tls_keyfile:
        raise ValueError("Refusing non-loopback bind without TLS certificate and key files")
    if not Path(tls_certfile).is_file() or not Path(tls_keyfile).is_file():
        raise ValueError("Configured TLS certfile or keyfile does not exist")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start ClashBolt API with bind validation")
    parser.add_argument("--host", default=os.getenv("CLASHBOLT_BIND_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--ssl-certfile", default=os.getenv("CLASHBOLT_TLS_CERTFILE"))
    parser.add_argument("--ssl-keyfile", default=os.getenv("CLASHBOLT_TLS_KEYFILE"))
    args = parser.parse_args(argv)

    access_mode = os.getenv("CLASHBOLT_ACCESS_MODE", "local")
    validate_bind_config(
        args.host,
        access_mode=access_mode,
        tls_certfile=args.ssl_certfile,
        tls_keyfile=args.ssl_keyfile,
    )
    import uvicorn

    uvicorn.run(
        "clashbolt.api:app",
        host=args.host,
        port=args.port,
        ssl_certfile=args.ssl_certfile,
        ssl_keyfile=args.ssl_keyfile,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
