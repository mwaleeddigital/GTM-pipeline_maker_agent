// Small chart components shared by all three dashboards. Each returns an HTML/SVG string
// rendered with Alpine's x-html. Colours come from CSS variables, so light and dark mode
// and each project's accent colour work without changes here.

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

// Half-circle gauge made of rounded segments. `value` is 0..1.
export function gauge(value, { segments = 32 } = {}) {
  const cx = 130, cy = 128, r1 = 86, r2 = 122, on = Math.round(Math.max(0, Math.min(1, value)) * segments);
  let out = `<svg viewBox="0 0 260 136" class="block w-full" aria-hidden="true">`;
  for (let i = 0; i < segments; i++) {
    const angle = -90 + (i / (segments - 1)) * 180;
    const fill = i < on ? "var(--accent)" : "var(--sunk)";
    out += `<rect x="${cx - 3.2}" y="${cy - r2}" width="6.4" height="${r2 - r1}" rx="3.2" fill="${fill}" ` +
      `transform="rotate(${angle.toFixed(2)} ${cx} ${cy})"/>`;
  }
  return out + "</svg>";
}

// Vertical pill bars. Normal bars are hatched; the highlighted one is solid with a value bubble.
// rows: [{ label, value, note? }]
export function pillBars(rows, { highlight = -1, fmt = (v) => v, height = 220, ticks = 4, axis = true } = {}) {
  const maxV = Math.max(...rows.map((r) => r.value), 0) || 1;
  const step = niceStep(maxV / ticks);
  const top = Math.ceil(maxV / step) * step;
  const left = axis ? 52 : 0;
  let grid = "";
  if (axis) {
    for (let t = 0; t <= top + 1e-9; t += step) {
      grid += `<div class="absolute left-0 right-0 flex items-center" style="bottom:${(t / top) * 100}%; transform: translateY(50%)">` +
        `<span class="w-[44px] shrink-0 text-right text-[11px] text-ink-3 num">${esc(fmt(t))}</span>` +
        `<span class="ml-2 h-px flex-1" style="background:var(--hair)"></span></div>`;
    }
  }
  let bars = "";
  rows.forEach((r, i) => {
    const hl = i === highlight;
    const h = Math.max(4, (r.value / top) * 100);
    bars += `<div class="relative flex h-full min-w-0 flex-1 items-end justify-center" title="${esc(r.label)}: ${esc(fmt(r.value))}${r.note ? " (" + esc(r.note) + ")" : ""}">` +
      `<div class="relative w-full max-w-[44px] rounded-full ${hl ? "bg-accent" : "hatch"}" style="height:${h}%">` +
      `<span class="absolute -top-1.5 left-1/2 size-2.5 -translate-x-1/2 rounded-full ${hl ? "bg-panel" : "bg-accent"}" style="box-shadow: 0 0 0 2px ${hl ? "var(--accent)" : "var(--panel)"}"></span>` +
      (hl ? `<span class="absolute -top-9 left-1/2 -translate-x-1/2 whitespace-nowrap rounded-full bg-ink px-2 py-0.5 text-[11px] font-medium text-page num">${esc(fmt(r.value))}</span>` : "") +
      `</div></div>`;
  });
  const labels = rows.map((r, i) => `<span class="min-w-0 flex-1 truncate text-center text-[11.5px] ${i === highlight ? "font-medium text-ink" : "text-ink-3"}">${r.short ? `<span class="sm:hidden">${esc(r.short)}</span><span class="hidden sm:inline">${esc(r.label)}</span>` : esc(r.label)}</span>`).join("");
  return `<div class="relative" style="height:${height}px">${grid}` +
    `<div class="absolute inset-y-0 right-0 flex items-end gap-2 sm:gap-3" style="left:${left + 8}px">${bars}</div></div>` +
    `<div class="mt-3 flex gap-2 sm:gap-3" style="padding-left:${left + 8}px">${labels}</div>`;
}

// Heatmap with texture for low values and solid fill for high ones.
// cells[r][c] = number; levels = thresholds for level 1..3 (anything below levels[0] is level 0).
export function heatmap(rowLabels, colLabels, cells, { levels, fmt = (v) => v, title = () => "", thin = false } = {}) {
  const cls = ["heat-0", "heat-1", "heat-2", "heat-3"];
  const level = (v) => (v >= levels[2] ? 3 : v >= levels[1] ? 2 : v >= levels[0] ? 1 : 0);
  const cols = `minmax(0,var(--heat-label,150px)) repeat(${colLabels.length}, minmax(0,1fr))`;
  let out = `<div class="grid gap-1.5" style="grid-template-columns:${cols}">`;
  rowLabels.forEach((rl, r) => {
    out += `<span class="flex min-w-0 items-center pr-2 text-[11.5px] leading-tight text-ink-2 sm:text-[12px]">${esc(rl)}</span>`;
    colLabels.forEach((cl, c) => {
      const v = cells[r][c];
      out += `<span class="h-8 rounded-[9px] ${cls[level(v)]}" title="${esc(rl)}, ${esc(cl)}: ${esc(fmt(v))}${esc(title(r, c))}"></span>`;
    });
  });
  out += `<span></span>` + colLabels.map((c, i) => `<span class="whitespace-nowrap pt-1 text-center text-[10px] tracking-[-0.01em] text-ink-3 sm:text-[11px]${thin && i % 2 ? " invisible sm:visible" : ""}">${esc(c)}</span>`).join("");
  return out + "</div>";
}

export function heatLegend(labels) {
  return labels.map((l, i) => `<span class="chip"><span class="inline-block size-3 rounded-[4px] heat-${i}"></span>${esc(l)}</span>`).join("");
}

// Small rounded delta badge, e.g. +138%.
export function delta(text, positive = true) {
  return `<span class="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium num ${positive ? "bg-ink text-page" : "text-page"}"` +
    `${positive ? "" : ' style="background:var(--crit)"'}>` +
    `<svg viewBox="0 0 12 12" class="size-2.5" aria-hidden="true"><path d="${positive ? "M3 9 9 3M4.5 3H9v4.5" : "M3 3l6 6M9 4.5V9H4.5"}" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>` +
    `${esc(text)}</span>`;
}

function niceStep(raw) {
  if (raw <= 0) return 1;
  const mag = 10 ** Math.floor(Math.log10(raw));
  for (const m of [1, 2, 2.5, 5, 10]) if (raw <= m * mag) return m * mag;
  return 10 * mag;
}
