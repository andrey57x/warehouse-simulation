export const colors = {
  ground: "#147b69", high: "#527fb0", flex: "#cb682d", pack: "#8961a6",
  late: "#be5554", slate: "#697f8a", queue: "#5680b5", ink: "#244149",
  muted: "#557176", grid: "#dce7e3"
};
export const strategies = ["fixed", "queue", "risk"];
export const strategyNames = {fixed: "Закрепление", queue: "По очереди", risk: "По риску"};
export const strategyColors = {fixed: colors.slate, queue: colors.queue, risk: colors.flex};
const num = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 1});
export const number = value => value == null ? "—" : num.format(value);
export const percent = value => value == null ? "—" : number(value * 100) + "%";
export function signed(value) {
  if (Math.abs(value) < .0005) return "0";
  return (value > 0 ? "+" : "−") + number(Math.abs(value) * 100);
}
export function clock(seconds, withSeconds = true) {
  const t = Math.floor(Math.max(0, seconds)) + 8 * 3600;
  const pad = n => String(n).padStart(2, "0");
  return pad(Math.floor(t / 3600)) + ":" + pad(Math.floor(t / 60) % 60) +
         (withSeconds ? ":" + pad(t % 60) : "");
}

export function fit(canvas) {
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 1 || rect.height < 1) return null;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.round(rect.width * dpr), h = Math.round(rect.height * dpr);
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0,0,rect.width,rect.height);
  ctx.textBaseline = "middle";
  return {ctx, w: rect.width, h: rect.height};
}

function text(ctx, value, x, y, opts = {}) {
  ctx.font = (opts.bold ? "650 " : "400 ") + (opts.size || 11) + 'px "Segoe UI", Arial, sans-serif';
  ctx.fillStyle = opts.color || colors.muted;
  ctx.textAlign = opts.align || "left";
  ctx.fillText(value, x, y);
}

function stroke(ctx, points, color, width = 1, dash = []) {
  if (!points.length) return;
  ctx.beginPath();
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.setLineDash(dash);
  ctx.moveTo(points[0][0], points[0][1]);
  for (const p of points.slice(1)) ctx.lineTo(p[0], p[1]);
  ctx.stroke();
  ctx.setLineDash([]);
}

function marker(ctx, x, y, color, radius = 3) {
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
}

export function timelineChart(canvas, rows, series, elapsed, end) {
  const size = fit(canvas);
  if (!size || !rows.length) return;
  const {ctx, w, h} = size;
  const box = {l: 36, r: w - 15, t: 10, b: h - 26};
  const observed = Math.max(1, ...rows.flatMap(r => series.map(s => r[s.key])));
  const factor = 10 ** Math.floor(Math.log10(observed / 4));
  const unit = Math.ceil(observed / 4 / factor) * factor;
  const max = 4 * unit;
  const x = t => box.l + (box.r - box.l) * t / end;
  const y = v => box.b - (box.b - box.t) * v / max;

  for (let i = 0; i <= 4; i++) {
    const yy = y(i * unit);
    stroke(ctx, [[box.l, yy], [box.r, yy]], colors.grid);
    text(ctx, number(i * unit), box.l - 6, yy, {align: "right"});
    const xx = x(i * end / 4);
    text(ctx, clock(i * end / 4, false), xx, h - 9, {align: i === 0 ? "left" : i === 4 ? "right" : "center"});
  }
  const now = x(elapsed);
  if (elapsed < end) {
    ctx.fillStyle = "#eef3ef";
    ctx.fillRect(now, box.t, box.r - now, box.b - box.t);
  }
  for (const item of series) {
    const points = rows.map(r => [x(r.t), y(r[item.key])]);
    stroke(ctx, points, item.color, 1.85);
  }
  stroke(ctx, [[now, box.t], [now, box.b]], "#1f554d", 1.1, [3,3]);
}

export function outcomeBars(canvas, block) {
  const size = fit(canvas);
  if (!size) return;
  const {ctx, w, h} = size;
  const l = Math.min(104, w * .30), r = w - 50, top = 22, rowH = (h - 40) / 3;
  const x = v => l + (r - l) * v;
  for (let i = 0; i <= 4; i++) {
    const v = i / 4;
    const xx = x(v);
    stroke(ctx, [[xx, 10], [xx, h - 27]], colors.grid);
    text(ctx, percent(v), xx, h - 14, {align: "center", size: 10});
  }
  strategies.forEach((s, i) => {
    const entry = block.metrics[s].otd;
    const y = top + rowH * i + 4;
    text(ctx, strategyNames[s], 4, y, {size: 11, color: colors.ink, bold: true});
    ctx.fillStyle = strategyColors[s];
    ctx.fillRect(l, y - 8, Math.max(0, x(entry.mean) - l), 16);
    stroke(ctx, [[x(entry.lo), y], [x(entry.hi), y]], "#213d43", 2);
    for (const v of [entry.lo, entry.hi]) stroke(ctx, [[x(v),y-5], [x(v),y+5]], "#213d43", 1.4);
    text(ctx, percent(entry.mean), w - 3, y, {align: "right", size: 11, bold: true, color: colors.ink});
  });
}

export function resourceBars(canvas, block) {
  const size = fit(canvas);
  if (!size) return;
  const {ctx, w, h} = size;
  const names = [
    ["Подъёмники", "util_lifts"], ["Упаковщики", "util_pack"],
    ["Универсальный", "util_flex_pick"], ["Закреплённые", "util_dedicated_pick"]
  ];
  const l = Math.min(105, w * .33), r = w - 20, top = 12, rowH = (h - 38) / names.length;
  const x = v => l + v * (r - l);
  for (let i = 0; i <= 4; i++) {
    const xx = x(i / 4);
    stroke(ctx, [[xx,6],[xx,h-25]], colors.grid);
    text(ctx, percent(i / 4), xx, h - 13, {align: "center", size: 10});
  }
  names.forEach(([label, key], i) => {
    const y = top + i * rowH;
    text(ctx, label, 4, y + 15, {size: 11, color: colors.ink});
    strategies.forEach((s, j) => {
      const v = block.metrics[s][key].mean;
      ctx.fillStyle = strategyColors[s];
      ctx.fillRect(l, y + j * 10, Math.max(0, x(v) - l), 8);
    });
  });
}

export function forest(canvas, blocks, comparison) {
  const size = fit(canvas);
  if (!size) return;
  const {ctx, w, h} = size;
  const entries = blocks.map(block => [block, block.contrasts[comparison]]);
  let min = Math.min(-.025, ...entries.map(([, c]) => c.lo));
  let max = Math.max(.025, ...entries.map(([, c]) => c.hi));
  const pad = (max - min) * .105;
  min -= pad;
  max += pad;
  const l = Math.min(122, w * .34), r = w - 19, top = 9, row = (h - 34) / entries.length;
  const x = v => l + (v - min) / (max - min) * (r - l);
  const steps = max - min > .19 ? .05 : max - min > .085 ? .02 : .01;
  for (let v = Math.ceil(min / steps) * steps; v <= max + 1e-8; v += steps) {
    const xx = x(v);
    stroke(ctx, [[xx,top],[xx,h-26]], Math.abs(v) < 1e-7 ? "#79958e" : colors.grid,
           1, Math.abs(v) < 1e-7 ? [4,3] : []);
    text(ctx, signed(v), xx, h - 13, {align: "center", size: 10});
  }
  entries.forEach(([block, stats], i) => {
    const y = top + row * (i + .5);
    const tint = stats.mean < 0 ? colors.late : colors.ground;
    text(ctx, number(block.rate) + " зак./мин · " + percent(block.share), 3, y, {size: 10});
    stroke(ctx, [[x(stats.lo),y],[x(stats.hi),y]], tint, 2);
    for (const v of [stats.lo, stats.hi]) stroke(ctx, [[x(v),y-4],[x(v),y+4]], tint, 1.3);
    marker(ctx, x(stats.mean), y, tint, 3.6);
  });
}

export function sensitivity(canvas, rows, key, axisLabels) {
  const size = fit(canvas);
  if (!size) return;
  const {ctx, w, h} = size;
  const all = rows.flatMap(row => strategies.map(s => row.metrics[s].otd.mean));
  const floor = Math.max(0, Math.min(.95, Math.floor((Math.min(...all) - .01) / .05) * .05));
  const l = 39, r = w - 24, top = 11, bottom = h - 36;
  const y = v => bottom - (bottom - top) * (v - floor) / (1 - floor);
  const first = rows[0][key], last = rows.at(-1)[key];
  const x = value => l + 6 + (r - l - 12) * (value - first) / (last - first);
  for (let i = 0; i <= 4; i++) {
    const v = floor + (1 - floor) * i / 4;
    stroke(ctx, [[l,y(v)],[r,y(v)]], colors.grid);
    text(ctx, percent(v), l - 5, y(v), {align: "right", size: 10});
  }
  rows.forEach(row => {
    text(ctx, axisLabels[0] + number(row[key]) + axisLabels[1], x(row[key]), h - 15,
         {align: row === rows[0] ? "left" : row === rows.at(-1) ? "right" : "center", size: 10});
  });
  for (const s of strategies) {
    const points = rows.map(row => [x(row[key]), y(row.metrics[s].otd.mean)]);
    const c = strategyColors[s];
    stroke(ctx, points, c, 2, s === "queue" ? [4,3] : []);
    points.forEach(([xx, yy]) => marker(ctx, xx, yy, c, s === "risk" ? 2.8 : 3.8));
  }
}
