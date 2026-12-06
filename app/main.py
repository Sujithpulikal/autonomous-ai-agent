"""FastAPI application entry point:  uvicorn app.main:app --reload"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.llm import LLMService
from app.memory import open_checkpointer
from app.routers import agent, documents, pages
from app.services.agent_service import AgentService

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")
APP_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    settings.output_dir.mkdir(parents=True, exist_ok=True)
    if not settings.groq_configured:
        log.warning("GROQ_API_KEY is not set - /agent will return a configuration error until it is.")
    if not settings.gemini_configured:
        log.info("GEMINI_API_KEY is not set - running Groq-only (no fallback).")
    async with open_checkpointer(settings.db_path) as checkpointer:  # connection closed on shutdown
        app.state.settings = settings
        app.state.agent_service = AgentService(settings, LLMService(settings), checkpointer)
        yield


app = FastAPI(title="Autonomous Document Agent", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
app.include_router(pages.router)
app.include_router(agent.router)
app.include_router(documents.router)


@app.get("/health")
async def health() -> dict[str, object]:
    settings = get_settings()
    return {
        "status": "ok",
        "primary_provider": "groq",
        "groq_configured": settings.groq_configured,
        "gemini_fallback_configured": settings.gemini_configured,
    }
