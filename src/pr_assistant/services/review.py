from __future__ import annotations

import logging

from pr_assistant.config import AssistantConfig
from pr_assistant.llm.client import LLMClient
from pr_assistant.llm.parser import parse_review_response
from pr_assistant.llm.prompts import build_review_messages
from pr_assistant.models import DiffPlan, PRInfo, ReviewFinding, ReviewResult
from pr_assistant.platform.base import PlatformAdapter
from pr_assistant.services.marker import REVIEW_COMMENT_MARKER, build_sticky_comment

logger = logging.getLogger(__name__)

_SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}

_SEVERITY_LABEL_ZH = {
    "high": "高",
    "medium": "中",
    "low": "低",
    "info": "提示",
}
_CATEGORY_LABEL_ZH = {
    "logic": "逻辑缺陷",
    "edge_case": "边界条件",
    "maintainability": "可维护性",
    "security_advisory": "安全复核提醒",
}
_CATEGORY_LABEL_EN = {
    "logic": "Logic",
    "edge_case": "Edge Case",
    "maintainability": "Maintainability",
    "security_advisory": "Security Advisory",
}


def _dedupe_findings(items: list[ReviewFinding]) -> list[ReviewFinding]:
    seen: set[tuple[str, str, str]] = set()
    unique: list[ReviewFinding] = []
    for item in items:
        key = (item.file.lower(), (item.line or "").strip(), item.title.lower())
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    unique.sort(key=lambda f: (_SEVERITY_ORDER.get(f.severity, 9), f.file, f.line or ""))
    return unique


def _format_location(finding: ReviewFinding) -> str:
    if finding.line:
        return f"`{finding.file}:{finding.line}`"
    return f"`{finding.file}`"


def render_review_markdown(
    review: ReviewResult,
    diff_plan: DiffPlan,
    *,
    head_sha: str,
    language: str = "zh-CN",
) -> str:
    is_en = language.lower().startswith("en")
    short_sha = head_sha[:7] if head_sha else "unknown"
    lines: list[str] = []

    if is_en:
        lines.append("## AI Preliminary Code Review (Non-Blocking)")
        lines.append(
            f"> Commit `{short_sha}` · Advisory only (never blocks merge). "
            "Security gate is enforced separately by static analysis."
        )
        lines.append("")
        if review.overall_assessment:
            lines.append(f"**Overview**: {review.overall_assessment}")
            lines.append("")

        if review.security_advisories:
            lines.append("### [Security Review Advisory - Manual Check Required]")
            lines.append(
                "> Potential business-logic security risks spotted by AI. "
                "This does **not** block CI, please verify manually during review:"
            )
            lines.append("")
            for item in review.security_advisories:
                lines.append(
                    f"- **[{item.severity.upper()}]** {_format_location(item)} — **{item.title}**"
                )
                lines.append(f"  - Detail: {item.detail}")
                if item.suggestion:
                    lines.append(f"  - Verify / Fix: {item.suggestion}")
            lines.append("")

        if review.findings:
            lines.append("### Findings & Suggestions")
            lines.append("")
            for item in review.findings:
                cat = _CATEGORY_LABEL_EN.get(item.category, item.category)
                lines.append(
                    f"- **[{item.severity.upper()} | {cat}]** {_format_location(item)} — **{item.title}**"
                )
                lines.append(f"  - Detail: {item.detail}")
                if item.suggestion:
                    lines.append(f"  - Suggestion: {item.suggestion}")
            lines.append("")
        elif not review.security_advisories:
            lines.append("No significant logic, edge-case, or maintainability issues found in the analyzed diff.")
            lines.append("")

        notes: list[str] = []
        if diff_plan.ignored_files:
            notes.append(f"Filtered {len(diff_plan.ignored_files)} lockfile/artifact/binary file(s).")
        if diff_plan.truncated_files:
            notes.append(
                f"Truncated oversized file(s): {', '.join(f'`{f}`' for f in diff_plan.truncated_files[:5])}."
            )
        if diff_plan.skipped_for_budget:
            preview = ", ".join(f"`{f}`" for f in diff_plan.skipped_for_budget[:8])
            extra = (
                f" (+{len(diff_plan.skipped_for_budget) - 8} more)"
                if len(diff_plan.skipped_for_budget) > 8
                else ""
            )
            notes.append(
                f"Skipped {len(diff_plan.skipped_for_budget)} file(s) due to context budget: {preview}{extra}."
            )
        if notes:
            lines.append("---")
            lines.append("<sub>" + " ".join(notes) + "</sub>")
    else:
        lines.append("## AI 初步代码审查（非阻断）")
        lines.append(
            f"> 评审提交 `{short_sha}` · 仅作人工复核参考，**永不阻断合并**；"
            "硬性安全门禁由独立的静态安全检查任务负责。"
        )
        lines.append("")
        if review.overall_assessment:
            lines.append(f"**总体评估**：{review.overall_assessment}")
            lines.append("")

        if review.security_advisories:
            lines.append("### ⚠️ 安全复核提醒（请人工重点确认）")
            lines.append(
                "> AI 在审查时发现以下疑似业务逻辑安全隐患，**不会阻断流水线**，请在人工 Review 时重点核实："
            )
            lines.append("")
            for item in review.security_advisories:
                sev = _SEVERITY_LABEL_ZH.get(item.severity, item.severity)
                lines.append(
                    f"- **[安全提醒 · {sev}]** {_format_location(item)} — **{item.title}**"
                )
                lines.append(f"  - 风险说明：{item.detail}")
                if item.suggestion:
                    lines.append(f"  - 核查建议：{item.suggestion}")
            lines.append("")

        if review.findings:
            lines.append("### 逻辑、边界与可维护性建议")
            lines.append("")
            for item in review.findings:
                sev = _SEVERITY_LABEL_ZH.get(item.severity, item.severity)
                cat = _CATEGORY_LABEL_ZH.get(item.category, item.category)
                lines.append(
                    f"- **[{sev} | {cat}]** {_format_location(item)} — **{item.title}**"
                )
                lines.append(f"  - 说明：{item.detail}")
                if item.suggestion:
                    lines.append(f"  - 建议：{item.suggestion}")
            lines.append("")
        elif not review.security_advisories:
            lines.append("本次纳入分析的变更中未发现明显的逻辑缺陷、边界问题或可维护性隐患。")
            lines.append("")

        notes = []
        if diff_plan.ignored_files:
            notes.append(f"已自动过滤 {len(diff_plan.ignored_files)} 个锁文件/构建产物/二进制文件。")
        if diff_plan.truncated_files:
            notes.append(
                f"以下单文件超长已截断：{', '.join(f'`{f}`' for f in diff_plan.truncated_files[:5])}。"
            )
        if diff_plan.skipped_for_budget:
            preview = ", ".join(f"`{f}`" for f in diff_plan.skipped_for_budget[:8])
            extra = (
                f" 等共 {len(diff_plan.skipped_for_budget)} 个文件"
                if len(diff_plan.skipped_for_budget) > 8
                else ""
            )
            notes.append(f"因上下文预算限制跳过：{preview}{extra}。")
        if notes:
            lines.append("---")
            lines.append("<sub>" + " ".join(notes) + "</sub>")

    return "\n".join(lines).strip()


def run_ai_review(
    pr: PRInfo,
    diff_plan: DiffPlan,
    llm_client: LLMClient,
    config: AssistantConfig,
) -> ReviewResult:
    if not diff_plan.chunks:
        is_en = config.language.lower().startswith("en")
        return ReviewResult(
            overall_assessment=(
                "No reviewable source code diff after filtering noise files."
                if is_en
                else "过滤噪声与二进制文件后，本次 PR 无可审查的文本代码变更。"
            )
        )

    assessments: list[str] = []
    all_findings: list[ReviewFinding] = []
    all_advisories: list[ReviewFinding] = []

    for chunk in diff_plan.chunks:
        messages = build_review_messages(pr, chunk, language=config.language)
        raw = llm_client.chat_completion(messages, expect_json=True)
        chunk_res = parse_review_response(raw)
        if chunk_res.overall_assessment:
            assessments.append(chunk_res.overall_assessment)
        all_findings.extend(chunk_res.findings)
        all_advisories.extend(chunk_res.security_advisories)

    combined_assessment = " ".join(assessments[:2]).strip()
    return ReviewResult(
        overall_assessment=combined_assessment,
        findings=_dedupe_findings(all_findings),
        security_advisories=_dedupe_findings(all_advisories),
    )


def sync_pr_review(
    pr: PRInfo,
    diff_plan: DiffPlan,
    adapter: PlatformAdapter,
    llm_client: LLMClient,
    config: AssistantConfig,
    *,
    dry_run: bool = False,
) -> str:
    """执行 AI 初步代码审查并原位更新 Sticky 评论，避免重复发帖刷屏。"""
    review = run_ai_review(pr, diff_plan, llm_client, config)
    body_md = render_review_markdown(
        review,
        diff_plan,
        head_sha=pr.head_sha,
        language=config.language,
    )
    sticky_body = build_sticky_comment(body_md, marker=REVIEW_COMMENT_MARKER)

    if dry_run:
        logger.info("[dry-run] Would upsert sticky review comment on PR #%s.", pr.number)
    else:
        adapter.upsert_sticky_comment(REVIEW_COMMENT_MARKER, sticky_body)
        logger.info("Upserted sticky AI review comment on PR #%s.", pr.number)

    return sticky_body
