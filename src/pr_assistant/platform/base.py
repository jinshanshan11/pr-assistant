from __future__ import annotations

from typing import Protocol

from pr_assistant.models import DiffFile, PRInfo


class PlatformAPIError(RuntimeError):
    """代码托管平台接口调用异常（顶层 Fail-Open 兜底）。"""


class PlatformAdapter(Protocol):
    """代码托管平台统一抽象接口，便于从 GitHub 扩展至 GitLab / Gitea。"""

    def get_pr_info(self) -> PRInfo: ...

    def get_pr_files(self) -> list[DiffFile]: ...

    def update_pr_description(self, new_body: str) -> None: ...

    def upsert_sticky_comment(self, marker: str, body: str) -> None: ...
