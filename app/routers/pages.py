from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.auth import BROWSER_COOKIE, TOKEN_LIFETIME, is_local_browser_request, issue_token

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))


@router.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    response = templates.TemplateResponse(request, "index.html", {"app_name": "Document Agent"})
    response.headers["Cache-Control"] = "no-store"
    if is_local_browser_request(request):
        try:
            token = issue_token()
        except ValueError as exc:
            raise HTTPException(status_code=503, detail="API authentication is not configured.") from exc
        response.set_cookie(
            BROWSER_COOKIE,
            token,
            max_age=int(TOKEN_LIFETIME.total_seconds()),
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="strict",
        )
    return response
