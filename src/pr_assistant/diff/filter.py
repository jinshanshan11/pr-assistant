from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Iterable, Optional

from pr_assistant.models import DiffFile, IgnoredFile

LOCKFILE_PATTERNS: tuple[str, ...] = (
    "**/package-lock.json",
    "package-lock.json",
    "**/yarn.lock",
    "yarn.lock",
    "**/pnpm-lock.yaml",
    "pnpm-lock.yaml",
    "**/poetry.lock",
    "poetry.lock",
    "**/uv.lock",
    "uv.lock",
    "**/Pipfile.lock",
    "Pipfile.lock",
    "**/Cargo.lock",
    "Cargo.lock",
    "**/go.sum",
    "go.sum",
    "**/composer.lock",
    "composer.lock",
    "**/Gemfile.lock",
    "Gemfile.lock",
    "**/flake.lock",
    "flake.lock",
)

BUILD_ARTIFACT_PATTERNS: tuple[str, ...] = (
    "dist/**",
    "**/dist/**",
    "build/**",
    "**/build/**",
    "out/**",
    "**/out/**",
    ".next/**",
    "target/**",
    "node_modules/**",
    "vendor/**",
    "__pycache__/**",
    "**/__pycache__/**",
    "**/*.min.js",
    "*.min.js",
    "**/*.min.css",
    "*.min.css",
    "**/*.bundle.js",
    "*.bundle.js",
    "**/*.map",
    "*.map",
    "**/*.pyc",
    "*.pyc",
    "**/*_pb2.py",
    "*_pb2.py",
    "**/*_pb2_grpc.py",
    "*_pb2_grpc.py",
    "**/*.pb.go",
    "*.pb.go",
    "**/*.snap",
    "*.snap",
)

BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".bmp",
        ".ico",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".jar",
        ".war",
        ".whl",
        ".so",
        ".dylib",
        ".dll",
        ".exe",
        ".bin",
        ".wasm",
        ".ttf",
        ".otf",
        ".woff",
        ".woff2",
        ".eot",
        ".mp3",
        ".mp4",
        ".mov",
        ".avi",
        ".wav",
        ".sqlite",
        ".db",
    }
)


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """将支持 `**`、`*`、`?` 的 POSIX glob 转换为正则表达式。"""
    normalized = pattern.strip().lstrip("./")
    i = 0
    n = len(normalized)
    regex_parts: list[str] = ["^"]
    while i < n:
        ch = normalized[i]
        if ch == "*":
            if i + 1 < n and normalized[i + 1] == "*":
                if i + 2 < n and normalized[i + 2] == "/":
                    regex_parts.append("(?:.*/)?")
                    i += 3
                else:
                    regex_parts.append(".*")
                    i += 2
            else:
                regex_parts.append("[^/]*")
                i += 1
        elif ch == "?":
            regex_parts.append("[^/]")
            i += 1
        else:
            regex_parts.append(re.escape(ch))
            i += 1
    regex_parts.append("$")
    return re.compile("".join(regex_parts))


def matches_any_glob(path: str, patterns: Iterable[str]) -> bool:
    normalized = path.replace("\\", "/").lstrip("./")
    for pattern in patterns:
        if not pattern.strip():
            continue
        if _glob_to_regex(pattern).match(normalized):
            return True
    return False


def is_binary_file(diff_file: DiffFile) -> bool:
    if diff_file.is_binary:
        return True
    suffix = PurePosixPath(diff_file.filename).suffix.lower()
    if suffix in BINARY_EXTENSIONS:
        return True
    if diff_file.patch is not None:
        if "\x00" in diff_file.patch:
            return True
        if diff_file.patch.startswith("Binary files "):
            return True
    elif diff_file.status != "renamed":
        # GitHub API 对二进制文件或空 patch 的大文件不返回 patch 字段
        return True
    return False


def get_ignore_reason(
    diff_file: DiffFile,
    custom_ignore_paths: Iterable[str] = (),
) -> Optional[str]:
    path = diff_file.filename.replace("\\", "/")
    if matches_any_glob(path, custom_ignore_paths):
        return "custom_ignore"
    if matches_any_glob(path, LOCKFILE_PATTERNS):
        return "lockfile"
    if matches_any_glob(path, BUILD_ARTIFACT_PATTERNS):
        return "build_or_generated"
    if is_binary_file(diff_file):
        return "binary_or_no_patch"
    return None


def filter_diff_files(
    files: Iterable[DiffFile],
    custom_ignore_paths: Iterable[str] = (),
) -> tuple[list[DiffFile], list[IgnoredFile]]:
    """过滤锁文件、构建产物、二进制文件与自定义忽略路径。"""
    included: list[DiffFile] = []
    ignored: list[IgnoredFile] = []
    custom_list = list(custom_ignore_paths)

    for diff_file in files:
        reason = get_ignore_reason(diff_file, custom_list)
        if reason is not None:
            ignored.append(IgnoredFile(filename=diff_file.filename, reason=reason))
        else:
            included.append(diff_file)

    return included, ignored
