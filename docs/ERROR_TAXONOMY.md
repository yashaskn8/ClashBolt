# ClashBolt Error Taxonomy

All API error responses follow the shape:

```json
{
  "code": "<error_code>",
  "detail": "<human_readable_detail>",
  "request_id": "<uuid>"
}
```

## Stable Error Codes

These codes are contractual and will not change without a major version bump.

### Authentication & Authorization

| Code | HTTP Status | Description |
|---|---|---|
| `local_only` | 403 | Request originated from a non-loopback address or Host header. |
| `csrf_origin_denied` | 403 | Cross-origin state-changing request was rejected. |
| `permission_denied` | 403 | Project access changed or revoked before the transaction committed. |
| `private_session_required` | 401 | Private-mode endpoint requires an operator session cookie. |
| `operator_token_required` | 403 | Private-mode write requires a valid X-Operator-Token header. |
| `account_session_required` | 401 | Accounts-mode endpoint requires a valid identity cookie. |
| `project_access_denied` | 403 | No project membership grant for the selected project. |
| `role_forbidden` | 403 | Account role is not authorized for this operation. |
| `reviewer_required` | 403 | Independent reviewer credential is required. |
| `unknown_project` | 403 | Tool capability references an unknown project. |

### Validation & Input

| Code | HTTP Status | Description |
|---|---|---|
| `validation_error` | 422 | Pydantic request body validation failed. |
| `payload_too_large` | 413 | Request body exceeds 65,536 bytes. |

### Resource & State Conflicts

| Code | HTTP Status | Description |
|---|---|---|
| `http_404` | 404 | Requested resource does not exist. |
| `http_409` | 409 | State conflict: version mismatch, duplicate key, or concurrent mutation. |
| `http_429` | 429 | Rate limit exceeded (login attempts or quota exhaustion). |

### Infrastructure

| Code | HTTP Status | Description |
|---|---|---|
| `http_503` | 503 | Backend dependency is unavailable (database, schema mismatch, no workers). |
| `internal_error` | 500 | Unhandled server error; details are never disclosed. |

## Response Headers

Every response includes:

| Header | Description |
|---|---|
| `X-Request-ID` | Correlation ID for distributed tracing. Client-provided or auto-generated UUID. |
| `X-Content-Type-Options` | Always `nosniff`. |
| `Content-Security-Policy` | Strict CSP blocking inline scripts and external origins. |
| `Referrer-Policy` | `no-referrer`. |
| `Cache-Control` | `no-store` for all API responses. |
| `X-Response-Time-Ms` | Server-side request processing duration in milliseconds. |
| `Strict-Transport-Security` | Present when TLS is enabled. |

## Rate Limiting

Login attempts are rate-limited per peer IP address. When exceeded:

```
HTTP 429 Too Many Requests
Retry-After: 60
```
