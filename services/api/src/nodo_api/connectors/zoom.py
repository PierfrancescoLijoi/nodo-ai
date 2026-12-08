from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from nodo_api.config import Settings

AUTHORIZE_URL = "https://zoom.us/oauth/authorize"
TOKEN_URL = "https://zoom.us/oauth/token"
API_URL = "https://api.zoom.us/v2"
STATE_TTL = timedelta(minutes=10)
TOKEN_SKEW = timedelta(seconds=30)


@dataclass(frozen=True, slots=True)
class ZoomAuthorization:
    url: str
    state: str


@dataclass(frozen=True, slots=True)
class ZoomStatus:
    connected: bool
    scope: str = ""


@dataclass(frozen=True, slots=True)
class ZoomRecordingFile:
    provider_id: str
    file_type: str
    file_extension: str
    download_url: str
    recording_start: str | None = None
    recording_end: str | None = None


@dataclass(frozen=True, slots=True)
class ZoomRecording:
    provider_id: str
    meeting_id: str
    title: str
    start_time: str | None
    duration_minutes: int
    files: tuple[ZoomRecordingFile, ...]


@dataclass(slots=True)
class _Token:
    access_token: str
    refresh_token: str
    expires_at: datetime
    scope: str


@dataclass(frozen=True, slots=True)
class _PendingState:
    workspace_id: str
    user_id: str
    expires_at: datetime


class ZoomConnector:
    """Small user-managed OAuth connector for Zoom cloud recordings.

    Secrets intentionally live only in process memory until the provider-neutral encrypted
    credential store from issue #91 exists. Access is isolated by workspace and user.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        http: httpx.Client | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._client_id = settings.zoom_client_id
        self._client_secret = (
            settings.zoom_client_secret.get_secret_value() if settings.zoom_client_secret else None
        )
        self._redirect_uri = settings.zoom_redirect_uri
        self._http = http or httpx.Client(timeout=20.0, follow_redirects=False)
        self._owns_http = http is None
        self._clock = clock or (lambda: datetime.now(UTC))
        self._states: dict[str, _PendingState] = {}
        self._tokens: dict[tuple[str, str], _Token] = {}
        self._lock = threading.RLock()
        self._store_path = (
            settings.local_data_dir / "zoom-credentials.enc"
            if settings.backend == "local" and settings.local_data_dir is not None
            else None
        )
        key_material = f"{self._client_secret or ''}:{settings.attestation_hmac_key}".encode()
        self._cipher = AESGCM(hashlib.sha256(key_material).digest())
        self._load_tokens()

    @property
    def configured(self) -> bool:
        return bool(self._client_id and self._client_secret and self._redirect_uri)

    def begin_authorization(self, workspace_id: str, user_id: str) -> ZoomAuthorization:
        self._require_configured()
        state = secrets.token_urlsafe(32)
        with self._lock:
            self._states[state] = _PendingState(workspace_id, user_id, self._clock() + STATE_TTL)
            self._discard_expired_states()
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self._client_id,
                "redirect_uri": self._redirect_uri,
                "state": state,
            }
        )
        return ZoomAuthorization(f"{AUTHORIZE_URL}?{query}", state)

    def complete_authorization(
        self, workspace_id: str, user_id: str, code: str, state: str
    ) -> ZoomStatus:
        with self._lock:
            pending = self._states.pop(state, None)
        if (
            pending is None
            or pending.expires_at <= self._clock()
            or pending.workspace_id != workspace_id
            or pending.user_id != user_id
        ):
            raise ValueError("Invalid or expired Zoom OAuth state")
        self._exchange_code(workspace_id, user_id, code)
        return self.status(workspace_id, user_id)

    def complete_pending_authorization(self, code: str, state: str) -> ZoomStatus:
        with self._lock:
            pending = self._states.get(state)
        if pending is None:
            raise ValueError("Invalid or expired Zoom OAuth state")
        return self.complete_authorization(pending.workspace_id, pending.user_id, code, state)

    def status(self, workspace_id: str, user_id: str) -> ZoomStatus:
        with self._lock:
            token = self._tokens.get((workspace_id, user_id))
            return ZoomStatus(token is not None, token.scope if token else "")

    def disconnect(self, workspace_id: str, user_id: str) -> None:
        with self._lock:
            self._tokens.pop((workspace_id, user_id), None)
            for state, pending in list(self._states.items()):
                if (pending.workspace_id, pending.user_id) == (workspace_id, user_id):
                    self._states.pop(state, None)
            self._persist_tokens()

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def list_recordings(
        self, workspace_id: str, user_id: str, from_date: datetime, to_date: datetime
    ) -> tuple[ZoomRecording, ...]:
        if from_date > to_date:
            raise ValueError("from_date must not be after to_date")
        token = self._access_token(workspace_id, user_id)
        meetings: list[ZoomRecording] = []
        next_page_token = ""
        while True:
            params = {
                "from": from_date.date().isoformat(),
                "to": to_date.date().isoformat(),
                "page_size": 300,
            }
            if next_page_token:
                params["next_page_token"] = next_page_token
            response = self._http.get(
                f"{API_URL}/users/me/recordings",
                params=params,
                headers={"Authorization": f"Bearer {token}"},
            )
            response.raise_for_status()
            payload = response.json()
            meetings.extend(self._map_recording(item) for item in payload.get("meetings", []))
            next_page_token = str(payload.get("next_page_token") or "")
            if not next_page_token:
                break
        return tuple(meetings)

    def get_recording(self, workspace_id: str, user_id: str, meeting_id: str) -> ZoomRecording:
        token = self._access_token(workspace_id, user_id)
        response = self._http.get(
            f"{API_URL}/meetings/{meeting_id}/recordings",
            headers={"Authorization": f"Bearer {token}"},
        )
        response.raise_for_status()
        return self._map_recording(response.json())

    def download_file(self, workspace_id: str, user_id: str, url: str) -> bytes:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not (host == "zoom.us" or host.endswith(".zoom.us")):
            raise ValueError("Zoom returned an invalid download URL")
        token = self._access_token(workspace_id, user_id)
        response = self._http.get(url, headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        return response.content

    def _exchange_code(self, workspace_id: str, user_id: str, code: str) -> None:
        response = self._http.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self._redirect_uri,
            },
            headers={"Authorization": self._basic_authorization()},
        )
        response.raise_for_status()
        self._save_token(workspace_id, user_id, response.json())

    def _access_token(self, workspace_id: str, user_id: str) -> str:
        key = (workspace_id, user_id)
        with self._lock:
            token = self._tokens.get(key)
        if token is None:
            raise ValueError("Zoom is not connected")
        if token.expires_at <= self._clock() + TOKEN_SKEW:
            response = self._http.post(
                TOKEN_URL,
                data={"grant_type": "refresh_token", "refresh_token": token.refresh_token},
                headers={"Authorization": self._basic_authorization()},
            )
            response.raise_for_status()
            token = self._save_token(workspace_id, user_id, response.json())
        return token.access_token

    def _save_token(self, workspace_id: str, user_id: str, payload: dict[str, Any]) -> _Token:
        token = _Token(
            access_token=str(payload["access_token"]),
            refresh_token=str(payload["refresh_token"]),
            expires_at=self._clock() + timedelta(seconds=int(payload.get("expires_in", 3600))),
            scope=str(payload.get("scope", "")),
        )
        with self._lock:
            self._tokens[(workspace_id, user_id)] = token
            self._persist_tokens()
        return token

    def _load_tokens(self) -> None:
        if self._store_path is None or not self._store_path.exists():
            return
        try:
            raw = self._cipher.decrypt(
                self._store_path.read_bytes()[:12], self._store_path.read_bytes()[12:], None
            )
            payload = json.loads(raw)
            for key, value in payload.items():
                workspace_id, user_id = key.split("\0", 1)
                self._tokens[(workspace_id, user_id)] = _Token(
                    value["access_token"],
                    value["refresh_token"],
                    datetime.fromisoformat(value["expires_at"]),
                    value.get("scope", ""),
                )
        except (OSError, ValueError, KeyError, json.JSONDecodeError, InvalidTag):
            # A rotated key or corrupt file must fail closed: reconnect instead of using bad tokens.
            self._tokens.clear()

    def _persist_tokens(self) -> None:
        if self._store_path is None:
            return
        payload = {
            f"{workspace_id}\0{user_id}": {
                "access_token": token.access_token,
                "refresh_token": token.refresh_token,
                "expires_at": token.expires_at.isoformat(),
                "scope": token.scope,
            }
            for (workspace_id, user_id), token in self._tokens.items()
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        nonce = os.urandom(12)
        encrypted = nonce + self._cipher.encrypt(nonce, encoded, None)
        self._store_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._store_path.with_suffix(".tmp")
        temporary.write_bytes(encrypted)
        temporary.replace(self._store_path)

    def _basic_authorization(self) -> str:
        credentials = f"{self._client_id}:{self._client_secret}".encode()
        return "Basic " + base64.b64encode(credentials).decode("ascii")

    def _require_configured(self) -> None:
        if not self.configured:
            raise ValueError("Zoom connector is not configured")

    def _discard_expired_states(self) -> None:
        now = self._clock()
        for state, pending in list(self._states.items()):
            if pending.expires_at <= now:
                self._states.pop(state, None)

    @staticmethod
    def _map_recording(item: dict[str, Any]) -> ZoomRecording:
        files = tuple(
            ZoomRecordingFile(
                provider_id=str(file.get("id", "")),
                file_type=str(file.get("file_type", "")),
                file_extension=str(file.get("file_extension", "")),
                download_url=str(file.get("download_url", "")),
                recording_start=file.get("recording_start"),
                recording_end=file.get("recording_end"),
            )
            for file in item.get("recording_files", [])
        )
        return ZoomRecording(
            provider_id=str(item.get("uuid", "")),
            meeting_id=str(item.get("id", "")),
            title=str(item.get("topic", "Untitled Zoom meeting")),
            start_time=item.get("start_time"),
            duration_minutes=int(item.get("duration", 0)),
            files=files,
        )
