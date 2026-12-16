"""Static SVG chart generator for A.I. Medical Scientist reports."""

from __future__ import annotations

import math
from xml.sax.saxutils import escape

from aims.models import Chart
from aims.render._common import format_number, nice_ticks, series_color, truncate_label

_FONT_STACK = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"


def _xml_text(value: str) -> str:
    return escape(value)


def _xml_attr(value: str) -> str:
    return escape(value, {'"': "&quot;", "'": "&apos;"})


def _theme_colors(theme: str) -> dict[str, str]:
    if theme == "dark":
        return {
            "ink": "#e5e7eb",
            "muted": "#9ca3af",
            "grid": "#2d3748",
            "axis": "#4b5563",
            "hole": "#191c22",
        }
    return {
        "ink": "#191919",
        "muted": "#666666",
        "grid": "#e5e7eb",
        "axis": "#d1d5db",
        "hole": "#ffffff",
    }


def _svg_open(width: int, height: int, title: str) -> str:
    aria = _xml_attr(title or "Chart")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-label="{aria}" '
        f'style="max-width:100%;height:auto;display:block;font-family:{_xml_attr(_FONT_STACK)};">'
    )


def _empty_svg(width: int, height: int, title: str, palette: dict[str, str]) -> str:
    cx = width / 2
    cy = height / 2
    return (
        f"{_svg_open(width, height, title)}"
        f'<text x="{cx:.1f}" y="{cy:.1f}" text-anchor="middle" '
        f'dominant-baseline="middle" font-size="13" fill="{palette["muted"]}">'
        f"No data available</text></svg>"
    )


def _rounded_top_bar_path(x: float, y: float, w: float, h: float, r: float = 4.0) -> str:
    """Return an SVG path for a vertical bar with rounded top corners and flat bottom."""
    if w <= 0 or h <= 0:
        return ""
    rad = min(r, w / 2.0, h)
    x2 = x + w
    y2 = y + h
    return (
        f"M {x:.2f},{y2:.2f} "
        f"L {x:.2f},{y + rad:.2f} "
        f"Q {x:.2f},{y:.2f} {x + rad:.2f},{y:.2f} "
        f"L {x2 - rad:.2f},{y:.2f} "
        f"Q {x2:.2f},{y:.2f} {x2:.2f},{y + rad:.2f} "
        f"L {x2:.2f},{y2:.2f} Z"
    )


def _rounded_right_bar_path(x: float, y: float, w: float, h: float, r: float = 4.0) -> str:
    """Return an SVG path for a horizontal bar with rounded right corners and flat left."""
    if w <= 0 or h <= 0:
        return ""
    rad = min(r, h / 2.0, w)
    x2 = x + w
    y2 = y + h
    return (
        f"M {x:.2f},{y:.2f} "
        f"L {x2 - rad:.2f},{y:.2f} "
        f"Q {x2:.2f},{y:.2f} {x2:.2f},{y + rad:.2f} "
        f"L {x2:.2f},{y2 - rad:.2f} "
        f"Q {x2:.2f},{y2:.2f} {x2 - rad:.2f},{y2:.2f} "
        f"L {x:.2f},{y2:.2f} Z"
    )


def _series_values(chart: Chart, series_idx: int, n_cats: int) -> list[float]:
    raw = chart.series[series_idx].values if series_idx < len(chart.series) else []
    out: list[float] = []
    for i in range(n_cats):
        v = float(raw[i]) if i < len(raw) and math.isfinite(float(raw[i])) else 0.0
        out.append(max(v, 0.0))
    return out


def _render_legend(
    chart: Chart,
    x_start: float,
    y: float,
    max_width: float,
    palette: dict[str, str],
) -> tuple[list[str], float]:
    """Render a horizontal legend for >=2 series, returning (svg_parts, height_used)."""
    if len(chart.series) < 2:
        return [], 0.0
    parts: list[str] = []
    cur_x = x_start
    cur_y = y
    row_h = 18.0
    for idx, s in enumerate(chart.series):
        label = truncate_label(s.name, 22)
        est_w = 18.0 + len(label) * 6.5 + 16.0
        if cur_x > x_start and cur_x + est_w > x_start + max_width:
            cur_x = x_start
            cur_y += row_h
        col = series_color(chart, idx, s.name)
        parts.append(
            f'<rect x="{cur_x:.1f}" y="{cur_y - 9:.1f}" width="10" height="10" rx="2" fill="{col}" />'
        )
        parts.append(
            f'<text x="{cur_x + 15:.1f}" y="{cur_y:.1f}" font-size="11" '
            f'fill="{palette["ink"]}">{_xml_text(label)}</text>'
        )
        cur_x += est_w
    return parts, (cur_y - y) + row_h + 6.0


def _render_bar(chart: Chart, width: int, height: int, palette: dict[str, str]) -> str:
    n_cats = len(chart.categories)
    n_series = len(chart.series)
    all_vals = [v for s_idx in range(n_series) for v in _series_values(chart, s_idx, n_cats)]
    max_val = max(all_vals, default=0.0)
    if max_val <= 0:
        return _empty_svg(width, height, chart.title, palette)

    ticks = nice_ticks(max_val, target_count=5)
    y_max = ticks[-1]

    pad_left = 58.0
    pad_right = 20.0
    pad_top = 18.0
    legend_parts, legend_h = _render_legend(
        chart, pad_left, pad_top + 6, width - pad_left - pad_right, palette
    )
    plot_top = pad_top + legend_h
    rotate_x = n_cats > 8 or any(len(c) > 10 for c in chart.categories)
    pad_bottom = 62.0 if rotate_x else 38.0
    if chart.x_label:
        pad_bottom += 14.0
    plot_h = max(height - plot_top - pad_bottom, 60.0)
    plot_w = max(width - pad_left - pad_right, 80.0)
    y_base = plot_top + plot_h

    parts: list[str] = [_svg_open(width, height, chart.title), *legend_parts]

    # Gridlines & y-axis tick labels
    for tick in ticks:
        ty = y_base - (tick / y_max) * plot_h
        is_zero = tick == 0.0
        stroke = palette["axis"] if is_zero else palette["grid"]
        parts.append(
            f'<line x1="{pad_left:.1f}" y1="{ty:.2f}" x2="{pad_left + plot_w:.1f}" y2="{ty:.2f}" '
            f'stroke="{stroke}" stroke-width="1" />'
        )
        parts.append(
            f'<text x="{pad_left - 8:.1f}" y="{ty + 3.5:.2f}" text-anchor="end" '
            f'font-size="11" fill="{palette["muted"]}">{_xml_text(format_number(tick))}</text>'
        )

    # Bars
    group_w = plot_w / n_cats
    inner_pad = min(group_w * 0.22, 18.0)
    usable_w = max(group_w - inner_pad * 2, 4.0)
    bar_gap = 2.0 if n_series > 1 else 0.0
    bar_w = min(
        max((usable_w - bar_gap * (n_series - 1)) / n_series, 3.0),
        34.0 if n_series == 1 else 22.0,
    )
    total_bars_w = bar_w * n_series + bar_gap * (n_series - 1)

    series_data = [_series_values(chart, s_idx, n_cats) for s_idx in range(n_series)]
    for c_idx, cat in enumerate(chart.categories):
        gx = pad_left + c_idx * group_w + (group_w - total_bars_w) / 2.0
        for s_idx in range(n_series):
            val = series_data[s_idx][c_idx]
            if val <= 0:
                continue
            bh = (val / y_max) * plot_h
            bx = gx + s_idx * (bar_w + bar_gap)
            by = y_base - bh
            col = series_color(chart, s_idx, chart.series[s_idx].name)
            path_d = _rounded_top_bar_path(bx, by, bar_w, bh, r=4.0)
            parts.append(f'<path d="{path_d}" fill="{col}" />')

        cx = pad_left + (c_idx + 0.5) * group_w
        lbl = truncate_label(cat, 16 if rotate_x else 14)
        if rotate_x:
            parts.append(
                f'<text x="{cx:.1f}" y="{y_base + 12:.1f}" text-anchor="end" font-size="10.5" '
                f'fill="{palette["muted"]}" transform="rotate(-32 {cx:.1f} {y_base + 12:.1f})">'
                f"{_xml_text(lbl)}</text>"
            )
        else:
            parts.append(
                f'<text x="{cx:.1f}" y="{y_base + 16:.1f}" text-anchor="middle" font-size="11" '
                f'fill="{palette["muted"]}">{_xml_text(lbl)}</text>'
            )

    if chart.y_label:
        cy = plot_top + plot_h / 2.0
        parts.append(
            f'<text x="14" y="{cy:.1f}" text-anchor="middle" font-size="11" '
            f'fill="{palette["muted"]}" transform="rotate(-90 14 {cy:.1f})">'
            f"{_xml_text(truncate_label(chart.y_label, 28))}</text>"
        )
    if chart.x_label:
        parts.append(
            f'<text x="{pad_left + plot_w / 2:.1f}" y="{height - 8:.1f}" text-anchor="middle" '
            f'font-size="11" fill="{palette["muted"]}">'
            f"{_xml_text(truncate_label(chart.x_label, 36))}</text>"
        )

    parts.append("</svg>")
    return "".join(parts)


def _render_stacked_bar(chart: Chart, width: int, height: int, palette: dict[str, str]) -> str:
    n_cats = len(chart.categories)
    n_series = len(chart.series)
    series_data = [_series_values(chart, s_idx, n_cats) for s_idx in range(n_series)]
    totals = [
        sum(series_data[s_idx][c_idx] for s_idx in range(n_series)) for c_idx in range(n_cats)
    ]
    max_val = max(totals, default=0.0)
    if max_val <= 0:
        return _empty_svg(width, height, chart.title, palette)

    ticks = nice_ticks(max_val, target_count=5)
    y_max = ticks[-1]

    pad_left = 56.0
    pad_right = 20.0
    pad_top = 18.0
    legend_parts, legend_h = _render_legend(
        chart, pad_left, pad_top + 6, width - pad_left - pad_right, palette
    )
    plot_top = pad_top + legend_h
    rotate_x = n_cats > 6 or any(len(c) > 12 for c in chart.categories)
    pad_bottom = 66.0 if rotate_x else 38.0
    if chart.x_label:
        pad_bottom += 14.0
    plot_h = max(height - plot_top - pad_bottom, 60.0)
    plot_w = max(width - pad_left - pad_right, 80.0)
    y_base = plot_top + plot_h

    parts: list[str] = [_svg_open(width, height, chart.title), *legend_parts]

    for tick in ticks:
        ty = y_base - (tick / y_max) * plot_h
        stroke = palette["axis"] if tick == 0.0 else palette["grid"]
        parts.append(
            f'<line x1="{pad_left:.1f}" y1="{ty:.2f}" x2="{pad_left + plot_w:.1f}" y2="{ty:.2f}" '
            f'stroke="{stroke}" stroke-width="1" />'
        )
        parts.append(
            f'<text x="{pad_left - 8:.1f}" y="{ty + 3.5:.2f}" text-anchor="end" '
            f'font-size="11" fill="{palette["muted"]}">{_xml_text(format_number(tick))}</text>'
        )

    group_w = plot_w / n_cats
    bar_w = min(max(group_w * 0.56, 8.0), 34.0)
    seg_gap = 2.0

    for c_idx, cat in enumerate(chart.categories):
        bx = pad_left + c_idx * group_w + (group_w - bar_w) / 2.0
        non_zero = [
            (s_idx, series_data[s_idx][c_idx])
            for s_idx in range(n_series)
            if series_data[s_idx][c_idx] > 0
        ]
        cur_bottom = y_base
        for pos, (s_idx, val) in enumerate(non_zero):
            raw_h = (val / y_max) * plot_h
            is_top = pos == len(non_zero) - 1
            gap = seg_gap if pos > 0 else 0.0
            seg_h = max(raw_h - gap, 1.5)
            seg_top = cur_bottom - gap - seg_h
            col = series_color(chart, s_idx, chart.series[s_idx].name)
            if is_top:
                path_d = _rounded_top_bar_path(bx, seg_top, bar_w, seg_h, r=4.0)
                parts.append(f'<path d="{path_d}" fill="{col}" />')
            else:
                parts.append(
                    f'<rect x="{bx:.2f}" y="{seg_top:.2f}" width="{bar_w:.2f}" '
                    f'height="{seg_h:.2f}" fill="{col}" />'
                )
            cur_bottom = seg_top

        cx = pad_left + (c_idx + 0.5) * group_w
        lbl = truncate_label(cat, 18 if rotate_x else 14)
        if rotate_x:
            parts.append(
                f'<text x="{cx:.1f}" y="{y_base + 12:.1f}" text-anchor="end" font-size="10.5" '
                f'fill="{palette["muted"]}" transform="rotate(-30 {cx:.1f} {y_base + 12:.1f})">'
                f"{_xml_text(lbl)}</text>"
            )
        else:
            parts.append(
                f'<text x="{cx:.1f}" y="{y_base + 16:.1f}" text-anchor="middle" font-size="11" '
                f'fill="{palette["muted"]}">{_xml_text(lbl)}</text>'
            )

    if chart.y_label:
        cy = plot_top + plot_h / 2.0
        parts.append(
            f'<text x="14" y="{cy:.1f}" text-anchor="middle" font-size="11" '
            f'fill="{palette["muted"]}" transform="rotate(-90 14 {cy:.1f})">'
            f"{_xml_text(truncate_label(chart.y_label, 28))}</text>"
        )
    parts.append("</svg>")
    return "".join(parts)


def _render_hbar(chart: Chart, width: int, height: int, palette: dict[str, str]) -> str:
    n_cats = len(chart.categories)
    n_series = len(chart.series)
    series_data = [_series_values(chart, s_idx, n_cats) for s_idx in range(n_series)]
    all_vals = [v for row in series_data for v in row]
    max_val = max(all_vals, default=0.0)
    if max_val <= 0:
        return _empty_svg(width, height, chart.title, palette)

    ticks = nice_ticks(max_val, target_count=5)
    x_max = ticks[-1]

    labels = [truncate_label(c, 24) for c in chart.categories]
    longest_lbl = max((len(lbl) for lbl in labels), default=8)
    pad_left = min(max(78.0, longest_lbl * 6.4 + 16.0), width * 0.36)
    pad_right = 56.0
    pad_top = 16.0
    legend_parts, legend_h = _render_legend(
        chart, pad_left, pad_top + 6, width - pad_left - pad_right, palette
    )
    plot_top = pad_top + legend_h
    pad_bottom = 34.0 + (14.0 if chart.x_label else 0.0)

    # Expand height gracefully if there are many horizontal bars
    min_row_h = 24.0 * max(n_series, 1)
    needed_h = int(plot_top + pad_bottom + n_cats * min_row_h)
    eff_height = max(height, needed_h)
    plot_h = max(eff_height - plot_top - pad_bottom, 60.0)
    plot_w = max(width - pad_left - pad_right, 80.0)
    y_base = plot_top + plot_h

    parts: list[str] = [_svg_open(width, eff_height, chart.title), *legend_parts]

    # Vertical gridlines & x-axis tick labels
    for tick in ticks:
        tx = pad_left + (tick / x_max) * plot_w
        stroke = palette["axis"] if tick == 0.0 else palette["grid"]
        parts.append(
            f'<line x1="{tx:.2f}" y1="{plot_top:.1f}" x2="{tx:.2f}" y2="{y_base:.1f}" '
            f'stroke="{stroke}" stroke-width="1" />'
        )
        parts.append(
            f'<text x="{tx:.2f}" y="{y_base + 16:.1f}" text-anchor="middle" '
            f'font-size="11" fill="{palette["muted"]}">{_xml_text(format_number(tick))}</text>'
        )

    row_h = plot_h / n_cats
    bar_gap = 2.0 if n_series > 1 else 0.0
    usable_h = max(row_h * 0.68, 6.0)
    bar_h = min(max((usable_h - bar_gap * (n_series - 1)) / n_series, 4.0), 18.0)
    total_bars_h = bar_h * n_series + bar_gap * (n_series - 1)

    for c_idx, lbl in enumerate(labels):
        row_top = plot_top + c_idx * row_h
        ry_start = row_top + (row_h - total_bars_h) / 2.0
        parts.append(
            f'<text x="{pad_left - 10:.1f}" y="{row_top + row_h / 2 + 3.8:.2f}" '
            f'text-anchor="end" font-size="11.5" fill="{palette["ink"]}">'
            f"{_xml_text(lbl)}</text>"
        )
        for s_idx in range(n_series):
            val = series_data[s_idx][c_idx]
            by = ry_start + s_idx * (bar_h + bar_gap)
            bw = (val / x_max) * plot_w
            col = series_color(chart, s_idx, chart.series[s_idx].name)
            if bw > 0:
                path_d = _rounded_right_bar_path(pad_left, by, bw, bar_h, r=4.0)
                parts.append(f'<path d="{path_d}" fill="{col}" />')
            parts.append(
                f'<text x="{pad_left + bw + 6:.2f}" y="{by + bar_h / 2 + 3.5:.2f}" '
                f'font-size="11" fill="{palette["ink"]}">{_xml_text(format_number(val))}</text>'
            )

    if chart.x_label:
        parts.append(
            f'<text x="{pad_left + plot_w / 2:.1f}" y="{eff_height - 8:.1f}" text-anchor="middle" '
            f'font-size="11" fill="{palette["muted"]}">'
            f"{_xml_text(truncate_label(chart.x_label, 36))}</text>"
        )
    parts.append("</svg>")
    return "".join(parts)


def _render_line(chart: Chart, width: int, height: int, palette: dict[str, str]) -> str:
    n_cats = len(chart.categories)
    n_series = len(chart.series)
    series_data = [_series_values(chart, s_idx, n_cats) for s_idx in range(n_series)]
    all_vals = [v for row in series_data for v in row]
    max_val = max(all_vals, default=0.0)
    if max_val <= 0:
        return _empty_svg(width, height, chart.title, palette)

    ticks = nice_ticks(max_val, target_count=5)
    y_max = ticks[-1]

    pad_left = 58.0
    pad_right = 24.0
    pad_top = 18.0
    legend_parts, legend_h = _render_legend(
        chart, pad_left, pad_top + 6, width - pad_left - pad_right, palette
    )
    plot_top = pad_top + legend_h
    pad_bottom = 42.0 + (14.0 if chart.x_label else 0.0)
    plot_h = max(height - plot_top - pad_bottom, 60.0)
    plot_w = max(width - pad_left - pad_right, 80.0)
    y_base = plot_top + plot_h

    parts: list[str] = [_svg_open(width, height, chart.title), *legend_parts]

    for tick in ticks:
        ty = y_base - (tick / y_max) * plot_h
        stroke = palette["axis"] if tick == 0.0 else palette["grid"]
        parts.append(
            f'<line x1="{pad_left:.1f}" y1="{ty:.2f}" x2="{pad_left + plot_w:.1f}" y2="{ty:.2f}" '
            f'stroke="{stroke}" stroke-width="1" />'
        )
        parts.append(
            f'<text x="{pad_left - 8:.1f}" y="{ty + 3.5:.2f}" text-anchor="end" '
            f'font-size="11" fill="{palette["muted"]}">{_xml_text(format_number(tick))}</text>'
        )

    def _x_pos(idx: int) -> float:
        if n_cats <= 1:
            return pad_left + plot_w / 2.0
        return pad_left + (idx / (n_cats - 1)) * plot_w

    # X-axis labels (thin out when dense)
    step = max(1, math.ceil(n_cats / 10))
    for c_idx, cat in enumerate(chart.categories):
        if c_idx % step != 0 and c_idx != n_cats - 1:
            continue
        cx = _x_pos(c_idx)
        parts.append(
            f'<text x="{cx:.2f}" y="{y_base + 18:.1f}" text-anchor="middle" font-size="11" '
            f'fill="{palette["muted"]}">{_xml_text(truncate_label(cat, 12))}</text>'
        )

    # Lines and point markers
    for s_idx in range(n_series):
        col = series_color(chart, s_idx, chart.series[s_idx].name)
        pts = [
            (_x_pos(c_idx), y_base - (series_data[s_idx][c_idx] / y_max) * plot_h)
            for c_idx in range(n_cats)
        ]
        if len(pts) >= 2:
            poly = " ".join(f"{x:.2f},{y:.2f}" for x, y in pts)
            parts.append(
                f'<polyline points="{poly}" fill="none" stroke="{col}" stroke-width="2" '
                f'stroke-linejoin="round" stroke-linecap="round" />'
            )
        for px, py in pts:
            parts.append(
                f'<circle cx="{px:.2f}" cy="{py:.2f}" r="3.2" fill="{col}" '
                f'stroke="{palette["hole"]}" stroke-width="1.2" />'
            )

    if chart.y_label:
        cy = plot_top + plot_h / 2.0
        parts.append(
            f'<text x="14" y="{cy:.1f}" text-anchor="middle" font-size="11" '
            f'fill="{palette["muted"]}" transform="rotate(-90 14 {cy:.1f})">'
            f"{_xml_text(truncate_label(chart.y_label, 28))}</text>"
        )
    if chart.x_label:
        parts.append(
            f'<text x="{pad_left + plot_w / 2:.1f}" y="{height - 8:.1f}" text-anchor="middle" '
            f'font-size="11" fill="{palette["muted"]}">'
            f"{_xml_text(truncate_label(chart.x_label, 36))}</text>"
        )

    parts.append("</svg>")
    return "".join(parts)


def _render_donut(chart: Chart, width: int, height: int, palette: dict[str, str]) -> str:
    n_cats = len(chart.categories)
    values = _series_values(chart, 0, n_cats)
    total = sum(values)
    if total <= 0:
        return _empty_svg(width, height, chart.title, palette)

    cx = min(width * 0.32, 180.0)
    cy = height / 2.0
    outer_r = min(cx - 24.0, height / 2.0 - 24.0, 120.0)
    inner_r = outer_r * 0.58

    parts: list[str] = [_svg_open(width, height, chart.title)]
    non_zero = [(i, chart.categories[i], values[i]) for i in range(n_cats) if values[i] > 0]

    if len(non_zero) == 1:
        idx, _, _ = non_zero[0]
        col = series_color(chart, idx, chart.categories[idx])
        parts.append(f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{outer_r:.2f}" fill="{col}" />')
        parts.append(
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{inner_r:.2f}" fill="{palette["hole"]}" />'
        )
    else:
        angle = -math.pi / 2.0
        for idx, cat, val in non_zero:
            frac = val / total
            sweep = frac * 2.0 * math.pi
            end_angle = angle + sweep
            large_arc = 1 if sweep > math.pi else 0

            x1 = cx + outer_r * math.cos(angle)
            y1 = cy + outer_r * math.sin(angle)
            x2 = cx + outer_r * math.cos(end_angle)
            y2 = cy + outer_r * math.sin(end_angle)
            x3 = cx + inner_r * math.cos(end_angle)
            y3 = cy + inner_r * math.sin(end_angle)
            x4 = cx + inner_r * math.cos(angle)
            y4 = cy + inner_r * math.sin(angle)

            col = series_color(chart, idx, cat)
            d = (
                f"M {x1:.2f},{y1:.2f} "
                f"A {outer_r:.2f},{outer_r:.2f} 0 {large_arc} 1 {x2:.2f},{y2:.2f} "
                f"L {x3:.2f},{y3:.2f} "
                f"A {inner_r:.2f},{inner_r:.2f} 0 {large_arc} 0 {x4:.2f},{y4:.2f} Z"
            )
            parts.append(
                f'<path d="{d}" fill="{col}" stroke="{palette["hole"]}" stroke-width="1.5" />'
            )
            angle = end_angle

    # Center total label in dark ink
    parts.append(
        f'<text x="{cx:.2f}" y="{cy - 2:.2f}" text-anchor="middle" font-size="18" '
        f'font-weight="600" fill="{palette["ink"]}">{_xml_text(format_number(total))}</text>'
    )
    parts.append(
        f'<text x="{cx:.2f}" y="{cy + 15:.2f}" text-anchor="middle" font-size="10.5" '
        f'fill="{palette["muted"]}">Total</text>'
    )

    # Legend on the right
    leg_x = cx + outer_r + 36.0
    row_h = 22.0
    leg_start_y = max(24.0, cy - (len(non_zero) * row_h) / 2.0 + 8.0)
    for pos, (idx, cat, val) in enumerate(non_zero):
        ly = leg_start_y + pos * row_h
        col = series_color(chart, idx, cat)
        pct = (val / total) * 100.0
        lbl = truncate_label(cat, 24)
        parts.append(
            f'<rect x="{leg_x:.1f}" y="{ly - 9:.1f}" width="10" height="10" rx="2" fill="{col}" />'
        )
        parts.append(
            f'<text x="{leg_x + 16:.1f}" y="{ly:.1f}" font-size="11.5" fill="{palette["ink"]}">'
            f"{_xml_text(lbl)}</text>"
        )
        parts.append(
            f'<text x="{width - 20:.1f}" y="{ly:.1f}" text-anchor="end" font-size="11" '
            f'fill="{palette["muted"]}">'
            f"{_xml_text(f'{format_number(val)} ({pct:.0f}%)')}</text>"
        )

    parts.append("</svg>")
    return "".join(parts)


def chart_to_svg(
    chart: Chart,
    *,
    width: int = 720,
    height: int = 360,
    theme: str = "light",
) -> str:
    """Render a renderer-agnostic Chart into a static, XML-escaped SVG string."""
    palette = _theme_colors(theme)
    if not chart.categories or not chart.series:
        return _empty_svg(width, height, chart.title, palette)

    if chart.kind == "bar":
        return _render_bar(chart, width, height, palette)
    if chart.kind == "hbar":
        return _render_hbar(chart, width, height, palette)
    if chart.kind == "line":
        return _render_line(chart, width, height, palette)
    if chart.kind == "stacked_bar":
        return _render_stacked_bar(chart, width, height, palette)
    if chart.kind == "donut":
        return _render_donut(chart, width, height, palette)
    return _empty_svg(width, height, chart.title, palette)
