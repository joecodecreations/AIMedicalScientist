/**
 * Accessible, interactive inline SVG chart renderer and key-number tiles for AIMS reports.
 * Vanilla ES module; DOM/SVG APIs only (never innerHTML).
 */

import { el, fmtNumber } from "./util.js";

const SVG_NS = "http://www.w3.org/2000/svg";

const SERIES_VARS = [
  "var(--series-1)",
  "var(--series-2)",
  "var(--series-3)",
  "var(--series-4)",
  "var(--series-5)",
  "var(--series-6)",
  "var(--series-7)",
  "var(--series-8)",
];

const EVIDENCE_COLORS = {
  established: "var(--ev-established)",
  emerging: "var(--ev-emerging)",
  speculative: "var(--ev-speculative)",
  insufficient: "var(--ev-insufficient)",
};

const EVIDENCE_LABELS = {
  established: "Established",
  emerging: "Emerging",
  speculative: "Speculative",
  insufficient: "Insufficient",
};

function svgEl(tag, attrs = null, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined || v === false) continue;
      node.setAttribute(k, String(v));
    }
  }
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    if (child instanceof Node) {
      node.appendChild(child);
    } else {
      node.appendChild(document.createTextNode(String(child)));
    }
  }
  return node;
}

function safeUrl(raw) {
  if (typeof raw !== "string" || !raw.trim()) return null;
  try {
    const u = new URL(raw.trim());
    if (u.protocol === "http:" || u.protocol === "https:") return u.href;
  } catch (_e) {
    return null;
  }
  return null;
}

function prefersReducedMotion() {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

function isEvidenceChart(chart) {
  if (chart.id === "evidence_levels") return true;
  if (!Array.isArray(chart.series) || chart.series.length === 0) return false;
  return chart.series.every((s) =>
    Object.prototype.hasOwnProperty.call(EVIDENCE_COLORS, String(s.name || "").toLowerCase())
  );
}

function seriesColor(chart, seriesIndex, seriesName) {
  if (isEvidenceChart(chart)) {
    const key = String(seriesName || "").toLowerCase();
    if (EVIDENCE_COLORS[key]) return EVIDENCE_COLORS[key];
  }
  return SERIES_VARS[seriesIndex % SERIES_VARS.length];
}

function seriesDisplayName(chart, name) {
  if (isEvidenceChart(chart)) {
    const key = String(name || "").toLowerCase();
    if (EVIDENCE_LABELS[key]) return EVIDENCE_LABELS[key];
  }
  return String(name || "");
}

function isIntegerSeries(chart) {
  for (const s of chart.series || []) {
    for (const v of s.values || []) {
      if (Number.isFinite(v) && Math.abs(v - Math.round(v)) > 1e-6) {
        return false;
      }
    }
  }
  return true;
}

function formatVal(v, allIntegers) {
  if (!Number.isFinite(v)) return "0";
  if (allIntegers) {
    return fmtNumber(Math.round(v));
  }
  if (Math.abs(v) >= 100) {
    return fmtNumber(Math.round(v));
  }
  return Number(v.toFixed(2)).toString();
}

function truncateLabel(text, maxChars) {
  const str = String(text ?? "");
  if (str.length <= maxChars) return str;
  if (maxChars <= 2) return str.slice(0, maxChars);
  return `${str.slice(0, maxChars - 1).trimEnd()}…`;
}

/**
 * Compute nice round ticks from 0 to >= maxVal.
 */
function niceTicks(maxVal, targetCount = 4, integerOnly = false) {
  if (!Number.isFinite(maxVal) || maxVal <= 0) {
    return { max: 1, ticks: [0, 1] };
  }
  const rawStep = maxVal / Math.max(1, targetCount);
  const mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
  const norm = rawStep / mag;
  let step;
  if (norm <= 1) step = 1 * mag;
  else if (norm <= 2) step = 2 * mag;
  else if (norm <= 2.5 && !integerOnly) step = 2.5 * mag;
  else if (norm <= 5) step = 5 * mag;
  else step = 10 * mag;

  if (integerOnly && step < 1) {
    step = 1;
  }

  const niceMax = Math.ceil(maxVal / step) * step;
  const ticks = [];
  for (let v = 0; v <= niceMax + step * 0.001; v += step) {
    const clean = Math.abs(v) < 1e-9 ? 0 : Number(v.toFixed(6));
    ticks.push(clean);
    if (ticks.length > 12) break;
  }
  return { max: ticks[ticks.length - 1] || niceMax, ticks };
}

/**
 * Vertical bar path with top corners rounded by r and bottom square on baseline.
 */
function vBarPath(x, y, w, h, rTop = 4) {
  if (h <= 0 || w <= 0) return "";
  const r = Math.max(0, Math.min(rTop, w / 2, h));
  if (r === 0) {
    return `M${x},${y} H${x + w} V${y + h} H${x} Z`;
  }
  return [
    `M${x},${y + h}`,
    `V${y + r}`,
    `A${r},${r} 0 0 1 ${x + r},${y}`,
    `H${x + w - r}`,
    `A${r},${r} 0 0 1 ${x + w},${y + r}`,
    `V${y + h}`,
    "Z",
  ].join(" ");
}

/**
 * Horizontal bar path with right corners rounded by r and left square on baseline.
 */
function hBarPath(x, y, w, h, rRight = 4) {
  if (w <= 0 || h <= 0) return "";
  const r = Math.max(0, Math.min(rRight, h / 2, w));
  if (r === 0) {
    return `M${x},${y} H${x + w} V${y + h} H${x} Z`;
  }
  return [
    `M${x},${y}`,
    `H${x + w - r}`,
    `A${r},${r} 0 0 1 ${x + w},${y + r}`,
    `V${y + h - r}`,
    `A${r},${r} 0 0 1 ${x + w - r},${y + h}`,
    `H${x}`,
    "Z",
  ].join(" ");
}

function buildChartSummary(chart, allIntegers) {
  const cats = chart.categories || [];
  const series = chart.series || [];
  const kindMap = {
    bar: "vertical bar chart",
    hbar: "horizontal bar chart",
    line: "line chart",
    stacked_bar: "stacked bar chart",
    donut: "donut chart",
  };
  const kindLabel = kindMap[chart.kind] || "chart";
  if (cats.length === 0 || series.length === 0) {
    return `${chart.title || "Chart"} (${kindLabel}, no data).`;
  }
  if (series.length === 1) {
    const vals = series[0].values || [];
    let maxIdx = 0;
    for (let i = 1; i < vals.length; i++) {
      if ((vals[i] ?? 0) > (vals[maxIdx] ?? 0)) maxIdx = i;
    }
    return `${chart.title}: ${kindLabel} with ${cats.length} categories. Highest is ${cats[maxIdx]} at ${formatVal(vals[maxIdx] ?? 0, allIntegers)}.`;
  }
  return `${chart.title}: ${kindLabel} comparing ${series.length} series across ${cats.length} categories.`;
}

function buildDataTable(chart, allIntegers) {
  const cats = chart.categories || [];
  const series = chart.series || [];
  const links = chart.links || [];

  const theadRow = el(
    "tr",
    null,
    el("th", { scope: "col" }, chart.x_label || "Category"),
    ...series.map((s) => el("th", { scope: "col", class: "rp-num" }, seriesDisplayName(chart, s.name)))
  );
  if (series.length > 1 && chart.kind === "stacked_bar") {
    theadRow.appendChild(el("th", { scope: "col", class: "rp-num" }, "Total"));
  }

  const tbody = el("tbody");
  cats.forEach((cat, idx) => {
    const url = safeUrl(links[idx]);
    const labelCell = el(
      "th",
      { scope: "row" },
      url
        ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, cat)
        : cat
    );
    const tr = el("tr", null, labelCell);
    let total = 0;
    series.forEach((s) => {
      const val = Number(s.values?.[idx] ?? 0);
      total += val;
      tr.appendChild(el("td", { class: "rp-num" }, formatVal(val, allIntegers)));
    });
    if (series.length > 1 && chart.kind === "stacked_bar") {
      tr.appendChild(el("td", { class: "rp-num rp-total-cell" }, formatVal(total, allIntegers)));
    }
    tbody.appendChild(tr);
  });

  return el(
    "div",
    { class: "rp-chart-table-wrap" },
    el(
      "table",
      { class: "rp-chart-table", "aria-label": `${chart.title} data table` },
      el("thead", null, theadRow),
      tbody
    )
  );
}

function createTooltip(stage) {
  const tip = el("div", { class: "rp-chart-tooltip", role: "tooltip", hidden: true });
  stage.appendChild(tip);

  function show(x, y, title, rows, hint = "") {
    tip.textContent = "";
    if (title) {
      tip.appendChild(el("div", { class: "rp-tt-title" }, title));
    }
    for (const row of rows) {
      tip.appendChild(
        el(
          "div",
          { class: "rp-tt-row" },
          row.color
            ? el("span", { class: "rp-tt-swatch", style: { backgroundColor: row.color } })
            : null,
          row.label ? el("span", { class: "rp-tt-label" }, row.label) : null,
          el("span", { class: "rp-tt-val" }, row.value)
        )
      );
    }
    if (hint) {
      tip.appendChild(el("div", { class: "rp-tt-hint" }, hint));
    }
    tip.hidden = false;

    const stageRect = stage.getBoundingClientRect();
    const tipRect = tip.getBoundingClientRect();
    const pad = 10;
    let left = x + 12;
    let top = y - tipRect.height - 10;
    if (left + tipRect.width > stageRect.width - pad) {
      left = Math.max(pad, x - tipRect.width - 12);
    }
    if (left < pad) left = pad;
    if (top < pad) {
      top = Math.min(stageRect.height - tipRect.height - pad, y + 14);
    }
    tip.style.transform = `translate3d(${Math.round(left)}px, ${Math.round(top)}px, 0)`;
  }

  function hide() {
    tip.hidden = true;
  }

  return { show, hide, element: tip };
}

function wireKeyboardNav(marks) {
  marks.forEach((mark, idx) => {
    mark.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowDown") {
        e.preventDefault();
        marks[(idx + 1) % marks.length]?.focus();
      } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
        e.preventDefault();
        marks[(idx - 1 + marks.length) % marks.length]?.focus();
      } else if (e.key === "Escape") {
        mark.blur();
      }
    });
  });
}

function openLinkIfAny(url) {
  if (!url) return;
  window.open(url, "_blank", "noopener,noreferrer");
}

function drawVerticalBar(svg, chart, width, allIntegers, tooltip, stage) {
  const cats = chart.categories || [];
  const series = chart.series || [];
  const links = chart.links || [];
  const n = cats.length;
  const sCount = series.length;
  const isStacked = chart.kind === "stacked_bar";

  let maxVal = 0;
  if (isStacked) {
    for (let i = 0; i < n; i++) {
      let sum = 0;
      for (const s of series) sum += Math.max(0, Number(s.values?.[i] ?? 0));
      if (sum > maxVal) maxVal = sum;
    }
  } else {
    for (const s of series) {
      for (const v of s.values || []) {
        if (Number(v) > maxVal) maxVal = Number(v);
      }
    }
  }

  const { max: yMax, ticks } = niceTicks(maxVal, 4, allIntegers);
  const longestCat = cats.reduce((m, c) => Math.max(m, String(c).length), 0);
  const perCatWidth = (width - 68) / Math.max(1, n);
  const rotateLabels = perCatWidth < 54 && longestCat > 5;

  const padTop = 16;
  const padRight = 14;
  const padLeft = Math.max(40, Math.min(62, formatVal(yMax, allIntegers).length * 7 + 16));
  const padBottom = rotateLabels ? 64 : 34;
  const plotH = 190;
  const height = padTop + plotH + padBottom;
  const plotW = Math.max(120, width - padLeft - padRight);

  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

  const yScale = (v) => padTop + plotH - (Math.max(0, v) / yMax) * plotH;

  // Gridlines & Y axis ticks
  const gridG = svgEl("g", { class: "rp-svg-grid" });
  ticks.forEach((t) => {
    const y = yScale(t);
    gridG.appendChild(
      svgEl("line", {
        x1: padLeft,
        x2: padLeft + plotW,
        y1: y,
        y2: y,
        class: t === 0 ? "rp-svg-baseline" : "rp-svg-gridline",
      })
    );
    gridG.appendChild(
      svgEl(
        "text",
        {
          x: padLeft - 8,
          y: y + 4,
          "text-anchor": "end",
          class: "rp-svg-tick",
        },
        formatVal(t, allIntegers)
      )
    );
  });
  svg.appendChild(gridG);

  const slotW = plotW / Math.max(1, n);
  const marksG = svgEl("g", { class: "rp-svg-marks" });
  const xAxisG = svgEl("g", { class: "rp-svg-xaxis" });
  const focusable = [];

  const maxChars = rotateLabels ? 14 : Math.max(5, Math.floor(slotW / 7));

  cats.forEach((cat, i) => {
    const cx = padLeft + i * slotW + slotW / 2;
    const url = safeUrl(links[i]);
    const labelText = truncateLabel(cat, maxChars);

    if (rotateLabels) {
      xAxisG.appendChild(
        svgEl(
          "text",
          {
            x: cx,
            y: padTop + plotH + 12,
            "text-anchor": "end",
            transform: `rotate(-35 ${cx} ${padTop + plotH + 12})`,
            class: "rp-svg-tick",
          },
          labelText
        )
      );
    } else {
      xAxisG.appendChild(
        svgEl(
          "text",
          {
            x: cx,
            y: padTop + plotH + 18,
            "text-anchor": "middle",
            class: "rp-svg-tick",
          },
          labelText
        )
      );
    }

    if (isStacked) {
      const barW = Math.max(8, Math.min(34, slotW * 0.56));
      const bx = cx - barW / 2;
      const gap = 2;
      // Find topmost non-zero series index for rounded top corners
      let topIdx = -1;
      for (let si = 0; si < sCount; si++) {
        if (Number(series[si].values?.[i] ?? 0) > 0) topIdx = si;
      }

      let acc = 0;
      const allRows = [];
      let total = 0;
      series.forEach((s, si) => {
        const val = Math.max(0, Number(s.values?.[i] ?? 0));
        total += val;
        if (val > 0) {
          allRows.push({
            color: seriesColor(chart, si, s.name),
            label: seriesDisplayName(chart, s.name),
            value: formatVal(val, allIntegers),
          });
        }
      });

      series.forEach((s, si) => {
        const val = Math.max(0, Number(s.values?.[i] ?? 0));
        if (val <= 0) return;
        const yBottom = yScale(acc);
        acc += val;
        const yTop = yScale(acc);
        const segY = yTop + (si === topIdx ? 0 : gap / 2);
        const segBottom = yBottom - (acc - val > 0 ? gap / 2 : 0);
        const segH = Math.max(2, segBottom - segY);
        const color = seriesColor(chart, si, s.name);
        const isTop = si === topIdx;
        const d = vBarPath(bx, segY, barW, segH, isTop ? 4 : 0);

        const seg = svgEl("path", {
          d,
          fill: color,
          class: `rp-svg-bar${url ? " is-linked" : ""}`,
        });
        marksG.appendChild(seg);

        // Generous hit target
        const hitPad = 4;
        const hit = svgEl("rect", {
          x: bx - hitPad,
          y: Math.max(padTop, segY - 2),
          width: barW + hitPad * 2,
          height: Math.max(14, segH + 4),
          fill: "transparent",
          class: `rp-svg-hit${url ? " is-linked" : ""}`,
          tabindex: "0",
          role: "button",
          "aria-label": `${cat}, ${seriesDisplayName(chart, s.name)}: ${formatVal(val, allIntegers)} (total ${formatVal(total, allIntegers)})`,
        });

        const showTip = () => {
          seg.classList.add("is-active");
          const stageW = stage.getBoundingClientRect().width || width;
          const scaleX = stageW / width;
          tooltip.show(
            cx * scaleX,
            segY * scaleX,
            cat,
            [
              {
                color,
                label: seriesDisplayName(chart, s.name),
                value: formatVal(val, allIntegers),
              },
              { label: "Section total", value: formatVal(total, allIntegers) },
            ],
            url ? "Click to open" : ""
          );
        };
        const hideTip = () => {
          seg.classList.remove("is-active");
          tooltip.hide();
        };

        hit.addEventListener("mouseenter", showTip);
        hit.addEventListener("focus", showTip);
        hit.addEventListener("mouseleave", hideTip);
        hit.addEventListener("blur", hideTip);
        if (url) {
          hit.addEventListener("click", () => openLinkIfAny(url));
          hit.addEventListener("keydown", (e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              openLinkIfAny(url);
            }
          });
        }
        marksG.appendChild(hit);
        focusable.push(hit);
      });
    } else {
      // Single or grouped vertical bars
      const groupW = Math.min(slotW * 0.72, sCount * 34);
      const innerGap = sCount > 1 ? 3 : 0;
      const barW = Math.max(6, Math.min(32, (groupW - innerGap * (sCount - 1)) / Math.max(1, sCount)));
      const totalGroupW = barW * sCount + innerGap * (sCount - 1);
      const startX = cx - totalGroupW / 2;

      series.forEach((s, si) => {
        const val = Math.max(0, Number(s.values?.[i] ?? 0));
        const bx = startX + si * (barW + innerGap);
        const by = yScale(val);
        const bh = Math.max(val > 0 ? 2 : 0, padTop + plotH - by);
        const color = seriesColor(chart, si, s.name);

        const bar = svgEl("path", {
          d: vBarPath(bx, by, barW, bh, 4),
          fill: color,
          class: `rp-svg-bar${url ? " is-linked" : ""}`,
        });
        marksG.appendChild(bar);

        const hitW = Math.max(barW + 8, Math.min(slotW, 28));
        const hitX = bx + barW / 2 - hitW / 2;
        const hit = svgEl("rect", {
          x: hitX,
          y: padTop,
          width: hitW,
          height: plotH,
          fill: "transparent",
          class: `rp-svg-hit${url ? " is-linked" : ""}`,
          tabindex: "0",
          role: "button",
          "aria-label": `${cat}${sCount > 1 ? `, ${seriesDisplayName(chart, s.name)}` : ""}: ${formatVal(val, allIntegers)}`,
        });

        const showTip = () => {
          bar.classList.add("is-active");
          const stageW = stage.getBoundingClientRect().width || width;
          const scale = stageW / width;
          tooltip.show(
            (bx + barW / 2) * scale,
            by * scale,
            cat,
            [
              {
                color: sCount > 1 ? color : null,
                label: seriesDisplayName(chart, s.name),
                value: formatVal(val, allIntegers),
              },
            ],
            url ? "Click to open" : ""
          );
        };
        const hideTip = () => {
          bar.classList.remove("is-active");
          tooltip.hide();
        };

        hit.addEventListener("mouseenter", showTip);
        hit.addEventListener("focus", showTip);
        hit.addEventListener("mouseleave", hideTip);
        hit.addEventListener("blur", hideTip);
        if (url) {
          hit.addEventListener("click", () => openLinkIfAny(url));
          hit.addEventListener("keydown", (e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              openLinkIfAny(url);
            }
          });
        }
        marksG.appendChild(hit);
        focusable.push(hit);
      });
    }
  });

  svg.appendChild(xAxisG);
  svg.appendChild(marksG);
  wireKeyboardNav(focusable);
}

function shouldUseHorizontalLayout(chart) {
  if (chart.kind === "hbar") return true;
  if (chart.kind !== "bar" && chart.kind !== "stacked_bar") return false;
  const cats = chart.categories || [];
  return cats.length > 6 || cats.some((c) => String(c ?? "").length > 14);
}

function drawHorizontalBar(svg, chart, width, allIntegers, tooltip, stage) {
  const cats = chart.categories || [];
  const series = chart.series || [];
  const links = chart.links || [];
  const n = cats.length;
  const sCount = series.length;
  const isStacked = chart.kind === "stacked_bar";

  let maxVal = 0;
  if (isStacked) {
    for (let i = 0; i < n; i++) {
      let sum = 0;
      for (const s of series) sum += Math.max(0, Number(s.values?.[i] ?? 0));
      if (sum > maxVal) maxVal = sum;
    }
  } else {
    for (const s of series) {
      for (const v of s.values || []) {
        if (Number(v) > maxVal) maxVal = Number(v);
      }
    }
  }
  const { max: xMax, ticks } = niceTicks(maxVal, 4, allIntegers);

  const labelColW = Math.min(180, Math.max(100, Math.round(width * 0.34)));
  const maxLabelChars = Math.max(10, Math.floor((labelColW - 14) / 6.6));
  const valueColW = Math.max(44, formatVal(maxVal, allIntegers).length * 7.5 + 14);
  const padTop = 8;
  const padBottom = 28;
  const isGrouped = !isStacked && sCount > 1;
  const subBarH = isGrouped ? Math.max(8, Math.min(12, Math.floor(24 / sCount))) : 16;
  const subGap = isGrouped ? 2 : 0;
  const rowH = isGrouped ? Math.max(32, sCount * (subBarH + subGap) + 12) : 30;
  const barH = 16;
  const plotH = Math.max(rowH, n * rowH);
  const height = padTop + plotH + padBottom;
  const plotW = Math.max(90, width - labelColW - valueColW);

  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

  const xScale = (v) => labelColW + (Math.max(0, v) / xMax) * plotW;

  const gridG = svgEl("g", { class: "rp-svg-grid" });
  ticks.forEach((t) => {
    const x = xScale(t);
    gridG.appendChild(
      svgEl("line", {
        x1: x,
        x2: x,
        y1: padTop,
        y2: padTop + plotH,
        class: t === 0 ? "rp-svg-baseline" : "rp-svg-gridline",
      })
    );
    gridG.appendChild(
      svgEl(
        "text",
        {
          x,
          y: padTop + plotH + 16,
          "text-anchor": "middle",
          class: "rp-svg-tick",
        },
        formatVal(t, allIntegers)
      )
    );
  });
  svg.appendChild(gridG);

  const marksG = svgEl("g", { class: "rp-svg-marks" });
  const focusable = [];

  cats.forEach((cat, i) => {
    const url = safeUrl(links[i]);
    const rowY = padTop + i * rowH;

    marksG.appendChild(
      svgEl(
        "text",
        {
          x: labelColW - 10,
          y: rowY + rowH / 2 + 4,
          "text-anchor": "end",
          class: "rp-svg-cat-label",
        },
        truncateLabel(cat, maxLabelChars)
      )
    );

    if (isStacked) {
      const barY = rowY + (rowH - barH) / 2;
      const gap = 2;
      let rightIdx = -1;
      let total = 0;
      for (let si = 0; si < sCount; si++) {
        const val = Math.max(0, Number(series[si].values?.[i] ?? 0));
        total += val;
        if (val > 0) rightIdx = si;
      }

      let acc = 0;
      let endX = labelColW;
      series.forEach((s, si) => {
        const val = Math.max(0, Number(s.values?.[i] ?? 0));
        if (val <= 0) return;
        const xStart = xScale(acc);
        const hadPrev = acc > 0;
        acc += val;
        const xEnd = xScale(acc);
        const segX = xStart + (hadPrev ? gap / 2 : 0);
        const segRight = xEnd - (si === rightIdx ? 0 : gap / 2);
        const segW = Math.max(2, segRight - segX);
        endX = Math.max(endX, segX + segW);
        const color = seriesColor(chart, si, s.name);
        const isRight = si === rightIdx;

        const seg = svgEl("path", {
          d: hBarPath(segX, barY, segW, barH, isRight ? 4 : 0),
          fill: color,
          class: `rp-svg-bar${url ? " is-linked" : ""}`,
        });
        marksG.appendChild(seg);

        const hit = svgEl("rect", {
          x: Math.max(labelColW, segX - 2),
          y: rowY + 2,
          width: Math.max(14, segW + 4),
          height: rowH - 4,
          fill: "transparent",
          class: `rp-svg-hit${url ? " is-linked" : ""}`,
          tabindex: "0",
          role: "button",
          "aria-label": `${cat}, ${seriesDisplayName(chart, s.name)}: ${formatVal(val, allIntegers)} (total ${formatVal(total, allIntegers)})`,
        });

        const showTip = () => {
          seg.classList.add("is-active");
          const stageW = stage.getBoundingClientRect().width || width;
          const scale = stageW / width;
          tooltip.show(
            (segX + segW / 2) * scale,
            barY * scale,
            cat,
            [
              {
                color,
                label: seriesDisplayName(chart, s.name),
                value: formatVal(val, allIntegers),
              },
              { label: "Total", value: formatVal(total, allIntegers) },
            ],
            url ? "Click to open" : ""
          );
        };
        const hideTip = () => {
          seg.classList.remove("is-active");
          tooltip.hide();
        };

        hit.addEventListener("mouseenter", showTip);
        hit.addEventListener("focus", showTip);
        hit.addEventListener("mouseleave", hideTip);
        hit.addEventListener("blur", hideTip);
        if (url) {
          hit.addEventListener("click", () => openLinkIfAny(url));
          hit.addEventListener("keydown", (e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              openLinkIfAny(url);
            }
          });
        }
        marksG.appendChild(hit);
        focusable.push(hit);
      });

      marksG.appendChild(
        svgEl(
          "text",
          {
            x: endX + 8,
            y: rowY + rowH / 2 + 4,
            "text-anchor": "start",
            class: "rp-svg-val-label",
          },
          formatVal(total, allIntegers)
        )
      );
    } else if (isGrouped) {
      const groupH = sCount * subBarH + (sCount - 1) * subGap;
      const startY = rowY + (rowH - groupH) / 2;
      series.forEach((s, si) => {
        const val = Math.max(0, Number(s.values?.[i] ?? 0));
        const by = startY + si * (subBarH + subGap);
        const bw = Math.max(val > 0 ? 3 : 0, xScale(val) - labelColW);
        const color = seriesColor(chart, si, s.name);

        const bar = svgEl("path", {
          d: hBarPath(labelColW, by, bw, subBarH, 3),
          fill: color,
          class: `rp-svg-bar${url ? " is-linked" : ""}`,
        });
        marksG.appendChild(bar);

        const hit = svgEl("rect", {
          x: labelColW,
          y: by - 1,
          width: plotW + valueColW,
          height: Math.max(12, subBarH + 2),
          fill: "transparent",
          class: `rp-svg-hit${url ? " is-linked" : ""}`,
          tabindex: "0",
          role: "button",
          "aria-label": `${cat}, ${seriesDisplayName(chart, s.name)}: ${formatVal(val, allIntegers)}`,
        });

        const showTip = () => {
          bar.classList.add("is-active");
          const stageW = stage.getBoundingClientRect().width || width;
          const scale = stageW / width;
          tooltip.show(
            (labelColW + Math.min(plotW * 0.7, bw)) * scale,
            by * scale,
            cat,
            [{ color, label: seriesDisplayName(chart, s.name), value: formatVal(val, allIntegers) }],
            url ? "Click to open" : ""
          );
        };
        const hideTip = () => {
          bar.classList.remove("is-active");
          tooltip.hide();
        };

        hit.addEventListener("mouseenter", showTip);
        hit.addEventListener("focus", showTip);
        hit.addEventListener("mouseleave", hideTip);
        hit.addEventListener("blur", hideTip);
        if (url) {
          hit.addEventListener("click", () => openLinkIfAny(url));
          hit.addEventListener("keydown", (e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              openLinkIfAny(url);
            }
          });
        }
        marksG.appendChild(hit);
        focusable.push(hit);
      });
    } else {
      const s = series[0] || { name: "Value", values: [] };
      const val = Math.max(0, Number(s.values?.[i] ?? 0));
      const barY = rowY + (rowH - barH) / 2;
      const barW = Math.max(val > 0 ? 3 : 0, xScale(val) - labelColW);
      const color = seriesColor(chart, 0, s.name);

      const bar = svgEl("path", {
        d: hBarPath(labelColW, barY, barW, barH, 4),
        fill: color,
        class: `rp-svg-bar${url ? " is-linked" : ""}`,
      });
      marksG.appendChild(bar);

      marksG.appendChild(
        svgEl(
          "text",
          {
            x: labelColW + barW + 8,
            y: rowY + rowH / 2 + 4,
            "text-anchor": "start",
            class: "rp-svg-val-label",
          },
          formatVal(val, allIntegers)
        )
      );

      const hit = svgEl("rect", {
        x: 0,
        y: rowY,
        width,
        height: rowH,
        fill: "transparent",
        class: `rp-svg-hit${url ? " is-linked" : ""}`,
        tabindex: "0",
        role: "button",
        "aria-label": `${cat}: ${formatVal(val, allIntegers)}${url ? " (opens link)" : ""}`,
      });

      const showTip = () => {
        bar.classList.add("is-active");
        const stageW = stage.getBoundingClientRect().width || width;
        const scale = stageW / width;
        tooltip.show(
          (labelColW + Math.min(plotW * 0.7, barW)) * scale,
          barY * scale,
          cat,
          [{ label: seriesDisplayName(chart, s.name), value: formatVal(val, allIntegers) }],
          url ? "Click to open" : ""
        );
      };
      const hideTip = () => {
        bar.classList.remove("is-active");
        tooltip.hide();
      };

      hit.addEventListener("mouseenter", showTip);
      hit.addEventListener("focus", showTip);
      hit.addEventListener("mouseleave", hideTip);
      hit.addEventListener("blur", hideTip);
      if (url) {
        hit.addEventListener("click", () => openLinkIfAny(url));
        hit.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            openLinkIfAny(url);
          }
        });
      }
      marksG.appendChild(hit);
      focusable.push(hit);
    }
  });

  svg.appendChild(marksG);
  wireKeyboardNav(focusable);
}

function drawLineChart(svg, chart, width, allIntegers, tooltip, stage) {
  const cats = chart.categories || [];
  const series = chart.series || [];
  const links = chart.links || [];
  const n = cats.length;

  let maxVal = 0;
  for (const s of series) {
    for (const v of s.values || []) {
      if (Number(v) > maxVal) maxVal = Number(v);
    }
  }
  const { max: yMax, ticks } = niceTicks(maxVal, 4, allIntegers);

  const padTop = 18;
  const padRight = 18;
  const padLeft = Math.max(44, Math.min(68, formatVal(yMax, allIntegers).length * 7 + 16));
  const padBottom = 34;
  const plotH = 190;
  const height = padTop + plotH + padBottom;
  const plotW = Math.max(120, width - padLeft - padRight);

  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

  const xScale = (i) => (n <= 1 ? padLeft + plotW / 2 : padLeft + (i / (n - 1)) * plotW);
  const yScale = (v) => padTop + plotH - (Math.max(0, v) / yMax) * plotH;

  // Gridlines + Y ticks
  const gridG = svgEl("g", { class: "rp-svg-grid" });
  ticks.forEach((t) => {
    const y = yScale(t);
    gridG.appendChild(
      svgEl("line", {
        x1: padLeft,
        x2: padLeft + plotW,
        y1: y,
        y2: y,
        class: t === 0 ? "rp-svg-baseline" : "rp-svg-gridline",
      })
    );
    gridG.appendChild(
      svgEl(
        "text",
        {
          x: padLeft - 8,
          y: y + 4,
          "text-anchor": "end",
          class: "rp-svg-tick",
        },
        formatVal(t, allIntegers)
      )
    );
  });
  svg.appendChild(gridG);

  // X ticks (thin out automatically to prevent overlap)
  const xAxisG = svgEl("g", { class: "rp-svg-xaxis" });
  const maxLabels = Math.max(2, Math.floor(plotW / 56));
  const step = Math.max(1, Math.ceil(n / maxLabels));
  cats.forEach((cat, i) => {
    if (i % step !== 0 && i !== n - 1) return;
    xAxisG.appendChild(
      svgEl(
        "text",
        {
          x: xScale(i),
          y: padTop + plotH + 18,
          "text-anchor": i === 0 ? "start" : i === n - 1 ? "end" : "middle",
          class: "rp-svg-tick",
        },
        truncateLabel(cat, 10)
      )
    );
  });
  svg.appendChild(xAxisG);

  // Crosshair line
  const crosshair = svgEl("line", {
    x1: padLeft,
    x2: padLeft,
    y1: padTop,
    y2: padTop + plotH,
    class: "rp-svg-crosshair",
    visibility: "hidden",
  });
  svg.appendChild(crosshair);

  // Lines & >=8px point markers (r=4.5 -> 9px diameter)
  const linesG = svgEl("g", { class: "rp-svg-lines" });
  const dotsByIndex = Array.from({ length: n }, () => []);

  series.forEach((s, si) => {
    const color = seriesColor(chart, si, s.name);
    const pts = [];
    for (let i = 0; i < n; i++) {
      const val = Number(s.values?.[i] ?? 0);
      pts.push(`${xScale(i)},${yScale(val)}`);
    }
    if (pts.length > 1) {
      linesG.appendChild(
        svgEl("polyline", {
          points: pts.join(" "),
          fill: "none",
          stroke: color,
          "stroke-width": "2",
          "stroke-linejoin": "round",
          "stroke-linecap": "round",
          class: "rp-svg-line",
        })
      );
    }
    for (let i = 0; i < n; i++) {
      const val = Number(s.values?.[i] ?? 0);
      const dot = svgEl("circle", {
        cx: xScale(i),
        cy: yScale(val),
        r: "4.5",
        fill: color,
        stroke: "var(--surface-chart)",
        "stroke-width": "2",
        class: "rp-svg-point",
      });
      linesG.appendChild(dot);
      dotsByIndex[i].push(dot);
    }
  });
  svg.appendChild(linesG);

  // Per-x hit slices for crosshair + tooltip
  const hitsG = svgEl("g", { class: "rp-svg-hits" });
  const focusable = [];
  const sliceW = n > 1 ? plotW / (n - 1) : plotW;

  cats.forEach((cat, i) => {
    const cx = xScale(i);
    const url = safeUrl(links[i]);
    const hx = i === 0 ? padLeft : cx - sliceW / 2;
    const hw = i === 0 || i === n - 1 ? Math.max(18, sliceW / 2) : Math.max(18, sliceW);

    const summaryVals = series
      .map((s) => `${seriesDisplayName(chart, s.name)}: ${formatVal(Number(s.values?.[i] ?? 0), allIntegers)}`)
      .join(", ");

    const hit = svgEl("rect", {
      x: Math.max(padLeft - 6, hx),
      y: padTop,
      width: hw,
      height: plotH,
      fill: "transparent",
      class: `rp-svg-hit${url ? " is-linked" : ""}`,
      tabindex: "0",
      role: "button",
      "aria-label": `${cat} — ${summaryVals}`,
    });

    const showTip = () => {
      crosshair.setAttribute("x1", String(cx));
      crosshair.setAttribute("x2", String(cx));
      crosshair.setAttribute("visibility", "visible");
      dotsByIndex[i].forEach((d) => {
        d.setAttribute("r", "6");
        d.classList.add("is-active");
      });

      let minY = padTop + plotH;
      const rows = series.map((s, si) => {
        const val = Number(s.values?.[i] ?? 0);
        const py = yScale(val);
        if (py < minY) minY = py;
        return {
          color: series.length > 1 ? seriesColor(chart, si, s.name) : null,
          label: seriesDisplayName(chart, s.name),
          value: formatVal(val, allIntegers),
        };
      });

      const stageW = stage.getBoundingClientRect().width || width;
      const scale = stageW / width;
      tooltip.show(cx * scale, minY * scale, cat, rows, url ? "Click to open" : "");
    };

    const hideTip = () => {
      crosshair.setAttribute("visibility", "hidden");
      dotsByIndex[i].forEach((d) => {
        d.setAttribute("r", "4.5");
        d.classList.remove("is-active");
      });
      tooltip.hide();
    };

    hit.addEventListener("mouseenter", showTip);
    hit.addEventListener("focus", showTip);
    hit.addEventListener("mouseleave", hideTip);
    hit.addEventListener("blur", hideTip);
    if (url) {
      hit.addEventListener("click", () => openLinkIfAny(url));
      hit.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          openLinkIfAny(url);
        }
      });
    }
    hitsG.appendChild(hit);
    focusable.push(hit);
  });

  svg.appendChild(hitsG);
  wireKeyboardNav(focusable);
}

function drawDonutChart(svg, chart, width, allIntegers, tooltip, stage) {
  const cats = chart.categories || [];
  const s = (chart.series || [])[0] || { name: "Value", values: [] };
  const vals = (s.values || []).map((v) => Math.max(0, Number(v ?? 0)));
  const links = chart.links || [];
  const total = vals.reduce((a, b) => a + b, 0);

  const height = 220;
  const cx = width / 2;
  const cy = height / 2;
  const outerR = Math.min(88, Math.min(width, height) * 0.4);
  const innerR = outerR * 0.62;

  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

  if (total <= 0) {
    svg.appendChild(
      svgEl("text", { x: cx, y: cy, "text-anchor": "middle", class: "rp-svg-tick" }, "No data")
    );
    return;
  }

  const g = svgEl("g", { class: "rp-svg-donut" });
  const focusable = [];
  let angle = -Math.PI / 2;

  cats.forEach((cat, i) => {
    const val = vals[i] ?? 0;
    if (val <= 0) return;
    const frac = val / total;
    const sweep = frac * Math.PI * 2;
    const startA = angle;
    const endA = angle + sweep;
    const midA = (startA + endA) / 2;
    angle = endA;

    const color = SERIES_VARS[i % SERIES_VARS.length];
    const url = safeUrl(links[i]);
    const pct = Math.round(frac * 100);

    let d;
    if (frac >= 0.9999) {
      d = [
        `M ${cx} ${cy - outerR}`,
        `A ${outerR} ${outerR} 0 1 1 ${cx - 0.01} ${cy - outerR}`,
        `L ${cx - 0.01} ${cy - innerR}`,
        `A ${innerR} ${innerR} 0 1 0 ${cx} ${cy - innerR}`,
        "Z",
      ].join(" ");
    } else {
      const largeArc = sweep > Math.PI ? 1 : 0;
      const x1 = cx + outerR * Math.cos(startA);
      const y1 = cy + outerR * Math.sin(startA);
      const x2 = cx + outerR * Math.cos(endA);
      const y2 = cy + outerR * Math.sin(endA);
      const x3 = cx + innerR * Math.cos(endA);
      const y3 = cy + innerR * Math.sin(endA);
      const x4 = cx + innerR * Math.cos(startA);
      const y4 = cy + innerR * Math.sin(startA);
      d = [
        `M ${x1} ${y1}`,
        `A ${outerR} ${outerR} 0 ${largeArc} 1 ${x2} ${y2}`,
        `L ${x3} ${y3}`,
        `A ${innerR} ${innerR} 0 ${largeArc} 0 ${x4} ${y4}`,
        "Z",
      ].join(" ");
    }

    const slice = svgEl("path", {
      d,
      fill: color,
      stroke: "var(--surface-chart)",
      "stroke-width": "2",
      class: `rp-svg-slice${url ? " is-linked" : ""}`,
      tabindex: "0",
      role: "button",
      "aria-label": `${cat}: ${formatVal(val, allIntegers)} (${pct}%)`,
    });

    const showTip = () => {
      slice.classList.add("is-active");
      const stageW = stage.getBoundingClientRect().width || width;
      const scale = stageW / width;
      const tx = cx + Math.cos(midA) * (outerR * 0.75);
      const ty = cy + Math.sin(midA) * (outerR * 0.75);
      tooltip.show(
        tx * scale,
        ty * scale,
        cat,
        [{ color, label: `${pct}%`, value: formatVal(val, allIntegers) }],
        url ? "Click to open" : ""
      );
    };
    const hideTip = () => {
      slice.classList.remove("is-active");
      tooltip.hide();
    };

    slice.addEventListener("mouseenter", showTip);
    slice.addEventListener("focus", showTip);
    slice.addEventListener("mouseleave", hideTip);
    slice.addEventListener("blur", hideTip);
    if (url) {
      slice.addEventListener("click", () => openLinkIfAny(url));
      slice.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          openLinkIfAny(url);
        }
      });
    }

    g.appendChild(slice);
    focusable.push(slice);
  });

  // Center total readout
  g.appendChild(
    svgEl(
      "text",
      { x: cx, y: cy - 2, "text-anchor": "middle", class: "rp-svg-donut-total" },
      formatVal(total, allIntegers)
    )
  );
  g.appendChild(
    svgEl(
      "text",
      { x: cx, y: cy + 16, "text-anchor": "middle", class: "rp-svg-tick" },
      "Total"
    )
  );

  svg.appendChild(g);
  wireKeyboardNav(focusable);
}

function buildLegend(chart) {
  const series = chart.series || [];
  const cats = chart.categories || [];
  let items = [];

  if (chart.kind === "donut") {
    if (cats.length < 2) return null;
    items = cats.map((cat, idx) => ({
      color: SERIES_VARS[idx % SERIES_VARS.length],
      label: cat,
    }));
  } else {
    if (series.length < 2) return null;
    items = series.map((s, idx) => ({
      color: seriesColor(chart, idx, s.name),
      label: seriesDisplayName(chart, s.name),
    }));
  }

  return el(
    "div",
    { class: "rp-chart-legend", role: "list", "aria-label": "Chart legend" },
    ...items.map((item) =>
      el(
        "span",
        { class: "rp-legend-item", role: "listitem" },
        el("span", { class: "rp-legend-swatch", style: { backgroundColor: item.color } }),
        el("span", { class: "rp-legend-label" }, item.label)
      )
    )
  );
}

/**
 * Render an interactive chart card into `container`.
 * @param {HTMLElement} container
 * @param {object} chart - models.Chart
 * @returns {() => void} cleanup function
 */
export function renderChart(container, chart) {
  const allIntegers = isIntegerSeries(chart);
  let showingTable = false;

  const toggleBtn = el(
    "button",
    {
      type: "button",
      class: "rp-btn-ghost rp-chart-toggle",
      "aria-pressed": "false",
    },
    "View data"
  );

  const header = el(
    "div",
    { class: "rp-chart-head" },
    el(
      "div",
      { class: "rp-chart-titles" },
      el("h3", { class: "rp-chart-title" }, chart.title || "Chart"),
      chart.subtitle ? el("p", { class: "rp-chart-subtitle" }, chart.subtitle) : null
    ),
    toggleBtn
  );

  const legend = buildLegend(chart);
  const stage = el("div", { class: "rp-chart-stage" });
  const svg = svgEl("svg", {
    class: "rp-chart-svg",
    role: "img",
    "aria-label": buildChartSummary(chart, allIntegers),
    preserveAspectRatio: "xMidYMid meet",
  });
  stage.appendChild(svg);
  const tooltip = createTooltip(stage);

  const tableWrap = buildDataTable(chart, allIntegers);
  tableWrap.hidden = true;

  const caption = chart.source_note
    ? el("p", { class: "rp-chart-caption" }, chart.source_note)
    : null;

  const card = el(
    "figure",
    { class: "rp-chart-card", dataset: { chartId: chart.id || "", chartKind: chart.kind || "" } },
    header,
    legend,
    stage,
    tableWrap,
    caption
  );

  container.appendChild(card);

  let lastWidth = 0;
  function draw() {
    const measured = Math.round(stage.getBoundingClientRect().width);
    const width = Math.max(260, measured || 480);
    if (Math.abs(width - lastWidth) < 4 && svg.childNodes.length > 0) return;
    lastWidth = width;
    tooltip.hide();
    while (svg.firstChild) svg.removeChild(svg.firstChild);

    if (shouldUseHorizontalLayout(chart)) {
      drawHorizontalBar(svg, chart, width, allIntegers, tooltip, stage);
    } else if (chart.kind === "line") {
      drawLineChart(svg, chart, width, allIntegers, tooltip, stage);
    } else if (chart.kind === "donut") {
      drawDonutChart(svg, chart, width, allIntegers, tooltip, stage);
    } else {
      // bar or stacked_bar
      drawVerticalBar(svg, chart, width, allIntegers, tooltip, stage);
    }
  }

  toggleBtn.addEventListener("click", () => {
    showingTable = !showingTable;
    toggleBtn.setAttribute("aria-pressed", String(showingTable));
    toggleBtn.textContent = showingTable ? "View chart" : "View data";
    stage.hidden = showingTable;
    if (legend) legend.hidden = showingTable;
    tableWrap.hidden = !showingTable;
    if (!showingTable) {
      lastWidth = 0;
      draw();
    }
  });

  draw();

  let ro = null;
  let rafId = 0;
  if (typeof ResizeObserver !== "undefined") {
    ro = new ResizeObserver(() => {
      if (showingTable) return;
      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        rafId = 0;
        draw();
      });
    });
    ro.observe(stage);
  }

  return () => {
    if (rafId) cancelAnimationFrame(rafId);
    if (ro) ro.disconnect();
  };
}

/**
 * Render headline KeyNumber tiles with count-up animation for numeric values.
 * @param {HTMLElement} container
 * @param {Array<{label: string, value: string, note?: string}>} keyNumbers
 * @returns {() => void} cleanup function
 */
export function renderKeyNumbers(container, keyNumbers) {
  if (!Array.isArray(keyNumbers) || keyNumbers.length === 0) {
    return () => {};
  }

  const grid = el("div", { class: "rp-kpi-grid" });
  const animTargets = [];
  const reduced = prefersReducedMotion();

  keyNumbers.forEach((kn) => {
    const raw = String(kn.value ?? "").trim();
    const valNode = el("div", { class: "rp-kpi-value" }, raw);
    const tile = el(
      "div",
      { class: "rp-kpi-tile" },
      el("div", { class: "rp-kpi-label" }, kn.label || ""),
      valNode,
      kn.note ? el("div", { class: "rp-kpi-note" }, kn.note) : null
    );
    grid.appendChild(tile);

    // Check if value is a pure formatted number (e.g. "1,240" or "42")
    const numMatch = raw.match(/^([0-9][0-9,]*(?:\.[0-9]+)?)$/);
    if (!reduced && numMatch) {
      const target = Number(numMatch[1].replace(/,/g, ""));
      const hasDecimal = numMatch[1].includes(".");
      if (Number.isFinite(target) && target > 0) {
        animTargets.push({ tile, node: valNode, target, raw, hasDecimal, done: false });
      }
    }
  });

  container.appendChild(grid);

  const rafIds = new Set();
  function finishImmediate(item) {
    if (item.done) return;
    item.done = true;
    item.node.textContent = item.raw;
  }

  function runCountUp(item) {
    if (item.done) return;
    item.done = true;
    const duration = 650;
    const start = performance.now();
    const step = (now) => {
      const t = Math.min(1, (now - start) / duration);
      // Ease out cubic
      const eased = 1 - Math.pow(1 - t, 3);
      const current = item.target * eased;
      if (t >= 1) {
        item.node.textContent = item.raw;
        return;
      }
      item.node.textContent = item.hasDecimal
        ? current.toFixed(2)
        : fmtNumber(Math.round(current));
      const id = requestAnimationFrame(step);
      rafIds.add(id);
    };
    const id = requestAnimationFrame(step);
    rafIds.add(id);
  }

  let io = null;
  if (animTargets.length > 0) {
    if (typeof IntersectionObserver !== "undefined") {
      const targetByTile = new Map(animTargets.map((item) => [item.tile, item]));
      io = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            const item = targetByTile.get(entry.target);
            if (!item || item.done) continue;
            if (entry.isIntersecting) {
              runCountUp(item);
              io.unobserve(entry.target);
            } else if (entry.boundingClientRect.bottom <= 0) {
              finishImmediate(item);
              io.unobserve(entry.target);
            }
          }
        },
        { threshold: 0.1 }
      );
      for (const item of animTargets) {
        const rect = item.tile.getBoundingClientRect();
        if (rect.bottom <= 0) {
          finishImmediate(item);
        } else if (rect.top < window.innerHeight) {
          runCountUp(item);
        } else {
          io.observe(item.tile);
        }
      }
    } else {
      animTargets.forEach(runCountUp);
    }
  }

  return () => {
    if (io) io.disconnect();
    for (const id of rafIds) cancelAnimationFrame(id);
    rafIds.clear();
    for (const item of animTargets) {
      item.node.textContent = item.raw;
    }
  };
}
