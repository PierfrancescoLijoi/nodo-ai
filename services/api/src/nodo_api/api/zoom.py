from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import NAMESPACE_URL, uuid5

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel

from nodo_api.api.v1.routes import PrincipalDep
from nodo_api.connectors.vtt import parse_vtt
from nodo_api.domain.models import Locale, TranscriptSegment

router = APIRouter(prefix="/v1/connectors/zoom", tags=["connectors"])


class ZoomImportInput(BaseModel):
    provider_id: str
    acknowledged: bool
    locale: Locale = Locale.EN
    retention_days: int = 30


def _zoom(request: Request):
    connector = request.app.state.container.zoom
    if not connector.configured:
        raise HTTPException(status_code=501, detail="Zoom connector is not configured")
    return connector


def _provider_error(error: Exception) -> HTTPException:
    if isinstance(error, ValueError):
        return HTTPException(status_code=400, detail=str(error))
    if isinstance(error, httpx.HTTPStatusError):
        return HTTPException(status_code=502, detail="Zoom API request failed")
    return HTTPException(status_code=503, detail="Zoom is unavailable")


@router.post("/authorize")
def authorize(actor: PrincipalDep, request: Request) -> dict[str, str]:
    try:
        authorization = _zoom(request).begin_authorization(actor.workspace_id, actor.user_id)
    except Exception as error:
        raise _provider_error(error) from error
    return {"authorization_url": authorization.url}


@router.get("/callback")
def callback(code: Annotated[str, Query(min_length=1)], state: str, request: Request):
    try:
        result = _zoom(request).complete_pending_authorization(code, state)
    except Exception as error:
        raise _provider_error(error) from error
    return {"connected": result.connected, "scope": result.scope}


@router.get("/status")
def connection_status(actor: PrincipalDep, request: Request):
    connector = request.app.state.container.zoom
    result = connector.status(actor.workspace_id, actor.user_id)
    return {
        "configured": connector.configured,
        "connected": result.connected,
        "scope": result.scope,
    }


@router.get("/recordings")
def recordings(
    actor: PrincipalDep,
    request: Request,
    from_date: Annotated[datetime | None, Query(alias="from")] = None,
    to_date: Annotated[datetime | None, Query(alias="to")] = None,
):
    end = to_date or datetime.now(UTC)
    start = from_date or end - timedelta(days=30)
    try:
        items = _zoom(request).list_recordings(actor.workspace_id, actor.user_id, start, end)
    except Exception as error:
        raise _provider_error(error) from error
    return {"items": items}


@router.post("/recordings/import")
def import_recording(payload: ZoomImportInput, actor: PrincipalDep, request: Request):
    if not payload.acknowledged or payload.retention_days not in (7, 30, 90):
        raise HTTPException(
            status_code=422, detail="Consent and a supported retention are required"
        )
    try:
        connector = _zoom(request)
        recording = connector.get_recording(actor.workspace_id, actor.user_id, payload.provider_id)
        transcript = next(
            (item for item in recording.files if item.file_type.upper() == "TRANSCRIPT"), None
        )
        if transcript is None:
            raise ValueError("This Zoom recording has no transcript")
        cues = parse_vtt(
            connector.download_file(actor.workspace_id, actor.user_id, transcript.download_url)
        )
        speakers: dict[str, str] = {}
        segments = []
        for index, cue in enumerate(cues, start=1):
            speaker_id = speakers.setdefault(cue.speaker, f"S{len(speakers) + 1}")
            segments.append(
                TranscriptSegment(
                    id=str(uuid5(NAMESPACE_URL, f"zoom:{recording.provider_id}:{index}")),
                    meeting_id="pending",
                    speaker_id=speaker_id,
                    start_ms=cue.start_ms,
                    end_ms=cue.end_ms,
                    text=cue.text,
                    confidence=1.0,
                    version=1,
                    locale=payload.locale,
                )
            )
        start = (
            datetime.fromisoformat(recording.start_time.replace("Z", "+00:00"))
            if recording.start_time
            else datetime.now(UTC)
        )
        meeting = request.app.state.container.meeting_service.import_transcript(
            actor.workspace_id,
            actor.user_id,
            f"zoom:{recording.provider_id}",
            {
                "notice_version": "2026-10-v1",
                "locale": payload.locale.value,
                "retention_policy_id": f"retention-{payload.retention_days}d",
                "acknowledged": True,
            },
            recording.title,
            start,
            recording.duration_minutes * 60_000,
            tuple(segments),
        )
    except Exception as error:
        raise _provider_error(error) from error
    return {"meeting_id": meeting.id, "created": True}


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def disconnect(actor: PrincipalDep, request: Request) -> Response:
    request.app.state.container.zoom.disconnect(actor.workspace_id, actor.user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
