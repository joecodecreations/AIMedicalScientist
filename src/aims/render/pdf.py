"""ReportLab Platypus PDF renderer for A.I. Medical Scientist reports."""

from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from PIL import Image as PILImage
from reportlab.graphics.charts.barcharts import HorizontalBarChart
from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String, Wedge
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, StyleSheet1, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    HRFlowable,
    Image,
    KeepTogether,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus.tableofcontents import TableOfContents

from aims.models import (
    AdverseEventCount,
    Chart,
    DrugApproval,
    EvidenceLevel,
    Finding,
    FundedProject,
    GeneAssociation,
    KeyNumber,
    KnownDrug,
    PatientResource,
    PipelineTrial,
    Report,
    ReportImage,
    Source,
)
from aims.render._common import (
    FAERS_CAVEAT,
    FDA_APPROVALS_CAVEAT,
    MEDLINEPLUS_CREDIT,
    PIPELINE_CAVEAT,
    build_citation_index,
    citation_numbers,
    compound_rows,
    evidence_label,
    format_authors_short,
    format_currency_compact,
    format_generated_date,
    format_max_phase,
    format_mode_label,
    format_model_label,
    format_number,
    get_disclaimer,
    group_findings_by_category,
    group_insights_by_kind,
    group_pipeline_trials_by_phase,
    has_insights,
    image_caption_text,
    load_header_image_bytes,
    nice_ticks,
    partition_charts,
    partition_images,
    resolve_image_path,
    section_status_note,
    series_color,
    sort_approvals_newest_first,
    source_tags,
    total_funded_amount,
    truncate_label,
)

MARGIN = 0.75 * inch
PAGE_WIDTH, PAGE_HEIGHT = letter
CONTENT_WIDTH = PAGE_WIDTH - (2 * MARGIN)

_UNICODE_REPLACEMENTS: dict[str, str] = {
    "\u2014": "--",
    "\u2013": "-",
    "\u2012": "-",
    "\u2010": "-",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2026": "...",
    "\u2022": "*",
    "\u00b7": "|",
    "\u2264": "<=",
    "\u2265": ">=",
    "\u2260": "!=",
    "\u00b1": "+/-",
    "\u00d7": "x",
    "\u03b1": "alpha",
    "\u03b2": "beta",
    "\u03b3": "gamma",
    "\u03b4": "delta",
    "\u03bc": "u",
    "\u00b5": "u",
    "\u2192": "->",
    "\u2190": "<-",
    "\u00a0": " ",
}

_EVIDENCE_COLORS: dict[EvidenceLevel, str] = {
    EvidenceLevel.established: "#166534",
    EvidenceLevel.emerging: "#1e40af",
    EvidenceLevel.speculative: "#92400e",
    EvidenceLevel.insufficient: "#475569",
}


def _safe_text(text: str) -> str:
    """Normalize unicode for Helvetica and escape XML characters for ReportLab Paragraph."""
    out = text
    for src, dst in _UNICODE_REPLACEMENTS.items():
        if src in out:
            out = out.replace(src, dst)
    # Helvetica uses WinAnsi / Latin-1 encoding; replace any remaining unencodable glyphs.
    latin1_safe = out.encode("latin-1", errors="replace").decode("latin-1")
    return escape(latin1_safe)


def _safe_plain(text: str) -> str:
    """Normalize unicode for Helvetica plain-text drawing strings (no XML escaping)."""
    out = text
    for src, dst in _UNICODE_REPLACEMENTS.items():
        if src in out:
            out = out.replace(src, dst)
    return out.encode("latin-1", errors="replace").decode("latin-1")


def _safe_url(url: str) -> str:
    """Escape a URL for safe inclusion inside an XML href attribute."""
    cleaned = url.strip().encode("ascii", errors="ignore").decode("ascii")
    return escape(cleaned, {'"': "&quot;", "'": "&apos;"})


class NumberedCanvas(canvas.Canvas):
    """Canvas subclass that draws a consistent footer with 'Page X of Y' on every page."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._saved_page_states: list[dict[str, Any]] = []

    def showPage(self) -> None:
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_footer(num_pages)
            super().showPage()
        super().save()

    def _draw_footer(self, page_count: int) -> None:
        self.saveState()
        y_line = 0.52 * inch
        y_text = 0.36 * inch
        self.setStrokeColor(colors.HexColor("#cbd5e1"))
        self.setLineWidth(0.5)
        self.line(MARGIN, y_line, PAGE_WIDTH - MARGIN, y_line)
        self.setFont("Helvetica", 8.5)
        self.setFillColor(colors.HexColor("#475569"))
        self.drawString(MARGIN, y_text, "A.I. Medical Scientist")
        self.drawRightString(
            PAGE_WIDTH - MARGIN,
            y_text,
            f"Page {self._pageNumber} of {page_count}",
        )
        self.restoreState()


class _ReportDocTemplate(BaseDocTemplate):
    """Multi-build document template that registers section headings in the TOC."""

    def __init__(self, filename: str | Path, **kwargs: Any) -> None:
        super().__init__(str(filename), **kwargs)
        frame = Frame(
            MARGIN,
            MARGIN,
            CONTENT_WIDTH,
            PAGE_HEIGHT - (2 * MARGIN),
            id="main_frame",
            leftPadding=0,
            rightPadding=0,
            topPadding=0,
            bottomPadding=0,
        )
        self.addPageTemplates([PageTemplate(id="main", frames=[frame])])

    def afterFlowable(self, flowable: Flowable) -> None:
        if isinstance(flowable, Paragraph) and flowable.style.name == "SectionHeading":
            raw_text = flowable.getPlainText()
            toc_text = _safe_text(raw_text)
            key = getattr(flowable, "_toc_key", None)
            if key:
                self.canv.bookmarkPage(key)
                self.canv.addOutlineEntry(raw_text, key, level=0, closed=False)
                self.notify("TOCEntry", (0, toc_text, self.page, key))
            else:
                self.notify("TOCEntry", (0, toc_text, self.page))


def _build_styles() -> StyleSheet1:
    styles = getSampleStyleSheet()
    styles.add(
        ParagraphStyle(
            name="CoverKicker",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=11,
            leading=14,
            textColor=colors.HexColor("#1d4ed8"),
            spaceAfter=6,
        )
    )
    styles.add(
        ParagraphStyle(
            name="CoverTitle",
            parent=styles["Title"],
            fontName="Helvetica-Bold",
            fontSize=24,
            leading=30,
            alignment=TA_LEFT,
            textColor=colors.HexColor("#0f172a"),
            spaceAfter=14,
        )
    )
    styles.add(
        ParagraphStyle(
            name="CoverMeta",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=10.5,
            leading=15,
            textColor=colors.HexColor("#334155"),
            spaceAfter=4,
        )
    )
    styles.add(
        ParagraphStyle(
            name="CoverFooter",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=13,
            textColor=colors.HexColor("#64748b"),
        )
    )
    styles.add(
        ParagraphStyle(
            name="TOCTitle",
            parent=styles["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=16,
            leading=20,
            textColor=colors.HexColor("#0f172a"),
            spaceBefore=0,
            spaceAfter=10,
        )
    )
    styles.add(
        ParagraphStyle(
            name="SectionHeading",
            parent=styles["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=14,
            leading=18,
            textColor=colors.HexColor("#0f172a"),
            spaceBefore=14,
            spaceAfter=6,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            name="CategoryHeading",
            parent=styles["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=11,
            leading=14,
            textColor=colors.HexColor("#334155"),
            spaceBefore=8,
            spaceAfter=4,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            name="SectionDesc",
            parent=styles["Normal"],
            fontName="Helvetica-Oblique",
            fontSize=9.5,
            leading=13,
            textColor=colors.HexColor("#475569"),
            spaceAfter=8,
        )
    )
    styles.add(
        ParagraphStyle(
            name="BodyTextAIMS",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=9.5,
            leading=13.5,
            textColor=colors.HexColor("#0f172a"),
            spaceAfter=6,
        )
    )
    styles.add(
        ParagraphStyle(
            name="FindingTitle",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=10.5,
            leading=14,
            textColor=colors.HexColor("#0f172a"),
            spaceBefore=6,
            spaceAfter=3,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            name="FindingBullet",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=9.2,
            leading=13,
            leftIndent=14,
            firstLineIndent=-8,
            textColor=colors.HexColor("#1e293b"),
            spaceAfter=2,
        )
    )
    styles.add(
        ParagraphStyle(
            name="WarningText",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.8,
            leading=12,
            textColor=colors.HexColor("#991b1b"),
            spaceAfter=4,
        )
    )
    styles.add(
        ParagraphStyle(
            name="StatusNote",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=12.5,
            textColor=colors.HexColor("#92400e"),
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableHeader",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#0f172a"),
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableCell",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=8.3,
            leading=11,
            textColor=colors.HexColor("#1e293b"),
        )
    )
    styles.add(
        ParagraphStyle(
            name="ReferenceItem",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=8.8,
            leading=12.5,
            leftIndent=18,
            firstLineIndent=-18,
            textColor=colors.HexColor("#1e293b"),
            spaceAfter=4,
        )
    )
    styles.add(
        ParagraphStyle(
            name="BottomLineText",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=10.5,
            leading=14.5,
            textColor=colors.HexColor("#0f172a"),
        )
    )
    styles.add(
        ParagraphStyle(
            name="KeyNumValue",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=14,
            leading=17,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#1d4ed8"),
        )
    )
    styles.add(
        ParagraphStyle(
            name="KeyNumLabel",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.5,
            leading=11,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#0f172a"),
        )
    )
    styles.add(
        ParagraphStyle(
            name="KeyNumNote",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=7.5,
            leading=10,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#64748b"),
        )
    )
    styles.add(
        ParagraphStyle(
            name="ChartTitle",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=10.5,
            leading=13.5,
            textColor=colors.HexColor("#0f172a"),
            spaceBefore=6,
            spaceAfter=2,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            name="SmallGrey",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=10.5,
            textColor=colors.HexColor("#64748b"),
            spaceAfter=4,
        )
    )
    return styles


def _section_heading(title: str, key: str, styles: StyleSheet1) -> Paragraph:
    para = Paragraph(_safe_text(title), styles["SectionHeading"])
    para._toc_key = key  # type: ignore[attr-defined]
    return para


def _status_box(status: str, note: str, styles: StyleSheet1) -> Table:
    is_alert = status in {"error", "refused"}
    bg = colors.HexColor("#fef2f2" if is_alert else "#fffbeb")
    bd = colors.HexColor("#fca5a5" if is_alert else "#fde68a")
    fg = "#991b1b" if is_alert else "#92400e"
    markup = f'<font color="{fg}"><b>Status ({_safe_text(status)}):</b> {_safe_text(note)}</font>'
    tbl = Table([[Paragraph(markup, styles["StatusNote"])]], colWidths=[CONTENT_WIDTH])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), bg),
                ("BOX", (0, 0), (-1, -1), 0.75, bd),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return tbl


def _load_report_image_flowable(
    image: ReportImage,
    report_dir: Path | None,
    max_width: float,
    max_height: float,
) -> Image | None:
    """Open a local ReportImage via Pillow, re-encode to PNG in memory, and scale to fit."""
    img_path = resolve_image_path(image, report_dir)
    if img_path is None:
        return None
    try:
        with PILImage.open(img_path) as pil_img:
            if pil_img.mode in ("CMYK", "P", "LA", "YCbCr", "LAB", "HSV"):
                converted = pil_img.convert("RGBA" if "A" in pil_img.mode else "RGB")
            elif pil_img.mode not in ("RGB", "RGBA", "L"):
                converted = pil_img.convert("RGB")
            else:
                converted = pil_img
            iw, ih = converted.size
            if iw <= 0 or ih <= 0:
                return None
            buf = io.BytesIO()
            converted.save(buf, format="PNG")
            buf.seek(0)
        scale = min(max_width / iw, max_height / ih)
        return Image(buf, width=iw * scale, height=ih * scale)
    except Exception:
        return None


def _image_attribution_paragraph(image: ReportImage, styles: StyleSheet1) -> Paragraph:
    """Build caption + credit + license + source URL in small grey text."""
    parts: list[str] = []
    caption = image_caption_text(image)
    if caption:
        parts.append(_safe_text(caption))
    credit = (image.credit or "").strip()
    if credit:
        parts.append(f"Credit: {_safe_text(credit)}")
    lic = (image.license or "").strip()
    if lic:
        if image.license_url:
            parts.append(
                f'License: <a href="{_safe_url(image.license_url)}" color="#475569">'
                f"<u>{_safe_text(lic)}</u></a>"
            )
        else:
            parts.append(f"License: {_safe_text(lic)}")
    src_url = (image.source_url or "").strip()
    if src_url:
        parts.append(
            f'Source: <a href="{_safe_url(src_url)}" color="#475569">'
            f"<u>{_safe_text(src_url)}</u></a>"
        )
    return Paragraph(" | ".join(parts), styles["SmallGrey"])


def _build_image_block(
    image: ReportImage,
    report_dir: Path | None,
    styles: StyleSheet1,
    max_width: float = 4.5 * inch,
    max_height: float = 3.2 * inch,
) -> list[Flowable]:
    img_flowable = _load_report_image_flowable(image, report_dir, max_width, max_height)
    if img_flowable is None:
        return []
    img_flowable.hAlign = "LEFT"
    return [
        KeepTogether(
            [
                Spacer(1, 4),
                img_flowable,
                Spacer(1, 3),
                _image_attribution_paragraph(image, styles),
                Spacer(1, 6),
            ]
        )
    ]


def _build_cover(
    report: Report,
    styles: StyleSheet1,
    hero_image: ReportImage | None = None,
    report_dir: Path | None = None,
) -> list[Flowable]:
    flowables: list[Flowable] = []

    hero_flowable: Image | None = None
    if hero_image is not None:
        hero_flowable = _load_report_image_flowable(
            hero_image, report_dir, CONTENT_WIDTH, 2.6 * inch
        )

    if hero_flowable is not None and hero_image is not None:
        hero_flowable.hAlign = "LEFT"
        flowables.append(hero_flowable)
        flowables.append(Spacer(1, 4))
        flowables.append(_image_attribution_paragraph(hero_image, styles))
        flowables.append(Spacer(1, 0.2 * inch))
    else:
        img_bytes = load_header_image_bytes()
        if img_bytes:
            reader = ImageReader(io.BytesIO(img_bytes))
            iw, ih = reader.getSize()
            if iw > 0 and ih > 0:
                max_h = 2.6 * inch
                scale = min(CONTENT_WIDTH / iw, max_h / ih)
                flowables.append(Image(io.BytesIO(img_bytes), width=iw * scale, height=ih * scale))
                flowables.append(Spacer(1, 0.28 * inch))

    flowables.append(Paragraph("A.I. Medical Scientist Report", styles["CoverKicker"]))
    flowables.append(Paragraph(_safe_text(report.topic), styles["CoverTitle"]))
    flowables.append(
        HRFlowable(width="100%", thickness=1.0, color=colors.HexColor("#cbd5e1"), spaceAfter=14)
    )

    meta_rows = [
        ("Mode", format_mode_label(report)),
        ("Generated", format_generated_date(report)),
        ("Model", format_model_label(report)),
        ("Sources Retrieved", str(len(report.sources))),
        ("Clinical Trials", str(len(report.trials))),
    ]
    for label, value in meta_rows:
        flowables.append(
            Paragraph(
                f"<b>{_safe_text(label)}:</b> {_safe_text(value)}",
                styles["CoverMeta"],
            )
        )

    flowables.append(Spacer(1, 0.45 * inch))
    flowables.append(
        HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#e2e8f0"), spaceAfter=8)
    )
    flowables.append(
        Paragraph(
            "Open-source software released under the MIT License — "
            '<a href="https://github.com/joecodecreations/AIMedicalScientist" color="#1d4ed8">'
            "<u>github.com/joecodecreations/AIMedicalScientist</u></a>",
            styles["CoverFooter"],
        )
    )
    flowables.append(PageBreak())
    return flowables


def _build_insights_page(
    report: Report,
    citation_index: dict[str, int],
    styles: StyleSheet1,
) -> list[Flowable]:
    if not has_insights(report) or report.insights is None:
        return []

    flowables: list[Flowable] = [_section_heading("Insights", "sec_insights", styles)]
    headline = (report.insights.headline or "").strip()
    if headline:
        box = Table(
            [
                [
                    Paragraph(
                        f'<font color="#1d4ed8"><b>Bottom line:</b></font> {_safe_text(headline)}',
                        styles["BottomLineText"],
                    )
                ]
            ],
            colWidths=[CONTENT_WIDTH],
        )
        box.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#eff6ff")),
                    ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#93c5fd")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 10),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                    ("TOPPADDING", (0, 0), (-1, -1), 8),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ]
            )
        )
        flowables.append(box)
        flowables.append(Spacer(1, 10))

    for _kind, group_label, items in group_insights_by_kind(report.insights):
        flowables.append(Paragraph(_safe_text(group_label), styles["CategoryHeading"]))
        for item in items:
            nums = citation_numbers(item.source_ids, citation_index)
            cite_str = " " + " ".join(f"[{n}]" for n in nums) if nums else ""
            unv_str = ' <font color="#991b1b">[unverified]</font>' if item.unverified else ""
            title_markup = f"{_safe_text(item.title)}{_safe_text(cite_str)}{unv_str}"
            block: list[Flowable] = [Paragraph(title_markup, styles["FindingTitle"])]
            if item.text:
                block.append(Paragraph(_safe_text(item.text), styles["BodyTextAIMS"]))
            flowables.append(KeepTogether(block))

    flowables.append(PageBreak())
    return flowables


def _build_key_numbers(key_numbers: list[KeyNumber], styles: StyleSheet1) -> list[Flowable]:
    if not key_numbers:
        return []

    cols = min(len(key_numbers), 3)
    col_width = CONTENT_WIDTH / cols
    rows: list[list[Any]] = []
    for i in range(0, len(key_numbers), cols):
        chunk = key_numbers[i : i + cols]
        row_cells: list[Any] = []
        for kn in chunk:
            cell_parts: list[Flowable] = [
                Paragraph(_safe_text(kn.value), styles["KeyNumValue"]),
                Paragraph(_safe_text(kn.label), styles["KeyNumLabel"]),
            ]
            if kn.note:
                cell_parts.append(Paragraph(_safe_text(kn.note), styles["KeyNumNote"]))
            row_cells.append(cell_parts)
        while len(row_cells) < cols:
            row_cells.append("")
        rows.append(row_cells)

    tbl = Table(rows, colWidths=[col_width] * cols)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    return [tbl, Spacer(1, 10)]


def _draw_legend(
    drawing: Drawing,
    items: list[tuple[str, str]],
    x_start: float,
    y_top: float,
    max_width: float,
) -> None:
    """Draw a compact horizontal legend along the top of a chart Drawing."""
    x = x_start
    y = y_top
    for label, hex_color in items:
        short = _safe_plain(truncate_label(label, 18))
        item_w = 14 + len(short) * 4.6 + 10
        if x + item_w > x_start + max_width and x > x_start:
            x = x_start
            y -= 11
        drawing.add(
            Rect(
                x,
                y - 2,
                8,
                8,
                fillColor=colors.HexColor(hex_color),
                strokeColor=None,
            )
        )
        drawing.add(
            String(
                x + 11,
                y - 1,
                short,
                fontName="Helvetica",
                fontSize=7.5,
                fillColor=colors.HexColor("#334155"),
            )
        )
        x += item_w


def _draw_bar_chart(chart: Chart, width: float, height: float) -> Drawing:
    d = Drawing(width, height)
    categories = chart.categories
    series = chart.series
    if not categories or not series:
        raise ValueError("Empty chart data")

    has_legend = len(series) >= 2
    left = 44.0
    right = 14.0
    bottom = 34.0
    top = 26.0 if has_legend else 14.0
    plot_w = width - left - right
    plot_h = height - bottom - top

    all_vals = [v for s in series for v in s.values[: len(categories)] if math.isfinite(v)]
    max_val = max(all_vals, default=0.0)
    ticks = nice_ticks(max_val, target_count=4)
    y_max = ticks[-1] if ticks[-1] > 0 else 1.0

    # Gridlines & y-axis labels
    for t in ticks:
        y = bottom + (t / y_max) * plot_h
        d.add(
            Line(left, y, left + plot_w, y, strokeColor=colors.HexColor("#e2e8f0"), strokeWidth=0.5)
        )
        d.add(
            String(
                left - 4,
                y - 2.5,
                format_number(t),
                fontName="Helvetica",
                fontSize=7,
                textAnchor="end",
                fillColor=colors.HexColor("#64748b"),
            )
        )

    # Axes
    d.add(
        Line(
            left,
            bottom,
            left + plot_w,
            bottom,
            strokeColor=colors.HexColor("#94a3b8"),
            strokeWidth=0.8,
        )
    )
    d.add(
        Line(
            left,
            bottom,
            left,
            bottom + plot_h,
            strokeColor=colors.HexColor("#94a3b8"),
            strokeWidth=0.8,
        )
    )

    n_cats = len(categories)
    n_ser = len(series)
    group_w = plot_w / n_cats
    bar_pad = group_w * 0.18
    usable_w = max(group_w - 2 * bar_pad, 4.0)
    bar_w = usable_w / n_ser

    for ci, cat in enumerate(categories):
        gx = left + ci * group_w + bar_pad
        for si, s in enumerate(series):
            val = s.values[ci] if ci < len(s.values) and math.isfinite(s.values[ci]) else 0.0
            val = max(val, 0.0)
            bh = (val / y_max) * plot_h
            bx = gx + si * bar_w
            col = series_color(chart, si if n_ser > 1 else ci, s.name if n_ser > 1 else cat)
            d.add(
                Rect(
                    bx,
                    bottom,
                    max(bar_w - 1.5, 2.0),
                    bh,
                    fillColor=colors.HexColor(col),
                    strokeColor=None,
                )
            )
            if val > 0:
                d.add(
                    String(
                        bx + bar_w / 2,
                        bottom + bh + 2.5,
                        format_number(val),
                        fontName="Helvetica",
                        fontSize=6.8,
                        textAnchor="middle",
                        fillColor=colors.HexColor("#334155"),
                    )
                )
        d.add(
            String(
                left + (ci + 0.5) * group_w,
                bottom - 11,
                _safe_plain(truncate_label(cat, 14)),
                fontName="Helvetica",
                fontSize=7.2,
                textAnchor="middle",
                fillColor=colors.HexColor("#334155"),
            )
        )

    if has_legend:
        legend_items = [(s.name, series_color(chart, i, s.name)) for i, s in enumerate(series)]
        _draw_legend(d, legend_items, left, height - 10, plot_w)

    return d


def _draw_hbar_chart(chart: Chart, width: float, height: float) -> Drawing:
    d = Drawing(width, height)
    categories = chart.categories
    series = chart.series
    if not categories or not series:
        raise ValueError("Empty chart data")

    has_legend = len(series) >= 2
    left = 108.0
    right = 34.0
    bottom = 22.0
    top = 24.0 if has_legend else 10.0
    plot_w = width - left - right
    plot_h = height - bottom - top

    all_vals = [v for s in series for v in s.values[: len(categories)] if math.isfinite(v)]
    max_val = max(all_vals, default=0.0)
    ticks = nice_ticks(max_val, target_count=4)
    x_max = ticks[-1] if ticks[-1] > 0 else 1.0

    for t in ticks:
        x = left + (t / x_max) * plot_w
        d.add(
            Line(
                x,
                bottom,
                x,
                bottom + plot_h,
                strokeColor=colors.HexColor("#e2e8f0"),
                strokeWidth=0.5,
            )
        )
        d.add(
            String(
                x,
                bottom - 10,
                format_number(t),
                fontName="Helvetica",
                fontSize=7,
                textAnchor="middle",
                fillColor=colors.HexColor("#64748b"),
            )
        )

    d.add(
        Line(
            left,
            bottom,
            left,
            bottom + plot_h,
            strokeColor=colors.HexColor("#94a3b8"),
            strokeWidth=0.8,
        )
    )
    d.add(
        Line(
            left,
            bottom,
            left + plot_w,
            bottom,
            strokeColor=colors.HexColor("#94a3b8"),
            strokeWidth=0.8,
        )
    )

    n_cats = len(categories)
    n_ser = len(series)
    row_h = plot_h / n_cats
    pad = row_h * 0.16
    bar_h = max((row_h - 2 * pad) / n_ser, 3.0)

    for ci, cat in enumerate(categories):
        row_top = bottom + plot_h - ci * row_h - pad
        for si, s in enumerate(series):
            val = s.values[ci] if ci < len(s.values) and math.isfinite(s.values[ci]) else 0.0
            val = max(val, 0.0)
            bw = (val / x_max) * plot_w
            by = row_top - (si + 1) * bar_h
            col = series_color(chart, si if n_ser > 1 else ci, s.name if n_ser > 1 else cat)
            d.add(
                Rect(
                    left,
                    by,
                    bw,
                    max(bar_h - 1.2, 2.0),
                    fillColor=colors.HexColor(col),
                    strokeColor=None,
                )
            )
            d.add(
                String(
                    left + bw + 3,
                    by + bar_h * 0.25,
                    format_number(val),
                    fontName="Helvetica",
                    fontSize=6.8,
                    fillColor=colors.HexColor("#334155"),
                )
            )
        d.add(
            String(
                left - 5,
                bottom + plot_h - (ci + 0.5) * row_h - 2.5,
                _safe_plain(truncate_label(cat, 20)),
                fontName="Helvetica",
                fontSize=7.2,
                textAnchor="end",
                fillColor=colors.HexColor("#334155"),
            )
        )

    if has_legend:
        legend_items = [(s.name, series_color(chart, i, s.name)) for i, s in enumerate(series)]
        _draw_legend(d, legend_items, left, height - 10, plot_w)

    return d


def _draw_stacked_bar_chart(chart: Chart, width: float, height: float) -> Drawing:
    d = Drawing(width, height)
    categories = chart.categories
    series = chart.series
    if not categories or not series:
        raise ValueError("Empty chart data")

    has_legend = len(series) >= 2
    left = 44.0
    right = 14.0
    bottom = 34.0
    top = 26.0 if has_legend else 14.0
    plot_w = width - left - right
    plot_h = height - bottom - top

    totals = [
        sum(
            max(s.values[ci], 0.0)
            for s in series
            if ci < len(s.values) and math.isfinite(s.values[ci])
        )
        for ci in range(len(categories))
    ]
    max_val = max(totals, default=0.0)
    ticks = nice_ticks(max_val, target_count=4)
    y_max = ticks[-1] if ticks[-1] > 0 else 1.0

    for t in ticks:
        y = bottom + (t / y_max) * plot_h
        d.add(
            Line(left, y, left + plot_w, y, strokeColor=colors.HexColor("#e2e8f0"), strokeWidth=0.5)
        )
        d.add(
            String(
                left - 4,
                y - 2.5,
                format_number(t),
                fontName="Helvetica",
                fontSize=7,
                textAnchor="end",
                fillColor=colors.HexColor("#64748b"),
            )
        )

    d.add(
        Line(
            left,
            bottom,
            left + plot_w,
            bottom,
            strokeColor=colors.HexColor("#94a3b8"),
            strokeWidth=0.8,
        )
    )
    d.add(
        Line(
            left,
            bottom,
            left,
            bottom + plot_h,
            strokeColor=colors.HexColor("#94a3b8"),
            strokeWidth=0.8,
        )
    )

    n_cats = len(categories)
    group_w = plot_w / n_cats
    bar_w = max(group_w * 0.56, 6.0)

    for ci, cat in enumerate(categories):
        bx = left + (ci + 0.5) * group_w - bar_w / 2
        cur_y = bottom
        for si, s in enumerate(series):
            val = s.values[ci] if ci < len(s.values) and math.isfinite(s.values[ci]) else 0.0
            val = max(val, 0.0)
            seg_h = (val / y_max) * plot_h
            if seg_h > 0:
                col = series_color(chart, si, s.name)
                d.add(
                    Rect(bx, cur_y, bar_w, seg_h, fillColor=colors.HexColor(col), strokeColor=None)
                )
                cur_y += seg_h
        if totals[ci] > 0:
            d.add(
                String(
                    bx + bar_w / 2,
                    cur_y + 2.5,
                    format_number(totals[ci]),
                    fontName="Helvetica",
                    fontSize=6.8,
                    textAnchor="middle",
                    fillColor=colors.HexColor("#334155"),
                )
            )
        d.add(
            String(
                left + (ci + 0.5) * group_w,
                bottom - 11,
                _safe_plain(truncate_label(cat, 14)),
                fontName="Helvetica",
                fontSize=7.2,
                textAnchor="middle",
                fillColor=colors.HexColor("#334155"),
            )
        )

    if has_legend:
        legend_items = [(s.name, series_color(chart, i, s.name)) for i, s in enumerate(series)]
        _draw_legend(d, legend_items, left, height - 10, plot_w)

    return d


def _draw_line_chart(chart: Chart, width: float, height: float) -> Drawing:
    d = Drawing(width, height)
    categories = chart.categories
    series = chart.series
    if not categories or not series:
        raise ValueError("Empty chart data")

    has_legend = len(series) >= 2
    left = 44.0
    right = 18.0
    bottom = 34.0
    top = 26.0 if has_legend else 14.0
    plot_w = width - left - right
    plot_h = height - bottom - top

    all_vals = [v for s in series for v in s.values[: len(categories)] if math.isfinite(v)]
    max_val = max(all_vals, default=0.0)
    ticks = nice_ticks(max_val, target_count=4)
    y_max = ticks[-1] if ticks[-1] > 0 else 1.0

    for t in ticks:
        y = bottom + (t / y_max) * plot_h
        d.add(
            Line(left, y, left + plot_w, y, strokeColor=colors.HexColor("#e2e8f0"), strokeWidth=0.5)
        )
        d.add(
            String(
                left - 4,
                y - 2.5,
                format_number(t),
                fontName="Helvetica",
                fontSize=7,
                textAnchor="end",
                fillColor=colors.HexColor("#64748b"),
            )
        )

    d.add(
        Line(
            left,
            bottom,
            left + plot_w,
            bottom,
            strokeColor=colors.HexColor("#94a3b8"),
            strokeWidth=0.8,
        )
    )
    d.add(
        Line(
            left,
            bottom,
            left,
            bottom + plot_h,
            strokeColor=colors.HexColor("#94a3b8"),
            strokeWidth=0.8,
        )
    )

    n_cats = len(categories)

    def _x_pos(idx: int) -> float:
        if n_cats == 1:
            return left + plot_w / 2
        return left + (idx / (n_cats - 1)) * plot_w

    for si, s in enumerate(series):
        col = colors.HexColor(series_color(chart, si, s.name))
        pts: list[float] = []
        for ci in range(n_cats):
            val = s.values[ci] if ci < len(s.values) and math.isfinite(s.values[ci]) else 0.0
            val = max(val, 0.0)
            px = _x_pos(ci)
            py = bottom + (val / y_max) * plot_h
            pts.extend([px, py])
        if len(pts) >= 4:
            d.add(PolyLine(pts, strokeColor=col, strokeWidth=1.6))
        for ci in range(n_cats):
            val = s.values[ci] if ci < len(s.values) and math.isfinite(s.values[ci]) else 0.0
            val = max(val, 0.0)
            px = _x_pos(ci)
            py = bottom + (val / y_max) * plot_h
            d.add(Circle(px, py, 2.5, fillColor=col, strokeColor=colors.white, strokeWidth=0.6))
            if len(series) == 1:
                d.add(
                    String(
                        px,
                        py + 4.5,
                        format_number(val),
                        fontName="Helvetica",
                        fontSize=6.8,
                        textAnchor="middle",
                        fillColor=colors.HexColor("#334155"),
                    )
                )

    step = max(1, math.ceil(n_cats / 8))
    for ci in range(0, n_cats, step):
        d.add(
            String(
                _x_pos(ci),
                bottom - 11,
                _safe_plain(truncate_label(categories[ci], 12)),
                fontName="Helvetica",
                fontSize=7.2,
                textAnchor="middle",
                fillColor=colors.HexColor("#334155"),
            )
        )

    if has_legend:
        legend_items = [(s.name, series_color(chart, i, s.name)) for i, s in enumerate(series)]
        _draw_legend(d, legend_items, left, height - 10, plot_w)

    return d


def _draw_donut_chart(chart: Chart, width: float, height: float) -> Drawing:
    d = Drawing(width, height)
    categories = chart.categories
    series = chart.series
    if not categories or not series:
        raise ValueError("Empty chart data")

    values = [
        max(series[0].values[i], 0.0)
        if i < len(series[0].values) and math.isfinite(series[0].values[i])
        else 0.0
        for i in range(len(categories))
    ]
    total = sum(values)
    if total <= 0:
        raise ValueError("Donut chart total is zero")

    radius = min(height * 0.40, 62.0)
    cx = radius + 28.0
    cy = height / 2.0

    angle = 90.0
    for idx, (cat, val) in enumerate(zip(categories, values, strict=False)):
        if val <= 0:
            continue
        sweep = (val / total) * 360.0
        col = colors.HexColor(series_color(chart, idx, cat))
        d.add(
            Wedge(
                cx,
                cy,
                radius,
                angle - sweep,
                angle,
                fillColor=col,
                strokeColor=colors.white,
                strokeWidth=1.0,
            )
        )
        angle -= sweep

    # Donut hole
    d.add(Circle(cx, cy, radius * 0.54, fillColor=colors.white, strokeColor=None))
    d.add(
        String(
            cx,
            cy - 3,
            format_number(total),
            fontName="Helvetica-Bold",
            fontSize=9,
            textAnchor="middle",
            fillColor=colors.HexColor("#0f172a"),
        )
    )

    # Right-side legend with values & percentages
    lx = cx + radius + 24.0
    ly = height - 22.0
    for idx, (cat, val) in enumerate(zip(categories, values, strict=False)):
        if ly < 10:
            break
        pct = (val / total) * 100.0
        col = colors.HexColor(series_color(chart, idx, cat))
        d.add(Rect(lx, ly - 2, 8, 8, fillColor=col, strokeColor=None))
        label_txt = f"{_safe_plain(truncate_label(cat, 24))}: {format_number(val)} ({pct:.0f}%)"
        d.add(
            String(
                lx + 12,
                ly - 1,
                label_txt,
                fontName="Helvetica",
                fontSize=7.8,
                fillColor=colors.HexColor("#334155"),
            )
        )
        ly -= 14.0

    return d


def _chart_fallback_table(chart: Chart, styles: StyleSheet1) -> Table:
    headers = [Paragraph("Category", styles["TableHeader"])] + [
        Paragraph(_safe_text(s.name or "Value"), styles["TableHeader"]) for s in chart.series
    ]
    rows: list[list[Flowable]] = [headers]
    for ci, cat in enumerate(chart.categories):
        row = [Paragraph(_safe_text(cat), styles["TableCell"])]
        for s in chart.series:
            val = s.values[ci] if ci < len(s.values) else 0.0
            row.append(Paragraph(_safe_text(format_number(val)), styles["TableCell"]))
        rows.append(row)

    n_cols = max(len(headers), 1)
    tbl = Table(rows, colWidths=[CONTENT_WIDTH / n_cols] * n_cols, repeatRows=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return tbl


def _should_use_horizontal_bars(chart: Chart) -> bool:
    """Use horizontal bars when vertical x-axis labels would collide."""
    return len(chart.categories) > 6 or any(len(cat) > 12 for cat in chart.categories)


def _draw_horizontal_bar_chart(
    chart: Chart, width: float, height: float, *, stacked: bool = False
) -> Drawing:
    """Draw a horizontal bar or stacked-bar chart using ReportLab HorizontalBarChart."""
    d = Drawing(width, height)
    categories = chart.categories
    series = chart.series
    if not categories or not series:
        raise ValueError("Empty chart data")

    has_legend = stacked or len(series) >= 2
    labels = [_safe_plain(truncate_label(cat, 34)) for cat in categories]
    max_label_len = max((len(lbl) for lbl in labels), default=8)
    left = min(195.0, max(72.0, max_label_len * 4.5 + 14.0))
    right = 34.0
    bottom = 22.0
    top = 26.0 if has_legend else 10.0
    plot_w = max(width - left - right, 80.0)
    plot_h = max(height - bottom - top, 40.0)

    n_cats = len(categories)
    # Reverse so the first category appears at the top.
    rev_labels = list(reversed(labels))
    data: list[list[float]] = []
    for s in series:
        row_vals = [
            max(s.values[ci], 0.0) if ci < len(s.values) and math.isfinite(s.values[ci]) else 0.0
            for ci in range(n_cats)
        ]
        data.append(list(reversed(row_vals)))

    if stacked:
        totals = [sum(s_vals[i] for s_vals in data) for i in range(n_cats)]
        max_val = max(totals, default=0.0)
    else:
        max_val = max((v for s_vals in data for v in s_vals), default=0.0)

    ticks = nice_ticks(max_val, target_count=4)
    x_max = ticks[-1] if ticks[-1] > 0 else 1.0

    bc = HorizontalBarChart()
    bc.x = left
    bc.y = bottom
    bc.width = plot_w
    bc.height = plot_h
    bc.data = data
    bc.strokeColor = None
    bc.bars.strokeColor = None
    bc.bars.strokeWidth = 0

    if stacked:
        bc.categoryAxis.style = "stacked"

    bc.categoryAxis.categoryNames = rev_labels
    bc.categoryAxis.labels.boxAnchor = "e"
    bc.categoryAxis.labels.dx = -5
    bc.categoryAxis.labels.fontName = "Helvetica"
    bc.categoryAxis.labels.fontSize = 7.2
    bc.categoryAxis.labels.fillColor = colors.HexColor("#334155")
    bc.categoryAxis.strokeColor = colors.HexColor("#94a3b8")
    bc.categoryAxis.strokeWidth = 0.8
    bc.categoryAxis.tickLeft = 0
    bc.categoryAxis.tickRight = 0

    bc.valueAxis.valueMin = 0
    bc.valueAxis.valueMax = x_max
    if len(ticks) >= 2:
        bc.valueAxis.valueStep = ticks[1] - ticks[0]
    bc.valueAxis.labels.fontName = "Helvetica"
    bc.valueAxis.labels.fontSize = 7
    bc.valueAxis.labels.fillColor = colors.HexColor("#64748b")
    bc.valueAxis.labelTextFormat = lambda v: format_number(v)
    bc.valueAxis.strokeColor = colors.HexColor("#94a3b8")
    bc.valueAxis.strokeWidth = 0.8
    bc.valueAxis.visibleGrid = True
    bc.valueAxis.gridStrokeColor = colors.HexColor("#e2e8f0")
    bc.valueAxis.gridStrokeWidth = 0.5

    if len(series) == 1 and not stacked:
        for rev_i in range(n_cats):
            orig_i = n_cats - 1 - rev_i
            col = series_color(chart, orig_i, categories[orig_i])
            bc.bars[(0, rev_i)].fillColor = colors.HexColor(col)
    else:
        for si, s in enumerate(series):
            col = series_color(chart, si, s.name)
            bc.bars[si].fillColor = colors.HexColor(col)

    if not stacked:
        bc.barLabelFormat = lambda v: format_number(v) if v > 0 else ""
        bc.barLabels.nudge = 4
        bc.barLabels.boxAnchor = "w"
        bc.barLabels.fontName = "Helvetica"
        bc.barLabels.fontSize = 6.8
        bc.barLabels.fillColor = colors.HexColor("#334155")

    d.add(bc)

    if stacked:
        row_h = plot_h / n_cats
        for rev_i, total in enumerate(totals):
            if total > 0:
                tx = left + (total / x_max) * plot_w + 3
                ty = bottom + (rev_i + 0.5) * row_h - 2.5
                d.add(
                    String(
                        tx,
                        ty,
                        format_number(total),
                        fontName="Helvetica",
                        fontSize=6.8,
                        fillColor=colors.HexColor("#334155"),
                    )
                )

    if has_legend:
        legend_items = [(s.name, series_color(chart, i, s.name)) for i, s in enumerate(series)]
        _draw_legend(d, legend_items, left, height - 10, plot_w)

    return d


def _build_chart_flowables(chart: Chart, styles: StyleSheet1) -> list[Flowable]:
    block: list[Flowable] = [Paragraph(_safe_text(chart.title), styles["ChartTitle"])]
    if chart.subtitle:
        block.append(Paragraph(_safe_text(chart.subtitle), styles["SmallGrey"]))

    chart_width = CONTENT_WIDTH
    use_horizontal = chart.kind in {"bar", "stacked_bar"} and _should_use_horizontal_bars(chart)
    if chart.kind == "hbar" or use_horizontal:
        row_h = (
            20.0
            if chart.kind == "stacked_bar" or len(chart.series) <= 1
            else max(20.0, 12.0 * len(chart.series))
        )
        chart_height = max(130.0, min(420.0, 48.0 + len(chart.categories) * row_h))
    elif chart.kind == "donut":
        chart_height = 155.0
    else:
        chart_height = 175.0

    try:
        if chart.kind == "bar":
            visual: Flowable = (
                _draw_horizontal_bar_chart(chart, chart_width, chart_height, stacked=False)
                if use_horizontal
                else _draw_bar_chart(chart, chart_width, chart_height)
            )
        elif chart.kind == "hbar":
            visual = _draw_hbar_chart(chart, chart_width, chart_height)
        elif chart.kind == "line":
            visual = _draw_line_chart(chart, chart_width, chart_height)
        elif chart.kind == "stacked_bar":
            visual = (
                _draw_horizontal_bar_chart(chart, chart_width, chart_height, stacked=True)
                if use_horizontal
                else _draw_stacked_bar_chart(chart, chart_width, chart_height)
            )
        elif chart.kind == "donut":
            visual = _draw_donut_chart(chart, chart_width, chart_height)
        else:
            raise ValueError(f"Unsupported chart kind: {chart.kind}")
    except Exception:
        visual = _chart_fallback_table(chart, styles)

    block.append(visual)
    if chart.source_note:
        block.append(Spacer(1, 3))
        block.append(Paragraph(_safe_text(chart.source_note), styles["SmallGrey"]))
    block.append(Spacer(1, 8))
    return [KeepTogether(block)]


def _build_finding_flowables(
    finding: Finding,
    citation_index: dict[str, int],
    styles: StyleSheet1,
) -> list[Flowable]:
    items: list[Flowable] = []
    nums = citation_numbers(finding.source_ids, citation_index)
    cite_str = " " + " ".join(f"[{n}]" for n in nums) if nums else ""
    ev_color = _EVIDENCE_COLORS.get(finding.evidence_level, "#475569")
    ev_text = evidence_label(finding.evidence_level)

    title_markup = (
        f"{_safe_text(finding.title)}"
        f"{_safe_text(cite_str)} "
        f'<font color="{ev_color}">[{_safe_text(ev_text)}]</font>'
    )
    items.append(Paragraph(title_markup, styles["FindingTitle"]))

    if finding.unverified:
        items.append(
            Paragraph(
                "Warning: Not supported by a retrieved source.",
                styles["WarningText"],
            )
        )

    if finding.summary:
        items.append(Paragraph(_safe_text(finding.summary), styles["BodyTextAIMS"]))

    for detail in finding.details:
        items.append(Paragraph(f"&bull; {_safe_text(detail)}", styles["FindingBullet"]))

    items.append(Spacer(1, 4))
    return [KeepTogether(items)] if len(items) <= 6 else items


def _build_patient_resources_section(
    resources: list[PatientResource], styles: StyleSheet1
) -> list[Flowable]:
    if not resources:
        return []
    flowables: list[Flowable] = [
        _section_heading("In Plain Language", "sec_patient_resources", styles)
    ]
    for res in resources:
        if res.url:
            title_markup = (
                f'<a href="{_safe_url(res.url)}" color="#1d4ed8"><u>{_safe_text(res.title)}</u></a>'
            )
        else:
            title_markup = _safe_text(res.title)
        block: list[Flowable] = [Paragraph(title_markup, styles["FindingTitle"])]
        if res.summary:
            block.append(Paragraph(_safe_text(res.summary), styles["BodyTextAIMS"]))
        flowables.append(KeepTogether(block))
    flowables.append(Paragraph(f"Credit: {_safe_text(MEDLINEPLUS_CREDIT)}", styles["SmallGrey"]))
    flowables.append(Spacer(1, 8))
    return flowables


def _build_pipeline_trials_section(
    trials: list[PipelineTrial], styles: StyleSheet1, max_rows: int = 30
) -> list[Flowable]:
    if not trials:
        return []
    flowables: list[Flowable] = [
        _section_heading("Treatment Pipeline", "sec_pipeline", styles),
        Paragraph(_safe_text(PIPELINE_CAVEAT), styles["SmallGrey"]),
    ]
    table_style = TableStyle(
        [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]
    )
    col_widths = [
        0.85 * inch,
        1.70 * inch,
        1.15 * inch,
        1.00 * inch,
        0.90 * inch,
        0.80 * inch,
        0.60 * inch,
    ]
    remaining = max_rows
    for phase_label, trials_in_phase in group_pipeline_trials_by_phase(trials):
        if remaining <= 0:
            break
        subset = trials_in_phase[:remaining]
        remaining -= len(subset)
        flowables.append(Paragraph(_safe_text(phase_label), styles["CategoryHeading"]))
        rows: list[list[Flowable]] = [
            [
                Paragraph("NCT ID", styles["TableHeader"]),
                Paragraph("Title", styles["TableHeader"]),
                Paragraph("Interventions", styles["TableHeader"]),
                Paragraph("Sponsor", styles["TableHeader"]),
                Paragraph("Status", styles["TableHeader"]),
                Paragraph("Primary Completion", styles["TableHeader"]),
                Paragraph("Results", styles["TableHeader"]),
            ]
        ]
        for pt in subset:
            if pt.url:
                nct_cell = Paragraph(
                    f'<a href="{_safe_url(pt.url)}" color="#1d4ed8">'
                    f"<u>{_safe_text(pt.nct_id)}</u></a>",
                    styles["TableCell"],
                )
            else:
                nct_cell = Paragraph(_safe_text(pt.nct_id), styles["TableCell"])
            interventions_txt = ", ".join(pt.interventions) if pt.interventions else "N/A"
            rows.append(
                [
                    nct_cell,
                    Paragraph(_safe_text(pt.title), styles["TableCell"]),
                    Paragraph(_safe_text(interventions_txt), styles["TableCell"]),
                    Paragraph(_safe_text(pt.sponsor or "N/A"), styles["TableCell"]),
                    Paragraph(_safe_text(pt.status or "N/A"), styles["TableCell"]),
                    Paragraph(_safe_text(pt.completion_date or "N/A"), styles["TableCell"]),
                    Paragraph("Yes" if pt.has_results else "No", styles["TableCell"]),
                ]
            )
        tbl = Table(rows, colWidths=col_widths, repeatRows=1)
        tbl.setStyle(table_style)
        flowables.append(tbl)
        flowables.append(Spacer(1, 6))

    omitted = len(trials) - max_rows
    if omitted > 0:
        flowables.append(Paragraph(f"+{omitted} more in the app", styles["SmallGrey"]))
    flowables.append(Spacer(1, 6))
    return flowables


def _build_fda_approvals_section(
    approvals: list[DrugApproval], styles: StyleSheet1
) -> list[Flowable]:
    if not approvals:
        return []
    rows: list[list[Flowable]] = [
        [
            Paragraph("Brand (Generic)", styles["TableHeader"]),
            Paragraph("Sponsor", styles["TableHeader"]),
            Paragraph("Application", styles["TableHeader"]),
            Paragraph("Original Approval", styles["TableHeader"]),
            Paragraph("Latest Action", styles["TableHeader"]),
        ]
    ]
    for app in sort_approvals_newest_first(approvals):
        brand = app.brand_name.strip()
        generic = app.generic_name.strip()
        drug_label = f"{brand} ({generic})" if brand and generic else brand or generic or "N/A"
        if app.url:
            app_cell = Paragraph(
                f'<a href="{_safe_url(app.url)}" color="#1d4ed8">'
                f"<u>{_safe_text(app.application_number)}</u></a>",
                styles["TableCell"],
            )
        else:
            app_cell = Paragraph(_safe_text(app.application_number), styles["TableCell"])
        latest = app.latest_action.strip()
        if app.latest_action_date:
            latest = f"{latest} ({app.latest_action_date})" if latest else app.latest_action_date
        rows.append(
            [
                Paragraph(_safe_text(drug_label), styles["TableCell"]),
                Paragraph(_safe_text(app.sponsor or "N/A"), styles["TableCell"]),
                app_cell,
                Paragraph(_safe_text(app.approval_date or "N/A"), styles["TableCell"]),
                Paragraph(_safe_text(latest or "N/A"), styles["TableCell"]),
            ]
        )
    tbl = Table(
        rows,
        colWidths=[1.55 * inch, 1.25 * inch, 1.00 * inch, 0.95 * inch, 2.25 * inch],
        repeatRows=1,
    )
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return [
        _section_heading("FDA Approvals", "sec_fda_approvals", styles),
        Paragraph(_safe_text(FDA_APPROVALS_CAVEAT), styles["SmallGrey"]),
        tbl,
        Spacer(1, 8),
    ]


def _build_funded_research_section(
    projects: list[FundedProject],
    funding_by_year: dict[int, int],
    styles: StyleSheet1,
    max_rows: int = 15,
) -> list[Flowable]:
    if not projects:
        return []
    flowables: list[Flowable] = [_section_heading("Funded Research", "sec_funded_research", styles)]
    total_usd = total_funded_amount(projects, funding_by_year)
    if total_usd > 0:
        flowables.append(
            Paragraph(
                f"<b>Total NIH funding:</b> {_safe_text(format_currency_compact(total_usd))}",
                styles["BodyTextAIMS"],
            )
        )
    rows: list[list[Flowable]] = [
        [
            Paragraph("Title", styles["TableHeader"]),
            Paragraph("Organisation", styles["TableHeader"]),
            Paragraph("Institute", styles["TableHeader"]),
            Paragraph("Fiscal Year", styles["TableHeader"]),
            Paragraph("Award", styles["TableHeader"]),
        ]
    ]
    for proj in projects[:max_rows]:
        if proj.url:
            title_cell = Paragraph(
                f'<a href="{_safe_url(proj.url)}" color="#1d4ed8">'
                f"<u>{_safe_text(proj.title)}</u></a>",
                styles["TableCell"],
            )
        else:
            title_cell = Paragraph(_safe_text(proj.title), styles["TableCell"])
        fy_txt = str(proj.fiscal_year) if proj.fiscal_year is not None else "N/A"
        rows.append(
            [
                title_cell,
                Paragraph(_safe_text(proj.organization or "N/A"), styles["TableCell"]),
                Paragraph(_safe_text(proj.institute or "N/A"), styles["TableCell"]),
                Paragraph(_safe_text(fy_txt), styles["TableCell"]),
                Paragraph(
                    _safe_text(format_currency_compact(proj.award_amount)), styles["TableCell"]
                ),
            ]
        )
    tbl = Table(
        rows,
        colWidths=[2.45 * inch, 1.80 * inch, 0.90 * inch, 0.85 * inch, 1.00 * inch],
        repeatRows=1,
    )
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    flowables.append(tbl)
    omitted = len(projects) - max_rows
    if omitted > 0:
        flowables.append(Spacer(1, 4))
        flowables.append(Paragraph(f"+{omitted} more in the app", styles["SmallGrey"]))
    flowables.append(Spacer(1, 8))
    return flowables


def _build_gene_associations_section(
    genes: list[GeneAssociation], styles: StyleSheet1
) -> list[Flowable]:
    if not genes:
        return []
    rows: list[list[Flowable]] = [
        [
            Paragraph("Symbol", styles["TableHeader"]),
            Paragraph("Name", styles["TableHeader"]),
            Paragraph("Score", styles["TableHeader"]),
        ]
    ]
    for g in genes:
        if g.url:
            sym_cell = Paragraph(
                f'<a href="{_safe_url(g.url)}" color="#1d4ed8"><u>{_safe_text(g.symbol)}</u></a>',
                styles["TableCell"],
            )
        else:
            sym_cell = Paragraph(_safe_text(g.symbol), styles["TableCell"])
        rows.append(
            [
                sym_cell,
                Paragraph(_safe_text(g.name or "N/A"), styles["TableCell"]),
                Paragraph(_safe_text(f"{g.score:.2f}"), styles["TableCell"]),
            ]
        )
    tbl = Table(
        rows,
        colWidths=[1.3 * inch, CONTENT_WIDTH - 2.2 * inch, 0.9 * inch],
        repeatRows=1,
    )
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return [_section_heading("Gene Associations", "sec_genes", styles), tbl, Spacer(1, 8)]


def _build_known_drugs_section(drugs: list[KnownDrug], styles: StyleSheet1) -> list[Flowable]:
    if not drugs:
        return []
    rows: list[list[Flowable]] = [
        [
            Paragraph("Name", styles["TableHeader"]),
            Paragraph("Type", styles["TableHeader"]),
            Paragraph("Mechanism", styles["TableHeader"]),
            Paragraph("Max Phase", styles["TableHeader"]),
        ]
    ]
    for d in drugs:
        if d.url:
            name_cell = Paragraph(
                f'<a href="{_safe_url(d.url)}" color="#1d4ed8"><u>{_safe_text(d.name)}</u></a>',
                styles["TableCell"],
            )
        else:
            name_cell = Paragraph(_safe_text(d.name), styles["TableCell"])
        rows.append(
            [
                name_cell,
                Paragraph(_safe_text(d.drug_type or "N/A"), styles["TableCell"]),
                Paragraph(_safe_text(d.mechanism or "N/A"), styles["TableCell"]),
                Paragraph(_safe_text(format_max_phase(d.max_phase)), styles["TableCell"]),
            ]
        )
    tbl = Table(
        rows,
        colWidths=[1.5 * inch, 1.2 * inch, CONTENT_WIDTH - 3.6 * inch, 0.9 * inch],
        repeatRows=1,
    )
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return [_section_heading("Known Drugs", "sec_drugs", styles), tbl, Spacer(1, 8)]


def _build_adverse_events_section(
    events: list[AdverseEventCount], styles: StyleSheet1
) -> list[Flowable]:
    if not events:
        return []
    rows: list[list[Flowable]] = [
        [
            Paragraph("Term", styles["TableHeader"]),
            Paragraph("Count", styles["TableHeader"]),
        ]
    ]
    for ev in events:
        rows.append(
            [
                Paragraph(_safe_text(ev.term), styles["TableCell"]),
                Paragraph(_safe_text(format_number(ev.count)), styles["TableCell"]),
            ]
        )
    tbl = Table(
        rows,
        colWidths=[CONTENT_WIDTH - 1.4 * inch, 1.4 * inch],
        repeatRows=1,
    )
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return [
        _section_heading("Adverse-Event Reports", "sec_adverse_events", styles),
        Paragraph(_safe_text(FAERS_CAVEAT), styles["SmallGrey"]),
        tbl,
        Spacer(1, 8),
    ]


def _build_reference_paragraph(idx: int, src: Source, styles: StyleSheet1) -> Paragraph:
    parts: list[str] = []
    if src.url:
        parts.append(
            f'<a href="{_safe_url(src.url)}" color="#1d4ed8"><u>{_safe_text(src.title)}</u></a>'
        )
    else:
        parts.append(_safe_text(src.title))

    authors = format_authors_short(src.authors)
    if authors:
        parts.append(_safe_text(authors))

    pub_bits: list[str] = []
    if src.journal:
        pub_bits.append(f"<i>{_safe_text(src.journal)}</i>")
    if src.year:
        pub_bits.append(f"({_safe_text(str(src.year))})")
    if pub_bits:
        parts.append(" ".join(pub_bits))

    parts.append(f"[{_safe_text(src.id)}]")

    tags = source_tags(src)
    if tags:
        parts.append(" ".join(f"[{_safe_text(tag)}]" for tag in tags))

    return Paragraph(f"<b>[{idx}]</b> " + ". ".join(parts), styles["ReferenceItem"])


def render_pdf(report: Report, path: Path, report_dir: Path | None = None) -> None:
    """Render a Report to a multi-page ReportLab Platypus PDF on US Letter."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    styles = _build_styles()
    ordered_sources, citation_index = build_citation_index(report)
    c_rows = compound_rows(report.compound)
    hero_image, inline_images_by_section, gallery_images = partition_images(report)
    top_charts, charts_by_section = partition_charts(report)

    story: list[Flowable] = []

    # 1. Cover page
    story.extend(_build_cover(report, styles, hero_image=hero_image, report_dir=report_dir))

    # 2. Table of Contents page
    story.append(Paragraph("Table of Contents", styles["TOCTitle"]))
    toc = TableOfContents()
    toc.levelStyles = [
        ParagraphStyle(
            name="TOCLevel0",
            fontName="Helvetica",
            fontSize=10,
            leading=15,
            leftIndent=6,
            firstLineIndent=-6,
            spaceBefore=2,
            textColor=colors.HexColor("#1e293b"),
        )
    ]
    story.append(toc)
    story.append(PageBreak())

    # 3. Insights page (if present)
    story.extend(_build_insights_page(report, citation_index, styles))

    # 4. Key numbers, report-level charts, and patient resources ("In Plain Language")
    story.extend(_build_key_numbers(report.key_numbers, styles))
    for chart in top_charts:
        story.extend(_build_chart_flowables(chart, styles))
    story.extend(_build_patient_resources_section(report.patient_resources, styles))

    # 5. Overview
    if report.overview:
        story.append(_section_heading("Overview", "sec_overview", styles))
        story.append(Paragraph(_safe_text(report.overview), styles["BodyTextAIMS"]))
        story.append(Spacer(1, 6))

    # 6. Compound facts
    if c_rows:
        story.append(_section_heading("Compound Facts", "sec_compound", styles))
        comp_table_data: list[list[Flowable]] = [
            [
                Paragraph("Property", styles["TableHeader"]),
                Paragraph("Value", styles["TableHeader"]),
            ]
        ]
        for label, value in c_rows:
            if label == "PubChem Record" and value.startswith(("http://", "https://")):
                val_para = Paragraph(
                    f'<a href="{_safe_url(value)}" color="#1d4ed8"><u>{_safe_text(value)}</u></a>',
                    styles["TableCell"],
                )
            else:
                val_para = Paragraph(_safe_text(value), styles["TableCell"])
            comp_table_data.append(
                [Paragraph(f"<b>{_safe_text(label)}</b>", styles["TableCell"]), val_para]
            )
        comp_tbl = Table(
            comp_table_data,
            colWidths=[1.8 * inch, CONTENT_WIDTH - (1.8 * inch)],
            repeatRows=1,
        )
        comp_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        story.append(comp_tbl)
        story.append(Spacer(1, 8))

    # 7. Report sections (with section-level charts and inline images)
    for idx, section in enumerate(report.sections, start=1):
        story.append(_section_heading(section.title, f"sec_{idx}_{section.key}", styles))
        if section.description:
            story.append(Paragraph(_safe_text(section.description), styles["SectionDesc"]))

        status_note = section_status_note(section)
        if status_note:
            story.append(_status_box(section.status, status_note, styles))
            story.append(Spacer(1, 6))

        if section.summary:
            story.append(Paragraph(_safe_text(section.summary), styles["BodyTextAIMS"]))

        for chart in charts_by_section.get(section.key, []):
            story.extend(_build_chart_flowables(chart, styles))

        for img in inline_images_by_section.get(section.key, []):
            story.extend(_build_image_block(img, report_dir, styles, max_width=4.5 * inch))

        grouped = group_findings_by_category(section.findings)
        for cat_label, findings in grouped:
            if cat_label is not None:
                story.append(Paragraph(_safe_text(cat_label), styles["CategoryHeading"]))
            for finding in findings:
                story.extend(_build_finding_flowables(finding, citation_index, styles))

        if not section.findings and not status_note:
            story.append(
                Paragraph("<i>No findings recorded for this section.</i>", styles["SectionDesc"])
            )

    # 8a. Treatment Pipeline, FDA Approvals, Funded Research
    story.extend(_build_pipeline_trials_section(report.pipeline_trials, styles))
    story.extend(_build_fda_approvals_section(report.approvals, styles))
    story.extend(
        _build_funded_research_section(report.funded_projects, report.funding_by_year, styles)
    )

    # 8. Clinical Trials table
    if report.trials:
        story.append(_section_heading("Clinical Trials", "sec_trials", styles))
        trial_rows: list[list[Flowable]] = [
            [
                Paragraph("NCT ID", styles["TableHeader"]),
                Paragraph("Title", styles["TableHeader"]),
                Paragraph("Status", styles["TableHeader"]),
                Paragraph("Phases", styles["TableHeader"]),
                Paragraph("Interventions", styles["TableHeader"]),
            ]
        ]
        for trial in report.trials:
            if trial.url:
                nct_cell = Paragraph(
                    f'<a href="{_safe_url(trial.url)}" color="#1d4ed8">'
                    f"<u>{_safe_text(trial.nct_id)}</u></a>",
                    styles["TableCell"],
                )
            else:
                nct_cell = Paragraph(_safe_text(trial.nct_id), styles["TableCell"])

            phases_txt = ", ".join(trial.phases) if trial.phases else "N/A"
            interventions_txt = ", ".join(trial.interventions) if trial.interventions else "N/A"
            trial_rows.append(
                [
                    nct_cell,
                    Paragraph(_safe_text(trial.title), styles["TableCell"]),
                    Paragraph(_safe_text(trial.status), styles["TableCell"]),
                    Paragraph(_safe_text(phases_txt), styles["TableCell"]),
                    Paragraph(_safe_text(interventions_txt), styles["TableCell"]),
                ]
            )

        trials_tbl = Table(
            trial_rows,
            colWidths=[1.05 * inch, 2.35 * inch, 1.05 * inch, 0.90 * inch, 1.65 * inch],
            repeatRows=1,
        )
        trials_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(trials_tbl)
        story.append(Spacer(1, 8))

    # 9. Gene Associations, Known Drugs, Adverse-Event Reports
    story.extend(_build_gene_associations_section(report.gene_associations, styles))
    story.extend(_build_known_drugs_section(report.known_drugs, styles))
    story.extend(_build_adverse_events_section(report.adverse_events, styles))

    # 10. Image gallery (if any gallery images load cleanly)
    gallery_blocks: list[Flowable] = []
    for img in gallery_images:
        gallery_blocks.extend(_build_image_block(img, report_dir, styles, max_width=4.5 * inch))
    if gallery_blocks:
        story.append(_section_heading("Image gallery", "sec_gallery", styles))
        story.extend(gallery_blocks)

    # 11. References
    if ordered_sources:
        story.append(_section_heading("References", "sec_references", styles))
        for idx, src in enumerate(ordered_sources, start=1):
            story.append(_build_reference_paragraph(idx, src, styles))
        story.append(Spacer(1, 6))

    # 12. Report Statistics
    story.append(_section_heading("Report Statistics", "sec_stats", styles))
    stats = report.stats
    stat_rows = [
        ("Sections Total", str(stats.sections_total or len(report.sections))),
        ("Sections OK", str(stats.sections_ok)),
        ("Sections Evidence-Only", str(stats.sections_evidence_only)),
        ("Sections Refused", str(stats.sections_refused)),
        ("Sections Error", str(stats.sections_error)),
        ("Sources Retrieved", str(stats.sources_count or len(ordered_sources))),
        ("Findings", str(stats.findings_count)),
        ("Unverified Findings", str(stats.unverified_findings_count)),
        ("Clinical Trials", str(stats.trials_count or len(report.trials))),
        ("Elapsed Time", f"{stats.elapsed_seconds:.2f}s"),
    ]
    stat_table_data: list[list[Flowable]] = [
        [
            Paragraph("Metric", styles["TableHeader"]),
            Paragraph("Value", styles["TableHeader"]),
        ]
    ] + [
        [
            Paragraph(_safe_text(k), styles["TableCell"]),
            Paragraph(_safe_text(v), styles["TableCell"]),
        ]
        for k, v in stat_rows
    ]
    stat_tbl = Table(
        stat_table_data,
        colWidths=[2.5 * inch, CONTENT_WIDTH - (2.5 * inch)],
        repeatRows=1,
    )
    stat_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(stat_tbl)
    story.append(Spacer(1, 8))

    # 13. Disclaimer & Disclosure
    story.append(_section_heading("Disclaimer & Disclosure", "sec_disclaimer", styles))
    for para in get_disclaimer(report).split("\n\n"):
        cleaned = para.strip()
        if cleaned:
            story.append(Paragraph(_safe_text(cleaned), styles["BodyTextAIMS"]))

    doc = _ReportDocTemplate(
        out_path,
        pagesize=letter,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=MARGIN,
        title=f"{report.topic} - A.I. Medical Scientist Report",
        author="A.I. Medical Scientist",
    )
    doc.multiBuild(story, canvasmaker=NumberedCanvas)
