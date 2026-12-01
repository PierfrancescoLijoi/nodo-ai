from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
from fastapi.testclient import TestClient

from nodo_api.config import Settings
from nodo_api.connectors.zoom import ZoomConnector, ZoomRecording, ZoomRecordingFile
from nodo_api.main import create_app

TOKEN = "dev-token-long-enough"


def _settings() -> Settings:
    return Settings(
        environment="test",
        auth_mode="dev",
        backend="memory",
        dev_token=TOKEN,
        zoom_client_id="client-id",
        zoom_client_secret="client-secret",
        zoom_redirect_uri="http://localhost:8765/v1/connectors/zoom/callback",
    )


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_authorization_callback_refresh_and_recording_pagination() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/oauth/token":
            form = dict(httpx.QueryParams(request.content.decode()))
            if form["grant_type"] == "authorization_code":
                return httpx.Response(
                    200,
                    json={
                        "access_token": "expired-access",
                        "refresh_token": "refresh-1",
                        "expires_in": 0,
                        "scope": "recording:read",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "access_token": "fresh-access",
                    "refresh_token": "refresh-2",
                    "expires_in": 3600,
                    "scope": "recording:read",
                },
            )
        token = request.url.params.get("next_page_token")
        if token:
            return httpx.Response(
                200,
                json={"meetings": [{"uuid": "m2", "topic": "Second", "recording_files": []}]},
            )
        return httpx.Response(
            200,
            json={
                "next_page_token": "page-2",
                "meetings": [
                    {
                        "uuid": "m1",
                        "id": 123,
                        "topic": "Planning",
                        "start_time": "2026-11-30T09:00:00Z",
                        "duration": 45,
                        "recording_files": [
                            {
                                "id": "f1",
                                "file_type": "TRANSCRIPT",
                                "file_extension": "VTT",
                                "download_url": "https://zoom.example/transcript",
                                "recording_start": "2026-11-30T09:00:00Z",
                                "recording_end": "2026-11-30T09:45:00Z",
                            }
                        ],
                    }
                ],
            },
        )

    def clock() -> datetime:
        return datetime(2026, 12, 1, tzinfo=UTC)

    zoom = ZoomConnector(_settings(), http=_client(handler), clock=clock)
    authorization = zoom.begin_authorization("workspace", "user")
    assert authorization.url.startswith("https://zoom.us/oauth/authorize?")
    assert "client_id=client-id" in authorization.url

    zoom.complete_authorization("workspace", "user", "code-1", authorization.state)
    assert zoom.status("workspace", "user").connected is True

    recordings = zoom.list_recordings(
        "workspace", "user", datetime(2026, 11, 1, tzinfo=UTC), clock()
    )
    assert [meeting.provider_id for meeting in recordings] == ["m1", "m2"]
    assert recordings[0].files[0].file_type == "TRANSCRIPT"
    assert any(request.headers.get("Authorization") == "Bearer fresh-access" for request in calls)

    zoom.disconnect("workspace", "user")
    assert zoom.status("workspace", "user").connected is False


def test_state_is_bound_to_the_user_and_single_use() -> None:
    zoom = ZoomConnector(_settings(), http=_client(lambda _: httpx.Response(500)))
    authorization = zoom.begin_authorization("workspace", "user")

    try:
        zoom.complete_authorization("workspace", "other", "code", authorization.state)
    except ValueError as error:
        assert str(error) == "Invalid or expired Zoom OAuth state"
    else:
        raise AssertionError("state accepted for another user")


def test_zoom_routes_connect_and_disconnect() -> None:
    app = create_app(_settings())
    with TestClient(app) as client:
        response = client.post(
            "/v1/connectors/zoom/authorize", headers={"Authorization": f"Bearer {TOKEN}"}
        )
        assert response.status_code == 200
        assert response.json()["authorization_url"].startswith("https://zoom.us/oauth/authorize?")

        status = client.get(
            "/v1/connectors/zoom/status", headers={"Authorization": f"Bearer {TOKEN}"}
        )
        assert status.json() == {"configured": True, "connected": False, "scope": ""}

        disconnected = client.delete(
            "/v1/connectors/zoom", headers={"Authorization": f"Bearer {TOKEN}"}
        )
        assert disconnected.status_code == 204


def test_expired_oauth_state_is_rejected() -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    current = [now]
    zoom = ZoomConnector(
        _settings(), http=_client(lambda _: httpx.Response(500)), clock=lambda: current[0]
    )
    authorization = zoom.begin_authorization("workspace", "user")
    current[0] = now + timedelta(minutes=11)

    try:
        zoom.complete_authorization("workspace", "user", "code", authorization.state)
    except ValueError as error:
        assert str(error) == "Invalid or expired Zoom OAuth state"
    else:
        raise AssertionError("expired state accepted")


def test_import_zoom_transcript_creates_searchable_meeting() -> None:
    class FakeZoom:
        configured = True

        def get_recording(self, workspace_id: str, user_id: str, meeting_id: str):
            assert (workspace_id, user_id, meeting_id) == ("dev-workspace", "dev-user", "zoom-1")
            return ZoomRecording(
                provider_id="zoom-1",
                meeting_id="123",
                title="Imported planning",
                start_time="2026-11-30T09:00:00Z",
                duration_minutes=12,
                files=(
                    ZoomRecordingFile(
                        "transcript-1", "TRANSCRIPT", "VTT", "https://example.zoom.us/file"
                    ),
                ),
            )

        def download_file(self, workspace_id: str, user_id: str, url: str) -> bytes:
            return b"WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nAlice: Ship on Friday.\n"

        def close(self) -> None:
            pass

    app = create_app(_settings())
    app.state.container.zoom = FakeZoom()
    with TestClient(app) as client:
        response = client.post(
            "/v1/connectors/zoom/recordings/import",
            headers={"Authorization": f"Bearer {TOKEN}"},
            json={
                "provider_id": "zoom-1",
                "acknowledged": True,
                "locale": "en",
                "retention_days": 30,
            },
        )
        assert response.status_code == 200
        meeting_id = response.json()["meeting_id"]
        detail = client.get(
            f"/v1/meetings/{meeting_id}", headers={"Authorization": f"Bearer {TOKEN}"}
        )
        transcript = client.get(
            f"/v1/meetings/{meeting_id}/transcript",
            headers={"Authorization": f"Bearer {TOKEN}"},
        )

    assert detail.json()["title"] == "Imported planning"
    assert detail.json()["state"] == "ready"
    assert transcript.json()["items"][0]["text"] == "Ship on Friday."


def test_local_tokens_are_encrypted_and_survive_restart(tmp_path) -> None:
    settings = Settings(
        environment="test",
        auth_mode="local",
        backend="local",
        local_token="local-token-that-is-at-least-32-characters",
        local_data_dir=tmp_path,
        attestation_hmac_key="attestation-key-that-is-at-least-32-characters",
        zoom_client_id="client-id",
        zoom_client_secret="client-secret",
        zoom_redirect_uri="http://127.0.0.1:8765/v1/connectors/zoom/callback",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "access_token": "secret-access-token",
                "refresh_token": "secret-refresh-token",
                "expires_in": 3600,
                "scope": "recording:read",
            },
        )

    first = ZoomConnector(settings, http=_client(handler))
    authorization = first.begin_authorization("local", "local-user")
    first.complete_authorization("local", "local-user", "code", authorization.state)

    stored = (tmp_path / "zoom-credentials.enc").read_bytes()
    assert b"secret-access-token" not in stored
    second = ZoomConnector(settings, http=_client(handler))
    assert second.status("local", "local-user").connected is True
