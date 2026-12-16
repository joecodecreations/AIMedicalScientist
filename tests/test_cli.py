"""Tests for the AIMS Typer CLI using CliRunner with offline mocked transport."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import aims.cli as cli_mod
from aims import __version__
from aims.pipeline import run_report as real_run_report
from tests.conftest import make_mock_transport

runner = CliRunner()


def _patch_cli_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Isolate CLI Settings and inject the offline MockTransport."""
    monkeypatch.setenv("AIMS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("AIMS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    transport = make_mock_transport()

    async def _run_report_mocked(*args: Any, **kwargs: Any) -> Any:
        kwargs["http_transport"] = transport
        return await real_run_report(*args, **kwargs)

    monkeypatch.setattr(cli_mod, "run_report", _run_report_mocked)


def test_cli_version() -> None:
    result = runner.invoke(cli_mod.app, ["--version"])
    assert result.exit_code == 0
    assert f"aims {__version__}" in result.stdout


def test_cli_sections_lists_medical_and_research() -> None:
    result = runner.invoke(cli_mod.app, ["sections"])
    assert result.exit_code == 0
    assert "overview" in result.stdout
    assert "clinical_trials" in result.stdout
    assert "mechanism_of_action" in result.stdout

    med_only = runner.invoke(cli_mod.app, ["sections", "--mode", "medical"])
    assert med_only.exit_code == 0
    assert "symptomatic_treatments" in med_only.stdout
    assert "mechanism_of_action" not in med_only.stdout


def test_cli_research_evidence_only_writes_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_cli_environment(monkeypatch, tmp_path)
    out_dir = tmp_path / "reports_out"

    result = runner.invoke(
        cli_mod.app,
        [
            "research",
            "Lung Cancer",
            "--mode",
            "medical",
            "--no-llm",
            "--sections",
            "overview,clinical_trials",
            "--out",
            str(out_dir),
        ],
    )

    assert result.exit_code == 0, result.output
    for ext in ("pdf", "html", "md", "json"):
        path = out_dir / f"lung-cancer_medical.{ext}"
        assert path.is_file(), f"Expected {path} to be created"
        assert path.stat().st_size > 0
    assert (out_dir / "lung-cancer_medical.pdf").read_bytes().startswith(b"%PDF")


def test_cli_research_mock_provider_writes_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_cli_environment(monkeypatch, tmp_path)
    out_dir = tmp_path / "reports_mock"

    result = runner.invoke(
        cli_mod.app,
        [
            "research",
            "Metformin",
            "--mode",
            "research",
            "--provider",
            "mock",
            "--sections",
            "overview,clinical_trials",
            "--no-cache",
            "--out",
            str(out_dir),
        ],
    )

    assert result.exit_code == 0, result.output
    assert (out_dir / "metformin_research.md").is_file()
    assert (out_dir / "metformin_research.html").is_file()
    assert (out_dir / "metformin_research.pdf").read_bytes().startswith(b"%PDF")
    assert (out_dir / "metformin_research.json").is_file()


def test_cli_research_unknown_section_exits_2(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_cli_environment(monkeypatch, tmp_path)

    result = runner.invoke(
        cli_mod.app,
        [
            "research",
            "Lung Cancer",
            "--sections",
            "not_a_real_section",
            "--out",
            str(tmp_path / "out"),
        ],
    )

    assert result.exit_code == 2


def test_cli_render_re_renders_saved_json(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _patch_cli_environment(monkeypatch, tmp_path)
    gen_dir = tmp_path / "gen"
    rerender_dir = tmp_path / "rerendered"

    gen_result = runner.invoke(
        cli_mod.app,
        [
            "research",
            "Lung Cancer",
            "--provider",
            "mock",
            "--sections",
            "overview",
            "--format",
            "json",
            "--out",
            str(gen_dir),
        ],
    )
    assert gen_result.exit_code == 0, gen_result.output

    report_json = gen_dir / "lung-cancer_medical.json"
    assert report_json.is_file()

    render_result = runner.invoke(
        cli_mod.app,
        [
            "render",
            str(report_json),
            "--format",
            "pdf,html,md,json",
            "--out",
            str(rerender_dir),
        ],
    )
    assert render_result.exit_code == 0, render_result.output
    assert (rerender_dir / "lung-cancer_medical.pdf").read_bytes().startswith(b"%PDF")
    assert (rerender_dir / "lung-cancer_medical.html").is_file()
    assert (rerender_dir / "lung-cancer_medical.md").is_file()
    assert (rerender_dir / "lung-cancer_medical.json").is_file()
