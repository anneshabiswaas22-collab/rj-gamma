"""Comprehensive positive & negative pytest suite for R30-F29 (R02 Multilingual TTS & R10 Voice Command Mode)."""

from __future__ import annotations

import asyncio
import hashlib
import time

import pytest
from api.v2.r30_batch6.r30_f29_router import API_V2_R30_F29_ROUTER
from api.v2.rj_gamma_auth import issue_signed_bearer_token
from core.r30_batch6.r30_f29_voice_tts import (
    EVENT_TYPE,
    F29_CIRCUIT_BREAKER,
    F29_RATE_LIMITER,
    SCHEMA_VERSION,
    TTFA_SLA_MS,
    parse_voice_command,
    synthesize_deterministic_wav,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.sql.r30_f29_voice_tts import (
    RjGammaAudioChunksF29,
    RjGammaAudioMediaSessionsF29,
)
from services.database import get_async_session
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel, select

BASE_URL = "/api/v2/rj_gamma/r02-multilingual-tts-r10-voice-command-mode"


@pytest.fixture()
def f29_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("RJ_GAMMA_VOICE_SIGNING_SECRET", "test-f29-voice-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_SIGNING_SECRET", "test-f29-signing-secret-0123456789abcdef")
    monkeypatch.setenv("RJ_GAMMA_AUTH_SECRET", "test-f29-auth-secret-0123456789abcdef")
    F29_RATE_LIMITER.reset()
    F29_CIRCUIT_BREAKER.reset()

    db_path = tmp_path / "f29_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(_init_db())
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = FastAPI()
    app.include_router(API_V2_R30_F29_ROUTER, prefix="/api/v2")

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    with TestClient(app) as client:
        yield client, session_maker
    asyncio.run(engine.dispose())


def _auth_headers(tenant_id: str, role: str = "editor", idem: str | None = None) -> dict[str, str]:
    token = issue_signed_bearer_token(
        actor_id=f"usr_{tenant_id}_{role}",
        tenant_id=tenant_id,
        roles=[role],
    )
    headers = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return headers


def test_f29_deterministic_wav_synthesizer_and_ttfa_sla() -> None:
    first = synthesize_deterministic_wav(
        script_text="Quarterly executive summary ready for review.",
        locale="en-US",
        voice_id="aria-neural",
        vad_threshold=0.05,
    )
    second = synthesize_deterministic_wav(
        script_text="Quarterly executive summary ready for review.",
        locale="en-US",
        voice_id="aria-neural",
        vad_threshold=0.05,
    )
    assert first["wav_bytes"] == second["wav_bytes"]
    assert first["audio_sha256"] == second["audio_sha256"]
    assert first["wav_bytes"][:4] == b"RIFF"
    assert first["wav_bytes"][8:12] == b"WAVE"
    assert first["ttfa_ms"] < TTFA_SLA_MS
    assert first["ttfa_sla_ok"] is True
    assert any(c["vad_speech_detected"] for c in first["chunks"])


def test_f29_voice_command_intent_parser() -> None:
    assert parse_voice_command("Please go to the next slide")["intent"] == "next_slide"
    assert parse_voice_command("previous slide please")["intent"] == "prev_slide"
    assert parse_voice_command("Can you summarize this deck?")["intent"] == "summarize"
    assert parse_voice_command("export pdf now")["intent"] == "export_pdf"

    translated = parse_voice_command("translate this deck to japanese", locale="en-US")
    assert translated["intent"] == "translate"
    assert translated["parameters"]["target_locale"] == "ja-JP"

    unknown = parse_voice_command("tell me a random joke")
    assert unknown["intent"] == "unknown"
    assert unknown["recognized"] is False


def test_f29_auth_rbac_validation_and_missing_idempotency(f29_env) -> None:
    client, _ = f29_env

    unauth = client.post(BASE_URL, json={"locale": "en-US", "script_text": "No auth"})
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"

    viewer = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="viewer", idem="i-viewer"),
        json={"locale": "en-US", "script_text": "Viewer denied"},
    )
    assert viewer.status_code == 403
    assert viewer.headers.get("cache-control") == "no-store"

    missing_idem = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor"),
        json={"locale": "en-US", "script_text": "Missing idem"},
    )
    assert missing_idem.status_code == 400
    assert missing_idem.headers.get("cache-control") == "no-store"

    bad_locale = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="i-bad-loc"),
        json={"locale": "zz-ZZ", "script_text": "Bad locale"},
    )
    assert bad_locale.status_code == 422
    assert bad_locale.headers.get("cache-control") == "no-store"

    extra_field = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-a", role="editor", idem="i-extra"),
        json={"locale": "en-US", "script_text": "Hello", "unexpected": True},
    )
    assert extra_field.status_code == 422
    assert extra_field.headers.get("cache-control") == "no-store"


def test_f29_full_lifecycle_idor_audio_command_sse_cascade_delete_and_rate_limit(f29_env) -> None:
    client, session_maker = f29_env
    payload = {
        "locale": "hi-IN",
        "voice_id": "ananya-neural",
        "script_text": "Namaste team welcome to the quarterly product briefing.",
        "vad_threshold": 0.05,
    }
    headers = _auth_headers("tenant-a", role="editor", idem="idem-f29-001")

    created = client.post(BASE_URL, headers=headers, json=payload)
    assert created.status_code == 201
    assert created.headers.get("cache-control") == "no-store"
    assert created.headers.get("x-idempotent-replayed") == "false"
    body = created.json()
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["checksum_valid"] is True
    assert body["ttfa_sla_ok"] is True
    assert body["chunk_count"] >= 2
    session_id = body["session_id"]

    replay = client.post(BASE_URL, headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.headers.get("x-idempotent-replayed") == "true"
    assert replay.headers.get("cache-control") == "no-store"

    idem_conflict = client.post(
        BASE_URL,
        headers=headers,
        json={**payload, "script_text": "Different payload"},
    )
    assert idem_conflict.status_code == 409
    assert idem_conflict.headers.get("cache-control") == "no-store"

    listed = client.get(BASE_URL, headers=_auth_headers("tenant-a", role="viewer"))
    assert listed.status_code == 200
    assert listed.headers.get("cache-control") == "no-store"
    assert listed.json()["count"] == 1

    # Cross-tenant IDOR protection
    idor_get = client.get(
        f"{BASE_URL}/{session_id}",
        headers=_auth_headers("tenant-b", role="viewer"),
    )
    assert idor_get.status_code == 404
    assert idor_get.headers.get("cache-control") == "no-store"

    idor_audio = client.get(
        f"{BASE_URL}/{session_id}/audio",
        headers=_auth_headers("tenant-b", role="viewer"),
    )
    assert idor_audio.status_code == 404

    # Real RIFF/WAVE binary audio download & SHA-256 verification
    audio_resp = client.get(
        f"{BASE_URL}/{session_id}/audio",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert audio_resp.status_code == 200
    assert audio_resp.headers.get("cache-control") == "no-store"
    assert audio_resp.headers.get("content-type", "").startswith("audio/wav")
    assert audio_resp.content[:4] == b"RIFF"
    assert audio_resp.content[8:12] == b"WAVE"
    expected_sha = hashlib.sha256(audio_resp.content).hexdigest()
    assert audio_resp.headers.get("x-artifact-sha256") == expected_sha
    assert body["audio_sha256"] == expected_sha

    # Optimistic locking conflict & valid PATCH
    stale_patch = client.patch(
        f"{BASE_URL}/{session_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": 99, "locale": "es-ES"},
    )
    assert stale_patch.status_code == 409
    assert stale_patch.headers.get("cache-control") == "no-store"

    patched = client.patch(
        f"{BASE_URL}/{session_id}",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"expected_version": body["version"], "locale": "es-ES"},
    )
    assert patched.status_code == 200
    assert patched.headers.get("cache-control") == "no-store"
    p_body = patched.json()
    assert p_body["locale"] == "es-ES"
    assert p_body["version"] == body["version"] + 1
    assert p_body["checksum_valid"] is True

    # Voice command execution
    cmd_resp = client.post(
        f"{BASE_URL}/{session_id}/voice-command",
        headers=_auth_headers("tenant-a", role="editor"),
        json={"transcript": "export pdf please"},
    )
    assert cmd_resp.status_code == 200
    assert cmd_resp.headers.get("cache-control") == "no-store"
    cmd_body = cmd_resp.json()
    assert cmd_body["status"] == "ACTIVE"
    assert cmd_body["command"]["intent"] == "export_pdf"
    assert cmd_body["command"]["recognized"] is True

    # SSE CloudEvents 1.0 stream
    sse = client.get(
        f"{BASE_URL}/{session_id}/stream",
        headers=_auth_headers("tenant-a", role="viewer"),
    )
    assert sse.status_code == 200
    assert sse.headers.get("cache-control") == "no-store"
    assert EVENT_TYPE in sse.text

    # RBAC delete check & cascading delete verification
    forbidden_del = client.delete(
        f"{BASE_URL}/{session_id}",
        headers=_auth_headers("tenant-a", role="editor"),
    )
    assert forbidden_del.status_code == 403
    assert forbidden_del.headers.get("cache-control") == "no-store"

    deleted = client.delete(
        f"{BASE_URL}/{session_id}",
        headers=_auth_headers("tenant-a", role="admin"),
    )
    assert deleted.status_code == 200
    assert deleted.headers.get("cache-control") == "no-store"
    assert deleted.json()["status"] == "DELETED"
    assert deleted.json()["deleted_chunks"] >= 2

    async def _verify_cascaded() -> tuple[int, int]:
        async with session_maker() as db:
            sessions_left = (
                (
                    await db.execute(
                        select(RjGammaAudioMediaSessionsF29).where(
                            RjGammaAudioMediaSessionsF29.id == session_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            chunks_left = (
                (
                    await db.execute(
                        select(RjGammaAudioChunksF29).where(
                            RjGammaAudioChunksF29.session_id == session_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            return len(sessions_left), len(chunks_left)

    assert asyncio.run(_verify_cascaded()) == (0, 0)

    # Rate limiting 429
    F29_RATE_LIMITER._buckets["tenant-rl"] = (0.0, time.monotonic())
    rl = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-rl", role="editor", idem="idem-rl"),
        json=payload,
    )
    assert rl.status_code == 429
    assert rl.headers.get("cache-control") == "no-store"
    assert "retry-after" in {k.lower() for k in rl.headers}

    # Circuit breaker open 503
    for _ in range(5):
        F29_CIRCUIT_BREAKER.record_failure("tenant-cb")
    cb = client.post(
        BASE_URL,
        headers=_auth_headers("tenant-cb", role="editor", idem="idem-cb"),
        json=payload,
    )
    assert cb.status_code == 503
    assert cb.headers.get("cache-control") == "no-store"
