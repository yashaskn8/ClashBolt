"""ClashBolt API: local scratch lab and optional PostgreSQL durable run control."""

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import threading as _threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import Body, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from psycopg import Error as DatabaseError
from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from clashbolt.accounting import (
    DEFAULT_RESERVED_CPU_MS,
    MAX_RESERVED_CPU_MS,
    MIN_RESERVED_CPU_MS,
)
from clashbolt.accounts import (
    ACCOUNT_SCHEMA_VERSION,
    AccountStore,
    sign_session,
    verify_session,
)
from clashbolt.context_manager import (
    context_quality_score,
)
from clashbolt.experiment import (
    ALLOWED_FIXTURES,
    FIXTURE,
    FIXTURE_HASH,
    ORACLE_HASH,
    ORACLE_ID,
    ORACLE_RULE,
    ORACLE_VERSION,
    SCHEDULES,
    TARGET_ID,
    TARGET_REVISION,
    execute,
)
from clashbolt.logging_utils import get_logger, log_event
from clashbolt.metrics import (
    db_health_metrics,
    operational_metrics,
    rate_limit_metrics,
    record_db_connection_acquire,
    record_rate_limit_reject,
    record_request_duration,
    request_duration_metrics,
)
from clashbolt.model_planner import is_ai_disabled
from clashbolt.ops_alerts import diagnose_operations
from clashbolt.policy import POLICY_SCHEMA_VERSION
from clashbolt.reducer import reduce_witness
from clashbolt.resilience import (
    all_breaker_statuses,
    dead_letter_snapshot,
    get_breaker,
)
from clashbolt.routes_policy import policy_router, require_operator
from clashbolt.server import validate_bind_config
from clashbolt.store import BASE_SCHEMA_VERSION, MAX_EVENT_VERSION, Ledger
from clashbolt.tool_registry import ToolStatus, get_tool_registry
from clashbolt.tracing import (
    Span,
    _store_span,
    format_traceparent,
    get_trace,
    parse_traceparent,
    recent_traces,
    trace_metrics,
)
from clashbolt.verification_jobs import VerificationJobs
from clashbolt.witness import validate_contract, verify
from clashbolt.witness_bundle import create_bundle

MAX_REQUEST_BODY_BYTES = 65_536
CSP_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; img-src 'self' data:; font-src 'self'; "
    "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)
_API_LOGGER = get_logger("clashbolt.api")

# ---------------------------------------------------------------------------
# Gap 3: Per-route rate limiting (in-process, no Redis dependency)
# ---------------------------------------------------------------------------
_RATE_LIMIT_MUTATION = max(1, int(os.getenv("CLASHBOLT_RATE_LIMIT_MUTATION", "120")))
_RATE_LIMIT_READ = max(1, int(os.getenv("CLASHBOLT_RATE_LIMIT_READ", "300")))
_RATE_WINDOW_SECONDS = 60
_RATE_EXEMPT = frozenset({
    "/api/health", "/api/ready", "/api/catalog", "/api/release-profile",
})

_rate_lock = _threading.Lock()
_rate_buckets: dict[str, list[float]] = {}
_RATE_MAX_PEERS = 256


def _check_rate_limit(peer_ip: str, path: str, method: str) -> tuple[bool, dict[str, str]]:
    """Return (allowed, headers). Headers always include current state."""
    if path in _RATE_EXEMPT:
        return True, {}
    is_mutation = method in ("POST", "PUT", "PATCH", "DELETE")
    limit = max(1, _RATE_LIMIT_MUTATION if is_mutation else _RATE_LIMIT_READ)
    # Key by peer and mutation class only — not raw path — to prevent
    # bucket-exhaustion attacks where arbitrary 404 paths evict live buckets.
    key = f"{peer_ip}:{1 if is_mutation else 0}"
    now = time.monotonic()
    cutoff = now - _RATE_WINDOW_SECONDS
    with _rate_lock:
        # Prune stale peers before active eviction so expired entries do not evict live traffic.
        if key not in _rate_buckets and len(_rate_buckets) >= _RATE_MAX_PEERS:
            stale_keys = [
                k for k, ts_list in _rate_buckets.items()
                if not ts_list or ts_list[-1] <= cutoff
            ]
            for stale_k in stale_keys:
                del _rate_buckets[stale_k]
            if len(_rate_buckets) >= _RATE_MAX_PEERS and _rate_buckets:
                oldest_key = min(
                    _rate_buckets,
                    key=lambda k: _rate_buckets[k][-1] if _rate_buckets[k] else 0.0,
                )
                del _rate_buckets[oldest_key]
        timestamps = _rate_buckets.setdefault(key, [])
        timestamps[:] = [t for t in timestamps if t > cutoff]
        remaining = max(0, limit - len(timestamps))
        headers = {
            "X-RateLimit-Limit": str(limit),
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Window": str(_RATE_WINDOW_SECONDS),
        }
        if remaining == 0:
            retry_after = int(timestamps[0] - cutoff) + 1
            headers["Retry-After"] = str(max(1, retry_after))
            return False, headers
        timestamps.append(now)
        headers["X-RateLimit-Remaining"] = str(max(0, remaining - 1))
    return True, headers


# ---------------------------------------------------------------------------
# Gap 4: Scoped idempotency keys for mutation endpoints (in-process LRU)
# ---------------------------------------------------------------------------
_IDEMPOTENCY_TTL = 300  # 5 minutes
_IDEMPOTENCY_MAX = 1024
_IDEMPOTENCY_MAX_BODY_BYTES = 262_144  # 256 KB response cache cap
_IDEMPOTENCY_CONFLICT = object()
_IDEMPOTENCY_INFLIGHT = object()

_idempotency_lock = _threading.Lock()
_idempotency_cache: OrderedDict[str, tuple[float, int, dict, str]] = OrderedDict()
_idempotency_inflight: set[str] = set()


def _scoped_idem_key(key: str, scope: str = "") -> str:
    return f"{scope}|{key}" if scope else key


def _lookup_idempotency(
    key: str | None,
    *,
    scope: str = "",
    body_sha256: str | None = None,
) -> tuple[int, dict] | object | None:
    """Return cached (status_code, body), conflict sentinel, or None."""
    if not key:
        return None
    cache_key = _scoped_idem_key(key, scope)
    now = time.monotonic()
    with _idempotency_lock:
        entry = _idempotency_cache.get(cache_key)
        if entry is None:
            return None
        ts, status, body, stored_hash = entry
        if now - ts > _IDEMPOTENCY_TTL:
            _idempotency_cache.pop(cache_key, None)
            return None
        if body_sha256 is not None and stored_hash and stored_hash != body_sha256:
            return _IDEMPOTENCY_CONFLICT
        _idempotency_cache.move_to_end(cache_key)
        return status, body


def _check_idempotency(key: str | None, *, scope: str = "") -> tuple[int, dict] | None:
    """Return cached (status_code, body) if a matching key exists and is fresh."""
    res = _lookup_idempotency(key, scope=scope)
    if res is _IDEMPOTENCY_CONFLICT:
        return None
    return res  # type: ignore[return-value]


def _claim_idempotency(
    key: str,
    *,
    scope: str = "",
    body_sha256: str = "",
) -> tuple[int, dict] | object | None:
    """Atomically look up cached result or mark key as in-flight under lock."""
    cache_key = _scoped_idem_key(key, scope)
    now = time.monotonic()
    with _idempotency_lock:
        entry = _idempotency_cache.get(cache_key)
        if entry is not None:
            ts, status, body, stored_hash = entry
            if now - ts > _IDEMPOTENCY_TTL:
                _idempotency_cache.pop(cache_key, None)
            elif stored_hash and stored_hash != body_sha256:
                return _IDEMPOTENCY_CONFLICT
            else:
                _idempotency_cache.move_to_end(cache_key)
                return status, body
        if cache_key in _idempotency_inflight:
            return _IDEMPOTENCY_INFLIGHT
        _idempotency_inflight.add(cache_key)
        return None


def _release_idempotency(key: str, *, scope: str = "") -> None:
    cache_key = _scoped_idem_key(key, scope)
    with _idempotency_lock:
        _idempotency_inflight.discard(cache_key)


def _store_idempotency(
    key: str | None,
    status_code: int,
    body: dict,
    *,
    scope: str = "",
    body_sha256: str = "",
) -> None:
    """Cache a mutation response for idempotent replay."""
    if not key:
        return
    cache_key = _scoped_idem_key(key, scope)
    now = time.monotonic()
    with _idempotency_lock:
        _idempotency_inflight.discard(cache_key)
        _idempotency_cache[cache_key] = (now, status_code, body, body_sha256)
        _idempotency_cache.move_to_end(cache_key)
        while len(_idempotency_cache) > _IDEMPOTENCY_MAX:
            _idempotency_cache.popitem(last=False)


# Mutation routes eligible for idempotency key support.
_IDEMPOTENT_ROUTES = frozenset({
    "/api/runs",
    "/api/oracle/proposals",
    "/api/agent/plans",
})
_IDEMPOTENT_PREFIXES = (
    "/api/agent/plans/",
    "/api/runs/",
)


def _is_idempotent_route(path: str) -> bool:
    """Check if a path is eligible for idempotency key caching."""
    if path in _IDEMPOTENT_ROUTES:
        return True
    for prefix in _IDEMPOTENT_PREFIXES:
        if path.startswith(prefix) and (
            path.endswith("/feedback")
            or path.endswith("/verification-jobs")
            or path.endswith("/exports")
        ):
            return True
    return False


def _resolve_request_id(request: Request) -> str:
    existing = getattr(request.state, "request_id", None)
    if isinstance(existing, str) and existing:
        return existing
    raw = request.headers.get("X-Request-ID", "").strip()
    if raw and len(raw) <= 64 and raw.isascii() and all(c.isalnum() or c in "-_" for c in raw):
        return raw
    return str(uuid4())


def _apply_security_headers(request: Request, response: Response, req_id: str) -> None:
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = CSP_POLICY
    response.headers["X-Request-ID"] = req_id
    if request.url.scheme == "https" or os.getenv("CLASHBOLT_TLS_ENABLED") == "1":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if not request.url.path.endswith("/stream") and "Cache-Control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"


def _error_response(
    request: Request,
    status_code: int,
    code: str,
    detail: str,
    *,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    req_id = _resolve_request_id(request)
    resp = JSONResponse(
        status_code=status_code,
        content={"code": code, "detail": detail, "request_id": req_id},
        headers=headers,
    )
    _apply_security_headers(request, resp, req_id)
    return resp


def _signed_session(secret: str) -> str:
    payload = f"{int(time.time()) + 3600}.{secrets.token_urlsafe(18)}"
    digest = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{digest}"


def _valid_session(cookie: str | None, secret: str | None) -> bool:
    if not cookie or not secret:
        return False
    try:
        expiry, nonce, digest = cookie.split(".", 2)
        if len(nonce) > 64 or len(digest) != 64 or not expiry.isdigit():
            return False
        if not int(time.time()) < int(expiry) <= int(time.time()) + 3600:
            return False
        payload = f"{expiry}.{nonce}"
        correct = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(correct, digest)
    except (TypeError, ValueError):
        return False


class ExperimentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_id: Literal["synthetic-inventory"] = "synthetic-inventory"
    variant: Literal["racy", "locked"]
    schedule: Literal["overlap", "serial"]


class AccountLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3, max_length=48)
    password: str = Field(min_length=1, max_length=256)


class ProjectSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=3, max_length=48)


class DraftRequest(ExperimentRequest):
    expected_version: int = Field(ge=0, le=2**63 - 2)
    execution_backend: Literal["memory", "native-postgresql"] = "memory"


class VerificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["REPLAY", "REDUCE"]


class RunRequest(ExperimentRequest):
    client_key: str = Field(min_length=1, max_length=100)
    step_budget: int = Field(default=4, ge=4, le=32)
    approved_oracle_id: UUID
    execution_backend: Literal["memory", "native-postgresql"] = "memory"
    reserved_cpu_ms: StrictInt = Field(
        default=DEFAULT_RESERVED_CPU_MS, ge=MIN_RESERVED_CPU_MS, le=MAX_RESERVED_CPU_MS
    )


class RunPreviewRequest(ExperimentRequest):
    step_budget: int = Field(default=4, ge=4, le=32)
    approved_oracle_id: UUID | None = None
    execution_backend: Literal["memory", "native-postgresql"] = "memory"
    reserved_cpu_ms: StrictInt = Field(
        default=DEFAULT_RESERVED_CPU_MS, ge=MIN_RESERVED_CPU_MS, le=MAX_RESERVED_CPU_MS
    )


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_run_version: StrictInt = Field(ge=1, le=2**63 - 2)


class WitnessReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_run_version: int = Field(ge=1)
    expected_evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["SUPPORTED", "WITHHELD"]
    reason: str = Field(min_length=12, max_length=400)


def create_app() -> FastAPI:
    dsn = os.getenv("CLASHBOLT_DATABASE_URL")

    @asynccontextmanager
    async def lifespan(_application: FastAPI):
        """Gap 2: Explicit startup validation and shutdown logging."""
        log_event(_API_LOGGER, "lifecycle_startup", phase="begin")
        if dsn:
            try:
                import psycopg
                with psycopg.connect(dsn, connect_timeout=5) as conn:
                    conn.execute("SELECT 1")
                log_event(
                    _API_LOGGER, "lifecycle_startup",
                    phase="database_verified", storage="postgresql",
                )
            except Exception as exc:
                log_event(
                    _API_LOGGER, "lifecycle_startup",
                    phase="database_unavailable", error=str(exc),
                )
        else:
            log_event(
                _API_LOGGER, "lifecycle_startup",
                phase="no_database", storage="memory-only",
            )
        log_event(_API_LOGGER, "lifecycle_startup", phase="complete")
        yield
        log_event(_API_LOGGER, "lifecycle_shutdown", phase="begin")
        # Clear in-process caches on shutdown.
        with _rate_lock:
            _rate_buckets.clear()
        with _idempotency_lock:
            _idempotency_cache.clear()
        log_event(_API_LOGGER, "lifecycle_shutdown", phase="complete")

    app = FastAPI(
        title="ClashBolt Synthetic Lab", version="0.3.0", lifespan=lifespan,
    )

    @app.exception_handler(PermissionError)
    async def permission_revoked(request: Request, _error: PermissionError):
        return _error_response(
            request, 403, "permission_denied", "Project access changed before transaction"
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException):
        return _error_response(
            request,
            exc.status_code,
            f"http_{exc.status_code}",
            str(exc.detail),
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        summary = "; ".join(
            str(err.get("msg", "Validation error")) for err in exc.errors()
        )[:240]
        return _error_response(request, 422, "validation_error", summary or "Invalid request")

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        log_event(
            _API_LOGGER,
            "unhandled_exception",
            correlation_id=_resolve_request_id(request),
            error_type=type(exc).__name__,
            path=request.url.path,
        )
        return _error_response(request, 500, "internal_error", "Internal server error")

    dist_path = os.getenv("CLASHBOLT_FRONTEND_DIST")
    frontend_dir = Path(dist_path).resolve() if dist_path else None
    if frontend_dir and (
        not (frontend_dir / "index.html").is_file()
        or not (frontend_dir / "assets").is_dir()
    ):
        raise ValueError("CLASHBOLT_FRONTEND_DIST must be a built Vite distribution")
    access_mode = os.getenv("CLASHBOLT_ACCESS_MODE", "local")
    if access_mode not in ("local", "private", "accounts"):
        raise ValueError("Unsupported CLASHBOLT_ACCESS_MODE")
    if bind_host := os.getenv("CLASHBOLT_BIND_HOST"):
        validate_bind_config(
            bind_host,
            access_mode=access_mode,
            tls_certfile=os.getenv("CLASHBOLT_TLS_CERTFILE"),
            tls_keyfile=os.getenv("CLASHBOLT_TLS_KEYFILE"),
        )
    account_store = AccountStore(dsn) if access_mode == "accounts" and dsn else None
    session_secret = os.getenv("CLASHBOLT_SESSION_SECRET", "")
    if access_mode == "accounts" and (
        account_store is None or len(session_secret) < 32
    ):
        raise ValueError("Account mode needs database and a 32-character session secret")
    # Register idempotency guard innermost so local_only, CORS, private_access,
    # and account_access enforce peer/origin/session/role before any replay.
    @app.middleware("http")
    async def idempotency_guard(request: Request, call_next):
        if request.method != "POST" or not _is_idempotent_route(request.url.path):
            return await call_next(request)
        raw_header = request.headers.get("X-Idempotency-Key")
        if raw_header is None:
            return await call_next(request)
        raw_key = raw_header.strip()
        if not raw_key:
            return await call_next(request)
        if len(raw_key) > 128 or not all(33 <= ord(c) <= 126 for c in raw_key):
            return _error_response(
                request, 400, "invalid_idempotency_key",
                "X-Idempotency-Key must be 1-128 printable ASCII characters",
            )
        acct = getattr(request.state, "account", None)
        if isinstance(acct, dict):
            caller_scope = f"acct:{acct.get('id')}:{acct.get('project_id')}:{acct.get('epoch')}"
        else:
            creds = "|".join((
                request.headers.get("X-Operator-Token", ""),
                request.headers.get("X-Reviewer-Token", ""),
                request.headers.get("Authorization", ""),
                request.cookies.get("clashbolt_session", ""),
            ))
            caller_scope = "tok:" + hashlib.sha256(creds.encode("utf-8")).hexdigest()[:24]
        scope = f"{request.method}:{request.url.path}:{caller_scope}"
        req_body = await request.body()
        req_sha256 = hashlib.sha256(req_body).hexdigest()

        cached = _claim_idempotency(raw_key, scope=scope, body_sha256=req_sha256)
        if cached is _IDEMPOTENCY_CONFLICT:
            return _error_response(
                request, 409, "idempotency_key_conflict",
                "X-Idempotency-Key was reused with a different request payload",
            )
        if cached is _IDEMPOTENCY_INFLIGHT:
            return _error_response(
                request, 409, "idempotency_key_in_flight",
                "A request with this X-Idempotency-Key is already in progress",
            )
        if cached is not None:
            status_code, body = cached  # type: ignore[misc]
            req_id = _resolve_request_id(request)
            resp = JSONResponse(status_code=status_code, content=body)
            _apply_security_headers(request, resp, req_id)
            resp.headers["X-Idempotency-Replayed"] = "true"
            return resp

        try:
            response = await call_next(request)
        except BaseException:
            _release_idempotency(raw_key, scope=scope)
            raise
        if (
            200 <= response.status_code < 300
            and not isinstance(response, StreamingResponse)
        ):
            chunks: list[bytes] = []
            total_bytes = 0
            overflow = False
            stored = False
            try:
                async for chunk in response.body_iterator:
                    total_bytes += len(chunk)
                    chunks.append(chunk)
                    if total_bytes > _IDEMPOTENCY_MAX_BODY_BYTES:
                        overflow = True
                body_bytes = b"".join(chunks)
                if not overflow:
                    try:
                        parsed = json.loads(body_bytes)
                        if isinstance(parsed, dict):
                            _store_idempotency(
                                raw_key,
                                response.status_code,
                                parsed,
                                scope=scope,
                                body_sha256=req_sha256,
                            )
                            stored = True
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        pass
            finally:
                if not stored:
                    _release_idempotency(raw_key, scope=scope)
            response = Response(
                content=body_bytes,
                status_code=response.status_code,
                headers=dict(response.headers),
                media_type=response.media_type,
            )
        else:
            _release_idempotency(raw_key, scope=scope)
        return response

    # The bundled UI is same-origin: never trust a separate dev-server origin
    # when the hardened static deployment is enabled.
    dev_origins = ("http://localhost:5173", "http://127.0.0.1:5173")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[] if frontend_dir else list(dev_origins),
        allow_methods=["GET", "POST"],
        allow_headers=[
            "Content-Type", "Authorization", "Last-Event-ID",
            "X-Operator-Token", "X-Reviewer-Token", "X-Idempotency-Key",
        ],
        allow_credentials=True,
    )
    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # Only the direct peer is considered. Reverse proxies must not expose
        # this unauthenticated development service to remote users.
        peer = request.client.host if request.client else None
        raw_host = request.headers.get("host", "")
        try:
            parsed_host = urlsplit("//" + raw_host)
            # URL parsing alone accepts invalid Host forms such as
            # "user@localhost", "localhost/path", or a nonnumeric port.
            _ = parsed_host.port
            requested_host = (
                parsed_host.hostname
                if not (
                    parsed_host.username is not None
                    or parsed_host.password is not None
                    or parsed_host.path or parsed_host.query or parsed_host.fragment
                )
                else None
            )
        except ValueError:
            requested_host = None
        if (
            peer not in ("127.0.0.1", "::1", "testclient")
            or requested_host not in ("127.0.0.1", "::1", "localhost", "testserver")
        ):
            return _error_response(
                request, 403, "local_only", "ClashBolt is restricted to local connections"
            )
        origin = request.headers.get("origin")
        trusted_origin = (
            origin == f"{request.url.scheme}://{raw_host}"
            if frontend_dir
            else origin in (
                *dev_origins, "http://127.0.0.1:8000", "http://localhost:8000",
            )
        )
        if (
            request.method not in ("GET", "HEAD", "OPTIONS")
            and origin is not None
            and not trusted_origin
        ):
            return _error_response(
                request, 403, "csrf_origin_denied", "Cross-origin write was denied"
            )
        response = await call_next(request)
        if not request.url.path.endswith("/stream"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.middleware("http")
    async def private_access(request: Request, call_next):
        if (
            os.getenv("CLASHBOLT_ACCESS_MODE") != "private"
            or not request.url.path.startswith("/api/")
            or request.url.path
            in ("/api/health", "/api/ready", "/api/catalog", "/api/release-profile", "/api/session")
        ):
            return await call_next(request)
        # Capability-only tool dispatch is independently authorized by the
        # broker. It must not also require an operator session or token.
        path = request.url.path
        if path == "/api/agent/tools/run" and request.method == "POST":
            return await call_next(request)
        # Review authority is independent: a reviewer must not need an
        # operator cookie or execution secret to approve or revoke a rule.
        reviewing = (
            request.method == "POST"
            and path.startswith("/api/oracle/proposals/")
            and (path.endswith("/approve") or path.endswith("/revoke"))
        )
        if reviewing:
            reviewer_secret = os.getenv("CLASHBOLT_REVIEWER_TOKEN")
            operator_secret = os.getenv("CLASHBOLT_OPERATOR_TOKEN")
            presented = request.headers.get("X-Reviewer-Token")
            if (
                not reviewer_secret
                or reviewer_secret == operator_secret
                or not presented
                or not hmac.compare_digest(reviewer_secret, presented)
            ):
                return _error_response(
                    request, 403, "reviewer_required", "Independent reviewer credential required"
                )
            return await call_next(request)
        secret = os.getenv("CLASHBOLT_OPERATOR_TOKEN")
        if not _valid_session(request.cookies.get("clashbolt_session"), secret):
            return _error_response(
                request, 401, "private_session_required", "Private operator session required"
            )
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            try:
                require_operator(request.headers.get("X-Operator-Token"))
            except HTTPException:
                return _error_response(
                    request, 403, "operator_token_required", "Operator token required"
                )
        return await call_next(request)

    @app.middleware("http")
    async def account_access(request: Request, call_next):
        if access_mode != "accounts" or not request.url.path.startswith("/api/"):
            return await call_next(request)
        path = request.url.path
        if path in (
            "/api/health",
            "/api/ready",
            "/api/catalog",
            "/api/release-profile",
            "/api/auth/login",
        ):
            return await call_next(request)
        if path == "/api/session":
            return _error_response(request, 404, "not_found", "Not found")

        # The HttpOnly project cookie is a *selector*, never authority.
        # All named API endpoints require a live project membership; the
        # one capability-only endpoint independently checks the issuer.
        project_id = request.cookies.get("clashbolt_project", "local")
        schema = account_store.project_schema(project_id)
        if path == "/api/agent/tools/run" and request.method == "POST":
            if schema is None:
                return _error_response(
                    request, 403, "unknown_project", "Unknown tool capability project"
                )
            request.state.project = {"project_id": project_id, "schema": schema}
            return await call_next(request)

        identity = verify_session(
            request.cookies.get("clashbolt_identity"), session_secret, account_store
        )
        if identity is None:
            return _error_response(
                request, 401, "account_session_required", "Named account session required"
            )
        account_id = UUID(identity["id"])
        # Project selection, listing and logout remain usable when the current
        # project was revoked; they do not access project resource tables.
        account_only = path in (
            "/api/auth/logout", "/api/auth/projects", "/api/auth/select-project"
        )
        effective_role = (
            account_store.project_role(account_id, project_id)
            if schema is not None else None
        )
        if not account_only and effective_role is None:
            return _error_response(
                request, 403, "project_access_denied", "No permission for the selected project"
            )
        request.state.account = {
            **identity, "role": effective_role,
            "project_id": project_id, "schema": schema,
        }
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            reviewing = (
                request.method == "POST"
                and (
                    (
                        path.startswith("/api/oracle/proposals/")
                        and (path.endswith("/approve") or path.endswith("/revoke"))
                    )
                    or (
                        path.startswith("/api/runs/") and path.endswith("/reviews")
                    )
                )
            )
            permitted = (
                account_only
                or (reviewing and effective_role == "reviewer")
                or (not reviewing and effective_role == "operator")
            )
            if not permitted:
                return _error_response(
                    request, 403, "role_forbidden", "Account role is not authorized"
                )
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/auth/login")
    def account_login(request: Request, credentials: AccountLogin):
        if account_store is None:
            raise HTTPException(404, "Named accounts are not enabled")
        peer = request.client.host if request.client else ""
        if not account_store.reserve_login_attempt(peer):
            raise HTTPException(
                429, "Too many login attempts; retry later",
                headers={"Retry-After": "60"},
            )
        identity = account_store.authenticate(
            credentials.username, credentials.password
        )
        if identity is None:
            raise HTTPException(401, "Invalid account credentials")
        projects = account_store.accessible_projects(UUID(identity["id"]))
        if not projects:
            raise HTTPException(403, "No project permission is configured")
        selected = next(
            (project for project in projects if project["id"] == "local"),
            projects[0],
        )
        response = JSONResponse(content={
            "username": identity["username"], "role": selected["role"],
            "project_id": selected["id"], "expires_in": 3600,
        })
        response.set_cookie(
            key="clashbolt_identity",
            value=sign_session(identity, session_secret),
            httponly=True, samesite="strict", path="/api", max_age=3600,
            secure=request.url.scheme == "https",
        )
        response.set_cookie(
            key="clashbolt_project", value=selected["id"],
            httponly=True, samesite="strict", path="/api", max_age=3600,
            secure=request.url.scheme == "https",
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/auth/me")
    def account_me(request: Request):
        if account_store is None:
            raise HTTPException(404, "Named accounts are not enabled")
        identity = request.state.account
        return {
            "username": identity["username"], "role": identity["role"],
            "project_id": identity["project_id"],
        }

    @app.get("/api/auth/projects")
    def account_projects(
        request: Request,
        limit: int = Query(default=50, ge=1, le=50),
    ) -> dict:
        if account_store is None:
            raise HTTPException(404, "Named accounts are not enabled")
        identity = request.state.account
        projects = account_store.accessible_projects(UUID(identity["id"]))[:limit]
        return {
            "projects": projects,
            "selected_project_id": identity["project_id"],
        }

    @app.post("/api/auth/select-project")
    def account_select_project(
        selection: ProjectSelection, request: Request
    ):
        if account_store is None:
            raise HTTPException(404, "Named accounts are not enabled")
        identity = request.state.account
        available = account_store.accessible_projects(UUID(identity["id"]))
        selected = next(
            (project for project in available if project["id"] == selection.project_id),
            None,
        )
        if not selected:
            raise HTTPException(403, "No grant for selected project")
        response = JSONResponse(content={
            "username": identity["username"], "role": selected["role"],
            "project_id": selected["id"],
        })
        response.set_cookie(
            key="clashbolt_project", value=selected["id"],
            httponly=True, samesite="strict", path="/api", max_age=3600,
            secure=request.url.scheme == "https",
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/auth/logout")
    def account_logout(request: Request):
        if account_store is None:
            raise HTTPException(404, "Named accounts are not enabled")
        account_store.revoke_sessions(UUID(request.state.account["id"]))
        response = JSONResponse(content={"status": "LOGGED_OUT"})
        response.delete_cookie("clashbolt_identity", path="/api")
        response.delete_cookie("clashbolt_project", path="/api")
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/session")
    def unlock_session(
        request: Request, x_operator_token: str | None = Header(default=None),
    ):
        require_operator(x_operator_token)
        response = JSONResponse(content={"status": "UNLOCKED", "expires_in": 3600})
        response.set_cookie(
            key="clashbolt_session",
            value=_signed_session(x_operator_token),
            max_age=3600, httponly=True, samesite="strict",
            path="/api", secure=request.url.scheme == "https",
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    # Scratch-only compatibility is intentionally bounded and volatile.
    runs: OrderedDict[str, dict] = OrderedDict()
    max_scratch_runs = 50
    ledger = Ledger(dsn) if dsn else None
    app.include_router(policy_router(dsn))

    def require_ledger(http_request: Request | None = None) -> Ledger:
        if ledger is None:
            raise HTTPException(503, "Set CLASHBOLT_DATABASE_URL for durable runs")
        if access_mode != "accounts":
            return ledger
        account = (
            getattr(http_request.state, "account", None) if http_request else None
        )
        if account is None or not account.get("schema"):
            raise HTTPException(403, "An authorized project context is required")
        operator_read = http_request.url.path in ("/api/operations", "/api/metrics")
        reviewer_write = (
            http_request.method == "POST"
            and http_request.url.path.startswith("/api/runs/")
            and http_request.url.path.endswith("/reviews")
        )
        return Ledger(
            dsn, schema=account["schema"], project_id=account["project_id"],
            actor_account_id=UUID(account["id"]), actor_session_epoch=account["epoch"],
            required_role=(
                "reviewer" if reviewer_write else
                "operator"
                if http_request.method not in ("GET", "HEAD", "OPTIONS")
                    or operator_read
                else "viewer"
            ),
        )

    def require_verifications(http_request: Request) -> VerificationJobs:
        return VerificationJobs(require_ledger(http_request))

    @app.get("/api/health")
    def health() -> dict:
        """Gap 6: Report subsystem status for graceful degradation."""
        db_breaker = get_breaker("database", failure_threshold=5, recovery_timeout=30.0)
        db_status = "unavailable"
        worker_status = "none"
        if ledger is not None:
            if not db_breaker.allow_request():
                db_status = "circuit_open"
            else:
                try:
                    with ledger.connect() as conn:
                        conn.execute("SELECT 1")
                    db_status = "ok"
                    db_breaker.record_success()
                except Exception:
                    db_status = "degraded"
                    db_breaker.record_failure()
            try:
                worker_count = ledger.operations()["responsive_workers"]
                worker_status = "ok" if worker_count > 0 else "none"
            except DatabaseError:
                worker_status = "unknown"
        overall = "ok" if db_status == "ok" else "degraded"
        return {
            "status": overall,
            "mode": "synthetic-local",
            "storage": "postgresql" if ledger else "memory-only",
            "subsystems": {
                "database": db_status,
                "workers": worker_status,
            },
            "circuit_breakers": all_breaker_statuses(),
        }

    @app.get("/api/ready")
    def ready(require_worker: bool = False) -> dict:
        """Readiness does not create schema or hide failed dependencies."""
        if ledger is None:
            return {"status": "ready", "storage": "volatile-scratch-only"}
        # Gap 5: Measure connection acquisition time.
        t0 = time.perf_counter()
        try:
            with ledger.connect() as connection:
                connection.execute("SELECT 1")
                acquire_ms = (time.perf_counter() - t0) * 1000.0
                record_db_connection_acquire(acquire_ms, success=True)
                revisions = connection.execute(
                    "SELECT component, version FROM schema_revision"
                ).fetchall()
                installed = {r["component"]: r["version"] for r in revisions}
                required = {
                    "control": BASE_SCHEMA_VERSION,
                    "policy": POLICY_SCHEMA_VERSION,
                }
                if access_mode == "accounts":
                    required["accounts"] = ACCOUNT_SCHEMA_VERSION
                if any(installed.get(key) != expected for key, expected in required.items()):
                    raise HTTPException(
                        503, "Database schema is missing or incompatible"
                    )
                if access_mode == "accounts":
                    active = connection.execute(
                        """
                        SELECT count(*) AS n FROM local_account a
                        JOIN project_membership m ON m.account_id = a.id
                        JOIN project_workspace w ON w.project_id = m.project_id
                        WHERE a.active = TRUE
                          AND (m.role = 'viewer' OR m.role = a.role)
                        """
                    ).fetchone()["n"]
                    if active == 0:
                        raise HTTPException(
                            503, "No active project account grants are configured"
                        )
        except DatabaseError as error:
            acquire_ms = (time.perf_counter() - t0) * 1000.0
            record_db_connection_acquire(acquire_ms, success=False)
            raise HTTPException(503, "Control database is unavailable") from error
        if require_worker:
            try:
                worker_count = ledger.operations()["responsive_workers"]
            except DatabaseError as error:
                raise HTTPException(503, "Worker liveness is unavailable") from error
            if worker_count < 1:
                raise HTTPException(503, "No responsive worker heartbeat")
        return {
            "status": "ready",
            "storage": "postgresql",
            "access_mode": access_mode,
            "connection_acquire_ms": round(acquire_ms, 3),
        }

    @app.get("/api/catalog")
    def catalog() -> dict:
        return {
            "target_id": TARGET_ID,
            "target_revision": TARGET_REVISION,
            "fixture": FIXTURE,
            "fixture_hash": FIXTURE_HASH,
            "variants": ["racy", "locked"],
            "schedules": [
                {"id": name, "gates": list(gates)} for name, gates in SCHEDULES.items()
            ],
            "oracle": {
                "id": ORACLE_ID,
                "version": ORACLE_VERSION,
                "sha256": ORACLE_HASH,
                "rule": ORACLE_RULE,
                "authority": "fixed-demo-rule",
            },
            "storage": "postgresql" if ledger else "memory-only",
            "access_mode": access_mode,
            "execution_backends": (
                ["memory", "native-postgresql"]
                if dsn and (
                    os.getenv("CLASHBOLT_TARGET_CLUSTER_URL")
                    or os.getenv("CLASHBOLT_TARGET_ADMIN_URL")
                )
                else ["memory"]
            ),
            "limitations": (
                "Local synthetic fixture only; no external targets, "
                "network isolation, or human-approved policy"
            ),
        }

    @app.get("/api/release-profile")
    def release_profile() -> dict:
        return {
            "scope": "SYNTHETIC_FIXTURE_ONLY",
            "evidence_class": "DEVELOPER_CONTROLLED",
            "supported_targets": sorted(ALLOWED_FIXTURES),
            "ai_enabled_by_default": False,
            "ai_kill_switch_active": is_ai_disabled(),
            "external_promotion_eligible": False,
        }

    @app.post("/api/experiments", status_code=201)
    async def create_experiment(request: ExperimentRequest) -> dict:
        # A process-global scratch cache cannot enforce project isolation.
        if access_mode == "accounts":
            raise HTTPException(404, "Use durable project-scoped runs")
        witness = await execute(request.variant, request.schedule)
        run_id = str(uuid4())
        result = {"run_id": run_id, "witness": witness, "replay_status": "NOT_RUN"}
        runs[run_id] = result
        if len(runs) > max_scratch_runs:
            runs.popitem(last=False)
        return result

    @app.get("/api/experiments/{run_id}")
    def get_experiment(run_id: str) -> dict:
        if access_mode == "accounts":
            raise HTTPException(404, "Use durable project-scoped runs")
        if run_id not in runs:
            raise HTTPException(404, "Experiment not found (state is in-memory)")
        return runs[run_id]

    @app.post("/api/experiments/{run_id}/replay")
    async def replay_experiment(run_id: str) -> dict:
        if access_mode == "accounts":
            raise HTTPException(404, "Use durable project-scoped runs")
        original = runs.get(run_id)
        if original is None:
            raise HTTPException(404, "Experiment not found (state is in-memory)")
        witness = original["witness"]
        replayed = await execute(witness["variant"], witness["schedule"])
        same = (
            witness["complete"]
            and replayed["complete"]
            and witness["evidence_sha256"] == replayed["evidence_sha256"]
        )
        original["replay_status"] = "REPRODUCED" if same else "UNCONFIRMED"
        return {
            "run_id": run_id,
            "replay_status": original["replay_status"],
            "original_sha256": witness["evidence_sha256"],
            "replay_sha256": replayed["evidence_sha256"],
            "replay_verdict": replayed["verdict"],
            "scope": "SYNTHETIC_ONLY",
        }

    @app.get("/api/operations")
    def operations(
        http_request: Request, x_operator_token: str | None = Header(default=None),
    ) -> dict:
        require_operator(x_operator_token, http_request)
        snapshot = require_ledger(http_request).operations()
        return {**snapshot, "diagnostics": diagnose_operations(snapshot)}

    @app.get("/api/metrics")
    def metrics(
        http_request: Request, x_operator_token: str | None = Header(default=None),
    ):
        require_operator(x_operator_token, http_request)
        body = operational_metrics(require_ledger(http_request).operations())
        body += request_duration_metrics()
        body += db_health_metrics()
        body += rate_limit_metrics()
        body += trace_metrics()
        return Response(
            body,
            media_type="text/plain; version=0.0.4; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/traces")
    def list_traces(
        http_request: Request, x_operator_token: str | None = Header(default=None),
    ) -> dict:
        """Gap D: List recent distributed traces."""
        require_operator(x_operator_token, http_request)
        # Scope traces by project_id in accounts mode to prevent cross-tenant disclosure.
        acct = getattr(http_request.state, "account", None)
        pid = acct["project_id"] if isinstance(acct, dict) and access_mode == "accounts" else None
        return {"traces": recent_traces(limit=50, project_id=pid)}

    @app.get("/api/traces/{trace_id}")
    def get_trace_detail(
        trace_id: str,
        http_request: Request,
        x_operator_token: str | None = Header(default=None),
    ) -> dict:
        """Gap D: Retrieve spans for a specific trace."""
        require_operator(x_operator_token, http_request)
        if len(trace_id) != 32 or not all(c in "0123456789abcdef" for c in trace_id):
            raise HTTPException(400, "Invalid trace ID format")
        acct = getattr(http_request.state, "account", None)
        pid = acct["project_id"] if isinstance(acct, dict) and access_mode == "accounts" else None
        spans = get_trace(trace_id, project_id=pid)
        if not spans:
            raise HTTPException(404, "Trace not found")
        return {"trace_id": trace_id, "spans": spans}

    @app.get("/api/dead-letters")
    def list_dead_letters(
        http_request: Request, x_operator_token: str | None = Header(default=None),
    ) -> dict:
        """Gap C: View failed operations in the dead letter log."""
        require_operator(x_operator_token, http_request)
        acct = getattr(http_request.state, "account", None)
        pid = acct["project_id"] if isinstance(acct, dict) and access_mode == "accounts" else None
        return {"dead_letters": dead_letter_snapshot(project_id=pid)}

    # -------------------------------------------------------------------
    # Gap B: Tool registry discovery endpoint
    # -------------------------------------------------------------------
    @app.get("/api/agent/tools")
    def list_agent_tools(
        http_request: Request,
        x_operator_token: str | None = Header(default=None),
        status_filter: str | None = Query(default=None),
        tag: str | None = Query(default=None),
    ) -> dict:
        """Gap B: List registered agent tools with optional filtering."""
        require_operator(x_operator_token, http_request)
        registry = get_tool_registry()
        status_enum = None
        if status_filter:
            try:
                status_enum = ToolStatus(status_filter.upper())
            except ValueError:
                raise HTTPException(400, f"Invalid status: {status_filter}")
        tools = registry.discover(status=status_enum, tag=tag)
        return {"tools": tools, "metrics": registry.metrics()}

    # -------------------------------------------------------------------
    # Gap A: Context quality diagnostics endpoint
    # -------------------------------------------------------------------
    @app.post("/api/agent/context-quality")
    def evaluate_context_quality(
        http_request: Request,
        x_operator_token: str | None = Header(default=None),
        body: dict = Body(...),
    ) -> dict:
        """Gap A: Score context window quality for agent interactions."""
        require_operator(x_operator_token, http_request)
        messages = body.get("messages", [])
        if not isinstance(messages, list):
            raise HTTPException(400, "messages must be a list")
        if len(messages) > 500:
            raise HTTPException(400, "Too many messages (max 500)")
        for item in messages:
            if not isinstance(item, dict):
                raise HTTPException(400, "Each message must be an object")
            if len(str(item.get("content", ""))) > 50_000:
                raise HTTPException(400, "Message content exceeds 50000 characters")
        return context_quality_score(messages)

    @app.get("/api/experiment-draft")
    def get_experiment_draft(http_request: Request) -> dict:
        if access_mode == "accounts":
            account = http_request.state.account
            return {"saved": account_store.get_account_draft(
                UUID(account["id"]), account["project_id"], session_epoch=account["epoch"],
            )}
        return {"saved": require_ledger(http_request).get_draft()}

    @app.post("/api/experiment-draft")
    def save_experiment_draft(
        request: DraftRequest, http_request: Request,
        x_operator_token: str | None = Header(default=None),
    ) -> dict:
        require_operator(x_operator_token, http_request)
        draft = {
            "variant": request.variant,
            "schedule": request.schedule,
            "execution_backend": request.execution_backend,
        }
        try:
            if access_mode == "accounts":
                account = http_request.state.account
                return account_store.save_account_draft(
                    UUID(account["id"]), draft, request.expected_version,
                    account["project_id"], session_epoch=account["epoch"],
                )
            return require_ledger(http_request).save_draft(draft, request.expected_version)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @app.get("/api/runs")
    def list_runs(
        http_request: Request, limit: int = Query(default=20, ge=1, le=100)
    ) -> dict:
        try:
            return {"runs": require_ledger(http_request).recent(limit)}
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/api/runs/preview")
    def preview_run(
        request: RunPreviewRequest, http_request: Request,
        x_operator_token: str | None = Header(default=None),
    ) -> dict:
        # An advisory, authorized, project-scoped DB snapshot. No admission or
        # target is created. Revalidate everything in the actual submit.
        require_operator(x_operator_token, http_request)
        return require_ledger(http_request).preview_run(
            approved_oracle_id=request.approved_oracle_id,
            execution_backend=request.execution_backend,
            step_budget=request.step_budget,
            reserved_cpu_ms=request.reserved_cpu_ms,
        )

    @app.post("/api/runs", status_code=201)
    def submit_run(
        request: RunRequest, http_request: Request,
        x_operator_token: str | None = Header(default=None),
    ) -> dict:
        require_operator(x_operator_token, http_request)
        store = require_ledger(http_request)
        try:
            return store.admit(
                client_key=request.client_key,
                variant=request.variant,
                schedule=request.schedule,
                step_budget=request.step_budget,
                approved_oracle_id=request.approved_oracle_id,
                execution_backend=request.execution_backend,
                reserved_cpu_ms=request.reserved_cpu_ms,
            )
        except ValueError as error:
            status = 429 if "quota" in str(error).lower() else 409
            raise HTTPException(status, str(error)) from error

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: UUID, http_request: Request) -> dict:
        run = require_ledger(http_request).get(run_id)
        if not run:
            raise HTTPException(404, "Run not found")
        return run

    @app.get("/api/runs/{run_id}/events")
    def get_events(
        run_id: UUID, http_request: Request, after: int = 0, limit: int = 100
    ) -> dict:
        if not 0 <= after <= MAX_EVENT_VERSION or not 1 <= limit <= 100:
            raise HTTPException(422, "Invalid event cursor or limit")
        store = require_ledger(http_request)
        if not store.get(run_id):
            raise HTTPException(404, "Run not found")
        return {
            "run_id": str(run_id),
            **store.transition_page(run_id, after=after, limit=limit),
        }

    @app.get("/api/runs/{run_id}/stream")
    async def stream_events(request: Request, run_id: UUID, after: int = 0):
        store = require_ledger(request)
        if not 0 <= after <= MAX_EVENT_VERSION:
            raise HTTPException(422, "Invalid event cursor")
        resume = request.headers.get("Last-Event-ID")
        if resume is not None:
            if (
                not resume.isascii() or not resume.isdigit() or len(resume) > 19
                or int(resume) > MAX_EVENT_VERSION
            ):
                raise HTTPException(422, "Malformed Last-Event-ID")
            after = max(after, int(resume))
        if not await run_in_threadpool(store.get, run_id):
            raise HTTPException(404, "Run not found")

        async def messages():
            cursor = after
            # Streaming is advisory. Reconnect and GET the canonical snapshot.
            for _ in range(30):
                if await request.is_disconnected():
                    break
                # Replay all pending pages before waiting for another hint.
                for _ in range(20):
                    try:
                        page = await run_in_threadpool(store.transition_page, run_id, cursor)
                    except PermissionError:
                        # Response headers were already sent. End the stream
                        # without disclosing further project transitions.
                        return
                    for event in page["events"]:
                        cursor = event["version"]
                        payload = json.dumps(event, separators=(",", ":"))
                        yield f"id: {cursor}\nevent: transition\ndata: {payload}\n\n"
                    if not page["has_more"]:
                        break
                await asyncio.sleep(1)

        return StreamingResponse(
            messages(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/runs/{run_id}/cancel")
    def cancel_run(
        run_id: UUID, http_request: Request,
        body: Any = Body(default=None),
        x_operator_token: str | None = Header(default=None),
    ) -> dict:
        require_operator(x_operator_token, http_request)
        # Authorize first so unauthenticated callers learn nothing about the body.
        try:
            expected = CancelRequest.model_validate(body).expected_run_version
        except ValidationError as error:
            raise HTTPException(422, "expected_run_version is required") from error
        try:
            result = require_ledger(http_request).cancel(run_id, expected)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        if result is None:
            raise HTTPException(404, "Run not found")
        return result

    @app.get("/api/runs/{run_id}/reviews")
    def read_witness_reviews(
        run_id: UUID,
        http_request: Request,
        limit: int = Query(default=50, ge=1, le=50),
    ) -> dict:
        if access_mode != "accounts":
            raise HTTPException(404, "Named reviewers are not enabled")
        result = require_ledger(http_request).witness_reviews(run_id)
        if result is None:
            raise HTTPException(404, "Run not found in this project")
        return {**result, "reviews": result["reviews"][:limit]}

    @app.post("/api/runs/{run_id}/reviews", status_code=201)
    def write_witness_review(
        run_id: UUID, body: WitnessReviewInput, http_request: Request,
    ) -> dict:
        if access_mode != "accounts":
            raise HTTPException(404, "Named reviewers are not enabled")
        try:
            return require_ledger(http_request).review_witness(
                run_id, expected_version=body.expected_run_version,
                expected_evidence_sha256=body.expected_evidence_sha256,
                decision=body.decision, reason=body.reason,
            )
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @app.post("/api/runs/{run_id}/exports", status_code=201)
    def record_witness_export(
        run_id: UUID, http_request: Request,
        x_operator_token: str | None = Header(default=None),
    ) -> dict:
        require_operator(x_operator_token, http_request)
        try:
            record = require_ledger(http_request).record_bundle_export(run_id)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        if record is None:
            raise HTTPException(404, "Run not found in this project")
        return {**record, "download_path": f"/api/runs/{run_id}/bundle"}

    @app.get("/api/runs/{run_id}/exports")
    def list_witness_exports(
        run_id: UUID,
        http_request: Request,
        limit: int = Query(default=50, ge=1, le=50),
    ) -> dict:
        record = require_ledger(http_request).bundle_exports(run_id)
        if record is None:
            raise HTTPException(404, "Run not found in this project")
        return {**record, "exports": record["exports"][:limit]}

    @app.get("/api/runs/{run_id}/bundle")
    def download_witness_bundle(run_id: UUID, http_request: Request):
        current = require_ledger(http_request).get(run_id)
        if not current:
            raise HTTPException(404, "Run not found")
        if (
            current["status"] != "COMPLETE"
            or current["verdict"] not in ("PASS", "FAIL")
            or not current["witness"]
        ):
            raise HTTPException(409, "No currently certified witness to package")
        try:
            data = create_bundle(current["witness"])
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        # Read-only evidence package; no new execution or side effects.
        return Response(
            content=data,
            media_type="application/zip",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="clashbolt-witness-{run_id}.zip"'
                ),
                "Cache-Control": "no-store",
                "X-Clashbolt-Artifact-Sha256": hashlib.sha256(data).hexdigest(),
            },
        )

    @app.get("/api/runs/{run_id}/witness")
    def download_witness(run_id: UUID, http_request: Request) -> dict:
        result = require_ledger(http_request).get(run_id)
        if result is None:
            raise HTTPException(404, "Run not found")
        witness = result["witness"]
        if (
            result["status"] != "COMPLETE" or result["verdict"] not in ("PASS", "FAIL")
            or validate_contract(witness) is not None
            or not witness["complete"] or witness["verdict"] != result["verdict"]
        ):
            raise HTTPException(409, "No currently certified witness to download")
        return witness

    @app.post("/api/runs/{run_id}/verification-jobs", status_code=202)
    def enqueue_verification(
        run_id: UUID, body: VerificationRequest, http_request: Request,
        x_operator_token: str | None = Header(default=None),
    ) -> dict:
        require_operator(x_operator_token, http_request)
        try:
            return require_verifications(http_request).submit(run_id, body.kind)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @app.get("/api/verification-jobs/{job_id}")
    def read_verification(job_id: UUID, http_request: Request) -> dict:
        record = require_verifications(http_request).get(job_id)
        if record is None:
            raise HTTPException(404, "Verification job not found")
        return record

    @app.post("/api/runs/{run_id}/reduce")
    async def minimize_witness(
        run_id: UUID, http_request: Request,
        x_operator_token: str | None = Header(default=None),
    ) -> dict:
        require_operator(x_operator_token, http_request)
        current = require_ledger(http_request).get(run_id)
        if not current or current["status"] != "COMPLETE" or current["verdict"] != "FAIL":
            raise HTTPException(409, "Only current approved failures can be reduced")
        if current["execution_backend"] == "native-postgresql":
            raise HTTPException(409, "Native reductions require a worker verification job")
        cached = require_ledger(http_request).get_reduction(run_id)
        if cached:
            return cached
        report = await asyncio.to_thread(
            reduce_witness,
            current["witness"],
            os.getenv("CLASHBOLT_TARGET_ADMIN_URL"),
            dsn,
        )
        if report["status"] not in ("MINIMAL", "BOUNDED"):
            raise HTTPException(409, report.get("reason", "Reduction not confirmed"))
        saved = require_ledger(http_request).record_reduction(
            run_id, current["version"], report
        )
        if not saved:
            raise HTTPException(409, "Run verdict changed during reduction")
        return saved

    @app.get("/api/runs/{run_id}/reduction")
    def read_reduction(run_id: UUID, http_request: Request) -> dict:
        saved = require_ledger(http_request).get_reduction(run_id)
        if not saved:
            raise HTTPException(404, "No current reduction report")
        return saved

    @app.post("/api/runs/{run_id}/replay")
    async def replay_durable_run(
        run_id: UUID, http_request: Request,
        x_operator_token: str | None = Header(default=None),
    ) -> dict:
        require_operator(x_operator_token, http_request)
        original = require_ledger(http_request).get(run_id)
        if original is None:
            raise HTTPException(404, "Run not found")
        if original["execution_backend"] == "native-postgresql":
            raise HTTPException(409, "Native replay requires a worker verification job")
        witness = original["witness"]
        if witness is None:
            raise HTTPException(409, "Run has no replayable witness")
        proof = await verify(witness)
        latest = require_ledger(http_request).get(run_id)
        same = (
            proof["status"] == "REPRODUCED"
            and latest is not None
            and latest["version"] == original["version"]
            and latest["status"] == "COMPLETE"
            and latest["verdict"] in ("PASS", "FAIL")
        )
        return {
            "run_id": str(run_id),
            "replay_status": "REPRODUCED" if same else "UNCONFIRMED",
            "original_sha256": witness.get("evidence_sha256"),
            "replay_sha256": proof.get("replay_sha256"),
            "replay_verdict": proof.get("verdict") if same else "UNKNOWN",
            "scope": "SYNTHETIC_ONLY",
            "adjudicated_verdict": latest["verdict"] if latest else "UNKNOWN",
        }

    @app.middleware("http")
    async def request_envelope(request: Request, call_next):
        req_id = _resolve_request_id(request)
        request.state.request_id = req_id
        t0 = time.perf_counter()

        # Gap D: Parse W3C traceparent or start new trace (always valid 32-hex ID).
        parsed = parse_traceparent(request.headers.get("traceparent"))
        if parsed:
            trace_id, parent_span_id = parsed
        else:
            trace_id = secrets.token_hex(16)
            parent_span_id = None

        # Gap 3: Per-route rate limiting for /api/ paths.
        rl_headers: dict[str, str] = {}
        if request.url.path.startswith("/api/"):
            peer = request.client.host if request.client else "unknown"
            allowed, rl_headers = _check_rate_limit(
                peer, request.url.path, request.method,
            )
            if not allowed:
                resp = _error_response(
                    request, 429, "rate_limited",
                    "Too many requests, slow down",
                    headers=rl_headers,
                )
                record_rate_limit_reject()
                return resp

        if request.method in ("POST", "PUT", "PATCH"):
            raw_len = request.headers.get("content-length")
            if raw_len is not None:
                if not raw_len.isdigit() or int(raw_len) > MAX_REQUEST_BODY_BYTES:
                    return _error_response(
                        request,
                        413,
                        "payload_too_large",
                        f"Request body exceeds {MAX_REQUEST_BODY_BYTES} bytes",
                    )
            else:
                received = bytearray()
                async for chunk in request.stream():
                    received.extend(chunk)
                    if len(received) > MAX_REQUEST_BODY_BYTES:
                        return _error_response(
                            request,
                            413,
                            "payload_too_large",
                            f"Request body exceeds {MAX_REQUEST_BODY_BYTES} bytes",
                        )
                request._body = bytes(received)
        response = await call_next(request)
        duration_ms = (time.perf_counter() - t0) * 1000.0
        _apply_security_headers(request, response, req_id)
        response.headers["X-Response-Time-Ms"] = f"{duration_ms:.1f}"

        # Gap D: Record request span and propagate trace context.
        span = Span(
            name=f"{request.method} {request.url.path}",
            trace_id=trace_id,
            parent_span_id=parent_span_id,
        )
        # Tag span with project_id for tenant-scoped trace queries.
        acct = getattr(request.state, "account", None)
        if isinstance(acct, dict) and acct.get("project_id"):
            span.project_id = acct["project_id"]
        span.set_attribute("http.method", request.method)
        span.set_attribute("http.route", request.url.path)
        span.set_attribute("http.status_code", response.status_code)
        span.set_attribute("duration_ms", round(duration_ms, 3))
        if response.status_code >= 400:
            span.set_error(f"HTTP {response.status_code}")
        span.finish()
        unauth_noise = (
            access_mode == "accounts"
            and acct is None
            and response.status_code in (401, 403, 404)
        )
        if not unauth_noise:
            _store_span(span)
        response.headers["traceparent"] = format_traceparent(
            trace_id, span.span_id,
        )

        # Attach rate-limit headers to all /api/ responses.
        if request.url.path.startswith("/api/"):
            for k, v in rl_headers.items():
                response.headers.setdefault(k, v)
            record_request_duration(
                request.method, request.url.path, response.status_code, duration_ms,
            )

        log_event(
            _API_LOGGER,
            "http_request",
            correlation_id=req_id,
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            duration_ms=round(duration_ms, 3),
        )
        return response

    if frontend_dir:
        # API routes are registered first; only static build artifacts are served.
        app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")
    return app


app = create_app()
