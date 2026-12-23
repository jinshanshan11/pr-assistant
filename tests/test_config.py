from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pr_assistant.config import load_config


class TestConfig(unittest.TestCase):
    def test_defaults_when_file_missing(self) -> None:
        cfg = load_config(config_path=Path("/nonexistent/.pr-assistant.yml"), env={})
        self.assertEqual(cfg.language, "zh-CN")
        self.assertTrue(cfg.features.summary.enabled)
        self.assertTrue(cfg.features.review.enabled)
        self.assertEqual(cfg.llm.model, "gpt-4o-mini")
        self.assertEqual(cfg.llm.api_key, "")

    def test_load_yaml_and_env_override(self) -> None:
        yaml_text = """
# comment line
language: en-US
features:
  summary:
    enabled: true
    skip_draft: false
  review:
    enabled: false
ignore_paths:
  - "generated/**"
  - "vendor_custom/*"
limits:
  max_files: 25
  max_chunk_chars: 8000
llm:
  model: "deepseek-chat"
  temperature: 0.1
  timeout_seconds: 30
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / ".pr-assistant.yml"
            cfg_path.write_text(yaml_text, encoding="utf-8")

            cfg = load_config(
                config_path=cfg_path,
                env={
                    "LLM_BASE_URL": "https://gateway.internal/v1/",
                    "LLM_API_KEY": "sk-test-secret",
                    "LLM_MODEL": "qwen-max",
                },
            )

        self.assertEqual(cfg.language, "en-US")
        self.assertTrue(cfg.features.summary.enabled)
        self.assertFalse(cfg.features.summary.skip_draft)
        self.assertFalse(cfg.features.review.enabled)
        self.assertEqual(cfg.ignore_paths, ["generated/**", "vendor_custom/*"])
        self.assertEqual(cfg.limits.max_files, 25)
        self.assertEqual(cfg.limits.max_chunk_chars, 8000)
        self.assertEqual(cfg.llm.base_url, "https://gateway.internal/v1")
        self.assertEqual(cfg.llm.api_key, "sk-test-secret")
        self.assertEqual(cfg.llm.model, "qwen-max")
        self.assertAlmostEqual(cfg.llm.temperature, 0.1)
        self.assertEqual(cfg.llm.timeout_seconds, 30)

    def test_repo_template_config_loads_cleanly(self) -> None:
        repo_cfg = Path(__file__).resolve().parents[1] / ".pr-assistant.yml"
        cfg = load_config(config_path=repo_cfg, env={})
        self.assertEqual(cfg.language, "zh-CN")
        self.assertIn("docs/generated/**", cfg.ignore_paths)
        self.assertEqual(cfg.limits.max_files, 60)


if __name__ == "__main__":
    unittest.main()
