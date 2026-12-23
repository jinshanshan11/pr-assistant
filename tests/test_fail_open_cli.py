from __future__ import annotations

import json
import unittest
from typing import Callable

from pr_assistant.cli import main
from pr_assistant.llm.client import LLMClientError
from pr_assistant.models import DiffFile, PRInfo
from pr_assistant.platform.base import PlatformAPIError
from pr_assistant.services.marker import SUMMARY_END_MARKER, SUMMARY_START_MARKER


class _FakeAdapter:
    def __init__(
        self,
        pr: PRInfo,
        files: list[DiffFile],
        *,
        fail_on_write: bool = False,
    ) -> None:
        self.pr = pr
        self.files = files
        self.fail_on_write = fail_on_write
        self.updated_descriptions: list[str] = []
        self.upserted_comments: list[tuple[str, str]] = []

    def get_pr_info(self) -> PRInfo:
        return self.pr

    def get_pr_files(self) -> list[DiffFile]:
        return self.files

    def update_pr_description(self, new_body: str) -> None:
        if self.fail_on_write:
            raise PlatformAPIError("GitHub 500")
        self.updated_descriptions.append(new_body)

    def upsert_sticky_comment(self, marker: str, body: str) -> None:
        if self.fail_on_write:
            raise PlatformAPIError("GitHub 500")
        self.upserted_comments.append((marker, body))


class _FakeLLM:
    def __init__(self, handler: Callable[[list[dict[str, str]]], str]) -> None:
        self._handler = handler

    def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        expect_json: bool = True,
    ) -> str:
        return self._handler(messages)


class TestFailOpenCLI(unittest.TestCase):
    def _sample_pr(self, *, is_fork: bool = False, is_draft: bool = False) -> PRInfo:
        return PRInfo(
            number=42,
            title="feat: add refund endpoint",
            body="手写 PR 背景说明",
            head_sha="1234567890abcdef",
            base_ref="main",
            head_ref="feat/refund",
            is_fork=is_fork,
            is_draft=is_draft,
        )

    def _sample_files(self) -> list[DiffFile]:
        return [
            DiffFile(
                filename="src/refund.py",
                status="modified",
                additions=20,
                deletions=2,
                patch="@@ -1,3 +1,5 @@\n+def refund(order_id):\n+    return True",
            )
        ]

    def test_end_to_end_summary_and_review_with_security_advisory(self) -> None:
        adapter = _FakeAdapter(self._sample_pr(), self._sample_files())

        def llm_handler(messages: list[dict[str, str]]) -> str:
            sys_prompt = messages[0]["content"]
            if "Pull Request summary" in sys_prompt:
                return json.dumps(
                    {
                        "overview": "新增退款接口基础逻辑",
                        "changes": ["新增 refund() 处理函数"],
                        "impact": "影响订单退款模块",
                    }
                )
            return json.dumps(
                {
                    "overall_assessment": "发现 1 处需人工复核的权限风险",
                    "findings": [
                        {
                            "file": "src/refund.py",
                            "line": "2",
                            "severity": "medium",
                            "category": "edge_case",
                            "title": "未校验重复退款状态",
                            "detail": "同一订单可能被重复调用退款",
                            "suggestion": "增加状态机与幂等键校验",
                        }
                    ],
                    "security_advisories": [
                        {
                            "file": "src/refund.py",
                            "line": "1",
                            "severity": "high",
                            "category": "security_advisory",
                            "title": "缺少操作人归属校验",
                            "detail": "未验证当前用户是否有权操作该 order_id",
                            "suggestion": "人工确认路由层是否已做归属鉴权",
                        }
                    ],
                }
            )

        code = main(
            ["--mode", "all"],
            env={"LLM_API_KEY": "sk-test"},
            adapter_override=adapter,
            llm_client_override=_FakeLLM(llm_handler),
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(adapter.updated_descriptions), 1)
        desc = adapter.updated_descriptions[0]
        self.assertIn("手写 PR 背景说明", desc)
        self.assertIn(SUMMARY_START_MARKER, desc)
        self.assertIn(SUMMARY_END_MARKER, desc)
        self.assertIn("新增退款接口基础逻辑", desc)

        self.assertEqual(len(adapter.upserted_comments), 1)
        _, review_body = adapter.upserted_comments[0]
        self.assertIn("安全复核提醒", review_body)
        self.assertIn("缺少操作人归属校验", review_body)
        self.assertIn("永不阻断合并", review_body)

    def test_fail_open_on_llm_timeout_rate_limit_and_bad_json(self) -> None:
        for exc_or_output in (
            LLMClientError("LLM network/timeout error: timed out"),
            LLMClientError("LLM HTTP 429: rate limit exceeded"),
            "<<<broken non-json>>>",
        ):
            adapter = _FakeAdapter(self._sample_pr(), self._sample_files())

            def make_handler(val: object) -> Callable[[list[dict[str, str]]], str]:
                def _h(_: list[dict[str, str]]) -> str:
                    if isinstance(val, Exception):
                        raise val
                    return str(val)

                return _h

            code = main(
                ["--mode", "all"],
                env={"LLM_API_KEY": "sk-test"},
                adapter_override=adapter,
                llm_client_override=_FakeLLM(make_handler(exc_or_output)),
            )
            self.assertEqual(code, 0)

    def test_summary_failure_does_not_block_review_and_exits_zero(self) -> None:
        adapter = _FakeAdapter(self._sample_pr(), self._sample_files())

        def partial_fail_handler(messages: list[dict[str, str]]) -> str:
            if "Pull Request summary" in messages[0]["content"]:
                raise LLMClientError("simulated summary timeout")
            return json.dumps(
                {
                    "overall_assessment": "代码简洁，无明显逻辑缺陷",
                    "findings": [],
                    "security_advisories": [],
                }
            )

        code = main(
            ["--mode", "all"],
            env={"LLM_API_KEY": "sk-test"},
            adapter_override=adapter,
            llm_client_override=_FakeLLM(partial_fail_handler),
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(adapter.updated_descriptions), 0)
        self.assertEqual(len(adapter.upserted_comments), 1)

    def test_fork_pr_without_api_key_skips_safely_with_exit_zero(self) -> None:
        adapter = _FakeAdapter(self._sample_pr(is_fork=True), self._sample_files())
        called = {"llm": False}

        def should_not_call(_: list[dict[str, str]]) -> str:
            called["llm"] = True
            return "{}"

        code = main(
            ["--mode", "all"],
            env={},  # Fork PR 无密钥注入
            adapter_override=adapter,
            llm_client_override=_FakeLLM(should_not_call),
        )
        self.assertEqual(code, 0)
        self.assertFalse(called["llm"])
        self.assertEqual(len(adapter.updated_descriptions), 0)
        self.assertEqual(len(adapter.upserted_comments), 0)

    def test_platform_api_error_exits_zero(self) -> None:
        adapter = _FakeAdapter(self._sample_pr(), self._sample_files(), fail_on_write=True)
        code = main(
            ["--mode", "all"],
            env={"LLM_API_KEY": "sk-test"},
            adapter_override=adapter,
            llm_client_override=_FakeLLM(
                lambda _: json.dumps(
                    {
                        "overview": "ok",
                        "changes": ["a"],
                        "overall_assessment": "ok",
                        "findings": [],
                        "security_advisories": [],
                    }
                )
            ),
        )
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
