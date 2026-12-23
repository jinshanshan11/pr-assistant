from __future__ import annotations

from pathlib import PurePosixPath

from pr_assistant.config import LimitsConfig
from pr_assistant.diff.filter import filter_diff_files
from pr_assistant.models import DiffChunk, DiffFile, DiffPlan

_SOURCE_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".go",
        ".java",
        ".kt",
        ".rs",
        ".c",
        ".cc",
        ".cpp",
        ".h",
        ".hpp",
        ".cs",
        ".rb",
        ".php",
        ".swift",
        ".scala",
        ".sql",
    }
)

_CONFIG_EXTENSIONS: frozenset[str] = frozenset(
    {".yml", ".yaml", ".toml", ".json", ".ini", ".cfg", ".tf", ".sh", ".bash"}
)

_DOC_EXTENSIONS: frozenset[str] = frozenset({".md", ".rst", ".txt", ".adoc"})


def _file_priority(diff_file: DiffFile) -> tuple[int, int, str]:
    """
    优先级越小越靠前：
    0: 核心业务源码
    1: 配置 / 基础设施 / CI
    2: 测试代码
    3: 文档及其他
    同优先级内按改动行数降序排列，确保核心变更优先进入上下文窗口。
    """
    path = diff_file.filename.replace("\\", "/")
    posix = PurePosixPath(path)
    name_lower = posix.name.lower()
    suffix = posix.suffix.lower()
    parts_lower = {p.lower() for p in posix.parts}

    is_test = (
        "tests" in parts_lower
        or "test" in parts_lower
        or "__tests__" in parts_lower
        or name_lower.startswith("test_")
        or "_test." in name_lower
        or ".test." in name_lower
        or ".spec." in name_lower
    )

    if is_test:
        tier = 2
    elif suffix in _SOURCE_EXTENSIONS:
        tier = 0
    elif suffix in _CONFIG_EXTENSIONS or name_lower in ("dockerfile", "makefile"):
        tier = 1
    elif suffix in _DOC_EXTENSIONS:
        tier = 3
    else:
        tier = 1

    churn = diff_file.additions + diff_file.deletions
    return (tier, -churn, path)


def render_file_diff(
    diff_file: DiffFile,
    max_chars: int,
) -> tuple[str, bool]:
    """将单个文件变更渲染为紧凑 unified diff 文本，超长时按行安全截断。"""
    header = f"### File: {diff_file.filename} (status={diff_file.status}, +{diff_file.additions}/-{diff_file.deletions})"
    if diff_file.previous_filename:
        header += f" [renamed from {diff_file.previous_filename}]"

    patch = (diff_file.patch or "").strip()
    if not patch:
        return f"{header}\n(no textual diff available)\n", False

    full_text = f"{header}\n```diff\n{patch}\n```\n"
    if len(full_text) <= max_chars:
        return full_text, False

    truncation_note = "\n... [truncated due to single-file size limit] ...\n```\n"
    available = max(200, max_chars - len(header) - len("\n```diff\n") - len(truncation_note))
    clipped = patch[:available]
    last_nl = clipped.rfind("\n")
    if last_nl > 100:
        clipped = clipped[:last_nl]

    return f"{header}\n```diff\n{clipped}{truncation_note}", True


def build_diff_plan(
    files: list[DiffFile],
    limits: LimitsConfig,
    custom_ignore_paths: list[str] | None = None,
) -> DiffPlan:
    """
    执行完整的 Diff 预处理管线：
    1. 噪声过滤（锁文件、构建产物、二进制、自定义忽略）
    2. 按重要性排序（源码 > 配置 > 测试 > 文档）
    3. 按 max_files 与 max_total_chars 预算截断
    4. 按 max_chunk_chars 打包为多个独立分片
    """
    filtered, ignored = filter_diff_files(files, custom_ignore_paths or [])
    prioritized = sorted(filtered, key=_file_priority)

    selected_entries: list[tuple[DiffFile, str]] = []
    skipped_for_budget: list[str] = []
    truncated_files: list[str] = []
    total_chars = 0

    single_cap = min(limits.max_single_file_chars, limits.max_chunk_chars)

    for diff_file in prioritized:
        if len(selected_entries) >= limits.max_files:
            skipped_for_budget.append(diff_file.filename)
            continue

        rendered, was_truncated = render_file_diff(diff_file, max_chars=single_cap)
        if total_chars + len(rendered) > limits.max_total_chars:
            # 若已有文件入选，则后续超出总预算的文件直接记入 skipped
            if selected_entries:
                skipped_for_budget.append(diff_file.filename)
                continue
            # 极端情况：第一个文件就超过 total_chars，强制按 total_chars 截断纳入
            rendered, was_truncated = render_file_diff(
                diff_file, max_chars=min(single_cap, limits.max_total_chars)
            )

        if was_truncated:
            truncated_files.append(diff_file.filename)
        selected_entries.append((diff_file, rendered))
        total_chars += len(rendered)

    raw_chunks: list[tuple[list[DiffFile], list[str], int]] = []
    cur_files: list[DiffFile] = []
    cur_parts: list[str] = []
    cur_chars = 0

    for diff_file, rendered in selected_entries:
        if cur_files and cur_chars + len(rendered) > limits.max_chunk_chars:
            raw_chunks.append((cur_files, cur_parts, cur_chars))
            cur_files = []
            cur_parts = []
            cur_chars = 0
        cur_files.append(diff_file)
        cur_parts.append(rendered)
        cur_chars += len(rendered)

    if cur_files:
        raw_chunks.append((cur_files, cur_parts, cur_chars))

    total_chunks = len(raw_chunks)
    chunks = [
        DiffChunk(
            index=idx + 1,
            total=total_chunks,
            files=c_files,
            rendered_diff="\n".join(c_parts),
            char_count=c_chars,
        )
        for idx, (c_files, c_parts, c_chars) in enumerate(raw_chunks)
    ]

    return DiffPlan(
        chunks=chunks,
        included_files=[f for f, _ in selected_entries],
        ignored_files=ignored,
        skipped_for_budget=skipped_for_budget,
        truncated_files=truncated_files,
    )
