"""Public session log endpoints."""
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response

from backend.api.schemas import Limit, LogDetail, LogPage, Offset
from backend.events.logging_agent import delete_log, list_logs, read_log


router = APIRouter(prefix="/api/logs", tags=["logs"])


@router.get("", response_model=LogPage)
def index(request: Request, limit: Limit = 20, offset: Offset = 0):
    return list_logs(request.app.state.settings.database_path, limit, offset)


@router.get("/{session_id}", response_model=LogDetail)
def detail(session_id: UUID, request: Request):
    events = read_log(request.app.state.settings.database_path, str(session_id))
    if not events:
        raise HTTPException(404, "LOG_NOT_FOUND")
    return {"session_id": str(session_id), "events": events}


@router.delete("/{session_id}", status_code=204)
def delete(session_id: UUID, request: Request):
    if not delete_log(request.app.state.settings.database_path, str(session_id)):
        raise HTTPException(404, "LOG_NOT_FOUND")
    return Response(status_code=204)
