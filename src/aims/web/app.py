"""FastAPI web application for A.I. Medical Scientist."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import mimetypes
import os
import shutil
import sys
import tempfile
import time
import unicodedata
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from starlette.background import BackgroundTask

from aims import __version__
from aims.chat import (
    answer_question,
    append_history,
    clear_history,
    load_history,
    validate_question,
)
from aims.config import DEFAULT_CATEGORIES, ReportOptions, Settings
from aims.llm.base import LLMError
from aims.models import ChatMessage, Mode, Report
from aims.pipeline import ProgressEvent, is_valid_slug, run_report, slugify
from aims.provider_settings import (
    active_provider_info,
    create_active_provider,
    effective_settings,
    list_provider_options,
    save_runtime_choice,
)
from aims.render import render_html, render_markdown, render_pdf
from aims.sections import all_section_keys, get_sections_for_mode

WEB_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"

MAX_CONCURRENT_JOBS = 2
JOB_TTL_SECONDS = 30 * 60
SSE_KEEPALIVE_SECONDS = 15.0

ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})
STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "DELETE"})

CSP_HEADER = (
    "default-src 'self'; "
    "img-src 'self' data: blob:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'; "
    "form-action 'self'"
)


def _strip_control_chars(value: str) -> str:
    return "".join(ch for ch in value if unicodedata.category(ch) != "Cc")


def _parse_host_port(value: str) -> tuple[str, int | None] | None:
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if cleaned.startswith("["):
        end = cleaned.find("]")
        if end == -1:
            return None
        host = cleaned[: end + 1]
        rest = cleaned[end + 1 :]
        if not rest:
            return host, None
        if not rest.startswith(":") or not rest[1:].isdigit():
            return None
        port = int(rest[1:])
        if not (1 <= port <= 65535):
            return None
        return host, port

    if ":" in cleaned:
        parts = cleaned.split(":")
        if len(parts) != 2 or not parts[0] or not parts[1].isdigit():
            return None
        port = int(parts[1])
        if not (1 <= port <= 65535):
            return None
        return parts[0], port

    return cleaned, None


def _is_allowed_local_host(host_header: str) -> bool:
    parsed = _parse_host_port(host_header)
    return parsed is not None and parsed[0] in ALLOWED_LOCAL_HOSTS


def _origin_matches_host(origin_header: str, host_header: str) -> bool:
    parsed_origin = urlsplit(origin_header.strip())
    if parsed_origin.scheme not in {"http", "https"} or not parsed_origin.netloc:
        return False
    if parsed_origin.username or parsed_origin.password:
        return False

    origin_hp = _parse_host_port(parsed_origin.netloc)
    host_hp = _parse_host_port(host_header)
    if origin_hp is None or host_hp is None:
        return False

    default_port = 443 if parsed_origin.scheme == "https" else 80
    origin_port = origin_hp[1] if origin_hp[1] is not None else default_port
    host_port = host_hp[1] if host_hp[1] is not None else default_port
    return origin_hp[0] == host_hp[0] and origin_port == host_port


class SetProviderRequest(BaseModel):
    """Payload for switching the active AI provider at runtime."""

    id: str = Field(..., min_length=1)
    model: str | None = Field(default=None)


class CreateReportRequest(BaseModel):
    """Payload for starting a background report generation job."""

    topic: str = Field(..., description="Biomedical topic (1-200 chars).")
    mode: Mode = Field(default=Mode.medical)
    sections: list[str] | None = Field(default=None)
    categories: list[str] | None = Field(default=None)
    use_llm: bool = Field(default=True)
    enrich: bool = Field(default=True)
    depth: Literal["standard", "deep"] = Field(default="standard")

    @field_validator("topic", mode="before")
    @classmethod
    def _clean_topic(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("Topic must be a string.")
        cleaned = _strip_control_chars(value).strip()
        if not cleaned:
            raise ValueError("Topic must not be empty.")
        if len(cleaned) > 200:
            raise ValueError("Topic must be at most 200 characters.")
        return cleaned


class ChatRequest(BaseModel):
    """Payload for asking a grounded question about a saved report."""

    question: str = Field(..., description="Question about the report (1-2000 chars).")

    @field_validator("question", mode="before")
    @classmethod
    def _clean_question(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("Question must be a string.")
        return validate_question(value)


@dataclass
class _ReportJob:
    """In-memory state for an async report generation job."""

    id: str
    topic: str
    mode: Mode
    started_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    state: str = "running"
    slug: str | None = None
    error: str | None = None
    events: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    finished: bool = False
    finished_monotonic: float | None = None
    condition: asyncio.Condition = field(default_factory=asyncio.Condition)
    task: asyncio.Task[None] | None = None

    async def publish(
        self,
        event_name: str,
        payload: dict[str, Any],
        *,
        final: bool = False,
    ) -> None:
        async with self.condition:
            self.events.append((event_name, payload))
            if final:
                self.finished = True
                self.finished_monotonic = time.monotonic()
            self.condition.notify_all()


def _normalize_event_payload(
    raw: dict[str, Any], *, default_type: str = "progress"
) -> dict[str, Any]:
    """Ensure every SSE event payload contains the full API v3 key set."""
    event_type = str(raw.get("type") or default_type)
    raw_data = raw.get("data")
    data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
    ts = raw.get("ts")
    if not isinstance(ts, str) or not ts:
        ts = datetime.now(UTC).isoformat()

    return {
        "type": event_type,
        "message": str(raw.get("message") or ""),
        "section_key": raw.get("section_key"),
        "section_title": raw.get("section_title"),
        "status": raw.get("status"),
        "sources_count": raw.get("sources_count"),
        "completed": int(raw.get("completed") or 0),
        "total": int(raw.get("total") or 0),
        "data": data,
        "ts": ts,
    }


def _resolve_saved_report_dir(data_dir: Path, mode_raw: str, slug: str) -> tuple[Mode, Path, Path]:
    """Validate mode and slug strictly; return (mode, report_dir, report_json_path) or raise 404."""
    try:
        mode = Mode(mode_raw)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Report not found.") from exc

    if not is_valid_slug(slug):
        raise HTTPException(status_code=404, detail="Report not found.")

    base = data_dir.resolve()
    report_dir = (base / mode.value / slug).resolve()
    report_path = (report_dir / "report.json").resolve()
    try:
        report_dir.relative_to(base)
        report_path.relative_to(report_dir)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Report not found.") from exc

    if not report_dir.is_dir() or not report_path.is_file():
        raise HTTPException(status_code=404, detail="Report not found.")

    return mode, report_dir, report_path


def _load_saved_report(data_dir: Path, mode_raw: str, slug: str) -> tuple[Mode, Path, Report]:
    mode, report_dir, path = _resolve_saved_report_dir(data_dir, mode_raw, slug)
    try:
        report = Report.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Saved report is corrupted.") from exc
    return mode, report_dir, report


def _extract_report_summary(raw: dict[str, Any], mode: Mode, slug: str) -> dict[str, Any]:
    """Extract summary fields from report.json, tolerant of older reports lacking v3 fields."""
    topic = str(raw.get("topic") or slug)
    generated_at = str(raw.get("generated_at") or "")
    provider = str(raw.get("provider") or "none")
    raw_model = raw.get("model")
    model = raw_model if isinstance(raw_model, str) and raw_model else None

    stats = raw.get("stats") if isinstance(raw.get("stats"), dict) else {}

    if isinstance(stats.get("findings_count"), int):
        findings_count = stats["findings_count"]
    else:
        raw_sections = raw.get("sections")
        if isinstance(raw_sections, list):
            findings_count = sum(
                len(sec.get("findings", []))
                for sec in raw_sections
                if isinstance(sec, dict) and isinstance(sec.get("findings"), list)
            )
        else:
            findings_count = 0

    if isinstance(stats.get("sources_count"), int):
        sources_count = stats["sources_count"]
    else:
        raw_sources = raw.get("sources")
        sources_count = len(raw_sources) if isinstance(raw_sources, dict) else 0

    if isinstance(stats.get("trials_count"), int):
        trials_count = stats["trials_count"]
    else:
        raw_trials = raw.get("trials")
        trials_count = len(raw_trials) if isinstance(raw_trials, list) else 0

    raw_insights = raw.get("insights")
    has_insights = bool(
        isinstance(raw_insights, dict)
        and (
            (isinstance(raw_insights.get("headline"), str) and raw_insights["headline"].strip())
            or (isinstance(raw_insights.get("items"), list) and len(raw_insights["items"]) > 0)
        )
    )

    hero_image: str | None = None
    raw_images = raw.get("images")
    if isinstance(raw_images, list):
        fallback_image: str | None = None
        for img in raw_images:
            if not isinstance(img, dict):
                continue
            fname = img.get("filename")
            if not isinstance(fname, str) or not fname.strip():
                continue
            if img.get("role") == "hero":
                hero_image = fname
                break
            if fallback_image is None:
                fallback_image = fname
        if hero_image is None:
            hero_image = fallback_image

    return {
        "topic": topic,
        "mode": mode.value,
        "slug": slug,
        "generated_at": generated_at,
        "provider": provider,
        "model": model,
        "findings_count": findings_count,
        "sources_count": sources_count,
        "trials_count": trials_count,
        "has_insights": has_insights,
        "hero_image": hero_image,
    }


def _list_saved_reports(data_dir: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not data_dir.is_dir():
        return items

    for mode in (Mode.medical, Mode.research):
        mode_dir = data_dir / mode.value
        if not mode_dir.is_dir():
            continue
        for slug_dir in mode_dir.iterdir():
            if not slug_dir.is_dir() or not is_valid_slug(slug_dir.name):
                continue
            report_file = slug_dir / "report.json"
            if not report_file.is_file():
                continue
            try:
                raw = json.loads(report_file.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    continue
                items.append(_extract_report_summary(raw, mode, slug_dir.name))
            except (OSError, ValueError, TypeError):
                continue

    items.sort(key=lambda item: item["generated_at"], reverse=True)
    return items


def _providers_payload(cfg: Settings) -> dict[str, Any]:
    info = active_provider_info(cfg)
    options = list_provider_options(cfg)
    return {
        "active": {
            "id": info.name,
            "label": info.label,
            "model": info.model,
        },
        "options": [
            {
                "id": opt.id,
                "label": opt.label,
                "kind": opt.kind,
                "available": opt.available,
                "detail": opt.detail,
                "default_model": opt.default_model,
                "active": opt.active,
            }
            for opt in options
        ],
    }


def _render_html_standalone(report: Report, report_dir: Path) -> str:
    params = inspect.signature(render_html).parameters
    if "report_dir" in params:
        return render_html(report, report_dir=report_dir)
    return render_html(report)


def _render_pdf_file(report: Report, out_path: Path, report_dir: Path) -> None:
    params = inspect.signature(render_pdf).parameters
    if "report_dir" in params:
        render_pdf(report, out_path, report_dir=report_dir)
    else:
        render_pdf(report, out_path)


def _format_sse(event_name: str, payload: dict[str, Any]) -> str:
    data = json.dumps(payload, ensure_ascii=False)
    return f"event: {event_name}\ndata: {data}\n\n"


def _unlink_silent(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)


def create_app(
    settings: Settings | None = None,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Create and configure the AIMS FastAPI application."""
    cfg = settings or Settings()
    application = FastAPI(
        title="A.I. Medical Scientist",
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
    )

    application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    jobs: dict[str, _ReportJob] = {}
    chat_locks: dict[tuple[str, str], asyncio.Lock] = {}

    def _prune_expired_jobs() -> None:
        now = time.monotonic()
        expired = [
            jid
            for jid, job in jobs.items()
            if job.finished
            and job.finished_monotonic is not None
            and (now - job.finished_monotonic) >= JOB_TTL_SECONDS
        ]
        for jid in expired:
            jobs.pop(jid, None)

    @application.middleware("http")
    async def _security_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        host_header = request.headers.get("host", "")
        allow_remote = os.environ.get("AIMS_ALLOW_REMOTE") == "1"

        if not allow_remote and not _is_allowed_local_host(host_header):
            response: Response = JSONResponse(
                {"detail": "Invalid Host header."},
                status_code=400,
            )
        elif request.method in STATE_CHANGING_METHODS and "origin" in request.headers:
            origin_header = request.headers.get("origin", "")
            if not _origin_matches_host(origin_header, host_header):
                response = JSONResponse(
                    {"detail": "Origin header does not match request host."},
                    status_code=403,
                )
            else:
                response = await call_next(request)
        else:
            response = await call_next(request)

        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = CSP_HEADER
        return response

    @application.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        index_path = TEMPLATES_DIR / "index.html"
        return HTMLResponse(content=index_path.read_text(encoding="utf-8"))

    # --- App metadata ---

    @application.get("/api/health")
    async def api_health() -> dict[str, Any]:
        is_desktop = os.environ.get("AIMS_DESKTOP") == "1" or bool(getattr(sys, "frozen", False))
        return {
            "version": __version__,
            "desktop": is_desktop,
        }

    @application.get("/api/sections")
    async def api_sections(
        mode: Mode = Query(default=Mode.medical),
    ) -> list[dict[str, Any]]:
        specs = get_sections_for_mode(mode)
        return [
            {
                "key": spec.key,
                "title": spec.title,
                "description": spec.description,
                "categories": list(spec.categories) if spec.categories else None,
            }
            for spec in specs
        ]

    @application.get("/api/categories")
    async def api_categories() -> list[str]:
        return list(DEFAULT_CATEGORIES)

    # --- AI provider switching ---

    @application.get("/api/providers")
    async def api_get_providers() -> dict[str, Any]:
        return _providers_payload(cfg)

    @application.put("/api/provider")
    async def api_set_provider(payload: SetProviderRequest) -> dict[str, Any]:
        try:
            save_runtime_choice(cfg, payload.id, payload.model)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _providers_payload(cfg)

    # --- Runs & SSE ---

    @application.post("/api/reports")
    async def api_create_report(payload: CreateReportRequest) -> dict[str, str]:
        _prune_expired_jobs()
        active_count = sum(1 for job in jobs.values() if not job.finished)
        if active_count >= MAX_CONCURRENT_JOBS:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"At most {MAX_CONCURRENT_JOBS} concurrent report jobs are allowed. "
                    "Please wait for an active job to complete."
                ),
            )

        valid_sections = set(all_section_keys(payload.mode))
        selected_sections: list[str] | None = None
        if payload.sections is not None:
            cleaned_sections = [s.strip().lower() for s in payload.sections if s.strip()]
            unknown_sections = [s for s in cleaned_sections if s not in valid_sections]
            if unknown_sections:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"Unknown section(s) for {payload.mode.value} mode: "
                        f"{', '.join(unknown_sections)}."
                    ),
                )
            if not cleaned_sections:
                raise HTTPException(
                    status_code=422,
                    detail="At least one section must be selected.",
                )
            selected_sections = list(dict.fromkeys(cleaned_sections))

        selected_categories = list(DEFAULT_CATEGORIES)
        if payload.categories is not None:
            valid_categories = set(DEFAULT_CATEGORIES)
            cleaned_cats = [c.strip().lower() for c in payload.categories if c.strip()]
            unknown_cats = [c for c in cleaned_cats if c not in valid_categories]
            if unknown_cats:
                raise HTTPException(
                    status_code=422,
                    detail=f"Unknown category(ies): {', '.join(unknown_cats)}.",
                )
            selected_categories = list(dict.fromkeys(cleaned_cats))

        eff_cfg = effective_settings(cfg)
        provider = create_active_provider(cfg) if payload.use_llm else None
        options = ReportOptions(
            topic=payload.topic,
            mode=payload.mode,
            sections=selected_sections,
            categories=selected_categories,
            max_sources=eff_cfg.max_sources,
            depth=payload.depth,
            enrich=payload.enrich,
        )

        job_id = uuid.uuid4().hex
        job = _ReportJob(
            id=job_id,
            topic=payload.topic,
            mode=payload.mode,
        )
        jobs[job_id] = job

        async def _runner() -> None:
            async def _on_event(event: ProgressEvent) -> None:
                normalized = _normalize_event_payload(event.to_dict())
                await job.publish(normalized["type"], normalized)

            try:
                report = await run_report(
                    payload.topic,
                    payload.mode,
                    options,
                    provider,
                    settings=eff_cfg,
                    on_event=_on_event,
                    http_transport=http_transport,
                    save=True,
                )
                report_slug = slugify(report.topic)
                job.slug = report_slug
                job.state = "done"
                done_payload = _normalize_event_payload(
                    {
                        "type": "done",
                        "message": f"Report complete: {report.topic}",
                        "data": {
                            "mode": report.mode.value,
                            "slug": report_slug,
                            "topic": report.topic,
                        },
                        "ts": datetime.now(UTC).isoformat(),
                    },
                    default_type="done",
                )
                await job.publish("done", done_payload, final=True)
            except Exception as exc:
                job.error = str(exc)
                job.state = "error"
                error_payload = _normalize_event_payload(
                    {
                        "type": "error",
                        "message": str(exc),
                        "data": {},
                        "ts": datetime.now(UTC).isoformat(),
                    },
                    default_type="error",
                )
                await job.publish("error", error_payload, final=True)

        job.task = asyncio.create_task(_runner(), name=f"aims-report-{job_id}")
        return {"id": job_id}

    @application.get("/api/jobs/{job_id}")
    async def api_get_job(job_id: str) -> dict[str, Any]:
        _prune_expired_jobs()
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        return {
            "id": job.id,
            "topic": job.topic,
            "mode": job.mode.value,
            "state": job.state,
            "slug": job.slug,
            "error": job.error,
            "started_at": job.started_at,
        }

    @application.get("/api/reports/{job_id}/events")
    async def api_report_events(job_id: str) -> StreamingResponse:
        _prune_expired_jobs()
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")

        async def _event_stream() -> AsyncIterator[str]:
            index = 0
            while True:
                timed_out = False
                async with job.condition:
                    if index >= len(job.events) and not job.finished:
                        try:
                            await asyncio.wait_for(
                                job.condition.wait(),
                                timeout=SSE_KEEPALIVE_SECONDS,
                            )
                        except TimeoutError:
                            timed_out = True
                    batch = job.events[index:]
                    index = len(job.events)
                    done = job.finished

                if batch:
                    for event_name, event_payload in batch:
                        yield _format_sse(event_name, event_payload)
                elif timed_out and not done:
                    yield ": keep-alive\n\n"

                if done and index >= len(job.events):
                    break

        return StreamingResponse(
            _event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # --- Saved reports ---

    @application.get("/api/reports")
    async def api_list_reports() -> list[dict[str, Any]]:
        return _list_saved_reports(cfg.data_dir)

    @application.get("/api/reports/{mode}/{slug}")
    async def api_get_report_json(mode: str, slug: str) -> Response:
        _, _, path = _resolve_saved_report_dir(cfg.data_dir, mode, slug)
        return Response(
            content=path.read_text(encoding="utf-8"),
            media_type="application/json",
        )

    @application.delete("/api/reports/{mode}/{slug}", status_code=204)
    async def api_delete_report(mode: str, slug: str) -> Response:
        resolved_mode, report_dir, _ = _resolve_saved_report_dir(cfg.data_dir, mode, slug)
        shutil.rmtree(report_dir)
        chat_locks.pop((resolved_mode.value, slug), None)
        return Response(status_code=204)

    @application.get("/api/reports/{mode}/{slug}/images/{filename}")
    async def api_get_report_image(mode: str, slug: str, filename: str) -> FileResponse:
        if (
            not filename
            or "/" in filename
            or "\\" in filename
            or ".." in filename
            or "\x00" in filename
        ):
            raise HTTPException(status_code=404, detail="Image not found.")

        _, report_dir, report = _load_saved_report(cfg.data_dir, mode, slug)
        matched = next(
            (img for img in report.images if img.filename is not None and img.filename == filename),
            None,
        )
        if matched is None:
            raise HTTPException(status_code=404, detail="Image not found.")

        images_dir = (report_dir / "images").resolve()
        img_path = (images_dir / filename).resolve()
        try:
            img_path.relative_to(images_dir)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="Image not found.") from exc

        if not img_path.is_file():
            raise HTTPException(status_code=404, detail="Image not found.")

        media_type = matched.mime if matched.mime and matched.mime.startswith("image/") else None
        if media_type is None:
            guessed, _ = mimetypes.guess_type(filename)
            media_type = guessed or "application/octet-stream"

        return FileResponse(
            path=img_path,
            media_type=media_type,
            headers={"Cache-Control": "private, max-age=86400"},
        )

    @application.get("/api/reports/{mode}/{slug}/html", response_class=HTMLResponse)
    async def api_get_report_html(mode: str, slug: str) -> HTMLResponse:
        resolved_mode, report_dir, report = _load_saved_report(cfg.data_dir, mode, slug)
        html_text = _render_html_standalone(report, report_dir)
        filename = f"{slug}_{resolved_mode.value}.html"
        return HTMLResponse(
            content=html_text,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @application.get("/api/reports/{mode}/{slug}/pdf")
    async def api_get_report_pdf(mode: str, slug: str) -> FileResponse:
        resolved_mode, report_dir, report = _load_saved_report(cfg.data_dir, mode, slug)
        with tempfile.NamedTemporaryFile(
            prefix=f"aims_{slug}_",
            suffix=".pdf",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
        try:
            _render_pdf_file(report, tmp_path, report_dir)
        except Exception as exc:
            _unlink_silent(tmp_path)
            raise HTTPException(status_code=500, detail=f"PDF rendering failed: {exc}") from exc

        filename = f"{slug}_{resolved_mode.value}.pdf"
        return FileResponse(
            path=tmp_path,
            media_type="application/pdf",
            filename=filename,
            background=BackgroundTask(_unlink_silent, tmp_path),
        )

    @application.get("/api/reports/{mode}/{slug}/md")
    async def api_get_report_md(mode: str, slug: str) -> Response:
        resolved_mode, _, report = _load_saved_report(cfg.data_dir, mode, slug)
        md_text = render_markdown(report)
        filename = f"{slug}_{resolved_mode.value}.md"
        return Response(
            content=md_text,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @application.get("/api/reports/{mode}/{slug}/json")
    async def api_download_report_json(mode: str, slug: str) -> Response:
        resolved_mode, _, path = _resolve_saved_report_dir(cfg.data_dir, mode, slug)
        filename = f"{slug}_{resolved_mode.value}.json"
        return Response(
            content=path.read_text(encoding="utf-8"),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # --- Per-report chat ---

    @application.get("/api/reports/{mode}/{slug}/chat")
    async def api_get_chat(mode: str, slug: str) -> dict[str, Any]:
        _, report_dir, _ = _resolve_saved_report_dir(cfg.data_dir, mode, slug)
        messages = load_history(report_dir)
        info = active_provider_info(cfg)
        provider_info = (
            None
            if info.name == "none"
            else {"id": info.name, "label": info.label, "model": info.model}
        )
        return {
            "messages": [msg.model_dump(mode="json") for msg in messages],
            "provider": provider_info,
        }

    @application.post("/api/reports/{mode}/{slug}/chat")
    async def api_post_chat(mode: str, slug: str, payload: ChatRequest) -> dict[str, Any]:
        resolved_mode, report_dir, report = _load_saved_report(cfg.data_dir, mode, slug)
        provider = create_active_provider(cfg)
        if provider is None:
            raise HTTPException(
                status_code=409,
                detail="No AI provider is active. Select a provider before using chat.",
            )

        lock_key = (resolved_mode.value, slug)
        lock = chat_locks.setdefault(lock_key, asyncio.Lock())
        if lock.locked():
            raise HTTPException(
                status_code=429,
                detail="Another chat request for this report is already in progress.",
            )

        eff_cfg = effective_settings(cfg)
        timeout_seconds = eff_cfg.cli_timeout + 30

        async with lock:
            history = load_history(report_dir)
            user_msg = ChatMessage(role="user", content=payload.question)
            try:
                assistant_msg = await asyncio.wait_for(
                    answer_question(report, provider, payload.question, history),
                    timeout=timeout_seconds,
                )
            except TimeoutError as exc:
                raise HTTPException(
                    status_code=502,
                    detail="AI provider timed out while answering the question.",
                ) from exc
            except LLMError as exc:
                short_detail = str(exc).strip()[:300] or "AI provider failed."
                raise HTTPException(status_code=502, detail=short_detail) from exc

            append_history(report_dir, user_msg, assistant_msg)
            return {
                "user": user_msg.model_dump(mode="json"),
                "assistant": assistant_msg.model_dump(mode="json"),
            }

    @application.delete("/api/reports/{mode}/{slug}/chat", status_code=204)
    async def api_delete_chat(mode: str, slug: str) -> Response:
        _, report_dir, _ = _resolve_saved_report_dir(cfg.data_dir, mode, slug)
        clear_history(report_dir)
        return Response(status_code=204)

    return application


app = create_app()
