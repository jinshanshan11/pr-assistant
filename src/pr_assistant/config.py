from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_FILENAME = ".pr-assistant.yml"


@dataclass
class FeatureSwitch:
    enabled: bool = True
    skip_draft: bool = True


@dataclass
class FeaturesConfig:
    summary: FeatureSwitch = field(default_factory=FeatureSwitch)
    review: FeatureSwitch = field(default_factory=FeatureSwitch)


@dataclass
class LimitsConfig:
    max_files: int = 60
    max_chunk_chars: int = 12000
    max_total_chars: int = 48000
    max_single_file_chars: int = 10000


@dataclass
class LLMConfig:
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = "gpt-4o-mini"
    temperature: float = 0.2
    timeout_seconds: int = 45
    max_retries: int = 2
    max_output_tokens: int = 1800


@dataclass
class AssistantConfig:
    language: str = "zh-CN"
    features: FeaturesConfig = field(default_factory=FeaturesConfig)
    ignore_paths: list[str] = field(default_factory=list)
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)


def _strip_inline_comment(line: str) -> str:
    in_single = False
    in_double = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx].rstrip()
    return line.rstrip()


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if not val or val in ("null", "Null", "NULL", "~"):
        return None
    if (val.startswith('"') and val.endswith('"')) or (
        val.startswith("'") and val.endswith("'")
    ):
        return val[1:-1]
    lower = val.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    try:
        return int(val)
    except ValueError:
        pass
    try:
        return float(val)
    except ValueError:
        pass
    if val == "[]":
        return []
    if val == "{}":
        return {}
    return val


def _parse_simple_yaml(text: str) -> dict[str, Any]:
    """轻量 YAML 子集解析器（在未安装 PyYAML 时作为零依赖兜底）。"""
    cleaned_lines: list[tuple[int, str]] = []
    for raw_line in text.splitlines():
        stripped_comment = _strip_inline_comment(raw_line)
        if not stripped_comment.strip():
            continue
        indent = len(stripped_comment) - len(stripped_comment.lstrip(" "))
        cleaned_lines.append((indent, stripped_comment.strip()))

    def parse_block(index: int, base_indent: int) -> tuple[Any, int]:
        if index >= len(cleaned_lines):
            return {}, index

        indent, content = cleaned_lines[index]
        if content.startswith("- "):
            items: list[Any] = []
            while index < len(cleaned_lines):
                cur_indent, cur_content = cleaned_lines[index]
                if cur_indent < base_indent:
                    break
                if cur_indent != base_indent or not cur_content.startswith("- "):
                    break
                items.append(_parse_scalar(cur_content[2:]))
                index += 1
            return items, index

        mapping: dict[str, Any] = {}
        while index < len(cleaned_lines):
            cur_indent, cur_content = cleaned_lines[index]
            if cur_indent < base_indent:
                break
            if cur_indent > base_indent:
                index += 1
                continue
            if ":" not in cur_content:
                index += 1
                continue
            key, rest = cur_content.split(":", 1)
            key = key.strip().strip('"').strip("'")
            rest = rest.strip()
            index += 1
            if rest:
                mapping[key] = _parse_scalar(rest)
            else:
                if index < len(cleaned_lines) and cleaned_lines[index][0] > cur_indent:
                    child_val, index = parse_block(index, cleaned_lines[index][0])
                    mapping[key] = child_val
                else:
                    mapping[key] = {}
        return mapping, index

    parsed, _ = parse_block(0, 0)
    return parsed if isinstance(parsed, dict) else {}


def parse_yaml_text(text: str) -> dict[str, Any]:
    try:
        import yaml  # type: ignore[import-not-found]

        data = yaml.safe_load(text)
        return data if isinstance(data, dict) else {}
    except ImportError:
        return _parse_simple_yaml(text)


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lower = value.strip().lower()
        if lower in ("true", "1", "yes", "on"):
            return True
        if lower in ("false", "0", "no", "off"):
            return False
    return default


def _as_int(value: Any, default: int, minimum: int = 1) -> int:
    try:
        parsed = int(value)
        return max(minimum, parsed)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def load_config(
    config_path: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> AssistantConfig:
    """加载仓库配置并与环境变量合并；配置损坏时记录告警并回落默认值。"""
    environ = env if env is not None else os.environ
    cfg = AssistantConfig()

    target_path = config_path if config_path is not None else Path(DEFAULT_CONFIG_FILENAME)
    raw: dict[str, Any] = {}
    if target_path.is_file():
        try:
            raw = parse_yaml_text(target_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to parse config %s (%s); using defaults.", target_path, exc)
            raw = {}

    if isinstance(raw.get("language"), str) and raw["language"].strip():
        cfg.language = raw["language"].strip()

    features_raw = raw.get("features")
    if isinstance(features_raw, dict):
        summary_raw = features_raw.get("summary")
        if isinstance(summary_raw, dict):
            cfg.features.summary.enabled = _as_bool(
                summary_raw.get("enabled"), cfg.features.summary.enabled
            )
            cfg.features.summary.skip_draft = _as_bool(
                summary_raw.get("skip_draft"), cfg.features.summary.skip_draft
            )
        review_raw = features_raw.get("review")
        if isinstance(review_raw, dict):
            cfg.features.review.enabled = _as_bool(
                review_raw.get("enabled"), cfg.features.review.enabled
            )
            cfg.features.review.skip_draft = _as_bool(
                review_raw.get("skip_draft"), cfg.features.review.skip_draft
            )

    ignore_raw = raw.get("ignore_paths")
    if isinstance(ignore_raw, list):
        cfg.ignore_paths = [str(item).strip() for item in ignore_raw if str(item).strip()]

    limits_raw = raw.get("limits")
    if isinstance(limits_raw, dict):
        cfg.limits.max_files = _as_int(limits_raw.get("max_files"), cfg.limits.max_files)
        cfg.limits.max_chunk_chars = _as_int(
            limits_raw.get("max_chunk_chars"), cfg.limits.max_chunk_chars, minimum=500
        )
        cfg.limits.max_total_chars = _as_int(
            limits_raw.get("max_total_chars"), cfg.limits.max_total_chars, minimum=1000
        )
        cfg.limits.max_single_file_chars = _as_int(
            limits_raw.get("max_single_file_chars"),
            cfg.limits.max_single_file_chars,
            minimum=500,
        )

    llm_raw = raw.get("llm")
    if isinstance(llm_raw, dict):
        if isinstance(llm_raw.get("model"), str) and llm_raw["model"].strip():
            cfg.llm.model = llm_raw["model"].strip()
        cfg.llm.temperature = _as_float(llm_raw.get("temperature"), cfg.llm.temperature)
        cfg.llm.timeout_seconds = _as_int(
            llm_raw.get("timeout_seconds"), cfg.llm.timeout_seconds, minimum=5
        )
        cfg.llm.max_retries = _as_int(
            llm_raw.get("max_retries"), cfg.llm.max_retries, minimum=0
        )
        cfg.llm.max_output_tokens = _as_int(
            llm_raw.get("max_output_tokens"), cfg.llm.max_output_tokens, minimum=256
        )

    # 环境变量优先级高于配置文件（特别是敏感凭证与网关地址）
    if environ.get("PR_ASSISTANT_LANGUAGE"):
        cfg.language = environ["PR_ASSISTANT_LANGUAGE"].strip()
    if environ.get("LLM_BASE_URL"):
        cfg.llm.base_url = environ["LLM_BASE_URL"].strip().rstrip("/")
    if environ.get("LLM_API_KEY"):
        cfg.llm.api_key = environ["LLM_API_KEY"].strip()
    if environ.get("LLM_MODEL"):
        cfg.llm.model = environ["LLM_MODEL"].strip()
    if environ.get("LLM_TIMEOUT_SECONDS"):
        cfg.llm.timeout_seconds = _as_int(
            environ["LLM_TIMEOUT_SECONDS"], cfg.llm.timeout_seconds, minimum=5
        )

    return cfg
