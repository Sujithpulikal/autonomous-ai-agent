"""Single-agent LangGraph workflow: understand -> plan -> execute -> review -> route -> finalize."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from app import state as st
from app.config import Settings
from app.llm import LLMError, LLMOutputError, LLMService
from app.prompts import (
    EXECUTE_SYSTEM, PLAN_SYSTEM, REVIEW_SYSTEM, UNDERSTAND_SYSTEM,
    execute_prompt, plan_prompt, review_prompt, understand_prompt,
)
from app.schemas import ExecuteOut, PlanOut, ReviewOut, UnderstandOut
from app.state import AgentState
from app.tools.document_generator import DocumentGenerationError
from app.tools.document_tools import (
    DocumentToolError, draft_for_prompt, draft_outline, empty_draft, generate_word_document,
    has_sections, review_document, update_document_draft,
)

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _trace(state: AgentState, node: str) -> list[str]:
    return [*state.get("trace", []), node]


def _history(state: AgentState, limit: int = 8, max_chars: int = 1500) -> list[BaseMessage]:
    """Previous turns (excluding the current user message) as trimmed chat history."""
    out: list[BaseMessage] = []
    for message in state.get("messages", [])[:-1][-limit:]:
        text = (message.content if isinstance(message.content, str) else str(message.content))[:max_chars]
        if isinstance(message, HumanMessage):
            out.append(HumanMessage(content=text))
        elif isinstance(message, AIMessage):
            out.append(AIMessage(content=text))
    while out and not isinstance(out[0], HumanMessage):
        out.pop(0)
    return out


def _resting_status(state: AgentState) -> str:
    if state.get("final_document"):
        return st.COMPLETED
    return st.DRAFT_READY if has_sections(state.get("draft")) else st.IDLE


def _fail(trace: list[str], exc: Exception, **extra: Any) -> dict[str, Any]:
    kind = getattr(exc, "kind", "tool")
    if kind == "config":
        text = str(exc)
    else:
        text = f"I couldn't finish that step: {exc} Your session and any drafted content were kept, so you can retry."
    return {
        "status": st.ERROR, "error": str(exc), "error_kind": kind,
        "response": text, "messages": [AIMessage(content=text)], "trace": trace, **extra,
    }


def _after(next_node: str) -> Callable[[AgentState], str]:
    def route(state: AgentState) -> str:
        return END if state.get("status") == st.ERROR else next_node
    return route


# --------------------------------------------------------------------------- #
# Graph factory
# --------------------------------------------------------------------------- #
def build_graph(llm: LLMService, settings: Settings, checkpointer: BaseCheckpointSaver):
    plan_system = PLAN_SYSTEM.replace("{max_tasks}", str(settings.max_tasks))

    # 1. Understand ---------------------------------------------------------
    async def understand(state: AgentState) -> dict[str, Any]:
        trace = _trace(state, "understand")
        if state.get("action") == "finalize":
            return {"intent": "finalize", "trace": trace}
        message = state.get("user_request", "")
        draft = state.get("draft")
        try:
            out = await llm.complete_json(
                UNDERSTAND_SYSTEM,
                understand_prompt(state.get("requirements"), draft_outline(draft), message),
                UnderstandOut,
                history=_history(state),
            )
        except LLMError as exc:
            return _fail(trace, exc)

        intent = out.intent
        if intent == "revise_document" and not has_sections(draft):
            intent = "new_document"
        if intent == "question":
            reply = out.reply or "Could you tell me what kind of document you need and who it is for?"
            return {
                "intent": intent, "response": reply, "messages": [AIMessage(content=reply)],
                "status": _resting_status(state), "trace": trace,
            }
        if intent == "finalize":
            return {"intent": intent, "trace": trace}

        reqs: dict[str, Any] = {} if intent == "new_document" else dict(state.get("requirements") or {})
        for key in ("goal", "doc_type", "title", "audience", "tone"):
            value = getattr(out, key)
            if value:
                reqs[key] = value
        if out.required_sections:
            reqs["required_sections"] = out.required_sections[:20]
        if out.key_points:
            reqs["key_points"] = out.key_points[:20]
        reqs["latest_request"] = message[:1000]
        return {"intent": intent, "requirements": reqs, "status": st.PLANNING, "trace": trace}

    # 2. Plan ---------------------------------------------------------------
    async def plan(state: AgentState) -> dict[str, Any]:
        trace = _trace(state, "plan")
        reqs = state.get("requirements") or {}
        intent = state.get("intent", "new_document")
        draft = state.get("draft")
        if intent == "new_document" or not has_sections(draft):
            draft = empty_draft(reqs)
        try:
            out = await llm.complete_json(
                plan_system,
                plan_prompt(reqs, draft_outline(draft), intent, state.get("user_request", "")),
                PlanOut,
                history=_history(state),
            )
        except LLMError as exc:
            return _fail(trace, exc)
        todos = [
            {
                "id": f"t{i}", "title": t.title, "description": t.description,
                "sections": t.sections, "status": st.PENDING, "result": "", "error": "",
            }
            for i, t in enumerate(out.tasks[: settings.max_tasks], start=1)
        ] or [{
            "id": "t1", "title": "Draft the document", "description": reqs.get("goal", ""),
            "sections": [], "status": st.PENDING, "result": "", "error": "",
        }]
        return {
            "todos": todos, "draft": draft, "review": None, "final_document": None,
            "status": st.EXECUTING, "trace": trace,
        }

    # 3. Execute ------------------------------------------------------------
    async def execute(state: AgentState) -> dict[str, Any]:
        trace = _trace(state, "execute")
        reqs = state.get("requirements") or {}
        draft = state.get("draft") or empty_draft(reqs)
        todos = [dict(t) for t in state.get("todos", [])]
        message = state.get("user_request", "")
        fatal: LLMError | None = None

        for todo in todos:
            if todo["status"] != st.PENDING:
                continue
            todo["status"] = st.IN_PROGRESS
            try:
                out = await llm.complete_json(
                    EXECUTE_SYSTEM,
                    execute_prompt(reqs, todo, draft_for_prompt(draft), message),
                    ExecuteOut,
                    history=None,
                )
                applied = update_document_draft(
                    draft, out.section_updates, title=out.title, doc_type=out.doc_type
                )
                draft = applied["draft"]
                todo["status"] = st.DONE
                todo["result"] = (out.summary or f"Updated: {', '.join(applied['changed']) or 'no sections'}")[:300]
                if not applied["changed"]:
                    todo["result"] += " (no sections changed)"
            except LLMOutputError as exc:
                todo["status"], todo["error"] = st.FAILED, str(exc)[:300]
            except (DocumentToolError, ValueError) as exc:
                todo["status"], todo["error"] = st.FAILED, f"Could not apply update: {exc}"[:300]
            except LLMError as exc:  # provider unavailable / rejected: stop, keep progress
                todo["status"], todo["error"] = st.FAILED, str(exc)[:300]
                fatal = exc
                break

        if fatal is not None:
            sections = len(draft.get("sections", []))
            result = _fail(trace, fatal, todos=todos, draft=draft)
            result["response"] += f" (Draft progress so far: {sections} section(s) saved.)"
            result["messages"] = [AIMessage(content=result["response"])]
            return result
        return {"todos": todos, "draft": draft, "status": st.REVIEWING, "trace": trace}

    # 4. Review -------------------------------------------------------------
    async def review(state: AgentState) -> dict[str, Any]:
        trace = _trace(state, "review")
        reqs = state.get("requirements") or {}
        draft = state.get("draft") or {}
        checks = review_document(draft, reqs)
        issues = list(checks["issues"])
        llm_state = "ok"
        try:
            out = await llm.complete_json(
                REVIEW_SYSTEM, review_prompt(reqs, draft_for_prompt(draft, 14000)), ReviewOut
            )
            for issue in out.issues[:5]:
                if issue not in issues:
                    issues.append(issue)
        except LLMError as exc:  # degrade gracefully: keep the deterministic result
            log.warning("LLM review unavailable (%s); using rule-based review only", exc.kind)
            llm_state = "unavailable"
        return {
            "review": {
                "approved": not issues, "issues": issues[:8],
                "missing_sections": checks["missing_sections"], "llm_review": llm_state,
            },
            "status": st.REVIEWING, "trace": trace,
        }

    # 5. Route (continue / revise / finish) ------------------------------------
    async def route(state: AgentState) -> dict[str, Any]:
        trace = _trace(state, "route")
        review_result = state.get("review") or {"approved": False, "issues": []}
        revisions = state.get("revision_count", 0)
        todos = [dict(t) for t in state.get("todos", [])]

        if not review_result["approved"] and revisions < settings.max_revisions:
            number = revisions + 1
            feedback = "\n".join(f"- {i}" for i in review_result["issues"])
            todos.append({
                "id": f"r{number}", "title": f"Revision {number}: address review feedback",
                "description": f"Fix these review issues:\n{feedback}",
                "sections": review_result.get("missing_sections", []),
                "status": st.PENDING, "result": "", "error": "",
            })
            return {"todos": todos, "revision_count": number, "status": st.REVISING, "trace": trace}

        draft = state.get("draft") or {}
        names = [s["heading"] for s in draft.get("sections", [])]
        failed = [t["title"] for t in todos if t["status"] == st.FAILED]
        done = sum(1 for t in todos if t["status"] == st.DONE)
        lines = [f"The draft \"{draft.get('title', 'Untitled')}\" has {len(names)} section(s): {', '.join(names)}."]
        lines.append(f"Completed {done} of {len(todos)} planned task(s)" + (f"; failed: {', '.join(failed)}." if failed else "."))
        if review_result["approved"]:
            lines.append("The self-review found no outstanding issues"
                         + (f" after {revisions} revision(s)." if revisions else "."))
        else:
            lines.append(f"After {revisions} revision(s), some review points remain open:")
            lines.extend(f"- {i}" for i in review_result["issues"])
        lines.append("Ask for changes, or press Finalize to generate the Word document.")
        text = "\n".join(lines)
        return {"status": st.DRAFT_READY, "response": text, "messages": [AIMessage(content=text)], "trace": trace}

    def after_route(state: AgentState) -> str:
        return "execute" if state.get("status") == st.REVISING else END

    # 6. Finalize -------------------------------------------------------------
    async def finalize(state: AgentState) -> dict[str, Any]:
        trace = _trace(state, "finalize")
        draft = state.get("draft")
        if not has_sections(draft):
            text = "There is no draft to finalize yet. Describe the document you need and I'll draft it first."
            return {"response": text, "messages": [AIMessage(content=text)],
                    "status": st.IDLE, "trace": trace}
        try:
            meta = await asyncio.to_thread(generate_word_document, draft, settings.output_dir)
        except (DocumentToolError, DocumentGenerationError, OSError, ValueError) as exc:
            return _fail(trace, DocumentToolError(f"The Word document could not be generated: {exc}"))
        text = f"Your Word document is ready: {meta['filename']}. Use the download link to save it."
        return {"final_document": meta, "status": st.COMPLETED, "response": text,
                "messages": [AIMessage(content=text)], "trace": trace}

    # Wiring -----------------------------------------------------------------
    def after_understand(state: AgentState) -> str:
        if state.get("status") == st.ERROR:
            return END
        intent = state.get("intent")
        if intent == "finalize":
            return "finalize"
        if intent == "question":
            return END
        return "plan"

    builder = StateGraph(AgentState)
    builder.add_node("understand", understand)
    builder.add_node("plan", plan)
    builder.add_node("execute", execute)
    builder.add_node("review", review)
    builder.add_node("route", route)
    builder.add_node("finalize", finalize)

    builder.add_edge(START, "understand")
    builder.add_conditional_edges("understand", after_understand, ["plan", "finalize", END])
    builder.add_conditional_edges("plan", _after("execute"), ["execute", END])
    builder.add_conditional_edges("execute", _after("review"), ["review", END])
    builder.add_edge("review", "route")
    builder.add_conditional_edges("route", after_route, ["execute", END])
    builder.add_edge("finalize", END)
    return builder.compile(checkpointer=checkpointer)
