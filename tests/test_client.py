import hashlib
import hmac
import json
import unittest
from typing import Any, Mapping

from postia import (
    DEFAULT_BASE_URL,
    PostiaClient,
    PostiaError,
    verify_webhook_signature,
)


class MockTransport:
    def __init__(self, handler: Any) -> None:
        self.calls: list[dict[str, Any]] = []
        self._handler = handler

    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
    ) -> tuple[int, Mapping[str, str], bytes]:
        decoded_body: Any = None
        if body is not None:
            try:
                decoded_body = json.loads(body.decode("utf-8"))
            except Exception:
                decoded_body = body
        call = {
            "method": method,
            "url": url,
            "headers": {k.lower(): v for k, v in headers.items()},
            "body": decoded_body,
            "raw_body": body,
            "timeout": timeout,
        }
        self.calls.append(call)
        return self._handler(call)


def json_resp(
    payload: Any, status: int = 200, headers: Mapping[str, str] | None = None
) -> tuple[int, Mapping[str, str], bytes]:
    hdrs = {"content-type": "application/json"}
    if headers:
        hdrs.update(headers)
    return status, hdrs, json.dumps(payload).encode("utf-8")


class PostiaClientTests(unittest.TestCase):
    def test_defaults_and_validation(self) -> None:
        self.assertEqual(DEFAULT_BASE_URL, "https://pub.postia.app")
        with self.assertRaises(ValueError):
            PostiaClient("")

        client = PostiaClient(apiKey="pst_test_123", baseUrl="https://example.test///")
        self.assertEqual(client.base_url, "https://example.test")
        self.assertEqual(client.api_key, "pst_test_123")

    def test_all_22_endpoints_and_idempotency(self) -> None:
        def handler(call: dict[str, Any]) -> tuple[int, Mapping[str, str], bytes]:
            url = call["url"]
            method = call["method"]
            if url.endswith("/v1/me"):
                return json_resp({"account": {"id": "acc-1", "status": "active"}, "credits": 20})
            if url.endswith("/v1/channels"):
                return json_resp({"data": [{"channel_id": "ch-1", "network": "telegram", "title": "News", "active": True}]})
            if "/v1/posts?" in url:
                return json_resp({"data": [{"post_id": "p-1", "status": "draft"}], "total": 1, "next_cursor": None})
            if method == "POST" and url.endswith("/v1/posts"):
                return json_resp({"post_id": "p-1", "status": "draft"}, status=201)
            if method == "POST" and url.endswith("/v1/media/uploads"):
                return json_resp(
                    {
                        "upload_id": "up-1",
                        "upload_url": "https://uploads.example/up-1",
                        "method": "PUT",
                        "expires_in_seconds": 300,
                    },
                    status=201,
                )
            if url.startswith("https://uploads.example/"):
                return 200, {}, b""
            if method == "DELETE":
                return json_resp({"deleted": True})
            return json_resp({"ok": True})

        transport = MockTransport(handler)
        with PostiaClient("pst_test_secret", base_url="https://api.postia.test", transport=transport) as client:
            self.assertEqual(client.get_me()["credits"], 20)
            self.assertEqual(client.list_channels()["data"][0]["channel_id"], "ch-1")
            self.assertEqual(
                len(list(client.paginate_posts(limit=10, status="draft", q="hello"))),
                1,
            )
            client.create_post(text="hi", channel_ids=["ch-1"], idempotency_key="idem-1")
            client.get_post("p-1")
            client.update_post("p-1", text="updated", title=None, idempotency_key="idem-2")
            client.publish_post("p-1", idempotency_key="idem-3")
            client.schedule_post("p-1", "2026-12-24T09:00:00Z", idempotency_key="idem-4")
            client.delete_post("p-1")
            client.start_upload(post_id="p-1", file_name="a.jpg", byte_size=10, idempotency_key="idem-5")
            client.complete_upload("up-1", post_id="p-1", alt="photo", idempotency_key="idem-6")
            client.upload_media(
                post_id="p-1",
                file_name="b.png",
                data=b"\x01\x02\x03",
                content_type="image/png",
                alt="alt text",
                idempotency_key="idem-up",
            )
            client.add_media_from_url(post_id="p-1", url="https://example.com/pic.jpg", idempotency_key="idem-7")
            client.get_analytics(days=7, channel_id="ch-1")
            client.list_webhooks()
            client.create_webhook(url="https://hook.example/in", events=["post.published"], idempotency_key="idem-8")
            client.get_webhook("wh-1")
            client.update_webhook("wh-1", active=True, idempotency_key="idem-9")
            client.delete_webhook("wh-1")
            client.rotate_webhook_secret("wh-1", idempotency_key="idem-10")
            client.test_webhook("wh-1", idempotency_key="idem-11")
            client.list_webhook_deliveries("wh-1", limit=10, cursor="c1")
            client.redeliver_webhook("wh-1", "del-1", idempotency_key="idem-12")

        api_calls = [c for c in transport.calls if c["url"].startswith("https://api.postia.test")]
        self.assertGreaterEqual(len(api_calls), 22)
        for call in api_calls:
            self.assertEqual(call["headers"]["authorization"], "Bearer pst_test_secret")

        create_call = next(c for c in api_calls if c["method"] == "POST" and c["url"].endswith("/v1/posts"))
        self.assertEqual(create_call["headers"]["idempotency-key"], "idem-1")

        patch_call = next(c for c in api_calls if c["method"] == "PATCH" and c["url"].endswith("/v1/posts/p-1"))
        self.assertEqual(patch_call["headers"]["idempotency-key"], "idem-2")
        self.assertIsNone(patch_call["body"]["title"])

    def test_parses_problem_json_into_postia_error(self) -> None:
        def handler(_call: dict[str, Any]) -> tuple[int, Mapping[str, str], bytes]:
            return json_resp(
                {
                    "type": "https://developers.postia.app/errors/validation_failed",
                    "title": "The request has invalid fields",
                    "status": 400,
                    "detail": "Check text length",
                    "errors": [{"field": "text", "message": "Must be at most 100000 characters"}],
                    "request_id": "req_abc123",
                },
                status=400,
                headers={
                    "content-type": "application/problem+json",
                    "retry-after": "5",
                    "ratelimit-limit": "20",
                    "ratelimit-remaining": "0",
                    "ratelimit-reset": "1",
                },
            )

        client = PostiaClient("pst_test_123", transport=MockTransport(handler))
        with self.assertRaises(PostiaError) as ctx:
            client.create_post(text="bad")

        err = ctx.exception
        self.assertEqual(err.status, 400)
        self.assertEqual(err.code, "validation_failed")
        self.assertEqual(err.title, "The request has invalid fields")
        self.assertEqual(err.detail, "Check text length")
        self.assertEqual(err.errors, [{"field": "text", "message": "Must be at most 100000 characters"}])
        self.assertEqual(err.request_id, "req_abc123")
        self.assertEqual(err.requestId, "req_abc123")
        self.assertEqual(err.retry_after, 5)
        self.assertIsNotNone(err.rate_limit)
        assert err.rate_limit is not None
        self.assertEqual(err.rate_limit.limit, 20)

    def test_verify_webhook_signature(self) -> None:
        secret = "whsec_test_secret_value"
        payload = b'{"id":"evt_1","type":"post.published"}'
        t = 1700000000
        sig = hmac.new(
            secret.encode("utf-8"),
            f"{t}.".encode("utf-8") + payload,
            hashlib.sha256,
        ).hexdigest()

        self.assertTrue(
            verify_webhook_signature(payload, f"t={t},v1={sig}", secret, now_seconds=t + 10)
        )
        self.assertFalse(
            verify_webhook_signature(payload, f"t={t},v1={sig}", secret, now_seconds=t + 400)
        )
        self.assertFalse(
            verify_webhook_signature(b'{"id":"evt_2"}', f"t={t},v1={sig}", secret, now_seconds=t + 10)
        )


if __name__ == "__main__":
    unittest.main()
