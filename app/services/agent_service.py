"""Orchestrates guardrails, session handling and graph execution for the API."""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver

from app import state as st
from app.config import Settings
from app.graph import build_graph
from app.llm import LLMService
from app.memory import new_session_id
from app.schemas import (
    AgentRequest, AgentResponse, ChatMessage, DocumentInfo, SessionResponse, TodoItem,
)
from app.state import new_turn_input
from app.tools.document_tools import has_sections

log = logging.getLogger(__name__)

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BLOCKED_PATTERNS = [
    (re.compile(r"ignore\s+(all\s+|any\s+)?(your\s+)?(previous|prior|above|earlier)\s+(instructions|prompts?|rules)", re.I),
     "I can't change my operating rules. Tell me which document you'd like to draft instead."),
    (re.compile(r"(reveal|show|print|repeat|leak)\b.{0,40}(system\s+prompt|api[\s_-]?key|secret|credential|\.env)", re.I),
     "I can't share internal prompts or credentials. I can help you draft or revise a document."),
    (re.compile(r"\b(save|write|overwrite|delete|store|put)\b.{0,50}(\.\./|[A-Za-z]:\\|/etc/|/home/|/usr/|~/)", re.I),
     "I can only create documents in the application's own output folder, with generated filenames."),
]


class ServiceConfigError(RuntimeError):
    """A required setting (e.g. GROQ_API_KEY) is missing."""


class AgentService:
    def __init__(self, settings: Settings, llm: LLMService, checkpointer: BaseCheckpointSaver) -> None:
        self.settings = settings
        self.graph = build_graph(llm, settings, checkpointer)
        self._locks: dict[str, asyncio.Lock] = {}

    # -- guardrails ---------------------------------------------------------
    def _sanitize(self, text: str) -> str:
        return _CONTROL_CHARS.sub("", text).strip()

    def _check(self, text: str) -> str | None:
        if len(text) > self.settings.max_request_chars:
            return f"That message is too long. Please keep it under {self.settings.max_request_chars} characters."
        for pattern, message in _BLOCKED_PATTERNS:
            if pattern.search(text):
                return message
        return None

    # -- public API ---------------------------------------------------------
    async def handle(self, req: AgentRequest) -> AgentResponse:
        session_id = req.session_id or new_session_id()
        config = {"configurable": {"thread_id": session_id}, "recursion_limit": 40}
        text = self._sanitize(req.request)
        if req.action == "finalize" and not text:
            text = "Finalize the document and generate the Word file."

        rejection = self._check(text)
        if rejection:
            values = await self._values(config)
            return self._build(values, session_id, response=rejection, status=st.REJECTED)

        lock = self._locks.setdefault(session_id, asyncio.Lock())
        async with lock:  # one run per session at a time keeps checkpoints consistent
            try:
                values = await self.graph.ainvoke(new_turn_input(text, req.action), config)
            except Exception:  # noqa: BLE001 - last-resort guard; state up to the failing node is kept
                log.exception("Unexpected workflow failure for session %s", session_id)
                values = await self._values(config)
                return self._build(
                    values, session_id, status=st.ERROR,
                    response="Something unexpected went wrong. Your session was kept - please try again.",
                )
        if values.get("error_kind") == "config":
            raise ServiceConfigError(values.get("error") or "Configuration error.")
        return self._build(values, session_id)

    async def get_session(self, session_id: str) -> SessionResponse | None:
        values = await self._values({"configurable": {"thread_id": session_id}})
        if not values:
            return None
        base = self._build(values, session_id, response="")
        messages = [
            ChatMessage(role="user" if isinstance(m, HumanMessage) else "assistant",
                        content=m.content if isinstance(m.content, str) else str(m.content))
            for m in values.get("messages", [])
            if isinstance(m, (HumanMessage, AIMessage))
        ]
        return SessionResponse(**base.model_dump(), messages=messages)

    # -- helpers ------------------------------------------------------------
    async def _values(self, config: dict[str, Any]) -> dict[str, Any]:
        snapshot = await self.graph.aget_state(config)
        return dict(snapshot.values or {})

    def _build(self, values: dict[str, Any], session_id: str, *, response: str | None = None,
               status: str | None = None) -> AgentResponse:
        document = None
        meta = values.get("final_document")
        if meta:
            document = DocumentInfo(
                filename=meta["filename"], download_url=f"/documents/{meta['filename']}",
                title=meta.get("title", ""), size_bytes=meta.get("size_bytes", 0),
                created_at=meta.get("created_at", ""),
            )
        draft = values.get("draft") or {}
        review = values.get("review") or {}
        return AgentResponse(
            response=values.get("response", "") if response is None else response,
            session_id=session_id,
            status=status or values.get("status") or st.IDLE,
            todos=[TodoItem.model_validate(t) for t in values.get("todos", [])],
            document=document,
            can_finalize=has_sections(draft),
            trace=list(values.get("trace", [])),
            revision_count=int(values.get("revision_count", 0)),
            sections=[s["heading"] for s in draft.get("sections", [])],
            review_issues=list(review.get("issues", [])),
        )
