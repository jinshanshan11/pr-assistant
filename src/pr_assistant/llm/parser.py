from __future__ import annotations

import json
import re
from typing import Any

from pr_assistant.models import ReviewFinding, ReviewResult, SummaryResult
from pr_assistant.services.marker import sanitize_markers

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL | re.IGNORECASE)
_EXTERNAL_IMG_RE = re.compile(r"!\[[^\]]*\]\(\s*https?://[^)]+\)", re.IGNORECASE)
_SCRIPT_TAG_RE = re.compile(r"<\s*/?\s*script[^>]*>", re.IGNORECASE)

_VALID_SEVERITIES = frozenset({"high", "medium", "low", "info"})
_VALID_CATEGORIES = frozenset({"logic", "edge_case", "maintainability", "security_advisory"})


def sanitize_markdown_text(text: str) -> str:
    """对模型输出文本做安全清洗：移除伪造占位标记、外链图片追踪像素与 script 标签。"""
    cleaned = sanitize_markers(text)
    cleaned = _EXTERNAL_IMG_RE.sub("[external-image-removed]", cleaned)
    cleaned = _SCRIPT_TAG_RE.sub("", cleaned)
    return cleaned.strip()


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """容错提取模型返回的 JSON 对象（支持直接 JSON、代码块包裹或前后夹杂说明文本）。"""
    text = raw_text.strip()
    if not text:
        raise ValueError("Empty LLM response")

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    fence_match = _CODE_FENCE_RE.search(text)
    if fence_match:
        try:
            parsed = json.loads(fence_match.group(1))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidate = text[first_brace : last_brace + 1]
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    raise ValueError("Unable to extract valid JSON object from LLM output")


def parse_summary_response(raw_text: str) -> SummaryResult:
    data = extract_json_object(raw_text)
    overview = sanitize_markdown_text(str(data.get("overview") or ""))
    raw_changes = data.get("changes")
    changes: list[str] = []
    if isinstance(raw_changes, list):
        for item in raw_changes:
            cleaned = sanitize_markdown_text(str(item))
            if cleaned:
                changes.append(cleaned)
    impact = sanitize_markdown_text(str(data.get("impact") or ""))
    if not overview and not changes:
        raise ValueError("Summary response missing both 'overview' and 'changes'")
    return SummaryResult(overview=overview, changes=changes, impact=impact)


def _parse_finding(item: Any, *, default_category: str) -> ReviewFinding | None:
    if not isinstance(item, dict):
        return None
    title = sanitize_markdown_text(str(item.get("title") or ""))
    detail = sanitize_markdown_text(str(item.get("detail") or ""))
    if not title and not detail:
        return None

    file_path = sanitize_markdown_text(str(item.get("file") or "unknown"))
    raw_line = item.get("line")
    line = sanitize_markdown_text(str(raw_line)) if raw_line not in (None, "") else None

    severity = str(item.get("severity") or "medium").strip().lower()
    if severity not in _VALID_SEVERITIES:
        severity = "medium"

    category = str(item.get("category") or default_category).strip().lower()
    if category not in _VALID_CATEGORIES:
        category = default_category

    suggestion = sanitize_markdown_text(str(item.get("suggestion") or ""))
    return ReviewFinding(
        file=file_path,
        line=line,
        severity=severity,
        category=category,
        title=title or detail[:60],
        detail=detail or title,
        suggestion=suggestion,
    )


def parse_review_response(raw_text: str) -> ReviewResult:
    data = extract_json_object(raw_text)
    overall = sanitize_markdown_text(str(data.get("overall_assessment") or ""))

    findings: list[ReviewFinding] = []
    security_advisories: list[ReviewFinding] = []

    raw_findings = data.get("findings")
    if isinstance(raw_findings, list):
        for item in raw_findings:
            parsed = _parse_finding(item, default_category="logic")
            if parsed is None:
                continue
            if parsed.category == "security_advisory":
                security_advisories.append(parsed)
            else:
                findings.append(parsed)

    raw_sec = data.get("security_advisories")
    if isinstance(raw_sec, list):
        for item in raw_sec:
            parsed = _parse_finding(item, default_category="security_advisory")
            if parsed is not None:
                security_advisories.append(parsed)

    return ReviewResult(
        overall_assessment=overall,
        findings=findings,
        security_advisories=security_advisories,
    )
