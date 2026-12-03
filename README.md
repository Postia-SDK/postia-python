# Postia Python SDK (`postia`)

[![Official Postia SDK](https://img.shields.io/badge/Postia-Official%20SDK-000000?style=flat-square)](https://developers.postia.app/)

Official Python 3.10+ SDK for the [Postia API](https://pub.postia.app). Zero runtime dependencies — built cleanly on the Python standard library with full type annotations.

## Installation

```bash
pip install postia
```

## Quick Start

```python
import os
from postia import PostiaClient, PostiaError

with PostiaClient(api_key=os.environ["POSTIA_API_KEY"]) as client:
    # 1. Check account, scopes, and credits
    me = client.get_me()
    print(f"Credits remaining: {me.get('credits')}")

    # 2. List connected channels
    channels = client.list_channels()["data"]

    # 3. Create & schedule a post (with optional Idempotency-Key)
    post = client.create_post(
        text="Hello from the Postia Python SDK!",
        channel_ids=[c["channel_id"] for c in channels],
        schedule_at="2026-12-24T09:00:00Z",
        idempotency_key="welcome-post-2026-12-24",
    )
    print(post["post_id"], post["status"])
```

## Error Handling (`application/problem+json`)

All non-2xx responses raise `PostiaError` parsed from RFC 9457 `application/problem+json`:

```python
try:
    client.create_post(text="Hello")
except PostiaError as err:
    print(
        err.status,      # e.g. 400
        err.code,        # e.g. "validation_failed", "credits_exhausted", "rate_limited"
        err.title,
        err.detail,
        err.errors,      # [{"field": "...", "message": "..."}]
        err.request_id,
        err.retry_after,
    )
```

## Endpoints Covered

| Group | Methods |
| --- | --- |
| Account | `get_me()`, `list_channels()` |
| Posts | `list_posts()`, `paginate_posts()`, `create_post()`, `get_post()`, `update_post()`, `delete_post()`, `publish_post()`, `schedule_post()` |
| Media | `start_upload()`, `complete_upload()`, `upload_media()`, `add_media_from_url()` |
| Analytics | `get_analytics()` |
| Webhooks | `list_webhooks()`, `create_webhook()`, `get_webhook()`, `update_webhook()`, `delete_webhook()`, `rotate_webhook_secret()`, `test_webhook()`, `list_webhook_deliveries()`, `redeliver_webhook()` |

## Media Upload Helper

```python
from pathlib import Path

draft = client.create_post(text="Check out this photo!", channel_ids=[channel_id])
updated = client.upload_media(
    post_id=draft["post_id"],
    file_name="photo.jpg",
    data=Path("photo.jpg").read_bytes(),
    content_type="image/jpeg",
    alt="A sunny landscape",
)
client.publish_post(updated["post_id"])
```

## Webhook Signature Verification

```python
from postia import verify_webhook_signature

is_valid = verify_webhook_signature(
    payload=raw_body_bytes,
    signature_header=request.headers["Postia-Signature"],
    secret=os.environ["POSTIA_WEBHOOK_SECRET"],
)
```

## License

MIT
