from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from app.auth import require_token
from app.memory import is_valid_session_id
from app.schemas import AgentRequest, AgentResponse, SessionResponse
from app.services.agent_service import AgentService, ServiceConfigError

router = APIRouter(tags=["agent"], dependencies=[Depends(require_token)])


async def get_service(request: Request) -> AgentService:
    return request.app.state.agent_service


@router.post("/agent", response_model=AgentResponse)
async def run_agent(payload: AgentRequest, service: AgentService = Depends(get_service)) -> AgentResponse:
    try:
        return await service.handle(payload)
    except ServiceConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# @router.get("/agent/session/{session_id}", response_model=SessionResponse)
# async def get_session(session_id: str, service: AgentService = Depends(get_service)) -> SessionResponse:
#     if not is_valid_session_id(session_id):
#         raise HTTPException(status_code=400, detail="Invalid session id.")
#     session = await service.get_session(session_id)
#     if session is None:
#         raise HTTPException(status_code=404, detail="Session not found.")
#     return session
