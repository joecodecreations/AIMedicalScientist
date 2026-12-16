"""Markdown renderer for A.I. Medical Scientist reports."""

from __future__ import annotations

import re
from pathlib import Path

from aims.models import Chart, Finding, Report, ReportImage, Source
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
    partition_charts,
    partition_images,
    resolve_image_path,
    section_status_note,
    sort_approvals_newest_first,
    source_tags,
    total_funded_amount,
)

_ANCHOR_RE = re.compile(r"[^a-z0-9 -]+")


def _md_anchor(heading: str) -> str:
    """Generate a GitHub-style Markdown heading anchor."""
    cleaned = _ANCHOR_RE.sub("", heading.lower().strip())
    return re.sub(r"\s+", "-", cleaned)


def _escape_table_cell(text: str) -> str:
    """Escape pipes and newlines for safe Markdown table cells."""
    return text.replace("|", "\\|").replace("\r\n", " ").replace("\n", " ").strip()


def _format_citations_md(nums: list[int]) -> str:
    if not nums:
        return ""
    return " " + " ".join(f"[{n}]" for n in nums)


def _render_image_md(
    image: ReportImage,
    report_dir: Path | None,
    image_dir_name: str,
) -> list[str]:
    """Render an image with mandatory caption/credit/license/source attribution."""
    local_path = resolve_image_path(image, report_dir)
    if local_path is not None:
        target = f"{image_dir_name}/{local_path.name}"
    elif image.remote_url:
        target = image.remote_url
    else:
        return []

    caption = image_caption_text(image)
    alt = caption.replace("]", "\\]")
    attr_parts: list[str] = [caption]
    if image.credit:
        attr_parts.append(f"Credit: {image.credit}")
    if image.license:
        if image.license_url:
            attr_parts.append(f"License: [{image.license}]({image.license_url})")
        else:
            attr_parts.append(f"License: {image.license}")
    if image.source_url:
        attr_parts.append(f"[Source]({image.source_url})")

    return [
        f"![{alt}]({target})",
        "",
        f"*{' | '.join(attr_parts)}*",
        "",
    ]


def _render_chart_md(chart: Chart, heading_level: int = 3) -> list[str]:
    """Render a Chart as a compact Markdown data table with title and source note."""
    hashes = "#" * heading_level
    lines: list[str] = [f"{hashes} {chart.title}", ""]
    if chart.subtitle:
        lines.extend([f"*{chart.subtitle}*", ""])

    if chart.categories and chart.series:
        cat_header = chart.x_label or chart.y_label or "Category"
        headers = [cat_header, *[s.name for s in chart.series]]
        lines.append("| " + " | ".join(_escape_table_cell(h) for h in headers) + " |")
        lines.append("| " + " | ".join("---" for _ in headers) + " |")
        for idx, cat in enumerate(chart.categories):
            row_cells = [_escape_table_cell(cat)]
            for s in chart.series:
                val = s.values[idx] if idx < len(s.values) else 0.0
                row_cells.append(format_number(float(val)))
            lines.append("| " + " | ".join(row_cells) + " |")
        lines.append("")
    else:
        lines.extend(["_No chart data available._", ""])

    if chart.source_note:
        lines.extend([f"*Source: {chart.source_note}*", ""])
    return lines


def _render_finding_md(
    finding: Finding,
    citation_index: dict[str, int],
    heading_level: int,
) -> list[str]:
    hashes = "#" * heading_level
    nums = citation_numbers(finding.source_ids, citation_index)
    cites = _format_citations_md(nums)
    badge = f"`Evidence: {evidence_label(finding.evidence_level)}`"
    lines = [f"{hashes} {finding.title}{cites}", "", f"**Evidence Level:** {badge}"]
    if finding.unverified:
        lines.append("")
        lines.append("> **Warning:** Not supported by a retrieved source.")
    if finding.summary:
        lines.append("")
        lines.append(finding.summary)
    if finding.details:
        lines.append("")
        for detail in finding.details:
            lines.append(f"- {detail}")
    lines.append("")
    return lines


def _format_reference_md(idx: int, src: Source) -> str:
    title_part = f"[{src.title}]({src.url})" if src.url else src.title
    parts: list[str] = [title_part]
    authors = format_authors_short(src.authors)
    if authors:
        parts.append(authors)
    pub_bits: list[str] = []
    if src.journal:
        pub_bits.append(f"*{src.journal}*")
    if src.year:
        pub_bits.append(f"({src.year})")
    if pub_bits:
        parts.append(" ".join(pub_bits))
    parts.append(f"`{src.id}`")
    tags = source_tags(src)
    if tags:
        parts.append(" ".join(f"[{t}]" for t in tags))
    return f"{idx}. " + ". ".join(parts)


def render_markdown(
    report: Report,
    report_dir: Path | None = None,
    *,
    _image_dir_name: str = "images",
) -> str:
    """Render a Report into clean, self-contained Markdown."""
    ordered_sources, citation_index = build_citation_index(report)
    c_rows = compound_rows(report.compound)
    mode_label = format_mode_label(report)
    date_label = format_generated_date(report)
    model_label = format_model_label(report)
    disclaimer_text = get_disclaimer(report)

    hero_img, inline_images_map, gallery_imgs = partition_images(report)
    report_charts, section_charts_map = partition_charts(report)

    lines: list[str] = [
        f"# {report.topic}",
        "",
        f"**A.I. Medical Scientist Report** — {mode_label} Mode",
        "",
        f"- **Generated:** {date_label}",
        f"- **Model:** {model_label}",
        f"- **Sources:** {len(ordered_sources)} | **Trials:** {len(report.trials)}",
        "",
    ]

    if hero_img is not None:
        lines.extend(_render_image_md(hero_img, report_dir, _image_dir_name))

    # Bottom line & Insights
    if has_insights(report) and report.insights is not None:
        lines.extend(["## Bottom Line & Insights", ""])
        headline = (report.insights.headline or "").strip()
        if headline:
            lines.extend([f"> **Bottom line:** {headline}", ""])
        for _kind, group_label, items in group_insights_by_kind(report.insights):
            lines.extend([f"### {group_label}", ""])
            for item in items:
                cites = _format_citations_md(citation_numbers(item.source_ids, citation_index))
                lines.append(f"- **{item.title}**{cites}: {item.text}")
                if item.unverified:
                    lines.append("  > **Warning:** Not supported by a retrieved source.")
            lines.append("")

    # Key numbers
    if report.key_numbers:
        lines.extend(
            [
                "## Key Numbers",
                "",
                "| Metric | Value | Note |",
                "| --- | --- | --- |",
            ]
        )
        for kn in report.key_numbers:
            lines.append(
                f"| {_escape_table_cell(kn.label)} "
                f"| **{_escape_table_cell(kn.value)}** "
                f"| {_escape_table_cell(kn.note or '')} |"
            )
        lines.append("")

    # Report-level charts
    if report_charts:
        lines.extend(["## At a Glance", ""])
        for chart in report_charts:
            lines.extend(_render_chart_md(chart, heading_level=3))

    # Patient resources ("In Plain Language") right after key numbers / charts
    if report.patient_resources:
        lines.extend(["## In Plain Language", ""])
        for res in report.patient_resources:
            title_md = f"[{res.title}]({res.url})" if res.url else res.title
            lines.append(f"- **{title_md}**")
            if res.summary:
                lines.append(f"  {res.summary}")
        lines.extend(["", f"*Credit: {MEDLINEPLUS_CREDIT}*", ""])

    # Table of Contents
    toc_entries: list[str] = []
    if has_insights(report):
        toc_entries.append("Bottom Line & Insights")
    if report.key_numbers:
        toc_entries.append("Key Numbers")
    if report_charts:
        toc_entries.append("At a Glance")
    if report.patient_resources:
        toc_entries.append("In Plain Language")
    if report.overview:
        toc_entries.append("Overview")
    for section in report.sections:
        toc_entries.append(section.title)
    if report.pipeline_trials:
        toc_entries.append("Treatment Pipeline")
    if report.approvals:
        toc_entries.append("FDA Approvals")
    if report.funded_projects:
        toc_entries.append("Funded Research")
    if c_rows:
        toc_entries.append("Compound Facts")
    if report.gene_associations:
        toc_entries.append("Gene Associations")
    if report.known_drugs:
        toc_entries.append("Known Drugs")
    if report.adverse_events:
        toc_entries.append("Adverse-Event Reports (FAERS)")
    if report.trials:
        toc_entries.append("Clinical Trials")
    rendered_gallery: list[list[str]] = [
        block
        for img in gallery_imgs
        if (block := _render_image_md(img, report_dir, _image_dir_name))
    ]
    if rendered_gallery:
        toc_entries.append("Image Gallery")
    if ordered_sources:
        toc_entries.append("References")
    toc_entries.append("Report Statistics")
    toc_entries.append("Disclaimer & Disclosure")

    lines.append("## Table of Contents")
    lines.append("")
    for entry in toc_entries:
        lines.append(f"- [{entry}](#{_md_anchor(entry)})")
    lines.append("")

    # Overview
    if report.overview:
        lines.extend(["## Overview", "", report.overview, ""])

    # Sections
    for section in report.sections:
        lines.append(f"## {section.title}")
        lines.append("")
        if section.description:
            lines.append(f"*{section.description}*")
            lines.append("")

        status_note = section_status_note(section)
        if status_note:
            lines.append(f"> **Status ({section.status}):** {status_note}")
            lines.append("")

        if section.summary:
            lines.append(section.summary)
            lines.append("")

        for chart in section_charts_map.get(section.key, []):
            lines.extend(_render_chart_md(chart, heading_level=3))

        for img in inline_images_map.get(section.key, []):
            lines.extend(_render_image_md(img, report_dir, _image_dir_name))

        grouped = group_findings_by_category(section.findings)
        for category_label, findings in grouped:
            if category_label is not None:
                lines.append(f"### {category_label}")
                lines.append("")
                finding_level = 4
            else:
                finding_level = 3
            for finding in findings:
                lines.extend(_render_finding_md(finding, citation_index, finding_level))

        if not section.findings and not status_note:
            lines.append("_No findings recorded for this section._")
            lines.append("")

    # Treatment Pipeline
    if report.pipeline_trials:
        lines.extend(
            [
                "## Treatment Pipeline",
                "",
                f"> **Caveat:** {PIPELINE_CAVEAT}",
                "",
            ]
        )
        for phase_label, trials_in_phase in group_pipeline_trials_by_phase(report.pipeline_trials):
            lines.extend(
                [
                    f"### {phase_label}",
                    "",
                    "| NCT ID | Title | Interventions | Sponsor | Status | Primary Completion | Results Posted |",
                    "| --- | --- | --- | --- | --- | --- | --- |",
                ]
            )
            for pt in trials_in_phase:
                nct_cell = (
                    f"[{_escape_table_cell(pt.nct_id)}]({pt.url})"
                    if pt.url
                    else _escape_table_cell(pt.nct_id)
                )
                interventions_cell = _escape_table_cell(
                    ", ".join(pt.interventions) if pt.interventions else "N/A"
                )
                results_cell = "Yes" if pt.has_results else "No"
                lines.append(
                    f"| {nct_cell} "
                    f"| {_escape_table_cell(pt.title)} "
                    f"| {interventions_cell} "
                    f"| {_escape_table_cell(pt.sponsor or 'N/A')} "
                    f"| {_escape_table_cell(pt.status or 'N/A')} "
                    f"| {_escape_table_cell(pt.completion_date or 'N/A')} "
                    f"| {results_cell} |"
                )
            lines.append("")

    # FDA Approvals
    if report.approvals:
        lines.extend(
            [
                "## FDA Approvals",
                "",
                f"> **Caveat:** {FDA_APPROVALS_CAVEAT}",
                "",
                "| Brand (Generic) | Sponsor | Application | Original Approval | Latest Action |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for app in sort_approvals_newest_first(report.approvals):
            brand = app.brand_name.strip()
            generic = app.generic_name.strip()
            drug_label = f"{brand} ({generic})" if brand and generic else brand or generic or "N/A"
            app_cell = (
                f"[{_escape_table_cell(app.application_number)}]({app.url})"
                if app.url
                else _escape_table_cell(app.application_number)
            )
            latest = app.latest_action.strip()
            if app.latest_action_date:
                latest = (
                    f"{latest} ({app.latest_action_date})" if latest else app.latest_action_date
                )
            lines.append(
                f"| {_escape_table_cell(drug_label)} "
                f"| {_escape_table_cell(app.sponsor or 'N/A')} "
                f"| {app_cell} "
                f"| {_escape_table_cell(app.approval_date or 'N/A')} "
                f"| {_escape_table_cell(latest or 'N/A')} |"
            )
        lines.append("")

    # Funded Research
    if report.funded_projects:
        total_usd = total_funded_amount(report.funded_projects, report.funding_by_year)
        lines.extend(["## Funded Research", ""])
        if total_usd > 0:
            lines.extend([f"**Total NIH funding:** {format_currency_compact(total_usd)}", ""])
        lines.extend(
            [
                "| Title | Organisation | Institute | Fiscal Year | Award |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for proj in report.funded_projects:
            title_cell = (
                f"[{_escape_table_cell(proj.title)}]({proj.url})"
                if proj.url
                else _escape_table_cell(proj.title)
            )
            fy_cell = str(proj.fiscal_year) if proj.fiscal_year is not None else "N/A"
            award_cell = format_currency_compact(proj.award_amount)
            lines.append(
                f"| {title_cell} "
                f"| {_escape_table_cell(proj.organization or 'N/A')} "
                f"| {_escape_table_cell(proj.institute or 'N/A')} "
                f"| {fy_cell} "
                f"| {award_cell} |"
            )
        lines.append("")

    # Compound facts
    if c_rows:
        lines.extend(
            [
                "## Compound Facts",
                "",
                "| Property | Value |",
                "| --- | --- |",
            ]
        )
        for label, value in c_rows:
            if label == "PubChem Record" and value.startswith(("http://", "https://")):
                cell_val = f"[{_escape_table_cell(value)}]({value})"
            else:
                cell_val = _escape_table_cell(value)
            lines.append(f"| {_escape_table_cell(label)} | {cell_val} |")
        lines.append("")

    # Gene associations
    if report.gene_associations:
        lines.extend(
            [
                "## Gene Associations",
                "",
                "| Symbol | Name | Score | Ensembl ID |",
                "| --- | --- | --- | --- |",
            ]
        )
        for g in report.gene_associations:
            sym = (
                f"[{_escape_table_cell(g.symbol)}]({g.url})"
                if g.url
                else _escape_table_cell(g.symbol)
            )
            lines.append(
                f"| {sym} "
                f"| {_escape_table_cell(g.name or 'N/A')} "
                f"| {g.score:.2f} "
                f"| {_escape_table_cell(g.ensembl_id or 'N/A')} |"
            )
        lines.append("")

    # Known drugs
    if report.known_drugs:
        lines.extend(
            [
                "## Known Drugs",
                "",
                "| Drug | Type | Mechanism | Max Phase | Target | Indication |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for d in report.known_drugs:
            name_cell = (
                f"[{_escape_table_cell(d.name)}]({d.url})" if d.url else _escape_table_cell(d.name)
            )
            lines.append(
                f"| {name_cell} "
                f"| {_escape_table_cell(d.drug_type or 'N/A')} "
                f"| {_escape_table_cell(d.mechanism or 'N/A')} "
                f"| {_escape_table_cell(format_max_phase(d.max_phase))} "
                f"| {_escape_table_cell(d.target or 'N/A')} "
                f"| {_escape_table_cell(d.indication or 'N/A')} |"
            )
        lines.append("")

    # Adverse events
    if report.adverse_events:
        lines.extend(
            [
                "## Adverse-Event Reports (FAERS)",
                "",
                f"> **Caveat:** {FAERS_CAVEAT}",
                "",
                "| Reaction Term | Reports |",
                "| --- | --- |",
            ]
        )
        for ae in report.adverse_events:
            lines.append(f"| {_escape_table_cell(ae.term)} | {format_number(float(ae.count))} |")
        lines.append("")

    # Clinical Trials table
    if report.trials:
        lines.extend(
            [
                "## Clinical Trials",
                "",
                "| NCT ID | Title | Status | Phases | Interventions |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for trial in report.trials:
            nct_cell = (
                f"[{_escape_table_cell(trial.nct_id)}]({trial.url})"
                if trial.url
                else _escape_table_cell(trial.nct_id)
            )
            phases_cell = _escape_table_cell(", ".join(trial.phases) if trial.phases else "N/A")
            interventions_cell = _escape_table_cell(
                ", ".join(trial.interventions) if trial.interventions else "N/A"
            )
            lines.append(
                f"| {nct_cell} "
                f"| {_escape_table_cell(trial.title)} "
                f"| {_escape_table_cell(trial.status)} "
                f"| {phases_cell} "
                f"| {interventions_cell} |"
            )
        lines.append("")

    # Image gallery
    if rendered_gallery:
        lines.extend(["## Image Gallery", ""])
        for block in rendered_gallery:
            lines.extend(block)

    # References
    if ordered_sources:
        lines.append("## References")
        lines.append("")
        for idx, src in enumerate(ordered_sources, start=1):
            lines.append(_format_reference_md(idx, src))
        lines.append("")

    # Stats
    stats = report.stats
    lines.extend(
        [
            "## Report Statistics",
            "",
            "| Metric | Value |",
            "| --- | --- |",
            f"| Sections Total | {stats.sections_total} |",
            f"| Sections OK | {stats.sections_ok} |",
            f"| Sections Evidence-Only | {stats.sections_evidence_only} |",
            f"| Sections Refused | {stats.sections_refused} |",
            f"| Sections Error | {stats.sections_error} |",
            f"| Sources Retrieved | {stats.sources_count or len(ordered_sources)} |",
            f"| Findings | {stats.findings_count} |",
            f"| Unverified Findings | {stats.unverified_findings_count} |",
            f"| Clinical Trials | {stats.trials_count or len(report.trials)} |",
            f"| Elapsed Time | {stats.elapsed_seconds:.2f}s |",
            "",
        ]
    )

    # Disclaimer
    lines.extend(
        [
            "## Disclaimer & Disclosure",
            "",
            disclaimer_text,
            "",
        ]
    )

    return "\n".join(lines)
