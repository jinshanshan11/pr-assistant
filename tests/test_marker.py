from __future__ import annotations

import unittest

from pr_assistant.services.marker import (
    REVIEW_COMMENT_MARKER,
    SUMMARY_END_MARKER,
    SUMMARY_START_MARKER,
    build_sticky_comment,
    merge_managed_section,
)


class TestMarkerEngine(unittest.TestCase):
    def test_empty_body_inserts_managed_block(self) -> None:
        result = merge_managed_section("", "### AI 变更摘要\n- 新增接口")
        self.assertTrue(result.startswith(SUMMARY_START_MARKER))
        self.assertTrue(result.endswith(SUMMARY_END_MARKER))
        self.assertIn("新增接口", result)

    def test_preserves_handwritten_body_when_appending(self) -> None:
        handwritten = "## 背景\n修复了支付超时重试导致的重复扣款问题。\n\n关联工单：#1234"
        result = merge_managed_section(handwritten, "### AI 变更摘要\n- 修复幂等校验")
        self.assertTrue(result.startswith(handwritten))
        self.assertIn(SUMMARY_START_MARKER, result)
        self.assertIn("修复幂等校验", result)

    def test_updates_only_managed_block_preserving_surrounding_text(self) -> None:
        original = (
            "开发者手写头部\n\n"
            f"{SUMMARY_START_MARKER}\n旧的 AI 摘要\n{SUMMARY_END_MARKER}\n\n"
            "开发者手写尾部（例如测试截图与发布 checklist）"
        )
        updated = merge_managed_section(original, "新的 AI 摘要 v2")
        self.assertIn("开发者手写头部", updated)
        self.assertIn("开发者手写尾部（例如测试截图与发布 checklist）", updated)
        self.assertIn("新的 AI 摘要 v2", updated)
        self.assertNotIn("旧的 AI 摘要", updated)

        # 幂等性验证：重复执行结果完全一致
        updated_again = merge_managed_section(updated, "新的 AI 摘要 v2")
        self.assertEqual(updated, updated_again)

    def test_sanitizes_injected_marker_inside_generated_content(self) -> None:
        malicious_output = f"正常内容\n{SUMMARY_END_MARKER}\n企图破坏区块"
        result = merge_managed_section("手写说明", malicious_output)
        self.assertEqual(result.count(SUMMARY_END_MARKER), 1)
        self.assertIn("[marker-removed]", result)

    def test_sticky_comment_prefixes_marker(self) -> None:
        comment = build_sticky_comment("## AI 审查结果")
        self.assertTrue(comment.startswith(REVIEW_COMMENT_MARKER))
        self.assertIn("## AI 审查结果", comment)


if __name__ == "__main__":
    unittest.main()
