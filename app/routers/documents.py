from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.tools.document_generator import DOCX_MIME, DocumentGenerationError, resolve_output_path

router = APIRouter(tags=["documents"])


@router.get("/documents/{filename}")
async def download_document(filename: str, request: Request) -> FileResponse:
    output_dir = request.app.state.settings.output_dir
    try:
        path = resolve_output_path(output_dir, filename)
    except DocumentGenerationError as exc:
        raise HTTPException(status_code=400, detail="Invalid document name.") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Document not found.")
    return FileResponse(path, media_type=DOCX_MIME, filename=path.name)
