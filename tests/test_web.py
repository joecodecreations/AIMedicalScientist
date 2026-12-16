"""Tests for the AIMS v3 FastAPI web application via TestClient."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aims import __version__
from aims.llm.base import LLMError
from aims.web.app import CSP_HEADER, create_app
from tests.conftest import make_mock_transport, make_settings

LOCAL_BASE_URL = "http://127.0.0.1:8000"


def _parse_sse_events(body: str) -> list[tuple[str, dict[str, Any]]]:
    """Parse text/event-stream body into (event_name, json_payload) tuples."""
    events: list[tuple[str, dict[str, Any]]] = []
    for block in body.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def _assert_security_headers(headers: Any) -> None:
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["content-security-policy"] == CSP_HEADER


def test_web_index_health_categories_sections_and_security_headers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AIMS_DESKTOP", raising=False)
    settings = make_settings(tmp_path, provider="none")
    app = create_app(settings, http_transport=make_mock_transport())

    with TestClient(app, base_url=LOCAL_BASE_URL) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "text/html" in resp.headers["content-type"]
        assert "A.I. Medical Scientist" in resp.text
        _assert_security_headers(resp.headers)

        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json() == {"version": __version__, "desktop": False}
        assert health.json()["version"] == "3.2.0"

        monkeypatch.setenv("AIMS_DESKTOP", "1")
        health_desktop = client.get("/api/health")
        assert health_desktop.status_code == 200
        assert health_desktop.json()["desktop"] is True

        cats = client.get("/api/categories")
        assert cats.status_code == 200
        assert "rx" in cats.json()
        assert "genetics" in cats.json()

        med = client.get("/api/sections")
        assert med.status_code == 200
        med_items = med.json()
        med_keys = [item["key"] for item in med_items]
        assert "overview" in med_keys
        assert "clinical_trials" in med_keys
        for item in med_items:
            assert item["categories"] is None or isinstance(item["categories"], list)

        res = client.get("/api/sections", params={"mode": "research"})
        assert res.status_code == 200
        res_keys = [item["key"] for item in res.json()]
        assert "mechanism_of_action" in res_keys
        assert "toxicity" in res_keys


def test_web_providers_list_and_runtime_switch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIMS_ENABLE_MOCK", "1")
    settings = make_settings(tmp_path, provider="none")
    app = create_app(settings, http_transport=make_mock_transport())

    with TestClient(app, base_url=LOCAL_BASE_URL) as client:
        resp = client.get("/api/providers")
        assert resp.status_code == 200
        body = resp.json()
        assert body["active"]["id"] == "none"
        option_ids = {opt["id"] for opt in body["options"]}
        assert {"none", "mock", "anthropic", "openai"}.issubset(option_ids)

        # Switch to mock provider at runtime
        switch = client.put("/api/provider", json={"id": "mock", "model": None})
        assert switch.status_code == 200
        switched = switch.json()
        assert switched["active"]["id"] == "mock"
        assert any(opt["id"] == "mock" and opt["active"] for opt in switched["options"])

        # Persisted in data/settings.json
        assert (settings.data_dir / "settings.json").is_file()

        # Unknown provider -> 400
        bad_unknown = client.put("/api/provider", json={"id": "does-not-exist", "model": None})
        assert bad_unknown.status_code == 400
        assert "detail" in bad_unknown.json()

        # Unavailable provider (anthropic with no key) -> 400
        bad_unavail = client.put("/api/provider", json={"id": "anthropic", "model": None})
        assert bad_unavail.status_code == 400
        assert "detail" in bad_unavail.json()


def test_web_run_sse_jobs_list_images_downloads_and_delete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIMS_ENABLE_MOCK", "1")
    settings = make_settings(tmp_path, provider="none")
    app = create_app(settings, http_transport=make_mock_transport())

    with TestClient(app, base_url=LOCAL_BASE_URL) as client:
        # Enable mock provider via runtime switch
        assert client.put("/api/provider", json={"id": "mock", "model": None}).status_code == 200

        create_resp = client.post(
            "/api/reports",
            json={
                "topic": "Lung Cancer",
                "mode": "medical",
                "sections": ["overview", "clinical_trials"],
                "use_llm": True,
                "enrich": True,
            },
        )
        assert create_resp.status_code == 200
        job_id = create_resp.json()["id"]
        assert job_id

        # Read SSE stream to completion ("done" event)
        sse_resp = client.get(f"/api/reports/{job_id}/events")
        assert sse_resp.status_code == 200
        assert "text/event-stream" in sse_resp.headers["content-type"]
        events = _parse_sse_events(sse_resp.text)
        assert len(events) >= 2
        event_names = [name for name, _ in events]
        assert event_names[-1] == "done"

        for name, payload in events:
            assert payload["type"] == name
            assert isinstance(payload.get("data", {}), dict)
            assert isinstance(payload.get("ts"), str) and payload["ts"]
            for key in (
                "message",
                "section_key",
                "section_title",
                "status",
                "sources_count",
                "completed",
                "total",
            ):
                assert key in payload

        done_payload = events[-1][1]
        done_data = done_payload.get("data", {})
        assert done_data.get("mode") == "medical"
        assert done_data.get("slug") == "lung-cancer"
        assert done_data.get("topic") == "Lung Cancer"

        # Late subscriber replay gets the same events including terminal done
        replay_resp = client.get(f"/api/reports/{job_id}/events")
        assert replay_resp.status_code == 200
        replay_events = _parse_sse_events(replay_resp.text)
        assert replay_events[-1][0] == "done"

        # Jobs endpoint
        job_resp = client.get(f"/api/jobs/{job_id}")
        assert job_resp.status_code == 200
        job_info = job_resp.json()
        assert job_info["id"] == job_id
        assert job_info["topic"] == "Lung Cancer"
        assert job_info["mode"] == "medical"
        assert job_info["state"] == "done"
        assert job_info["slug"] == "lung-cancer"
        assert job_info["error"] is None
        assert job_info["started_at"]
        assert client.get("/api/jobs/unknown-job-id").status_code == 404

        # List reports includes v3 summary fields
        list_resp = client.get("/api/reports")
        assert list_resp.status_code == 200
        listed = list_resp.json()
        assert len(listed) == 1
        item = listed[0]
        assert item["slug"] == "lung-cancer"
        assert item["mode"] == "medical"
        assert item["provider"] == "mock"
        assert isinstance(item["findings_count"], int)
        assert isinstance(item["sources_count"], int)
        assert isinstance(item["trials_count"], int)
        assert isinstance(item["has_insights"], bool)
        assert "hero_image" in item

        # Report JSON endpoint
        json_resp = client.get("/api/reports/medical/lung-cancer")
        assert json_resp.status_code == 200
        report_data = json_resp.json()
        assert report_data["topic"] == "Lung Cancer"
        assert len(report_data["sections"]) == 2

        # Image endpoint: verify existing downloaded image (or seed one if mock didn't save any)
        downloaded_images = [img for img in report_data.get("images", []) if img.get("filename")]
        if downloaded_images:
            img_name = downloaded_images[0]["filename"]
            img_resp = client.get(f"/api/reports/medical/lung-cancer/images/{img_name}")
            assert img_resp.status_code == 200
            assert img_resp.headers["content-type"].startswith("image/")
            assert img_resp.headers["cache-control"] == "private, max-age=86400"
            assert len(img_resp.content) > 0

        # Unknown image filename & traversal -> 404
        assert (
            client.get("/api/reports/medical/lung-cancer/images/not-in-report.jpg").status_code
            == 404
        )
        assert (
            client.get("/api/reports/medical/lung-cancer/images/..%2Freport.json").status_code
            == 404
        )
        assert client.get("/api/reports/medical/lung-cancer/images/%2e%2e").status_code == 404

        # Downloads with Content-Disposition: attachment
        html_resp = client.get("/api/reports/medical/lung-cancer/html")
        assert html_resp.status_code == 200
        assert "text/html" in html_resp.headers["content-type"]
        assert (
            html_resp.headers["content-disposition"]
            == 'attachment; filename="lung-cancer_medical.html"'
        )
        assert "Lung Cancer" in html_resp.text

        pdf_resp = client.get("/api/reports/medical/lung-cancer/pdf")
        assert pdf_resp.status_code == 200
        assert pdf_resp.headers["content-type"] == "application/pdf"
        assert 'filename="lung-cancer_medical.pdf"' in pdf_resp.headers["content-disposition"]
        assert pdf_resp.headers["content-disposition"].startswith("attachment;")
        assert pdf_resp.content.startswith(b"%PDF")

        md_resp = client.get("/api/reports/medical/lung-cancer/md")
        assert md_resp.status_code == 200
        assert "text/markdown" in md_resp.headers["content-type"]
        assert (
            md_resp.headers["content-disposition"]
            == 'attachment; filename="lung-cancer_medical.md"'
        )
        assert "# Lung Cancer" in md_resp.text

        dl_json_resp = client.get("/api/reports/medical/lung-cancer/json")
        assert dl_json_resp.status_code == 200
        assert dl_json_resp.headers["content-type"] == "application/json"
        assert (
            dl_json_resp.headers["content-disposition"]
            == 'attachment; filename="lung-cancer_medical.json"'
        )
        assert dl_json_resp.json()["topic"] == "Lung Cancer"

        # Delete report
        del_resp = client.delete("/api/reports/medical/lung-cancer")
        assert del_resp.status_code == 204
        assert client.get("/api/reports/medical/lung-cancer").status_code == 404
        assert client.get("/api/reports").json() == []


def test_web_list_tolerates_legacy_report_json(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, provider="none")
    legacy_dir = settings.data_dir / "medical" / "legacy-topic"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    (legacy_dir / "report.json").write_text(
        json.dumps(
            {
                "topic": "Legacy Topic",
                "mode": "medical",
                "generated_at": "2025-01-01T00:00:00+00:00",
                "sections": [{"key": "overview", "title": "Overview", "findings": [{}]}],
                "sources": {"PMID:1": {"id": "PMID:1"}},
            }
        ),
        encoding="utf-8",
    )

    app = create_app(settings, http_transport=make_mock_transport())
    with TestClient(app, base_url=LOCAL_BASE_URL) as client:
        listed = client.get("/api/reports").json()
        assert len(listed) == 1
        item = listed[0]
        assert item["topic"] == "Legacy Topic"
        assert item["slug"] == "legacy-topic"
        assert item["provider"] == "none"
        assert item["model"] is None
        assert item["findings_count"] == 1
        assert item["sources_count"] == 1
        assert item["trials_count"] == 0
        assert item["has_insights"] is False
        assert item["hero_image"] is None


def test_web_chat_round_trip_and_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIMS_ENABLE_MOCK", "1")
    settings = make_settings(tmp_path, provider="none")
    app = create_app(settings, http_transport=make_mock_transport())

    with TestClient(app, base_url=LOCAL_BASE_URL) as client:
        # Generate an evidence-only report first (provider is "none")
        create_resp = client.post(
            "/api/reports",
            json={
                "topic": "Lung Cancer",
                "mode": "medical",
                "sections": ["overview"],
                "use_llm": False,
                "enrich": False,
            },
        )
        assert create_resp.status_code == 200
        job_id = create_resp.json()["id"]
        client.get(f"/api/reports/{job_id}/events")

        # GET chat with no provider -> provider is null, empty messages
        chat_get = client.get("/api/reports/medical/lung-cancer/chat")
        assert chat_get.status_code == 200
        assert chat_get.json() == {"messages": [], "provider": None}

        # POST chat without active provider -> 409
        no_prov = client.post(
            "/api/reports/medical/lung-cancer/chat",
            json={"question": "What does the report say?"},
        )
        assert no_prov.status_code == 409

        # Switch to mock provider -> POST chat succeeds and persists
        assert client.put("/api/provider", json={"id": "mock", "model": None}).status_code == 200

        chat_post = client.post(
            "/api/reports/medical/lung-cancer/chat",
            json={"question": "Summarize the overview."},
        )
        assert chat_post.status_code == 200
        pair = chat_post.json()
        assert pair["user"]["role"] == "user"
        assert pair["user"]["content"] == "Summarize the overview."
        assert pair["assistant"]["role"] == "assistant"
        assert pair["assistant"]["content"]
        assert pair["assistant"]["provider"] == "mock"

        # History is persisted
        chat_hist = client.get("/api/reports/medical/lung-cancer/chat")
        assert chat_hist.status_code == 200
        hist_data = chat_hist.json()
        assert len(hist_data["messages"]) == 2
        assert hist_data["provider"]["id"] == "mock"

        # Empty question -> 422
        assert (
            client.post(
                "/api/reports/medical/lung-cancer/chat",
                json={"question": "   "},
            ).status_code
            == 422
        )

        # Provider LLMError -> 502
        async def _boom(*_args: Any, **_kwargs: Any) -> Any:
            raise LLMError("upstream failure")

        monkeypatch.setattr("aims.web.app.answer_question", _boom)
        err_resp = client.post(
            "/api/reports/medical/lung-cancer/chat",
            json={"question": "Trigger failure"},
        )
        assert err_resp.status_code == 502
        assert "upstream failure" in err_resp.json()["detail"]

        # Clear chat history -> 204
        clear_resp = client.delete("/api/reports/medical/lung-cancer/chat")
        assert clear_resp.status_code == 204
        assert client.get("/api/reports/medical/lung-cancer/chat").json()["messages"] == []


def test_web_host_header_and_origin_enforcement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AIMS_ALLOW_REMOTE", raising=False)
    monkeypatch.setenv("AIMS_ENABLE_MOCK", "1")
    settings = make_settings(tmp_path, provider="none")
    app = create_app(settings, http_transport=make_mock_transport())

    # Allowed local hosts
    for base in ("http://127.0.0.1:8000", "http://localhost:9000", "http://[::1]:8000"):
        with TestClient(app, base_url=base) as client:
            resp = client.get("/api/health")
            assert resp.status_code == 200
            _assert_security_headers(resp.headers)

    # Disallowed Host header -> 400 (with security headers)
    with TestClient(app, base_url="http://evil.example") as client:
        bad_host = client.get("/api/health")
        assert bad_host.status_code == 400
        _assert_security_headers(bad_host.headers)

    # AIMS_ALLOW_REMOTE=1 bypasses Host restriction
    monkeypatch.setenv("AIMS_ALLOW_REMOTE", "1")
    with TestClient(app, base_url="http://remote.example:8000") as client:
        assert client.get("/api/health").status_code == 200
    monkeypatch.delenv("AIMS_ALLOW_REMOTE", raising=False)

    # Origin mismatch on state-changing methods -> 403
    with TestClient(app, base_url=LOCAL_BASE_URL) as client:
        bad_origin_put = client.put(
            "/api/provider",
            json={"id": "mock", "model": None},
            headers={"Origin": "http://evil.example"},
        )
        assert bad_origin_put.status_code == 403
        _assert_security_headers(bad_origin_put.headers)

        bad_origin_port = client.put(
            "/api/provider",
            json={"id": "mock", "model": None},
            headers={"Origin": "http://127.0.0.1:9999"},
        )
        assert bad_origin_port.status_code == 403

        good_origin = client.put(
            "/api/provider",
            json={"id": "mock", "model": None},
            headers={"Origin": LOCAL_BASE_URL},
        )
        assert good_origin.status_code == 200


def test_web_invalid_mode_slug_traversal_and_topic_validation(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, provider="mock")
    app = create_app(settings, http_transport=make_mock_transport())

    with TestClient(app, base_url=LOCAL_BASE_URL) as client:
        # Invalid mode -> 404
        assert client.get("/api/reports/invalidmode/lung-cancer").status_code == 404
        # Invalid slug -> 404
        assert client.get("/api/reports/medical/INVALID_SLUG!").status_code == 404
        # Traversal attempts (URL-encoded so httpx doesn't normalize to /api/reports) -> 404
        assert client.get("/api/reports/medical/..%2F..%2Fetc").status_code == 404
        assert client.get("/api/reports/medical/%2e%2e").status_code == 404
        assert client.get("/api/reports/medical/..foo").status_code == 404
        assert client.get("/api/reports/medical/a/b").status_code == 404
        # Nonexistent report -> 404
        assert client.get("/api/reports/medical/does-not-exist").status_code == 404
        assert client.delete("/api/reports/medical/does-not-exist").status_code == 404
        # Nonexistent job events -> 404
        assert client.get("/api/reports/nonexistent-job-id/events").status_code == 404

        # Empty / whitespace / overlong topics -> 422
        assert client.post("/api/reports", json={"topic": ""}).status_code == 422
        assert client.post("/api/reports", json={"topic": "   \t\n  "}).status_code == 422
        assert client.post("/api/reports", json={"topic": "a" * 201}).status_code == 422


@pytest.mark.asyncio
async def test_web_chat_concurrent_request_returns_429(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    monkeypatch.setenv("AIMS_ENABLE_MOCK", "1")
    settings = make_settings(tmp_path, provider="none")
    app = create_app(settings, http_transport=make_mock_transport())

    # Seed a saved report quickly
    with TestClient(app, base_url=LOCAL_BASE_URL) as sync_client:
        sync_client.put("/api/provider", json={"id": "mock", "model": None})
        jid = sync_client.post(
            "/api/reports",
            json={
                "topic": "Lung Cancer",
                "mode": "medical",
                "sections": ["overview"],
                "enrich": False,
            },
        ).json()["id"]
        sync_client.get(f"/api/reports/{jid}/events")

    started = asyncio.Event()
    release = asyncio.Event()

    async def _slow_answer(*_args: Any, **_kwargs: Any) -> Any:
        from aims.models import ChatMessage

        started.set()
        await release.wait()
        return ChatMessage(role="assistant", content="Done", provider="mock")

    monkeypatch.setattr("aims.web.app.answer_question", _slow_answer)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=LOCAL_BASE_URL) as ac:
        first_task = asyncio.create_task(
            ac.post("/api/reports/medical/lung-cancer/chat", json={"question": "First?"})
        )
        await started.wait()
        second_resp = await ac.post(
            "/api/reports/medical/lung-cancer/chat",
            json={"question": "Second?"},
        )
        assert second_resp.status_code == 429
        release.set()
        first_resp = await first_task
        assert first_resp.status_code == 200
