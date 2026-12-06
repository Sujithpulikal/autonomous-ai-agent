"""LangGraph state schema (persisted by the SQLite checkpointer)."""
from __future__ import annotations

from typing import Annotated, Any, Optional, TypedDict

from langchain_core.messages import BaseMessage, HumanMessage
from langgraph.graph.message import add_messages

# Workflow statuses
IDLE = "idle"
UNDERSTANDING = "understanding"
PLANNING = "planning"
EXECUTING = "executing"
REVIEWING = "reviewing"
REVISING = "revising"
DRAFT_READY = "draft_ready"
FINALIZING = "finalizing"
COMPLETED = "completed"
ERROR = "error"
REJECTED = "rejected"

# Task statuses
PENDING = "pending"
IN_PROGRESS = "in_progress"
DONE = "completed"
FAILED = "failed"


class AgentState(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]  # conversation memory
    action: str                      # "chat" | "finalize" (current turn)
    user_request: str                # latest user text (current turn)
    intent: str                      # new_document | revise_document | question | finalize
    requirements: dict[str, Any]     # goal, doc_type, title, audience, tone, required_sections...
    todos: list[dict[str, Any]]      # id, title, description, sections, status, result, error
    draft: dict[str, Any]            # {"title", "doc_type", "sections": [...]}
    review: Optional[dict[str, Any]]  # approved, issues, missing_sections, llm_review
    status: str
    revision_count: int
    final_document: Optional[dict[str, Any]]  # filename, title, size_bytes, created_at
    response: str                    # assistant text for the current turn
    error: Optional[str]
    error_kind: Optional[str]        # "config" | "transient" | "permanent" | "output" | "tool"
    trace: list[str]                 # nodes visited in the current turn


def new_turn_input(text: str, action: str) -> dict[str, Any]:
    """Per-turn input. Keys not listed here (draft, todos, ...) are restored from the checkpoint."""
    return {
        "messages": [HumanMessage(content=text)],
        "action": action,
        "user_request": text,
        "intent": "",
        "status": UNDERSTANDING,
        "revision_count": 0,
        "response": "",
        "error": None,
        "error_kind": None,
        "trace": [],
    }
