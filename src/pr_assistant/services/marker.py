from __future__ import annotations

import re
from typing import Optional

SUMMARY_START_MARKER = "<!-- pr-assistant:summary:start -->"
SUMMARY_END_MARKER = "<!-- pr-assistant:summary:end -->"
REVIEW_COMMENT_MARKER = "<!-- pr-assistant:review:v1 -->"

_MARKER_SANITIZE_PATTERN = re.compile(r"<!--\s*pr-assistant:[^>]*-->", re.IGNORECASE)


def sanitize_markers(text: str) -> str:
    """移除模型输出中可能被提示词注入伪造的内部占位标记，防止破坏幂等区块边界。"""
    return _MARKER_SANITIZE_PATTERN.sub("[marker-removed]", text)


def merge_managed_section(
    existing_body: Optional[str],
    generated_content: str,
    start_marker: str = SUMMARY_START_MARKER,
    end_marker: str = SUMMARY_END_MARKER,
) -> str:
    """
    幂等更新 PR 描述中的受管区块，严格保护开发者手写内容不被覆盖。

    - 若已存在合法的 start/end 标记对，仅替换标记之间的内容。
    - 若不存在标记对，在原有内容末尾追加受管区块（原有内容为空则仅返回受管区块）。
    """
    body = existing_body or ""
    safe_content = sanitize_markers(generated_content).strip()
    managed_block = f"{start_marker}\n{safe_content}\n{end_marker}"

    start_idx = body.find(start_marker)
    end_idx = body.find(end_marker, start_idx + len(start_marker)) if start_idx != -1 else -1

    if start_idx != -1 and end_idx != -1:
        prefix = body[:start_idx]
        suffix = body[end_idx + len(end_marker) :]
        return f"{prefix}{managed_block}{suffix}"

    stripped = body.rstrip()
    if not stripped:
        return managed_block
    return f"{stripped}\n\n{managed_block}"


def build_sticky_comment(
    content: str,
    marker: str = REVIEW_COMMENT_MARKER,
) -> str:
    """构造带隐藏定位标记的 Sticky 评论正文，用于后续原位更新。"""
    safe_content = sanitize_markers(content).strip()
    return f"{marker}\n{safe_content}"
