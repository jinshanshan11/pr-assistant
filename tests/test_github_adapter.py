from __future__ import annotations

import io
import json
import unittest
import urllib.error
from typing import Any

from pr_assistant.config import LLMConfig
from pr_assistant.llm.client import OpenAICompatibleClient
from pr_assistant.platform.github import GitHubAdapter
from pr_assistant.services.marker import REVIEW_COMMENT_MARKER


class _FakeHTTPResponse:
    def __init__(self, body: Any) -> None:
        self._raw = json.dumps(body).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *args: Any) -> None:
        return None


class TestGitHubAdapterAndLLMClient(unittest.TestCase):
    def test_upsert_sticky_comment_creates_then_updates_in_place(self) -> None:
        recorded_calls: list[tuple[str, str, dict[str, Any] | None]] = []
        existing_comments: list[dict[str, Any]] = []

        def fake_urlopen(req: Any, timeout: int = 20) -> _FakeHTTPResponse:
            payload = json.loads(req.data.decode("utf-8")) if req.data else None
            recorded_calls.append((req.method, req.full_url, payload))
            if req.method == "GET" and "/issues/12/comments" in req.full_url:
                return _FakeHTTPResponse(existing_comments)
            if req.method == "POST" and "/issues/12/comments" in req.full_url:
                existing_comments.append({"id": 999, "body": payload["body"]})
                return _FakeHTTPResponse({"id": 999})
            if req.method == "PATCH" and "/issues/comments/999" in req.full_url:
                existing_comments[0]["body"] = payload["body"]
                return _FakeHTTPResponse({"id": 999})
            raise AssertionError(f"Unexpected call: {req.method} {req.full_url}")

        adapter = GitHubAdapter(
            "acme/backend",
            12,
            "ghs_fake",
            urlopen_fn=fake_urlopen,
        )

        # 第一次推送：无历史评论 -> POST 新建
        adapter.upsert_sticky_comment(
            REVIEW_COMMENT_MARKER, f"{REVIEW_COMMENT_MARKER}\n第一次审查"
        )
        self.assertEqual(recorded_calls[-1][0], "POST")

        # 第二次推送：命中已有 Sticky 评论 -> PATCH 原位更新（不发新评论）
        adapter.upsert_sticky_comment(
            REVIEW_COMMENT_MARKER, f"{REVIEW_COMMENT_MARKER}\n第二次审查"
        )
        self.assertEqual(recorded_calls[-1][0], "PATCH")
        self.assertIn("/issues/comments/999", recorded_calls[-1][1])
        self.assertEqual(len(existing_comments), 1)
        self.assertIn("第二次审查", existing_comments[0]["body"])

    def test_llm_client_retries_429_and_falls_back_on_400_json_mode(self) -> None:
        attempts = {"count": 0}

        def fake_urlopen(req: Any, timeout: int = 30) -> _FakeHTTPResponse:
            attempts["count"] += 1
            body = json.loads(req.data.decode("utf-8"))
            if attempts["count"] == 1:
                raise urllib.error.HTTPError(
                    req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"rate limit")
                )
            if attempts["count"] == 2:
                self.assertIn("response_format", body)
                raise urllib.error.HTTPError(
                    req.full_url, 400, "Bad Request", {}, io.BytesIO(b"response_format unsupported")
                )
            self.assertNotIn("response_format", body)
            return _FakeHTTPResponse(
                {"choices": [{"message": {"content": '{"overview":"ok","changes":[]}'}}]}
            )

        client = OpenAICompatibleClient(
            LLMConfig(
                base_url="https://internal-gateway.local/v1",
                api_key="sk-test",
                max_retries=2,
            ),
            sleep_fn=lambda _: None,
            urlopen_fn=fake_urlopen,
        )
        content = client.chat_completion([{"role": "user", "content": "hi"}], expect_json=True)
        self.assertIn('"overview":"ok"', content)
        self.assertEqual(attempts["count"], 3)


if __name__ == "__main__":
    unittest.main()
