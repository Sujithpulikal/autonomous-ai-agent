"""Pydantic models: document structure, LLM outputs and API payloads."""
from __future__ import annotations

import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
MAX_SECTIONS = 40
MAX_BLOCKS = 40

BlockType = Literal["paragraph", "subheading", "bullets", "numbered", "table"]


def _clean(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _clean_list(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        value = [value]
    return [s for s in (_clean(v) for v in value) if s]


# --------------------------------------------------------------------------- #
# Document model
# --------------------------------------------------------------------------- #
class Block(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: BlockType
    text: str = Field(default="", max_length=6000)
    items: list[str] = Field(default_factory=list, max_length=40)
    headers: list[str] = Field(default_factory=list, max_length=10)
    rows: list[list[str]] = Field(default_factory=list, max_length=60)

    @field_validator("text", mode="before")
    @classmethod
    def _text(cls, v: Any) -> str:
        return _clean(v)

    @field_validator("items", "headers", mode="before")
    @classmethod
    def _lists(cls, v: Any) -> list[str]:
        return _clean_list(v)

    @field_validator("rows", mode="before")
    @classmethod
    def _rows(cls, v: Any) -> list[list[str]]:
        if v is None:
            return []
        if not isinstance(v, (list, tuple)):
            raise ValueError("rows must be a list of lists")
        return [[_clean(c) for c in (r if isinstance(r, (list, tuple)) else [r])] for r in v]

    @model_validator(mode="after")
    def _check_content(self) -> "Block":
        if self.type in ("paragraph", "subheading") and not self.text:
            raise ValueError(f"'{self.type}' block needs non-empty 'text'")
        if self.type in ("bullets", "numbered") and not self.items:
            raise ValueError(f"'{self.type}' block needs a non-empty 'items' list")
        if self.type == "table":
            if not self.headers:
                raise ValueError("'table' block needs 'headers'")
            width = len(self.headers)
            self.rows = [(r + [""] * width)[:width] for r in self.rows]
        return self


class Section(BaseModel):
    model_config = ConfigDict(extra="ignore")

    heading: str = Field(min_length=1, max_length=150)
    blocks: list[Block] = Field(default_factory=list, max_length=MAX_BLOCKS)

    @field_validator("heading", mode="before")
    @classmethod
    def _heading(cls, v: Any) -> str:
        return _clean(v)


class Draft(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(default="", max_length=200)
    doc_type: str = Field(default="", max_length=60)
    sections: list[Section] = Field(default_factory=list, max_length=MAX_SECTIONS)

    @field_validator("title", "doc_type", mode="before")
    @classmethod
    def _strs(cls, v: Any) -> str:
        return _clean(v)


class SectionUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    heading: str = Field(min_length=1, max_length=150)
    action: Literal["replace", "append", "remove"] = "replace"
    position: Optional[int] = Field(default=None, ge=0, le=MAX_SECTIONS)
    blocks: list[Block] = Field(default_factory=list, max_length=MAX_BLOCKS)

    @field_validator("heading", mode="before")
    @classmethod
    def _heading(cls, v: Any) -> str:
        return _clean(v)

    @field_validator("action", mode="before")
    @classmethod
    def _action(cls, v: Any) -> str:
        v = _clean(v).lower()
        return v if v in ("replace", "append", "remove") else "replace"


# --------------------------------------------------------------------------- #
# LLM structured outputs
# --------------------------------------------------------------------------- #
class UnderstandOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    intent: Literal["new_document", "revise_document", "question", "finalize"] = "new_document"
    goal: str = ""
    doc_type: str = ""
    title: str = ""
    audience: str = ""
    tone: str = ""
    required_sections: list[str] = Field(default_factory=list)
    key_points: list[str] = Field(default_factory=list)
    reply: str = ""

    @field_validator("intent", mode="before")
    @classmethod
    def _intent(cls, v: Any) -> str:
        v = _clean(v).lower()
        return v if v in ("new_document", "revise_document", "question", "finalize") else "new_document"

    @field_validator("goal", "doc_type", "title", "audience", "tone", "reply", mode="before")
    @classmethod
    def _strs(cls, v: Any) -> str:
        return _clean(v)

    @field_validator("required_sections", "key_points", mode="before")
    @classmethod
    def _lists(cls, v: Any) -> list[str]:
        return _clean_list(v)


class PlanTask(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    sections: list[str] = Field(default_factory=list)

    @field_validator("title", "description", mode="before")
    @classmethod
    def _strs(cls, v: Any) -> str:
        return _clean(v)

    @field_validator("sections", mode="before")
    @classmethod
    def _lists(cls, v: Any) -> list[str]:
        return _clean_list(v)


class PlanOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tasks: list[PlanTask] = Field(default_factory=list, max_length=20)


class ExecuteOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    summary: str = ""
    title: Optional[str] = None
    doc_type: Optional[str] = None
    section_updates: list[SectionUpdate] = Field(default_factory=list, max_length=MAX_SECTIONS)

    @field_validator("summary", mode="before")
    @classmethod
    def _summary(cls, v: Any) -> str:
        return _clean(v)


class ReviewOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    approved: bool = True
    issues: list[str] = Field(default_factory=list)

    @field_validator("issues", mode="before")
    @classmethod
    def _issues(cls, v: Any) -> list[str]:
        return _clean_list(v)


# --------------------------------------------------------------------------- #
# API payloads
# --------------------------------------------------------------------------- #
class AgentRequest(BaseModel):
    request: str = Field(default="", max_length=20000)
    session_id: Optional[str] = Field(default=None, pattern=SESSION_ID_PATTERN.pattern)
    action: Literal["chat", "finalize"] = "chat"

    @model_validator(mode="after")
    def _require_text_for_chat(self) -> "AgentRequest":
        if self.action == "chat" and not self.request.strip():
            raise ValueError("'request' must not be empty for action 'chat'")
        return self


class TodoItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    title: str
    description: str = ""
    status: Literal["pending", "in_progress", "completed", "failed"] = "pending"
    result: str = ""
    error: str = ""


class DocumentInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")

    filename: str
    download_url: str
    title: str = ""
    size_bytes: int = 0
    created_at: str = ""


class AgentResponse(BaseModel):
    response: str
    session_id: str
    status: str
    todos: list[TodoItem] = Field(default_factory=list)
    document: Optional[DocumentInfo] = None
    can_finalize: bool = False
    trace: list[str] = Field(default_factory=list)
    revision_count: int = 0
    sections: list[str] = Field(default_factory=list)
    review_issues: list[str] = Field(default_factory=list)


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class SessionResponse(AgentResponse):
    messages: list[ChatMessage] = Field(default_factory=list)
