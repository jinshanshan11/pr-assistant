from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Optional, Protocol

from pr_assistant.config import LLMConfig

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class LLMClientError(RuntimeError):
    """LLM 网关调用异常（在顶层由 Fail-Open 策略兜底，不阻断流水线）。"""


class LLMClient(Protocol):
    def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        expect_json: bool = True,
    ) -> str: ...


class OpenAICompatibleClient:
    """
    兼容 OpenAI Chat Completions 开放协议的轻量客户端。
    支持通过 base_url 与 model 无缝切换 OpenAI、Azure、vLLM、LiteLLM、OneAPI 或企业内部网关。
    """

    def __init__(
        self,
        config: LLMConfig,
        *,
        extra_headers: Optional[dict[str, str]] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        urlopen_fn: Optional[Callable[..., Any]] = None,
    ) -> None:
        self._config = config
        self._extra_headers = dict(extra_headers or {})
        self._sleep = sleep_fn
        self._urlopen = urlopen_fn or urllib.request.urlopen

    def _endpoint_url(self) -> str:
        base = self._config.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _build_payload(
        self,
        messages: list[dict[str, str]],
        *,
        use_json_mode: bool,
    ) -> bytes:
        body: dict[str, Any] = {
            "model": self._config.model,
            "messages": messages,
            "temperature": self._config.temperature,
            "max_tokens": self._config.max_output_tokens,
        }
        if use_json_mode:
            body["response_format"] = {"type": "json_object"}
        return json.dumps(body).encode("utf-8")

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "pr-assistant/0.1",
        }
        if self._config.api_key:
            headers["Authorization"] = f"Bearer {self._config.api_key}"
        headers.update(self._extra_headers)
        return headers

    def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        expect_json: bool = True,
    ) -> str:
        url = self._endpoint_url()
        headers = self._build_headers()
        use_json_mode = expect_json
        max_attempts = max(1, self._config.max_retries + 1)
        last_error: Optional[Exception] = None

        for attempt in range(max_attempts):
            payload = self._build_payload(messages, use_json_mode=use_json_mode)
            request = urllib.request.Request(
                url,
                data=payload,
                headers=headers,
                method="POST",
            )
            try:
                with self._urlopen(request, timeout=self._config.timeout_seconds) as resp:
                    raw_body = resp.read().decode("utf-8", errors="replace")
                return self._extract_content(raw_body)
            except urllib.error.HTTPError as exc:
                status = exc.code
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="replace")[:300]
                except Exception:  # noqa: BLE001
                    pass

                # 部分内部兼容网关不支持 response_format=json_object，降级重试一次
                if status == 400 and use_json_mode:
                    logger.info(
                        "LLM gateway returned HTTP 400 with json_object mode; retrying without response_format."
                    )
                    use_json_mode = False
                    last_error = exc
                    continue

                last_error = LLMClientError(f"LLM HTTP {status}: {err_body}")
                if status in _RETRYABLE_STATUS_CODES and attempt + 1 < max_attempts:
                    delay = min(8.0, 1.0 * (2**attempt))
                    logger.warning(
                        "LLM transient HTTP %s (attempt %d/%d); retrying in %.1fs.",
                        status,
                        attempt + 1,
                        max_attempts,
                        delay,
                    )
                    self._sleep(delay)
                    continue
                raise last_error from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = LLMClientError(f"LLM network/timeout error: {exc}")
                if attempt + 1 < max_attempts:
                    delay = min(8.0, 1.0 * (2**attempt))
                    logger.warning(
                        "LLM network/timeout error (attempt %d/%d); retrying in %.1fs.",
                        attempt + 1,
                        max_attempts,
                        delay,
                    )
                    self._sleep(delay)
                    continue
                raise last_error from exc

        raise LLMClientError(f"LLM call exhausted retries: {last_error}")

    @staticmethod
    def _extract_content(raw_body: str) -> str:
        try:
            data = json.loads(raw_body)
        except json.JSONDecodeError as exc:
            raise LLMClientError(f"Invalid JSON from LLM gateway: {exc}") from exc

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMClientError("LLM response missing non-empty 'choices'.")
        message = choices[0].get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise LLMClientError("LLM response missing string 'choices[0].message.content'.")
        return message["content"]
