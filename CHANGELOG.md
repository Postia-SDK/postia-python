# Changelog

All notable changes to the Postia Python SDK (`postia`) will be documented in this file.

## [1.2.0] - 2026-12-22

### Added

- Types for `posts` in the analytics response: views, reach, likes, comments, shares, saves and clicks, in total and per post. A number the network does not give is null.

## [1.1.0] - 2026-12-04

### Added

- Analytics filters: period (`from` / `to`), networks and several channels at once.
- Channel `external_id` (username or id on the network) and `account` (the connected account of a destination).

### Changed

- A destination channel's `title` is now its own name instead of "account / destination".

## [1.0.0] - 2026-12-03

### Added

- Initial release of the official zero-dependency Python 3.10+ SDK for the Postia API (`https://pub.postia.app`), built on the Python standard library with full type annotations (`py.typed`).
- Full coverage of all 22 OpenAPI 3.1 endpoints:
  - **Account**: `get_me()`, `list_channels()`
  - **Posts**: `list_posts()`, `paginate_posts()`, `create_post()`, `get_post()`, `update_post()`, `delete_post()`, `publish_post()`, `schedule_post()`
  - **Media**: `start_upload()`, `complete_upload()`, `upload_media()`, `add_media_from_url()`
  - **Analytics**: `get_analytics()`
  - **Webhooks**: `list_webhooks()`, `create_webhook()`, `get_webhook()`, `update_webhook()`, `delete_webhook()`, `rotate_webhook_secret()`, `test_webhook()`, `list_webhook_deliveries()`, `redeliver_webhook()`
- Bearer API key authentication (`Authorization: Bearer <api_key>`) via `PostiaClient` (with context manager support).
- `Idempotency-Key` header support (`idempotency_key`) on `POST` and `PATCH` requests.
- Typed RFC 9457 `application/problem+json` error handling via `PostiaError` (exposing `status`, `code`, `title`, `detail`, `errors`, `request_id`, `type`, `retry_after`, and `rate_limit`).
- Webhook HMAC-SHA256 signature and timestamp-window verification via `verify_webhook_signature()`.
