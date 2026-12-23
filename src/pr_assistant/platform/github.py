from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional

from pr_assistant.models import DiffFile, PRInfo
from pr_assistant.platform.base import PlatformAPIError

logger = logging.getLogger(__name__)


class GitHubAdapter:
    """基于 GitHub REST API v3 的平台适配器（支持分页与 Sticky Comment 幂等更新）。"""

    def __init__(
        self,
        repo: str,
        pr_number: int,
        token: str,
        *,
        api_url: str = "https://api.github.com",
        timeout_seconds: int = 20,
        urlopen_fn: Optional[Callable[..., Any]] = None,
    ) -> None:
        if "/" not in repo:
            raise ValueError(f"Invalid GitHub repo format (expected owner/repo): {repo}")
        self._repo = repo.strip()
        self._pr_number = pr_number
        self._token = token
        self._api_url = api_url.rstrip("/")
        self._timeout = timeout_seconds
        self._urlopen = urlopen_fn or urllib.request.urlopen

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "pr-assistant/0.1",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        payload: Optional[dict[str, Any]] = None,
    ) -> Any:
        url = f"{self._api_url}{path}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"

        headers = self._headers()
        data: Optional[bytes] = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:  # noqa: BLE001
                pass
            raise PlatformAPIError(
                f"GitHub API {method} {path} failed with HTTP {exc.code}: {err_body}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise PlatformAPIError(f"GitHub API {method} {path} error: {exc}") from exc

    def get_pr_info(self) -> PRInfo:
        data = self._request_json(
            "GET", f"/repos/{self._repo}/pulls/{self._pr_number}"
        )
        head = data.get("head") or {}
        base = data.get("base") or {}
        head_repo = head.get("repo") or {}
        base_repo = base.get("repo") or {}

        head_full_name = head_repo.get("full_name") or ""
        base_full_name = base_repo.get("full_name") or self._repo
        is_fork = bool(head_repo.get("fork")) or (
            bool(head_full_name) and head_full_name != base_full_name
        )

        return PRInfo(
            number=int(data.get("number", self._pr_number)),
            title=str(data.get("title") or ""),
            body=str(data.get("body") or ""),
            head_sha=str(head.get("sha") or ""),
            base_sha=str(base.get("sha") or ""),
            base_ref=str(base.get("ref") or ""),
            head_ref=str(head.get("ref") or ""),
            is_draft=bool(data.get("draft", False)),
            is_fork=is_fork,
            author=str((data.get("user") or {}).get("login") or ""),
        )

    def get_pr_files(self) -> list[DiffFile]:
        files: list[DiffFile] = []
        page = 1
        per_page = 100
        while True:
            batch = self._request_json(
                "GET",
                f"/repos/{self._repo}/pulls/{self._pr_number}/files",
                params={"per_page": per_page, "page": page},
            )
            if not isinstance(batch, list) or not batch:
                break
            for item in batch:
                if not isinstance(item, dict):
                    continue
                files.append(
                    DiffFile(
                        filename=str(item.get("filename") or ""),
                        status=str(item.get("status") or "modified"),
                        additions=int(item.get("additions") or 0),
                        deletions=int(item.get("deletions") or 0),
                        patch=item.get("patch"),
                        previous_filename=item.get("previous_filename"),
                    )
                )
            if len(batch) < per_page or page >= 30:
                break
            page += 1
        return files

    def update_pr_description(self, new_body: str) -> None:
        self._request_json(
            "PATCH",
            f"/repos/{self._repo}/pulls/{self._pr_number}",
            payload={"body": new_body},
        )

    def _find_sticky_comment_id(self, marker: str) -> Optional[int]:
        page = 1
        per_page = 100
        while True:
            comments = self._request_json(
                "GET",
                f"/repos/{self._repo}/issues/{self._pr_number}/comments",
                params={"per_page": per_page, "page": page},
            )
            if not isinstance(comments, list) or not comments:
                break
            for comment in comments:
                if not isinstance(comment, dict):
                    continue
                body = str(comment.get("body") or "")
                if marker in body and comment.get("id") is not None:
                    return int(comment["id"])
            if len(comments) < per_page or page >= 20:
                break
            page += 1
        return None

    def upsert_sticky_comment(self, marker: str, body: str) -> None:
        existing_id = self._find_sticky_comment_id(marker)
        if existing_id is not None:
            logger.info("Updating existing sticky review comment id=%s", existing_id)
            self._request_json(
                "PATCH",
                f"/repos/{self._repo}/issues/comments/{existing_id}",
                payload={"body": body},
            )
        else:
            logger.info("Creating new sticky review comment on PR #%s", self._pr_number)
            self._request_json(
                "POST",
                f"/repos/{self._repo}/issues/{self._pr_number}/comments",
                payload={"body": body},
            )
