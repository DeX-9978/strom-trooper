"""OpenAI-compatible chat client with tolerant JSON extraction (TASK-006, DEP-005)."""
from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger("llm")


class LLMError(RuntimeError):
    """Raised on HTTP errors or unusable responses; provider message surfaced."""


def chat(messages: list[dict[str, str]], temperature: float = 0.2, max_tokens: int = 4096) -> str:
    """POST to {llm_base_url}/chat/completions and return the assistant message text."""
    settings = get_settings()
    if not settings.llm_api_key:
        raise LLMError("LLM_API_KEY is not configured; set it in .env")
    url = f"{settings.llm_base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": settings.llm_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if settings.llm_reasoning_effort:
        payload["reasoning_effort"] = settings.llm_reasoning_effort
    headers = {"Authorization": f"Bearer {settings.llm_api_key}"}
    start = time.monotonic()
    try:
        resp = httpx.post(url, json=payload, headers=headers, timeout=settings.llm_timeout)
    except httpx.HTTPError as exc:
        raise LLMError(f"LLM endpoint unreachable at {url}: {exc}") from exc
    latency = time.monotonic() - start
    if resp.status_code >= 400:
        detail = resp.text[:500]
        logger.warning("llm.http_error", extra={"status": resp.status_code})
        raise LLMError(f"LLM HTTP {resp.status_code}: {detail}")
    try:
        body = resp.json()
        text = body["choices"][0]["message"]["content"]
        usage = body.get("usage") or {}
    except (KeyError, IndexError, ValueError) as exc:
        raise LLMError(f"Unexpected LLM response shape: {resp.text[:500]}") from exc
    logger.info(
        "llm.call model=%s latency=%.2fs prompt=%s completion=%s",
        settings.llm_model, latency, usage.get("prompt_tokens"), usage.get("completion_tokens"),
    )
    return text


def complete_text(system: str, user: str, temperature: float = 0.2, max_tokens: int = 4096) -> str:
    return chat(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=temperature,
        max_tokens=max_tokens,
    )


def extract_json(text: str) -> Any:
    """Extract the first JSON value from LLM output, tolerating code fences and prose."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    # fall back: first balanced {...} or [...] block
    for opener, closer in (("{", "}"), ("[", "]")):
        start = cleaned.find(opener)
        if start == -1:
            continue
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(cleaned)):
            ch = cleaned[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(cleaned[start : i + 1])
                    except json.JSONDecodeError:
                        break
    raise LLMError(f"Could not extract JSON from LLM output: {text[:300]}")
