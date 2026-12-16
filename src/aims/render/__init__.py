"""Report rendering package for Markdown, standalone HTML, PDF, and JSON outputs."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from aims.models import DISCLAIMER, Report
from aims.pipeline import slugify
from aims.render.html import render_html
from aims.render.markdown import render_markdown
from aims.render.pdf import render_pdf

FORMATS: tuple[str, ...] = ("pdf", "html", "md", "json")

__all__ = [
    "DISCLAIMER",
    "FORMATS",
    "render_html",
    "render_markdown",
    "render_pdf",
    "write_outputs",
]


def write_outputs(
    report: Report,
    out_dir: Path,
    formats: Iterable[str] = FORMATS,
    report_dir: Path | None = None,
) -> dict[str, Path]:
    """Render and write requested report formats to <out_dir>/<slug>_<mode>.<ext>."""
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    mode_str = report.mode.value if hasattr(report.mode, "value") else str(report.mode)
    stem = f"{slugify(report.topic)}_{mode_str}"

    written: dict[str, Path] = {}
    for raw_fmt in formats:
        fmt = raw_fmt.strip().lower()
        if fmt not in FORMATS:
            raise ValueError(f"Unsupported output format: {raw_fmt!r}. Expected one of {FORMATS}.")
        out_path = target_dir / f"{stem}.{fmt}"
        if fmt == "md":
            out_path.write_text(render_markdown(report, report_dir=report_dir), encoding="utf-8")
        elif fmt == "html":
            out_path.write_text(render_html(report, report_dir=report_dir), encoding="utf-8")
        elif fmt == "pdf":
            render_pdf(report, out_path, report_dir=report_dir)
        elif fmt == "json":
            out_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        written[fmt] = out_path

    return written
