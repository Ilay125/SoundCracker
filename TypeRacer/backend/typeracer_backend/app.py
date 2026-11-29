"""FastAPI application: public config, invite check, round upload, static frontend.

Run with:  python -m typeracer_backend serve
"""

from __future__ import annotations

import json
import mimetypes
import tempfile
from typing import Any, Dict, List, Optional, Tuple

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from . import SCHEMA_VERSION, __version__
from .auth import LOCKOUT_SECONDS, FailureLimiter, InviteAuth
from .config import Settings, load_settings
from .logging_setup import audit, log, setup_logging
from .models import UUID_PATTERN, Events, Metadata
from .nicknames import NicknameError, NicknameStore
from .storage import RoundConflict, RoundRejected, Storage

import re

_UUID_RE = re.compile(UUID_PATTERN)
MAX_METADATA_BYTES = 4 * 1024 * 1024
MAX_EVENTS_BYTES = 16 * 1024 * 1024
INVITE_HEADER = "x-invite-code"

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "media-src 'self' blob:; connect-src 'self'; worker-src 'self' blob:; "
       "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


def _error(status: int, code: str, message: str, problems: Optional[List[str]] = None) -> JSONResponse:
    body: Dict[str, Any] = {"error": code, "message": message}
    if problems:
        body["problems"] = problems[:50]
    return JSONResponse(body, status_code=status)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite number ({name}) is not valid JSON")


def _parse_json(data: bytes) -> Any:
    return json.loads(data.decode("utf-8"), parse_constant=_reject_constant)


def _validation_problems(exc: ValidationError, prefix: str) -> List[str]:
    out = []
    for err in exc.errors()[:30]:
        loc = ".".join(str(p) for p in err.get("loc", ()))
        out.append(f"{prefix}.{loc}: {err.get('msg')}")
    return out


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or load_settings()
    storage = Storage(settings.data_dir)
    setup_logging(storage.logs_dir)
    removed = storage.cleanup_incoming()

    # Large multipart parts are spooled to temporary files. Keep those inside
    # the data directory instead of the system temp folder.
    tempfile.tempdir = str(storage.spool_dir)

    # Windows takes MIME types from the registry, which is often wrong for .js;
    # browsers refuse ES modules served with the wrong type.
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("text/css", ".css")
    mimetypes.add_type("application/json", ".json")

    auth = InviteAuth(settings.invites, settings.config_path)
    limiter = FailureLimiter()
    nicknames = NicknameStore(storage.data_dir)

    app = FastAPI(title="TypeRacer dataset collection", version=__version__,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.storage = storage
    app.state.nicknames = nicknames

    if settings.dev_cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.dev_cors_origins,
                           allow_methods=["GET", "POST", "PUT"],
                           allow_headers=["X-Invite-Code", "Content-Type"])

    log.info("backend %s starting; data_dir=%s frontend=%s invites=%d staging_removed=%d",
             __version__, storage.data_dir,
             settings.frontend_dir if settings.serve_frontend else "(not served)",
             len(settings.invites), removed)
    if settings.consent_has_placeholders:
        log.warning("consent text still contains REPLACE placeholders; edit %s",
                    settings.config_path or "the [consent] section of the config")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "no-referrer")
        h.setdefault("Permissions-Policy", "microphone=(self), camera=(), geolocation=()")
        if request.url.path.startswith("/api/"):
            h["Cache-Control"] = "no-store"
        else:
            h.setdefault("Content-Security-Policy", CSP)
            # always revalidate so participants never run a stale frontend
            h["Cache-Control"] = "no-cache"
        return response

    def client_key(request: Request) -> str:
        if settings.trust_proxy_headers:
            fwd = request.headers.get("x-forwarded-for")
            if fwd:
                return fwd.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def check_invite(request: Request) -> Tuple[Optional[str], Optional[JSONResponse]]:
        who = client_key(request)
        if limiter.blocked(who):
            return None, _error(429, "too_many_attempts",
                                f"Too many wrong invite codes. Wait {int(LOCKOUT_SECONDS)} seconds "
                                "and try again.")
        label = auth.check(request.headers.get(INVITE_HEADER))
        if label is None:
            limiter.record_failure(who)
            return None, _error(401, "invalid_invite", "The invite code is missing or not valid.")
        return label, None

    # ---------------------------------------------------------------- API --

    @app.get("/api/health")
    async def health() -> Dict[str, Any]:
        return {
            "status": "ok",
            "service": "typeracer-backend",
            "version": __version__,
            "schema_version": SCHEMA_VERSION,
            "storage_writable": storage.writable(),
        }

    @app.get("/api/config")
    async def public_config() -> Dict[str, Any]:
        """Public, non-secret settings the page needs before consent."""
        return {
            "app_version": __version__,
            "schema_version": SCHEMA_VERSION,
            "consent": settings.consent,
            "consent_has_placeholders": settings.consent_has_placeholders,
            "limits": {
                "max_upload_bytes": settings.max_upload_bytes,
                "max_round_seconds": settings.max_round_seconds,
            },
        }

    @app.post("/api/invite/verify")
    async def verify_invite(request: Request) -> JSONResponse:
        _label, err = check_invite(request)
        if err is not None:
            return err
        return JSONResponse({"ok": True})

    @app.put("/api/rounds/{round_id}")
    async def upload_round(round_id: str, request: Request) -> JSONResponse:
        label, err = check_invite(request)
        if err is not None:
            audit("upload_refused", round_id=round_id[:36], reason="invite")
            return err
        if not _UUID_RE.match(round_id):
            return _error(400, "bad_round_id", "The round id is not a valid UUID.")

        length = request.headers.get("content-length")
        if length is None or not length.isdigit():
            return _error(411, "length_required", "Content-Length is required.")
        if int(length) > settings.max_upload_bytes:
            audit("upload_refused", round_id=round_id, reason="too_large", bytes=int(length))
            return _error(413, "too_large",
                          f"The round is larger than {settings.max_upload_bytes // (1024 * 1024)} MB.")

        nickname_raw = None
        try:
            form_cm = request.form(max_files=3, max_fields=3)
            async with form_cm as form:
                parts = {name: form.get(name) for name in ("metadata", "events", "audio")}
                missing = [n for n, p in parts.items() if not isinstance(p, UploadFile)]
                if missing:
                    return _error(400, "missing_parts",
                                  "The upload must contain file parts named metadata, events and audio.",
                                  [f"missing or not a file: {n}" for n in missing])
                meta_part, events_part, audio_part = parts["metadata"], parts["events"], parts["audio"]
                # Optional plain-text field. It is a lookup aid for deletion requests and is
                # stored apart from the round (see nicknames.py), never inside it.
                nickname_raw = form.get("nickname")
                if (meta_part.size or 0) > MAX_METADATA_BYTES or (events_part.size or 0) > MAX_EVENTS_BYTES:
                    return _error(413, "too_large", "The metadata or event log is unreasonably large.")
                metadata_bytes = await meta_part.read()
                events_bytes = await events_part.read()

                problems: List[str] = []
                metadata = events = None
                try:
                    metadata = Metadata.model_validate(_parse_json(metadata_bytes))
                except ValidationError as exc:
                    problems += _validation_problems(exc, "metadata")
                except (ValueError, UnicodeDecodeError) as exc:
                    problems.append(f"metadata: not valid JSON ({exc})")
                try:
                    events = Events.model_validate(_parse_json(events_bytes))
                except ValidationError as exc:
                    problems += _validation_problems(exc, "events")
                except (ValueError, UnicodeDecodeError) as exc:
                    problems.append(f"events: not valid JSON ({exc})")
                if problems or metadata is None or events is None:
                    audit("upload_rejected", round_id=round_id, problems=problems[:10])
                    return _error(422, "validation_failed", "The round failed validation.", problems)

                try:
                    result = await run_in_threadpool(
                        storage.store_round, round_id=round_id, metadata=metadata, events=events,
                        metadata_bytes=metadata_bytes, events_bytes=events_bytes,
                        audio=audio_part.file, invite_label=label or "",
                        max_round_seconds=settings.max_round_seconds)
                except RoundRejected as exc:
                    audit("upload_rejected", round_id=round_id, problems=exc.problems[:10])
                    return _error(422, "validation_failed", "The round failed validation.", exc.problems)
                except RoundConflict as exc:
                    audit("upload_conflict", round_id=round_id)
                    return _error(409, "conflict", str(exc))
        except Exception as exc:  # malformed multipart, disk errors, ...
            if exc.__class__.__name__ == "MultiPartException":
                return _error(400, "bad_multipart", str(exc))
            log.exception("upload of round %s failed", round_id)
            audit("upload_error", round_id=round_id, error=exc.__class__.__name__)
            return _error(500, "storage_error", "The server could not store the round. Please retry.")

        m = result.manifest
        if isinstance(nickname_raw, str) and nickname_raw.strip():
            try:
                await run_in_threadpool(nicknames.record, m["participant_id"], nickname_raw)
                audit("nickname_recorded", participant_id=m["participant_id"])   # never the text itself
            except NicknameError:
                # An unusable nickname must not cost the participant their round.
                audit("nickname_ignored", participant_id=m["participant_id"])
            except OSError:
                log.exception("could not save the nickname file")
        audit("round_" + result.status, round_id=round_id, participant_id=m["participant_id"],
              session_id=m["session_id"], status=m["status"], passage_id=m["passage_id"],
              audio_bytes=m["files"]["audio.wav"]["bytes"], invite_label=m["invite_label"])
        log.info("round %s %s (participant %s, %d bytes audio)", round_id, result.status,
                 m["participant_id"], m["files"]["audio.wav"]["bytes"])
        return JSONResponse(
            {"status": result.status, "round_id": round_id,
             "received_at_utc": m["received_at_utc"],
             "files": {k: v["bytes"] for k, v in m["files"].items()}},
            status_code=201 if result.status == "stored" else 200)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def api_not_found(rest: str) -> JSONResponse:
        return _error(404, "not_found", "No such API endpoint.")

    # ----------------------------------------------------------- frontend --

    if settings.serve_frontend:
        if not settings.frontend_dir.is_dir():
            raise RuntimeError(f"frontend folder not found: {settings.frontend_dir}")
        app.mount("/", StaticFiles(directory=str(settings.frontend_dir), html=True), name="frontend")

    return app
