"""LLM access: Groq primary, Gemini fallback, bounded retries and timeouts."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, TypeVar

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from app.config import Settings

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    kind = "llm"

    def __init__(self, message: str, kind: str | None = None) -> None:
        super().__init__(message)
        if kind:
            self.kind = kind


class LLMConfigError(LLMError):
    kind = "config"


class LLMOutputError(LLMError):
    kind = "output"


class _EmptyResponse(Exception):
    """The provider returned no text (treated as a transient failure)."""


@dataclass
class _Provider:
    label: str
    model: BaseChatModel


_TRANSIENT_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}
_PERMANENT_STATUS = {400, 401, 403, 404, 413, 422}
_TRANSIENT_NAMES = (
    "ratelimit", "timeout", "connection", "serviceunavailable", "resourceexhausted",
    "internalserver", "deadlineexceeded", "toomanyrequests", "overloaded", "apiconnection",
)
_TRANSIENT_TEXT = (
    "rate limit", "rate_limit", "quota", "429", "503", "502", "504", "overloaded",
    "unavailable", "timed out", "timeout", "temporarily", "try again", "connection",
)


def classify_error(exc: BaseException) -> str:
    """Return 'transient' (retry, then fall back), 'unavailable' (model/endpoint not found:
    no retry, fall back) or 'permanent' (fail fast)."""
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, _EmptyResponse, ConnectionError)):
        return "transient"
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if isinstance(status, int):
        if status == 404:
            return "unavailable"
        if status in _TRANSIENT_STATUS:
            return "transient"
        if status in _PERMANENT_STATUS:
            return "permanent"
    name = type(exc).__name__.lower()
    if any(t in name for t in _TRANSIENT_NAMES):
        return "transient"
    text = str(exc).lower()
    if any(t in text for t in ("api key", "api_key", "unauthorized", "permission", "invalid argument")):
        return "permanent"
    if any(t in text for t in _TRANSIENT_TEXT):
        return "transient"
    return "permanent"


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "".join(parts)
    return str(content or "")


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object found in the reply")
    data = json.loads(cleaned[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("top-level JSON value must be an object")
    return data


class LLMService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._providers: list[_Provider] | None = None

    # -- provider setup ------------------------------------------------------
    def _get_providers(self) -> list[_Provider]:
        if self._providers is not None:
            return self._providers
        s = self.settings
        if not s.groq_configured:
            raise LLMConfigError(
                "Configuration error: GROQ_API_KEY is not set. Copy .env.example to .env, "
                "add your Groq API key and restart the application."
            )
        from langchain_groq import ChatGroq

        providers = [
            _Provider(
                "groq",
                ChatGroq(
                    model=s.groq_model,
                    api_key=s.groq_api_key,
                    temperature=s.llm_temperature,
                    max_tokens=s.llm_max_tokens,
                    timeout=s.llm_timeout_seconds,
                    max_retries=0,  # retries are handled here, with a bound
                ),
            )
        ]
        if s.gemini_configured:
            from langchain_google_genai import ChatGoogleGenerativeAI

            providers.append(
                _Provider(
                    "gemini",
                    ChatGoogleGenerativeAI(
                        model=s.gemini_model,
                        google_api_key=s.gemini_api_key,
                        temperature=s.llm_temperature,
                        timeout=s.llm_timeout_seconds,
                        max_retries=0,
                    ),
                )
            )
        self._providers = providers
        return providers

    def _redact(self, text: str) -> str:
        for secret in (self.settings.groq_api_key, self.settings.gemini_api_key):
            if secret:
                text = text.replace(secret, "[redacted]")
        return text[:300]

    # -- core invocation -----------------------------------------------------
    async def _invoke(self, messages: list[BaseMessage]) -> str:
        providers = self._get_providers()
        s = self.settings
        unavailable_msg: str | None = None
        for index, provider in enumerate(providers):
            for attempt in range(s.llm_max_retries + 1):
                try:
                    reply = await asyncio.wait_for(
                        provider.model.ainvoke(messages), timeout=s.llm_timeout_seconds + 5
                    )
                    text = _content_to_text(reply.content)
                    if not text.strip():
                        raise _EmptyResponse("empty completion")
                    if index > 0:
                        log.info("Request served by fallback provider '%s'", provider.label)
                    return text
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - classified below
                    kind = classify_error(exc)
                    log.warning(
                        "LLM provider=%s attempt=%d/%d kind=%s error=%s",
                        provider.label, attempt + 1, s.llm_max_retries + 1, kind, type(exc).__name__,
                    )
                    if kind == "unavailable":
                        log.error("Provider '%s' returned 404 for model: %s", provider.label, self._redact(str(exc)))
                        unavailable_msg = (
                            f"The {provider.label} model was not found or is not available to your key "
                            f"({self._redact(str(exc))}). Set a valid model in .env "
                            f"({'GROQ_MODEL' if provider.label == 'groq' else 'GEMINI_MODEL'})."
                        )
                        break  # no point retrying; try the next provider
                    if kind == "permanent":
                        log.error("Provider '%s' rejected the request: %s", provider.label, self._redact(str(exc)))
                        raise LLMError(
                            f"The {provider.label} request was rejected ({type(exc).__name__}): "
                            f"{self._redact(str(exc))}. Check the API key, model name and request.",
                            kind="permanent",
                        ) from exc
                    if attempt < s.llm_max_retries:
                        await asyncio.sleep(min(2**attempt, 8) * 0.75)
            if index + 1 < len(providers):
                log.warning("Provider '%s' exhausted retries; falling back to '%s'",
                            provider.label, providers[index + 1].label)
        if unavailable_msg:
            raise LLMError(unavailable_msg, kind="permanent")
        raise LLMError(
            "The language model providers are temporarily unavailable (rate limit, timeout or "
            "service error). Please try again in a moment.",
            kind="transient",
        )

    async def complete_json(
        self,
        system: str,
        user: str,
        schema: type[T],
        history: list[BaseMessage] | None = None,
    ) -> T:
        messages: list[BaseMessage] = [SystemMessage(content=system), *(history or []), HumanMessage(content=user)]
        last_error = ""
        for _ in range(2):  # one initial attempt + one repair attempt
            text = await self._invoke(messages)
            try:
                return schema.model_validate(_extract_json(text))
            except ValueError as exc:  # JSONDecodeError and pydantic ValidationError both subclass ValueError
                last_error = str(exc)[:600]
                messages = [
                    *messages,
                    AIMessage(content=text[:6000]),
                    HumanMessage(
                        content="Your previous reply was not a valid JSON object for the required "
                        f"schema. Problem: {last_error}\nReply again with ONLY the corrected JSON object."
                    ),
                ]
        raise LLMOutputError(
            "The model returned output that could not be parsed into the expected structure "
            f"({last_error[:150]})."
        )
