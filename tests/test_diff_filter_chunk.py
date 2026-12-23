from __future__ import annotations

import unittest

from pr_assistant.config import LimitsConfig
from pr_assistant.diff.chunker import build_diff_plan
from pr_assistant.diff.filter import filter_diff_files
from pr_assistant.models import DiffFile


class TestDiffFilterAndChunker(unittest.TestCase):
    def test_filters_lockfiles_artifacts_binaries_and_custom_globs(self) -> None:
        files = [
            DiffFile(filename="src/order.py", status="modified", additions=12, deletions=3, patch="@@ -1 +1 @@\n+x=1"),
            DiffFile(filename="package-lock.json", status="modified", additions=500, deletions=200, patch="@@ ..."),
            DiffFile(filename="services/api/poetry.lock", status="modified", additions=100, deletions=50, patch="@@ ..."),
            DiffFile(filename="web/dist/app.min.js", status="added", additions=1, deletions=0, patch="+minified"),
            DiffFile(filename="proto/user_pb2.py", status="modified", additions=50, deletions=10, patch="+gen"),
            DiffFile(filename="assets/logo.png", status="added", additions=0, deletions=0, patch=None),
            DiffFile(filename="data/blob.dat", status="modified", additions=0, deletions=0, patch="Binary files a/x and b/x differ"),
            DiffFile(filename="docs/generated/api.md", status="modified", additions=20, deletions=5, patch="+doc"),
        ]

        included, ignored = filter_diff_files(files, custom_ignore_paths=["docs/generated/**"])
        self.assertEqual([f.filename for f in included], ["src/order.py"])
        reasons = {item.filename: item.reason for item in ignored}
        self.assertEqual(reasons["package-lock.json"], "lockfile")
        self.assertEqual(reasons["services/api/poetry.lock"], "lockfile")
        self.assertEqual(reasons["web/dist/app.min.js"], "build_or_generated")
        self.assertEqual(reasons["proto/user_pb2.py"], "build_or_generated")
        self.assertEqual(reasons["assets/logo.png"], "binary_or_no_patch")
        self.assertEqual(reasons["data/blob.dat"], "binary_or_no_patch")
        self.assertEqual(reasons["docs/generated/api.md"], "custom_ignore")

    def test_priority_chunking_truncation_and_budget_limits(self) -> None:
        long_patch = "\n".join(f"+line_{i} = {i}" for i in range(200))
        files = [
            DiffFile(filename="README.md", status="modified", additions=5, deletions=1, patch="+doc update"),
            DiffFile(filename="tests/test_order.py", status="modified", additions=10, deletions=2, patch="+assert True"),
            DiffFile(filename="src/payment.py", status="modified", additions=200, deletions=5, patch=long_patch),
            DiffFile(filename="src/auth.py", status="modified", additions=30, deletions=2, patch="\n".join(f"+auth_{i}" for i in range(40))),
            DiffFile(filename="config/settings.yml", status="modified", additions=10, deletions=1, patch="+timeout: 30"),
        ]
        limits = LimitsConfig(
            max_files=4,
            max_chunk_chars=900,
            max_total_chars=2200,
            max_single_file_chars=800,
        )

        plan = build_diff_plan(files, limits)
        # 核心源码优先于配置、测试与文档；README.md 应排在最后并因 max_files=4 被跳过
        included_names = [f.filename for f in plan.included_files]
        self.assertEqual(included_names[0], "src/payment.py")
        self.assertEqual(included_names[1], "src/auth.py")
        self.assertIn("README.md", plan.skipped_for_budget)
        self.assertIn("src/payment.py", plan.truncated_files)
        self.assertGreaterEqual(len(plan.chunks), 2)
        for chunk in plan.chunks:
            self.assertLessEqual(chunk.char_count, limits.max_chunk_chars)


if __name__ == "__main__":
    unittest.main()
