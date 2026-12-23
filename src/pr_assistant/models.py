from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class PRInfo:
    number: int
    title: str
    body: str
    head_sha: str
    base_sha: str = ""
    base_ref: str = ""
    head_ref: str = ""
    is_draft: bool = False
    is_fork: bool = False
    author: str = ""


@dataclass(frozen=True)
class DiffFile:
    filename: str
    status: str  # added, modified, removed, renamed, copied, changed
    additions: int = 0
    deletions: int = 0
    patch: Optional[str] = None
    previous_filename: Optional[str] = None
    is_binary: bool = False


@dataclass(frozen=True)
class IgnoredFile:
    filename: str
    reason: str


@dataclass(frozen=True)
class DiffChunk:
    index: int
    total: int
    files: list[DiffFile]
    rendered_diff: str
    char_count: int


@dataclass(frozen=True)
class DiffPlan:
    chunks: list[DiffChunk]
    included_files: list[DiffFile]
    ignored_files: list[IgnoredFile] = field(default_factory=list)
    skipped_for_budget: list[str] = field(default_factory=list)
    truncated_files: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SummaryResult:
    overview: str
    changes: list[str] = field(default_factory=list)
    impact: str = ""


@dataclass(frozen=True)
class ReviewFinding:
    file: str
    title: str
    detail: str
    line: Optional[str] = None
    severity: str = "medium"  # high, medium, low, info
    category: str = "logic"  # logic, edge_case, maintainability, security_advisory
    suggestion: str = ""


@dataclass(frozen=True)
class ReviewResult:
    overall_assessment: str
    findings: list[ReviewFinding] = field(default_factory=list)
    security_advisories: list[ReviewFinding] = field(default_factory=list)
