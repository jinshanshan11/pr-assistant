from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Mapping, Optional, Sequence

from pr_assistant.config import AssistantConfig, load_config
from pr_assistant.diff.chunker import build_diff_plan
from pr_assistant.llm.client import LLMClient, OpenAICompatibleClient
from pr_assistant.platform.base import PlatformAdapter
from pr_assistant.platform.github import GitHubAdapter
from pr_assistant.services.review import sync_pr_review
from pr_assistant.services.summary import sync_pr_summary

logger = logging.getLogger("pr_assistant")


def _resolve_pr_number(
    explicit_pr: Optional[int],
    env: Mapping[str, str],
) -> Optional[int]:
    if explicit_pr is not None:
        return explicit_pr
    if env.get("PR_NUMBER"):
        try:
            return int(env["PR_NUMBER"])
        except ValueError:
            return None
    event_path = env.get("GITHUB_EVENT_PATH")
    if event_path and Path(event_path).is_file():
        try:
            event = json.loads(Path(event_path).read_text(encoding="utf-8"))
            pr_obj = event.get("pull_request") or {}
            if pr_obj.get("number") is not None:
                return int(pr_obj["number"])
            if event.get("number") is not None:
                return int(event["number"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to parse GITHUB_EVENT_PATH: %s", exc)
    return None


def execute_assistant(
    *,
    mode: str,
    config: AssistantConfig,
    adapter: PlatformAdapter,
    llm_client: LLMClient,
    dry_run: bool = False,
) -> None:
    """
    执行 PR 助手核心编排。
    - 外部 Fork PR 且缺少 LLM_API_KEY 时自动跳过（由调用方保证 exit 0）。
    - summary 与 review 子任务相互隔离，单任务失败不影响另一任务执行。
    """
    pr = adapter.get_pr_info()
    if pr.is_fork and not config.llm.api_key:
        logger.info(
            "Skipping AI assistant on external fork PR #%s (no LLM_API_KEY exposed).",
            pr.number,
        )
        return

    run_summary = mode in ("all", "summary") and config.features.summary.enabled
    run_review = mode in ("all", "review") and config.features.review.enabled

    if pr.is_draft:
        if config.features.summary.skip_draft:
            run_summary = False
        if config.features.review.skip_draft:
            run_review = False

    if not run_summary and not run_review:
        logger.info("No enabled AI assistant tasks for PR #%s (draft=%s).", pr.number, pr.is_draft)
        return

    files = adapter.get_pr_files()
    diff_plan = build_diff_plan(
        files,
        config.limits,
        custom_ignore_paths=config.ignore_paths,
    )

    if run_summary:
        try:
            sync_pr_summary(pr, diff_plan, adapter, llm_client, config, dry_run=dry_run)
        except Exception as exc:  # noqa: BLE001
            logger.warning("AI summary failed (Fail-Open, continuing): %s", exc)

    if run_review:
        try:
            sync_pr_review(pr, diff_plan, adapter, llm_client, config, dry_run=dry_run)
        except Exception as exc:  # noqa: BLE001
            logger.warning("AI review failed (Fail-Open, continuing): %s", exc)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pr-assistant",
        description="Non-blocking, Fail-Open AI PR summary and code review assistant.",
    )
    parser.add_argument(
        "--mode",
        choices=("all", "summary", "review"),
        default="all",
        help="Execution mode (default: all).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to .pr-assistant.yml config file.",
    )
    parser.add_argument(
        "--repo",
        default=None,
        help="GitHub repository in owner/repo format (defaults to GITHUB_REPOSITORY).",
    )
    parser.add_argument(
        "--pr",
        type=int,
        default=None,
        help="Pull Request number (defaults to PR_NUMBER or GITHUB_EVENT_PATH).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run analysis without calling write APIs on GitHub.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    return parser


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
    adapter_override: Optional[PlatformAdapter] = None,
    llm_client_override: Optional[LLMClient] = None,
) -> int:
    """
    CLI 顶层入口：严格执行 Fail-Open（异常默认放行）策略。
    无论模型超时、限流、解析失败还是平台接口异常，均恒定返回退出码 0，绝不阻断流水线。
    """
    environ = env if env is not None else os.environ
    try:
        parser = build_arg_parser()
        args = parser.parse_args(list(argv) if argv is not None else None)

        logging.basicConfig(
            level=logging.DEBUG if args.verbose else logging.INFO,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        )

        config = load_config(config_path=args.config, env=environ)

        if llm_client_override is None and not config.llm.api_key:
            logger.info(
                "LLM_API_KEY is not configured (e.g., fork PR or unset secret); "
                "skipping AI assistant gracefully (exit 0)."
            )
            return 0

        if adapter_override is not None:
            adapter: PlatformAdapter = adapter_override
        else:
            repo = args.repo or environ.get("GITHUB_REPOSITORY", "")
            pr_number = _resolve_pr_number(args.pr, environ)
            token = environ.get("GITHUB_TOKEN", "")
            api_url = environ.get("GITHUB_API_URL", "https://api.github.com")
            if not repo or pr_number is None:
                logger.warning(
                    "Missing repository or PR number (repo=%r, pr=%r); skipping gracefully.",
                    repo,
                    pr_number,
                )
                return 0
            adapter = GitHubAdapter(
                repo=repo,
                pr_number=pr_number,
                token=token,
                api_url=api_url,
            )

        llm_client: LLMClient = llm_client_override or OpenAICompatibleClient(config.llm)
        execute_assistant(
            mode=args.mode,
            config=config,
            adapter=adapter,
            llm_client=llm_client,
            dry_run=args.dry_run,
        )
    except SystemExit as exc:
        # 保留 --help 正常退出，但参数错误也按 Fail-Open 避免误伤 CI 绿灯
        code = exc.code if isinstance(exc.code, int) else 0
        if code != 0:
            logger.warning("CLI argument error (code=%s); exiting 0 under Fail-Open policy.", code)
        return 0
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "Unhandled error in PR assistant (Fail-Open -> exit 0): %s",
            exc,
            exc_info=True,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
