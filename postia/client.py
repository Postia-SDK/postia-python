"""Postia API client, types, error handling, and webhook signature verification."""

from __future__ import annotations

from datetime import date

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Literal, Mapping, Sequence, TypedDict

DEFAULT_BASE_URL = "https://pub.postia.app"
DEFAULT_TIMEOUT = 30.0

PostStatus = Literal[
    "draft",
    "scheduled",
    "publishing",
    "published",
    "partiallyFailed",
    "failed",
    "canceled",
]

WebhookEventType = Literal[
    "post.published",
    "post.failed",
    "channel.disconnected",
]

WebhookDeliveryStatus = Literal["pending", "succeeded", "failed"]


class PostiaFieldError(TypedDict):
    field: str
    message: str


@dataclass(frozen=True, slots=True)
class RateLimitInfo:
    limit: int | None = None
    remaining: int | None = None
    reset: int | None = None


class MeAccount(TypedDict, total=False):
    id: str
    status: str


class MeKey(TypedDict, total=False):
    prefix: str
    mode: str
    scopes: list[str]
    expires_at: str | None


class MeLimits(TypedDict, total=False):
    requests_per_second: int


class MeResponse(TypedDict, total=False):
    account: MeAccount
    key: MeKey
    limits: MeLimits
    credits: int


class ChannelAccount(TypedDict):
    title: str
    external_id: str


class Channel(TypedDict, total=False):
    channel_id: str
    network: str
    title: str
    external_id: str
    account: ChannelAccount
    active: bool


class ListChannelsResponse(TypedDict):
    data: list[Channel]


class PostMedia(TypedDict, total=False):
    media_id: str
    kind: str
    mime_type: str
    file_name: str
    alt: str | None
    bytes: int
    width: int
    height: int


class PostChannelResult(TypedDict, total=False):
    channel_id: str | None
    publication_id: str
    status: str
    url: str
    error: str


class PostSummary(TypedDict, total=False):
    post_id: str
    status: PostStatus
    title: str | None
    text: str
    scheduled_at: str | None
    published_at: str | None
    repeat: dict[str, Any] | None
    channels: list[PostChannelResult]
    media: int


class Post(TypedDict, total=False):
    post_id: str
    status: PostStatus
    title: str | None
    text: str
    scheduled_at: str | None
    published_at: str | None
    repeat: dict[str, Any] | None
    media: list[PostMedia]
    has_cover: bool
    append_signature: bool
    settings: list[dict[str, Any]]
    cross_post: dict[str, Any] | None
    channels: list[PostChannelResult]


class ListPostsResponse(TypedDict):
    data: list[PostSummary]
    total: int
    next_cursor: str | None


class DeleteResponse(TypedDict):
    deleted: bool


class StartUploadResponse(TypedDict):
    upload_id: str
    upload_url: str
    method: Literal["PUT"]
    expires_in_seconds: int


class AnalyticsPublishing(TypedDict, total=False):
    days: int
    published: int
    failed: int
    skipped: int
    pending: int
    per_network: list[dict[str, Any]]
    daily_published: list[dict[str, Any]]


class AnalyticsAudiencePoint(TypedDict):
    at: str
    members: int


class AnalyticsAudienceSeries(TypedDict):
    channel_id: str
    network: str
    title: str
    change: float
    points: list[AnalyticsAudiencePoint]


class AnalyticsPostNumbers(TypedDict):
    """None means the network does not give that number."""

    views: int | None
    reach: int | None
    likes: int | None
    comments: int | None
    shares: int | None
    saves: int | None
    clicks: int | None


class AnalyticsPost(AnalyticsPostNumbers):
    post_id: str
    channel_id: str | None
    network: str | None
    title: str | None
    text: str
    url: str | None
    published_at: str
    read_at: str


class AnalyticsPosts(TypedDict):
    """Totals over the `measured` posts, and the 20 most recent of them."""

    measured: int
    totals: AnalyticsPostNumbers
    posts: list[AnalyticsPost]


class AnalyticsResponse(TypedDict, total=False):
    publishing: AnalyticsPublishing
    audience: list[AnalyticsAudienceSeries]
    posts: AnalyticsPosts


class Webhook(TypedDict, total=False):
    id: str
    url: str
    events: list[WebhookEventType]
    active: bool
    failing_since: str | None
    created_at: str
    secret: str


class ListWebhooksResponse(TypedDict):
    data: list[Webhook]


class WebhookDelivery(TypedDict):
    id: str
    event_id: str
    type: str
    status: WebhookDeliveryStatus
    attempt: int
    next_attempt_at: str | None
    response_status: int | None
    response_ms: int | None
    error: str | None
    created_at: str


class ListWebhookDeliveriesResponse(TypedDict):
    data: list[WebhookDelivery]
    next_cursor: str | None


class WebhookEvent(TypedDict):
    id: str
    type: str
    created_at: str
    data: dict[str, Any]


@dataclass(slots=True)
class PostiaError(Exception):
    """Exception raised when the Postia API returns a non-2xx RFC 9457 problem response."""

    status: int
    code: str
    title: str
    detail: str | None = None
    errors: list[PostiaFieldError] = field(default_factory=list)
    request_id: str | None = None
    type: str | None = None
    retry_after: int | None = None
    rate_limit: RateLimitInfo | None = None

    def __post_init__(self) -> None:
        message = f"{self.title}: {self.detail}" if self.detail else self.title
        Exception.__init__(self, message)

    @property
    def requestId(self) -> str | None:
        """CamelCase alias for `request_id`."""
        return self.request_id

    @property
    def retryAfter(self) -> int | None:
        """CamelCase alias for `retry_after`."""
        return self.retry_after


TransportFn = Callable[
    [str, str, Mapping[str, str], bytes | None, float],
    tuple[int, Mapping[str, str], bytes],
]


def _default_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: bytes | None,
    timeout: float,
) -> tuple[int, Mapping[str, str], bytes]:
    req = urllib.request.Request(
        url=url,
        data=body,
        headers=dict(headers),
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, resp_headers, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        return exc.code, resp_headers, raw


def _extract_code_from_type(problem_type: Any, status: int) -> str:
    if isinstance(problem_type, str) and problem_type and problem_type != "about:blank":
        clean = problem_type.split("?", 1)[0].split("#", 1)[0]
        parts = [p for p in clean.split("/") if p]
        if parts:
            return parts[-1]
    return f"http_{status}"


def _parse_optional_int(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _parse_rate_limit(headers: Mapping[str, str]) -> RateLimitInfo | None:
    limit = _parse_optional_int(headers.get("ratelimit-limit"))
    remaining = _parse_optional_int(headers.get("ratelimit-remaining"))
    reset = _parse_optional_int(headers.get("ratelimit-reset"))
    if limit is None and remaining is None and reset is None:
        return None
    return RateLimitInfo(limit=limit, remaining=remaining, reset=reset)


def _normalize_field_errors(value: Any) -> list[PostiaFieldError]:
    if not isinstance(value, list):
        return []
    out: list[PostiaFieldError] = []
    for item in value:
        if (
            isinstance(item, dict)
            and isinstance(item.get("field"), str)
            and isinstance(item.get("message"), str)
        ):
            out.append({"field": item["field"], "message": item["message"]})
    return out


def verify_webhook_signature(
    payload: str | bytes,
    signature_header: str,
    secret: str,
    *,
    tolerance_seconds: int = 300,
    now_seconds: int | None = None,
) -> bool:
    """Verify a `Postia-Signature` header (`t=<unix>,v1=<hex>`) using HMAC-SHA256."""
    if not signature_header or not secret:
        return False

    timestamp_str: str | None = None
    signatures: list[str] = []

    for part in signature_header.split(","):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip()
        v = v.strip()
        if k == "t":
            timestamp_str = v
        elif k == "v1" and v:
            signatures.append(v.lower())

    if not timestamp_str or not signatures or not timestamp_str.isdigit():
        return False

    timestamp = int(timestamp_str)
    current = int(time.time()) if now_seconds is None else now_seconds
    if abs(current - timestamp) > tolerance_seconds:
        return False

    payload_bytes = payload.encode("utf-8") if isinstance(payload, str) else payload
    signed = timestamp_str.encode("utf-8") + b"." + payload_bytes
    expected_hex = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()

    return any(hmac.compare_digest(sig, expected_hex) for sig in signatures)


class PostiaClient:
    """Synchronous client for the Postia public API (`https://pub.postia.app`)."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        transport: TransportFn | None = None,
        apiKey: str | None = None,
        baseUrl: str | None = None,
    ) -> None:
        resolved_key = api_key if api_key is not None else apiKey
        if not isinstance(resolved_key, str) or not resolved_key.strip():
            raise ValueError("PostiaClient requires a non-empty api_key")

        resolved_base = base_url if base_url is not None else baseUrl
        self.api_key: str = resolved_key
        self.base_url: str = (resolved_base or DEFAULT_BASE_URL).rstrip("/")
        self.timeout: float = timeout
        self._transport: TransportFn = transport or _default_transport

    def close(self) -> None:
        """No-op for context-manager compatibility (stdlib urllib opens per request)."""

    def __enter__(self) -> PostiaClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, Any] | None = None,
        body: Mapping[str, Any] | None = None,
        idempotency_key: str | None = None,
        timeout: float | None = None,
    ) -> Any:
        url = f"{self.base_url}{path}"
        if query:
            filtered = {k: str(v) for k, v in query.items() if v is not None}
            if filtered:
                url = f"{url}?{urllib.parse.urlencode(filtered)}"

        headers: dict[str, str] = {
            "Accept": "application/json, application/problem+json",
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": "postia-python/1.2.0",
        }
        if method in ("POST", "PATCH") and idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key

        raw_body: bytes | None = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            raw_body = json.dumps(body, separators=(",", ":")).encode("utf-8")

        status, resp_headers, raw_resp = self._transport(
            method,
            url,
            headers,
            raw_body,
            self.timeout if timeout is None else timeout,
        )

        # Normalize header keys to lowercase for safe lookup
        norm_headers = {k.lower(): v for k, v in resp_headers.items()}

        parsed: Any = None
        raw_text = raw_resp.decode("utf-8", errors="replace") if raw_resp else ""
        if raw_text:
            try:
                parsed = json.loads(raw_text)
            except json.JSONDecodeError:
                parsed = None

        if status < 200 or status >= 300:
            problem = parsed if isinstance(parsed, dict) else {}
            err_status = problem.get("status") if isinstance(problem.get("status"), int) else status
            problem_type = problem.get("type") if isinstance(problem.get("type"), str) else None
            code = (
                problem["code"]
                if isinstance(problem.get("code"), str)
                else _extract_code_from_type(problem_type, err_status)
            )
            title = (
                problem["title"]
                if isinstance(problem.get("title"), str)
                else f"HTTP {err_status}"
            )
            detail = (
                problem["detail"]
                if isinstance(problem.get("detail"), str)
                else (raw_text[:500] if parsed is None and raw_text else None)
            )
            errors = _normalize_field_errors(problem.get("errors"))
            request_id = (
                problem["request_id"]
                if isinstance(problem.get("request_id"), str)
                else norm_headers.get("x-request-id")
            )
            raise PostiaError(
                status=err_status,
                code=code,
                title=title,
                detail=detail,
                errors=errors,
                request_id=request_id,
                type=problem_type,
                retry_after=_parse_optional_int(norm_headers.get("retry-after")),
                rate_limit=_parse_rate_limit(norm_headers),
            )

        return parsed if parsed is not None else {}

    @staticmethod
    def _resolve_idempotency(
        idempotency_key: str | None,
        idempotencyKey: str | None,
    ) -> str | None:
        return idempotency_key if idempotency_key is not None else idempotencyKey

    # ---- Account ----

    def get_me(self) -> MeResponse:
        """`GET /v1/me` — Inspect the caller's account, key scopes, rate limits, and credits."""
        return self._request("GET", "/v1/me")

    def list_channels(self) -> ListChannelsResponse:
        """`GET /v1/channels` — List connected social channels (`channels:read`)."""
        return self._request("GET", "/v1/channels")

    # ---- Posts ----

    def list_posts(
        self,
        *,
        limit: int | None = None,
        cursor: str | None = None,
        status: PostStatus | None = None,
        q: str | None = None,
    ) -> ListPostsResponse:
        """`GET /v1/posts` — List posts, newest first (`posts:read`)."""
        return self._request(
            "GET",
            "/v1/posts",
            query={"limit": limit, "cursor": cursor, "status": status, "q": q},
        )

    def paginate_posts(
        self,
        *,
        limit: int | None = None,
        status: PostStatus | None = None,
        q: str | None = None,
    ) -> Iterator[PostSummary]:
        """Iterate through all pages of posts matching the filters."""
        cursor: str | None = None
        while True:
            page = self.list_posts(limit=limit, cursor=cursor, status=status, q=q)
            for item in page.get("data", []):
                yield item
            cursor = page.get("next_cursor")
            if not cursor:
                break

    def create_post(
        self,
        *,
        text: str | None = None,
        title: str | None = None,
        channel_ids: Sequence[str] | None = None,
        channel_set_id: str | None = None,
        schedule_at: str | None = None,
        publish: bool | None = None,
        append_signature: bool | None = None,
        signature_id: str | None = None,
        watermark_id: str | None = None,
        folder_id: str | None = None,
        settings: Sequence[Mapping[str, Any]] | None = None,
        cross_post: Mapping[str, Any] | None = None,
        repeat: Mapping[str, Any] | None = None,
        channel_overrides: Sequence[Mapping[str, Any]] | None = None,
        idempotency_key: str | None = None,
        idempotencyKey: str | None = None,
    ) -> Post:
        """`POST /v1/posts` — Create a draft, or schedule/publish immediately (`posts:write`)."""
        body: dict[str, Any] = {}
        if text is not None:
            body["text"] = text
        if title is not None:
            body["title"] = title
        if channel_ids is not None:
            body["channel_ids"] = list(channel_ids)
        if channel_set_id is not None:
            body["channel_set_id"] = channel_set_id
        if schedule_at is not None:
            body["schedule_at"] = schedule_at
        if publish is not None:
            body["publish"] = publish
        if append_signature is not None:
            body["append_signature"] = append_signature
        if signature_id is not None:
            body["signature_id"] = signature_id
        if watermark_id is not None:
            body["watermark_id"] = watermark_id
        if folder_id is not None:
            body["folder_id"] = folder_id
        if settings is not None:
            body["settings"] = [dict(item) for item in settings]
        if cross_post is not None:
            body["cross_post"] = dict(cross_post)
        if repeat is not None:
            body["repeat"] = dict(repeat)
        if channel_overrides is not None:
            body["channel_overrides"] = [dict(item) for item in channel_overrides]

        return self._request(
            "POST",
            "/v1/posts",
            body=body,
            idempotency_key=self._resolve_idempotency(idempotency_key, idempotencyKey),
        )

    def get_post(self, post_id: str) -> Post:
        """`GET /v1/posts/{post_id}` — Fetch one post with media and per-channel results."""
        encoded = urllib.parse.quote(post_id, safe="")
        return self._request("GET", f"/v1/posts/{encoded}")

    def update_post(
        self,
        post_id: str,
        *,
        fields: Mapping[str, Any] | None = None,
        idempotency_key: str | None = None,
        idempotencyKey: str | None = None,
        **kwargs: Any,
    ) -> Post:
        """
        `PATCH /v1/posts/{post_id}` — Update a draft post (`posts:write`).

        Pass fields as keyword arguments (including explicit `None` to clear
        `title`, `signature_id`, `watermark_id`, or `folder_id`) or via `fields`.
        """
        body: dict[str, Any] = {}
        if fields is not None:
            body.update(fields)
        body.update(kwargs)

        encoded = urllib.parse.quote(post_id, safe="")
        return self._request(
            "PATCH",
            f"/v1/posts/{encoded}",
            body=body,
            idempotency_key=self._resolve_idempotency(idempotency_key, idempotencyKey),
        )

    def delete_post(self, post_id: str) -> DeleteResponse:
        """`DELETE /v1/posts/{post_id}` — Delete a post (`posts:write`)."""
        encoded = urllib.parse.quote(post_id, safe="")
        return self._request("DELETE", f"/v1/posts/{encoded}")

    def publish_post(
        self,
        post_id: str,
        *,
        idempotency_key: str | None = None,
        idempotencyKey: str | None = None,
    ) -> Post:
        """`POST /v1/posts/{post_id}/publish` — Send a draft post now (`posts:write`)."""
        encoded = urllib.parse.quote(post_id, safe="")
        return self._request(
            "POST",
            f"/v1/posts/{encoded}/publish",
            idempotency_key=self._resolve_idempotency(idempotency_key, idempotencyKey),
        )

    def schedule_post(
        self,
        post_id: str,
        schedule_at: str,
        *,
        idempotency_key: str | None = None,
        idempotencyKey: str | None = None,
    ) -> Post:
        """`POST /v1/posts/{post_id}/schedule` — Schedule a draft post (`posts:write`)."""
        encoded = urllib.parse.quote(post_id, safe="")
        return self._request(
            "POST",
            f"/v1/posts/{encoded}/schedule",
            body={"schedule_at": schedule_at},
            idempotency_key=self._resolve_idempotency(idempotency_key, idempotencyKey),
        )

    # ---- Media ----

    def start_upload(
        self,
        *,
        post_id: str,
        file_name: str,
        byte_size: int | None = None,
        as_role: Literal["cover"] | None = None,
        idempotency_key: str | None = None,
        idempotencyKey: str | None = None,
    ) -> StartUploadResponse:
        """`POST /v1/media/uploads` — Request a presigned upload URL (`media:write`)."""
        body: dict[str, Any] = {"post_id": post_id, "file_name": file_name}
        if byte_size is not None:
            body["byte_size"] = byte_size
        if as_role is not None:
            body["as"] = as_role

        return self._request(
            "POST",
            "/v1/media/uploads",
            body=body,
            idempotency_key=self._resolve_idempotency(idempotency_key, idempotencyKey),
        )

    def complete_upload(
        self,
        upload_id: str,
        *,
        post_id: str,
        as_role: Literal["cover"] | None = None,
        alt: str | None = None,
        file_name: str | None = None,
        idempotency_key: str | None = None,
        idempotencyKey: str | None = None,
    ) -> Post:
        """`POST /v1/media/uploads/{upload_id}/complete` — Attach an uploaded file (`media:write`)."""
        body: dict[str, Any] = {"post_id": post_id}
        if as_role is not None:
            body["as"] = as_role
        if alt is not None:
            body["alt"] = alt
        if file_name is not None:
            body["file_name"] = file_name

        encoded = urllib.parse.quote(upload_id, safe="")
        return self._request(
            "POST",
            f"/v1/media/uploads/{encoded}/complete",
            body=body,
            idempotency_key=self._resolve_idempotency(idempotency_key, idempotencyKey),
        )

    def upload_media(
        self,
        *,
        post_id: str,
        file_name: str,
        data: bytes,
        content_type: str | None = None,
        as_role: Literal["cover"] | None = None,
        alt: str | None = None,
        idempotency_key: str | None = None,
        idempotencyKey: str | None = None,
    ) -> Post:
        """Convenience helper: `start_upload` -> `PUT` bytes -> `complete_upload`."""
        idem = self._resolve_idempotency(idempotency_key, idempotencyKey)
        start = self.start_upload(
            post_id=post_id,
            file_name=file_name,
            byte_size=len(data),
            as_role=as_role,
            idempotency_key=f"{idem}:start" if idem else None,
        )

        put_headers: dict[str, str] = {}
        if content_type:
            put_headers["Content-Type"] = content_type

        put_status, _, _ = self._transport(
            start["method"],
            start["upload_url"],
            put_headers,
            data,
            self.timeout,
        )
        if put_status < 200 or put_status >= 300:
            raise PostiaError(
                status=put_status,
                code="upload_failed",
                title=f"Presigned upload failed with HTTP {put_status}",
            )

        return self.complete_upload(
            start["upload_id"],
            post_id=post_id,
            as_role=as_role,
            alt=alt,
            file_name=file_name,
            idempotency_key=f"{idem}:complete" if idem else None,
        )

    def add_media_from_url(
        self,
        *,
        post_id: str,
        url: str,
        alt: str | None = None,
        idempotency_key: str | None = None,
        idempotencyKey: str | None = None,
    ) -> Post:
        """`POST /v1/media/from_url` — Attach media downloaded from a public HTTPS URL."""
        body: dict[str, Any] = {"post_id": post_id, "url": url}
        if alt is not None:
            body["alt"] = alt

        return self._request(
            "POST",
            "/v1/media/from_url",
            body=body,
            idempotency_key=self._resolve_idempotency(idempotency_key, idempotencyKey),
        )

    # ---- Analytics ----

    def get_analytics(
        self,
        *,
        days: int | None = None,
        channel_id: str | list[str] | None = None,
        network: str | list[str] | None = None,
        from_: str | date | None = None,
        to: str | date | None = None,
    ) -> AnalyticsResponse:
        """`GET /v1/analytics` — Get publishing counts, audience series and post numbers (`analytics:read`).

        Filter by period (`from_`/`to`, ISO 8601 or `date`/`datetime`; `from_`
        overrides `days`), by network and by channel. Lists are sent comma-separated.
        """

        def csv(v: str | list[str] | None) -> str | None:
            return ",".join(v) if isinstance(v, (list, tuple)) else v

        def iso(v: str | date | None) -> str | None:
            return v.isoformat() if isinstance(v, date) else v

        return self._request(
            "GET",
            "/v1/analytics",
            query={
                "days": days,
                "channel_id": csv(channel_id),
                "network": csv(network),
                "from": iso(from_),
                "to": iso(to),
            },
        )

    # ---- Webhooks ----

    def list_webhooks(self) -> ListWebhooksResponse:
        """`GET /v1/webhooks` — List webhook endpoints (`webhooks:manage`)."""
        return self._request("GET", "/v1/webhooks")

    def create_webhook(
        self,
        *,
        url: str,
        events: Sequence[WebhookEventType],
        idempotency_key: str | None = None,
        idempotencyKey: str | None = None,
    ) -> Webhook:
        """`POST /v1/webhooks` — Create a webhook endpoint (`webhooks:manage`)."""
        return self._request(
            "POST",
            "/v1/webhooks",
            body={"url": url, "events": list(events)},
            idempotency_key=self._resolve_idempotency(idempotency_key, idempotencyKey),
        )

    def get_webhook(self, webhook_id: str) -> Webhook:
        """`GET /v1/webhooks/{webhook_id}` — Fetch one webhook endpoint (`webhooks:manage`)."""
        encoded = urllib.parse.quote(webhook_id, safe="")
        return self._request("GET", f"/v1/webhooks/{encoded}")

    def update_webhook(
        self,
        webhook_id: str,
        *,
        url: str | None = None,
        events: Sequence[WebhookEventType] | None = None,
        active: bool | None = None,
        idempotency_key: str | None = None,
        idempotencyKey: str | None = None,
    ) -> Webhook:
        """`PATCH /v1/webhooks/{webhook_id}` — Update or re-enable a webhook endpoint."""
        body: dict[str, Any] = {}
        if url is not None:
            body["url"] = url
        if events is not None:
            body["events"] = list(events)
        if active is not None:
            body["active"] = active

        encoded = urllib.parse.quote(webhook_id, safe="")
        return self._request(
            "PATCH",
            f"/v1/webhooks/{encoded}",
            body=body,
            idempotency_key=self._resolve_idempotency(idempotency_key, idempotencyKey),
        )

    def delete_webhook(self, webhook_id: str) -> DeleteResponse:
        """`DELETE /v1/webhooks/{webhook_id}` — Delete a webhook endpoint and its history."""
        encoded = urllib.parse.quote(webhook_id, safe="")
        return self._request("DELETE", f"/v1/webhooks/{encoded}")

    def rotate_webhook_secret(
        self,
        webhook_id: str,
        *,
        idempotency_key: str | None = None,
        idempotencyKey: str | None = None,
    ) -> Webhook:
        """`POST /v1/webhooks/{webhook_id}/rotate_secret` — Rotate the signing secret."""
        encoded = urllib.parse.quote(webhook_id, safe="")
        return self._request(
            "POST",
            f"/v1/webhooks/{encoded}/rotate_secret",
            idempotency_key=self._resolve_idempotency(idempotency_key, idempotencyKey),
        )

    def test_webhook(
        self,
        webhook_id: str,
        *,
        idempotency_key: str | None = None,
        idempotencyKey: str | None = None,
    ) -> WebhookDelivery:
        """`POST /v1/webhooks/{webhook_id}/test` — Queue a `ping` delivery."""
        encoded = urllib.parse.quote(webhook_id, safe="")
        return self._request(
            "POST",
            f"/v1/webhooks/{encoded}/test",
            idempotency_key=self._resolve_idempotency(idempotency_key, idempotencyKey),
        )

    def list_webhook_deliveries(
        self,
        webhook_id: str,
        *,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> ListWebhookDeliveriesResponse:
        """`GET /v1/webhooks/{webhook_id}/deliveries` — List deliveries, newest first."""
        encoded = urllib.parse.quote(webhook_id, safe="")
        return self._request(
            "GET",
            f"/v1/webhooks/{encoded}/deliveries",
            query={"limit": limit, "cursor": cursor},
        )

    def redeliver_webhook(
        self,
        webhook_id: str,
        delivery_id: str,
        *,
        idempotency_key: str | None = None,
        idempotencyKey: str | None = None,
    ) -> WebhookDelivery:
        """`POST /v1/webhooks/{webhook_id}/deliveries/{delivery_id}/redeliver`."""
        encoded_wh = urllib.parse.quote(webhook_id, safe="")
        encoded_del = urllib.parse.quote(delivery_id, safe="")
        return self._request(
            "POST",
            f"/v1/webhooks/{encoded_wh}/deliveries/{encoded_del}/redeliver",
            idempotency_key=self._resolve_idempotency(idempotency_key, idempotencyKey),
        )
