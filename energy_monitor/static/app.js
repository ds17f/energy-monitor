"use strict";
/* Home energy monitor dashboard. Hand-rolled SVG charts, no external libraries. */
const NS = "http://www.w3.org/2000/svg";
const $ = (s) => document.querySelector(s);
const MON = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
const PLAN_IDS = ["E-23", "E-28", "E-16"];
const S = { events: [], status: null, summary: null, daily: null, hourly: null, monthly: null,
            plans: null, holidays: new Set(), plan: "E-23", prof: null, cmp: null,
            dailyRange: "90", heatRange: "90", yoyMode: "kwh", profRange: "30", profDay: "all", costRange: "12m" };
/* Plan colors follow the plan, in fixed palette order (slots 2 to 4). Blue is for usage. */
const planColor = (p) => css("--s" + (PLAN_IDS.indexOf(p) + 2));
const PERIOD_NAME = { super: "Super off-peak", on: "On-peak", off: "Off-peak", all: "All hours" };
const bandVar = { super: "--band-super", on: "--band-on", off: "--band-off" };
const bandSolid = { super: "--solid-super", on: "--solid-on", off: "--solid-off" };

/* ---------- helpers ---------- */
function svgEl(tag, attrs, parent, text) {
  const e = document.createElementNS(NS, tag);
  for (const k in attrs || {}) e.setAttribute(k, attrs[k]);
  if (text != null) e.textContent = text;
  if (parent) parent.appendChild(e);
  return e;
}
const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const fmtDay = (s) => { const [y, m, d] = s.split("-"); return `${+d} ${MON[m - 1]} ${y}`; };
const fmtDayShort = (s) => { const [, m, d] = s.split("-"); return `${+d} ${MON[m - 1]}`; };
const dayNum = (s) => { const [y, m, d] = s.split("-").map(Number); return Date.UTC(y, m - 1, d) / 864e5; };
const numDay = (n) => new Date(n * 864e5).toISOString().slice(0, 10);
const addDays = (s, n) => numDay(dayNum(s) + n);
const hourLong = (h) => `${h % 12 || 12} ${h < 12 ? "a.m." : "p.m."}`;
const hourShort = (h) => `${h % 12 || 12}${h < 12 ? "a" : "p"}`;
const n1 = (v) => (v == null ? "n/a" : v.toFixed(1));
const pct = (v) => (v == null ? "n/a" : `${(v * 100).toFixed(1)}%`);
const money = (v) => (v == null ? "n/a" : `$${v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
const sgn = (v, d = 0) => (v == null ? "n/a" : `${v < 0 ? "\u2212" : "+"}${Math.abs(v).toFixed(d)}`);
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
async function api(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok && r.status !== 409 && r.status !== 202) throw new Error(`${path}: ${r.status}`);
  return r.json();
}
function niceTicks(max, n = 4) {
  if (!(max > 0)) return { max: 1, ticks: [0, 1] };
  const raw = max / n, mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
  const top = Math.ceil(max / step) * step, ticks = [];
  for (let v = 0; v <= top + 1e-9; v += step) ticks.push(+v.toFixed(6));
  return { max: top, ticks };
}
function mkSvg(container, h, minW) {
  container.innerHTML = "";
  const w = Math.max(container.clientWidth || 320, minW || 0);
  const svg = svgEl("svg", { width: w, height: h, viewBox: `0 0 ${w} ${h}`, role: "img" }, container);
  return { svg, w, h };
}
function yAxis(svg, y, ticks, left, right, fmt, unit) {
  ticks.forEach((t) => {
    svgEl("line", { x1: left, x2: right, y1: y(t), y2: y(t), stroke: css("--grid"), "stroke-width": 1 }, svg);
    svgEl("text", { x: left - 6, y: y(t) + 4, "text-anchor": "end" }, svg, fmt ? fmt(t) : t);
  });
  if (unit) svgEl("text", { x: left - 6, y: y(ticks[ticks.length - 1]) - 10, "text-anchor": "start", transform: "translate(-" + (left - 8) + ",0)" }, svg, unit);
}
function legend(id, items) {
  $(id).innerHTML = items.map((i) =>
    `<span><i class="${i.cls || ""}" style="background:${i.color};${i.dash ? "background:none;border-top:2px dashed " + i.color + ";height:0" : ""}${i.box ? "background:none;border:2px solid " + i.color + ";height:10px;width:16px;border-radius:2px" : ""}${i.style || ""}"></i>${esc(i.label)}</span>`).join("");
}
function hourRange(a, b) { return `${hourLong(a)} to ${hourLong(b % 24)}`; }
const isWeekday = (day) => { const d = (dayNum(day) + 4) % 7; return d >= 1 && d <= 5 && !S.holidays.has(day); };
const planInfo = (id) => S.plans && S.plans.plans.find((p) => p.id === id);
/* Period of a clock hour on the selected plan. weekday=false covers weekends and holidays. */
function periodOf(plan, weekday, hr) {
  const info = planInfo(plan); if (!info || !info.periods.length) return "all";
  const sup = info.periods[0], on = info.periods[1];
  if (hr >= sup.start && hr < sup.end) return "super";
  if (weekday && hr >= on.start && hr < on.end) return "on";
  return "off";
}
const tip = $("#tip");
function showTip(html, cx, cy) {
  tip.innerHTML = html; tip.hidden = false;
  const r = tip.getBoundingClientRect();
  let x = cx + 14, y = cy - r.height - 12;
  if (x + r.width > innerWidth - 6) x = cx - r.width - 14;
  if (x < 6) x = 6;
  if (y < 6) y = cy + 18;
  tip.style.left = x + "px"; tip.style.top = y + "px";
}
const hideTip = () => { tip.hidden = true; };
function tipRow(color, label, value) {
  return `<div class="row"><span><i class="sw" style="background:${color}"></i>${esc(label)}</span><b>${value}</b></div>`;
}
function setTable(id, headers, rows) {
  const box = $("#tbl-" + id);
  box.innerHTML = `<table><thead><tr>${headers.map((h) => `<th scope="col">${esc(h)}</th>`).join("")}</tr></thead><tbody>` +
    rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c ?? "")}</td>`).join("")}</tr>`).join("") + "</tbody></table>";
}
function emptyMsg(container, text) { container.innerHTML = `<div class="empty">${esc(text)}</div>`; }

/* ---------- header ---------- */
const STATUS_TEXT = { ok: ["ok", "OK"], no_credentials: ["warn", "no SRP credentials set"],
  auth_error: ["bad", "SRP login failed"], error: ["bad", "error"], running: ["warn", "running"] };
function renderStatus() {
  const s = S.status; if (!s) return;
  const lr = s.last_run;
  let run = "no update yet";
  if (lr) {
    const [cls, txt] = STATUS_TEXT[lr.status] || ["warn", lr.status];
    const when = (lr.finished_at || lr.started_at).replace("T", " ").slice(0, 16);
    run = `last update ${esc(when)} <span class="st-${cls}">${esc(txt)}</span>`;
    if (lr.status !== "ok" && lr.message) run += ` (${esc(lr.message)})`;
  }
  $("#status").innerHTML = (s.data_through ? `Data through ${fmtDay(s.data_through)}` : "No data") +
    `, ${run}` + (s.next_update ? `. Next update ${esc(s.next_update.replace("T", " "))}.` : "");
  $("#btn-update").disabled = !!s.update_running;
  $("#btn-update").textContent = s.update_running ? "Updating..." : "Update now";
}
async function loadStatus() { S.status = await api("/api/status"); renderStatus(); return S.status; }
$("#btn-update").addEventListener("click", async () => {
  await api("/api/update", { method: "POST" });
  for (let i = 0; i < 120; i++) {
    await new Promise((r) => setTimeout(r, 1500));
    const s = await loadStatus();
    if (!s.update_running) break;
  }
  await loadAll(true);
});
$("#btn-theme").addEventListener("click", () => {
  const cur = document.documentElement.dataset.theme ||
    (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const next = cur === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem("theme", next); } catch (e) {}
  drawAll();
});
try { const t = new URLSearchParams(location.search).get("theme") || localStorage.getItem("theme"); if (t === "dark" || t === "light") document.documentElement.dataset.theme = t; } catch (e) {}
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => drawAll());

/* ---------- plan selector, tiles, rate card ---------- */
function planLabel(id) { const p = planInfo(id); return p ? `${id} ${p.name}` : id; }
function fillPlanSelect() {
  $("#sel-plan").innerHTML = PLAN_IDS.map((id) => `<option value="${id}">${esc(planLabel(id))}</option>`).join("");
  $("#sel-plan").value = S.plan;
}
function renderTiles() {
  const box = $("#tiles"), s = S.summary;
  if (!s || !s.data_end) { box.innerHTML = ""; return; }
  const cur = s.last7, ly = s.last7_last_year, l30 = s.last30;
  const tiles = [];
  tiles.push({ lab: "Last 7 days, average", val: n1(cur.avg_kwh_per_day), unit: " kWh/day",
               sub: `${fmtDayShort(cur.start)} to ${fmtDay(cur.end)}` });
  const dLy = deltaText(cur.avg_kwh_per_day, ly.avg_kwh_per_day);
  tiles.push({ lab: "vs same days last year", val: sgn(dLy) + (dLy == null ? "" : "%"),
               sub: ly.days ? `${n1(ly.avg_kwh_per_day)} kWh/day then` : "No data for last year" });
  const info = planInfo(S.plan);
  if (info && info.periods.length) {
    const a = cur.shares[S.plan], b = l30 && l30.days ? l30.shares[S.plan] : null;
    const sup = info.periods[0], on = info.periods[1];
    const more = (k) => (b ? `${pct(b[k])} over the last ${l30.days} days` : "");
    tiles.push({ lab: `In ${S.plan} super off-peak, ${hourRange(sup.start, sup.end).replace(" to ", "-")}`, val: pct(a.super_offpeak),
                 sub: "Last 7 days. " + more("super_offpeak") });
    tiles.push({ lab: `In ${S.plan} on-peak, ${hourRange(on.start, on.end).replace(" to ", "-")} weekdays`, val: pct(a.onpeak),
                 sub: "Last 7 days. " + more("onpeak") });
  } else {
    tiles.push({ lab: `${S.plan} ${info ? info.name : ""}`, val: "Flat", sub: "One price in every hour. Select E-28 or E-16 to see the peak and super off-peak shares." });
  }
  box.innerHTML = tiles.map((t) => `<div class="tile"><div class="lab">${esc(t.lab)}</div>
    <div class="val">${esc(t.val)}<small>${esc(t.unit || "")}</small></div><div class="sub">${esc(t.sub)}</div></div>`).join("");
}
function deltaText(a, b) { return a == null || b == null || !b ? null : (a - b) / b * 100; }
function renderRateCard() {
  const info = planInfo(S.plan), box = $("#ratecard");
  if (!info) { box.innerHTML = ""; return; }
  const r = info.rates_cents, c = (v) => (v == null ? "" : v.toFixed(2));
  const rows = info.periods.length ? info.periods : [{ key: "all", label: "All hours", days: "every day" }];
  const hrs = (p) => (p.start == null ? (p.key === "all" ? "all hours" : "all other hours") : hourRange(p.start, p.end));
  const body = rows.map((p) => `<tr><td><i class="sw" style="background:${p.key === "all" ? "var(--axis)" : css(bandSolid[p.key])}"></i>${esc(p.label)}</td><td>${esc(hrs(p))}</td><td>${esc(p.days)}</td>` +
    ["winter", "summer", "summer_peak"].map((sn) => `<td>${c(r[sn][p.key])}</td>`).join("") + "</tr>").join("");
  const dem = info.demand_per_kw ? `<tr class="dem"><td colspan="3">Demand charge, $ per kW each month</td>` +
    ["winter", "summer", "summer_peak"].map((sn) => `<td>$${info.demand_per_kw[sn].toFixed(2)}</td>`).join("") + "</tr>" : "";
  box.innerHTML = `<div class="card-head"><h2>${esc(planLabel(S.plan))}: rate card</h2></div>
    <div class="tbl-wrap"><table><thead><tr><th>Period</th><th>Hours</th><th>Days</th><th>Winter<br><small>Nov-Apr</small></th><th>Summer<br><small>May, Jun, Sep, Oct</small></th><th>Summer peak<br><small>Jul, Aug</small></th></tr></thead>
    <tbody>${body}${dem}</tbody></table></div>
    <p class="note">Energy rates in cents per kWh. They exclude taxes, fees and the monthly service charge.${info.demand_per_kw ? " The demand charge is the monthly average of the highest on-peak hour of each weekday (kW), times the rate." : ""}${info.periods.length ? "" : " Flat rate: no peak or off-peak periods."}</p>`;
}

/* ---------- 1. average load by hour, with plan bands ---------- */
const PROF_LABEL = { 7: "last 7 days", 30: "last 30 days", 90: "last 90 days", 365: "last year" };
const DAY_LABEL = { all: "all days", weekday: "weekdays", weekend: "weekends" };
async function loadProfile() {
  if (!S.status || !S.status.data_through) { S.prof = null; return; }
  const end = S.status.data_through;
  S.prof = await api(`/api/profile?start=${addDays(end, -(+S.profRange - 1))}&end=${end}&daytype=${S.profDay}`);
}
function drawProfile() {
  const c = $("#c-profile"), P = S.prof;
  if (!P || !P.days) { $("#profile-legend").innerHTML = ""; $("#profile-sub").textContent = ""; emptyMsg(c, "No data in this range."); return; }
  const info = planInfo(S.plan), hasBands = info && info.periods.length;
  const wk = S.profDay !== "weekend";   // on weekends there is no on-peak period
  $("#profile-sub").textContent = `Average kWh used in each hour of the day. ${DAY_LABEL[S.profDay][0].toUpperCase() + DAY_LABEL[S.profDay].slice(1)}, ${PROF_LABEL[S.profRange]} (${P.days} days).`;
  const per = (hr) => (hasBands ? periodOf(S.plan, wk, hr) : "all");
  const present = hasBands ? ["super", "on", "off"].filter((k) => k !== "on" || S.profDay !== "weekend") : [];
  const onLabel = S.profDay === "all" ? "On-peak (weekdays)" : "On-peak";
  const nameOf = (k) => (k === "on" ? onLabel : PERIOD_NAME[k]);
  legend("#profile-legend", [{ color: css("--s1"), cls: "sq", label: "Average kWh in the hour" }]
    .concat(present.map((k) => ({ color: css(bandSolid[k]), cls: "sq", label: nameOf(k) }))));
  $("#profile-note").textContent = hasBands ? "" : `${S.plan} is a flat rate: the price is the same in every hour, so there are no bands.`;
  const { svg, w, h } = mkSvg(c, 300);
  const m = { l: 40, r: 10, t: 26, b: 28 }, pw = w - m.l - m.r, ph = h - m.t - m.b;
  const v = P.avg_kwh, nt = niceTicks(Math.max(0.5, ...v.filter((q) => q != null)));
  const bw = pw / 24, bx = (hr) => m.l + hr * bw, y = (q) => m.t + ph - q / nt.max * ph;
  // bands: runs of equal period
  const bandLabels = [];
  if (hasBands) {
    let a = 0;
    for (let hr = 1; hr <= 24; hr++) {
      if (hr < 24 && per(hr) === per(a)) continue;
      const k = per(a);
      svgEl("rect", { x: bx(a), y: m.t, width: bx(hr) - bx(a), height: ph, fill: css(bandVar[k]) }, svg);
      const lab = nameOf(k), fit = (bx(hr) - bx(a)) > lab.length * 6.1 + 8;
      if (fit) bandLabels.push([bx(a) + 5, lab]);
      a = hr;
    }
  }
  yAxis(svg, y, nt.ticks, m.l, w - m.r, (t) => t);
  svgEl("text", { x: m.l, y: 12 }, svg, "kWh per hour");
  for (let hr = 0; hr < 24; hr += 3) svgEl("text", { x: bx(hr), y: h - 8, "text-anchor": "middle" }, svg, hourShort(hr));
  v.forEach((q, hr) => { if (q == null) return;
    const x0 = bx(hr) + 1, x1 = bx(hr + 1) - 1, top = y(q), r = Math.min(3, (x1 - x0) / 2, y(0) - top);
    svgEl("path", { d: `M${x0},${y(0)}V${top + r}Q${x0},${top} ${x0 + r},${top}H${x1 - r}Q${x1},${top} ${x1},${top + r}V${y(0)}Z`, fill: css("--s1") }, svg); });
  svgEl("line", { x1: m.l, x2: w - m.r, y1: y(0), y2: y(0), stroke: css("--axis") }, svg);
  bandLabels.forEach(([lx, lab]) => svgEl("text", { x: lx, y: m.t + 12, class: "ink halo" }, svg, lab));
  const ov = svgEl("rect", { class: "overlay", x: m.l, y: m.t, width: pw, height: ph }, svg);
  const mark = svgEl("rect", { fill: "none", stroke: css("--ink"), "stroke-width": 1.5, visibility: "hidden", "pointer-events": "none" }, svg);
  const move = (e) => {
    const hr = Math.max(0, Math.min(23, Math.floor((e.offsetX - m.l) / pw * 24))), q = v[hr];
    mark.setAttribute("x", bx(hr)); mark.setAttribute("y", m.t); mark.setAttribute("width", bw); mark.setAttribute("height", ph); mark.setAttribute("visibility", "visible");
    showTip(`<b>${hourRange(hr, hr + 1)}</b>` + tipRow(css("--s1"), "Average", q == null ? "n/a" : q.toFixed(2) + " kWh") +
      `<div>${esc(hasBands ? S.plan + " " + nameOf(per(hr)).toLowerCase() : S.plan + " flat rate")}</div>`, e.clientX, e.clientY);
  };
  ov.addEventListener("pointermove", move); ov.addEventListener("pointerdown", move);
  ov.addEventListener("pointerleave", () => { hideTip(); mark.setAttribute("visibility", "hidden"); });
  setTable("profile", ["Hour", "Average kWh", S.plan + " period"], v.map((q, hr) => [hourRange(hr, hr + 1), q == null ? "" : q.toFixed(3), PERIOD_NAME[per(hr)]]));
}

function eventTag(e) { return e.placeholder ? " (planned)" : ""; }

/* ---------- 2. daily ---------- */
function rangeStart(r) {
  const end = S.status.data_through;
  return r === "all" ? S.status.first_day : addDays(end, -(+r - 1));
}
async function loadDaily() {
  if (!S.status || !S.status.data_through) { S.daily = []; return; }
  const r = await api(`/api/daily?start=${rangeStart(S.dailyRange)}&end=${S.status.data_through}`);
  S.daily = r.days;
}
function eventLines(svg, x, m, h, y0, x0, x1, evs) {
  evs.forEach((e, i) => {
    const px = x(dayNum(e.date)); if (px < x0 || px > x1) return;
    svgEl("line", { x1: px, x2: px, y1: m.t, y2: y0, stroke: css("--ink2"), "stroke-width": 1.25, "stroke-dasharray": e.placeholder ? "2 3" : "5 3" }, svg);
    const left = px > x1 - 150, ty = m.t + 10 + (i % 3) * 13;
    svgEl("text", { x: left ? px - 4 : px + 4, y: ty, "text-anchor": left ? "end" : "start", class: "ink", "font-size": 11 }, svg, e.label + eventTag(e));
  });
}
function drawDaily() {
  const c = $("#c-daily"), D = S.daily;
  legend("#daily-legend", [{ color: css("--muted"), label: "Daily kWh" }, { color: css("--s1"), label: "7-day average" }].concat(S.events.length ? [{ color: css("--ink2"), label: "Change (dashed line)", dash: true }] : []));
  if (!D || !D.length) { emptyMsg(c, "No data."); return; }
  const { svg, w, h } = mkSvg(c, 300);
  const m = { l: 40, r: 12, t: 26, b: 26 }, pw = w - m.l - m.r, ph = h - m.t - m.b;
  const t0 = dayNum(D[0].day), t1 = dayNum(D[D.length - 1].day), span = Math.max(1, t1 - t0);
  const nt = niceTicks(Math.max(...D.map((d) => d.kwh)));
  const x = (t) => m.l + (t - t0) / span * pw, y = (v) => m.t + ph - v / nt.max * ph;
  yAxis(svg, y, nt.ticks, m.l, w - m.r, (t) => t);
  svgEl("text", { x: m.l, y: 12 }, svg, "kWh per day");
  // x labels at month starts (thinned)
  const months = []; let cur = "";
  D.forEach((d) => { const mm = d.day.slice(0, 7); if (mm !== cur) { cur = mm; months.push(d); } });
  const every = Math.ceil(months.length / Math.max(2, Math.floor(pw / 70)));
  months.forEach((d, i) => { if (i % every) return;
    const [yy, mo] = d.day.split("-"); svgEl("text", { x: x(dayNum(d.day)), y: h - 8, "text-anchor": "middle" }, svg, `${MON[mo - 1]}${(mo == 1 || i === 0) ? " " + yy : ""}`); });
  const mk = (key) => { let p = "", prev = null;
    D.forEach((d) => { const t = dayNum(d.day); p += `${prev === null || t - prev > 1 ? "M" : "L"}${x(t).toFixed(1)},${y(d[key]).toFixed(1)}`; prev = t; }); return p; };
  svgEl("path", { d: mk("kwh"), fill: "none", stroke: css("--muted"), "stroke-width": 1, "stroke-linejoin": "round" }, svg);
  svgEl("path", { d: mk("roll7"), fill: "none", stroke: css("--s1"), "stroke-width": 2.25, "stroke-linejoin": "round" }, svg);
  eventLines(svg, x, m, h, y(0), m.l, w - m.r, S.events);
  const cross = svgEl("line", { y1: m.t, y2: y(0), stroke: css("--ink2"), "stroke-dasharray": "3 3", visibility: "hidden" }, svg);
  const dot = svgEl("circle", { r: 4.5, fill: css("--s1"), stroke: css("--surface"), "stroke-width": 2, visibility: "hidden" }, svg);
  const ov = svgEl("rect", { class: "overlay", x: m.l, y: m.t, width: pw, height: ph }, svg);
  const move = (e) => {
    const t = t0 + (e.offsetX - m.l) / pw * span;
    let lo = 0, hi = D.length - 1;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (dayNum(D[mid].day) < t) lo = mid + 1; else hi = mid; }
    if (lo > 0 && Math.abs(dayNum(D[lo - 1].day) - t) < Math.abs(dayNum(D[lo].day) - t)) lo--;
    const d = D[lo], px = x(dayNum(d.day));
    cross.setAttribute("x1", px); cross.setAttribute("x2", px); cross.setAttribute("visibility", "visible");
    dot.setAttribute("cx", px); dot.setAttribute("cy", y(d.roll7)); dot.setAttribute("visibility", "visible");
    const ev = S.events.filter((q) => q.date === d.day).map((q) => `<div>${esc(q.label)}${eventTag(q)}</div>`).join("");
    showTip(`<b>${fmtDay(d.day)}</b>` + tipRow(css("--muted"), "Day", d.kwh.toFixed(1) + " kWh") +
      tipRow(css("--s1"), "7-day average", d.roll7.toFixed(1) + " kWh") + (d.cost != null ? tipRow(css("--ink2"), "Billed cost", money(d.cost)) : "") + ev, e.clientX, e.clientY);
  };
  ov.addEventListener("pointermove", move); ov.addEventListener("pointerdown", move);
  ov.addEventListener("pointerleave", () => { hideTip(); cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); });
  setTable("daily", ["Day", "kWh", "7-day average kWh", "Billed cost"], D.slice().reverse().map((d) => [d.day, d.kwh.toFixed(1), d.roll7.toFixed(1), d.cost == null ? "" : d.cost.toFixed(2)]));
}

/* ---------- 3. heatmap ---------- */
const RAMP = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"];
function hex(c) { return [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16)); }
function ramp(t) {
  const dark = css("color-scheme") === "dark";
  const R = dark ? RAMP.slice().reverse().slice(0, 6) : RAMP;  // dark: near zero is the darkest step
  const p = Math.max(0, Math.min(1, t)) * (R.length - 1), i = Math.min(R.length - 2, Math.floor(p)), f = p - i;
  const a = hex(R[i]), b = hex(R[i + 1]);
  return `rgb(${a.map((v, k) => Math.round(v + (b[k] - v) * f)).join(",")})`;
}
async function loadHourly() {
  if (!S.status || !S.status.data_through) { S.hourly = null; return; }
  const end = S.status.data_through;
  S.hourly = await api(`/api/hourly?start=${addDays(end, -(+S.heatRange - 1))}&end=${end}`);
}
function drawHeat() {
  const c = $("#c-heat"), H = S.hourly;
  if (!H || !H.hour.length) { emptyMsg(c, "No data."); return; }
  const start = H.hour[0].slice(0, 10), end = H.hour[H.hour.length - 1].slice(0, 10);
  const nd = dayNum(end) - dayNum(start) + 1, grid = new Map();
  H.hour.forEach((s, i) => grid.set(s.slice(0, 10) + s.slice(11, 13), H.kwh[i]));
  const sorted = H.kwh.slice().sort((a, b) => a - b), vmax = Math.max(0.5, sorted[Math.floor(sorted.length * 0.97)]);
  const m = { l: 34, r: 8, t: 30, b: 4 }, ch = 11, minCell = 5;
  const cw0 = c.clientWidth || 320;
  const { svg, w, h } = mkSvg(c, m.t + 24 * ch + m.b + 18, m.l + m.r + nd * minCell);
  const cell = (w - m.l - m.r) / nd;
  for (let hr = 0; hr < 24; hr += 3) svgEl("text", { x: m.l - 5, y: m.t + hr * ch + 9, "text-anchor": "end" }, svg, hourShort(hr));
  let prevM = "";
  for (let i = 0; i < nd; i++) {
    const day = addDays(start, i);
    if (day.slice(0, 7) !== prevM && (day.slice(8) === "01" || i === 0)) {
      prevM = day.slice(0, 7);
      if (cell * 28 > 10 || prevM.endsWith("01") || i === 0) svgEl("text", { x: m.l + i * cell, y: m.t - 18 }, svg, MON[+day.slice(5, 7) - 1] + (day.slice(5, 7) === "01" || i === 0 ? " " + day.slice(0, 4) : ""));
    }
    for (let hr = 0; hr < 24; hr++) {
      const v = grid.get(day + String(hr).padStart(2, "0")); if (v == null) continue;
      svgEl("rect", { x: m.l + i * cell, y: m.t + hr * ch, width: cell + 0.4, height: ch + 0.4, fill: ramp(v / vmax), "shape-rendering": "crispEdges" }, svg);
    }
  }
  const hinfo = planInfo(S.plan), hOver = hinfo && hinfo.periods.length;
  if (hOver) {   // plan windows: dashed lines for super off-peak (every day), boxes for on-peak (weekdays)
    const sup = hinfo.periods[0], on = hinfo.periods[1], x0 = m.l, x1 = m.l + nd * cell;
    const both = (attrs, dash) => { svgEl("line", Object.assign({ stroke: css("--surface"), "stroke-width": 4, opacity: .85 }, attrs), svg);
      svgEl("line", Object.assign({ stroke: css("--ink"), "stroke-width": 1.5, "stroke-dasharray": dash }, attrs), svg); };
    [sup.start, sup.end].forEach((hr) => both({ x1: x0, x2: x1, y1: m.t + hr * ch, y2: m.t + hr * ch }, "5 3"));
    for (let i = 0; i < nd;) {
      if (!isWeekday(addDays(start, i))) { i++; continue; }
      let j = i; while (j + 1 < nd && isWeekday(addDays(start, j + 1))) j++;
      const rx = m.l + i * cell, rw = (j - i + 1) * cell, ry = m.t + on.start * ch, rh = (on.end - on.start) * ch;
      svgEl("rect", { x: rx, y: ry, width: rw, height: rh, fill: "none", stroke: css("--surface"), "stroke-width": 4, opacity: .85 }, svg);
      svgEl("rect", { x: rx, y: ry, width: rw, height: rh, fill: "none", stroke: css("--ink"), "stroke-width": 1.5 }, svg);
      i = j + 1;
    }
  }
  S.events.forEach((e, i) => { if (e.date < start || e.date > end) return;
    const px = m.l + (dayNum(e.date) - dayNum(start)) * cell;
    svgEl("line", { x1: px, x2: px, y1: m.t - 6, y2: m.t + 24 * ch, stroke: css("--ink"), "stroke-width": 1.5, "stroke-dasharray": e.placeholder ? "2 3" : "5 3" }, svg);
  });
  const ov = svgEl("rect", { class: "overlay", x: m.l, y: m.t, width: w - m.l - m.r, height: 24 * ch }, svg);
  const mark = svgEl("rect", { fill: "none", stroke: css("--ink"), "stroke-width": 1.5, visibility: "hidden", "pointer-events": "none" }, svg);
  const move = (e) => {
    const i = Math.max(0, Math.min(nd - 1, Math.floor((e.offsetX - m.l) / cell))), hr = Math.max(0, Math.min(23, Math.floor((e.offsetY - m.t) / ch)));
    const day = addDays(start, i), v = grid.get(day + String(hr).padStart(2, "0"));
    mark.setAttribute("x", m.l + i * cell); mark.setAttribute("y", m.t + hr * ch); mark.setAttribute("width", Math.max(cell, 3)); mark.setAttribute("height", ch); mark.setAttribute("visibility", "visible");
    const ev = S.events.filter((q) => q.date === day).map((q) => `<div>${esc(q.label)}${eventTag(q)}</div>`).join("");
    showTip(`<b>${fmtDay(day)}, ${hourLong(hr)}</b><div>${v == null ? "No data" : v.toFixed(2) + " kWh"}</div>${ev}`, e.clientX, e.clientY);
  };
  ov.addEventListener("pointermove", move); ov.addEventListener("pointerdown", move);
  ov.addEventListener("pointerleave", () => { hideTip(); mark.setAttribute("visibility", "hidden"); });
  const stops = [0, .25, .5, .75, 1].map((t) => ramp(t)).join(",");
  $("#heat-legend").innerHTML = `<span>0 kWh<i class="grad" style="background:linear-gradient(90deg,${stops})"></i>${vmax.toFixed(1)}+ kWh in one hour</span>` +
    (hOver ? `<span><i style="background:none;border-top:2px dashed ${css("--ink")};height:0"></i>${S.plan} super off-peak edges</span><span><i style="background:none;border:2px solid ${css("--ink")};width:16px;height:10px;border-radius:2px"></i>${S.plan} on-peak (weekdays only)</span>` : "") +
    (S.events.length ? `<span><i style="background:none;border-top:2px dashed ${css("--ink")};height:0"></i>Change</span>` : "");
  $("#heat-sub").textContent = hOver ? `Each cell is one hour. Dark cells use more kWh. Dashed lines mark the ${S.plan} super off-peak window. Boxes mark the on-peak window on weekdays that are not SRP holidays.` : `Each cell is one hour. Dark cells use more kWh. ${S.plan} is a flat rate, so there are no plan windows.`;
  // table: hours in rows by day
  const days = []; for (let i = nd - 1; i >= 0; i--) days.push(addDays(start, i));
  setTable("heat", ["Day", ...Array.from({ length: 24 }, (_, k) => hourShort(k))],
    days.map((d) => [d, ...Array.from({ length: 24 }, (_, k) => { const v = grid.get(d + String(k).padStart(2, "0")); return v == null ? "" : v.toFixed(1); })]));
}

/* ---------- 4. year over year ---------- */
async function loadMonthly() { S.monthly = (await api("/api/monthly")).months; }
function drawYoy() {
  const c = $("#c-yoy"), M = S.monthly;
  if (!M || !M.length) { emptyMsg(c, "No data."); return; }
  const key = S.yoyMode === "kwh" ? "kwh" : "kwh_per_day";
  const years = [...new Set(M.map((r) => +r.month.slice(0, 4)))].sort((a, b) => b - a);
  const cols = [css("--s1"), css("--s2"), css("--s3"), css("--s4")];
  const colOf = (yr) => cols[Math.min(years.indexOf(yr), 3)];
  legend("#yoy-legend", years.map((yr) => ({ color: colOf(yr), label: String(yr) })));
  const { svg, w, h } = mkSvg(c, 300);
  const m = { l: 44, r: 40, t: 14, b: 28 }, pw = w - m.l - m.r, ph = h - m.t - m.b;
  const nt = niceTicks(Math.max(...M.map((r) => r[key])));
  const x = (mo) => m.l + (mo - 0.5) / 12 * pw, y = (v) => m.t + ph - v / nt.max * ph;
  yAxis(svg, y, nt.ticks, m.l, w - m.r, (t) => t);
  MON.forEach((n, i) => svgEl("text", { x: x(i + 1), y: h - 8, "text-anchor": "middle" }, svg, pw < 420 ? n[0] : n));
  const usedLabels = [];
  years.forEach((yr) => {
    const pts = M.filter((r) => +r.month.slice(0, 4) === yr).map((r) => ({ mo: +r.month.slice(5), v: r[key], r }));
    let p = ""; pts.forEach((q, i) => { p += `${i && q.mo - pts[i - 1].mo === 1 ? "L" : "M"}${x(q.mo)},${y(q.v)}`; });
    svgEl("path", { d: p, fill: "none", stroke: colOf(yr), "stroke-width": 2.25, "stroke-linejoin": "round" }, svg);
    pts.forEach((q) => { const part = q.r.days < q.r.days_in_month && S.yoyMode === "kwh";
      svgEl("circle", { cx: x(q.mo), cy: y(q.v), r: 4, fill: part ? css("--surface") : colOf(yr), stroke: part ? colOf(yr) : css("--surface"), "stroke-width": part ? 2 : 1.5 }, svg); });
    const last = pts[pts.length - 1];
    if (last) { let ty = y(last.v) + 4; const tk = x(last.mo);
      if (!usedLabels.some((q) => Math.abs(q[0] - tk) < 40 && Math.abs(q[1] - ty) < 12)) { usedLabels.push([tk, ty]); svgEl("text", { x: tk + 8, y: ty, class: "ink" }, svg, String(yr)); } }
  });
  const ov = svgEl("rect", { class: "overlay", x: m.l, y: m.t, width: pw, height: ph }, svg);
  const cross = svgEl("line", { y1: m.t, y2: y(0), stroke: css("--ink2"), "stroke-dasharray": "3 3", visibility: "hidden" }, svg);
  const move = (e) => {
    const mo = Math.max(1, Math.min(12, Math.floor((e.offsetX - m.l) / pw * 12) + 1));
    cross.setAttribute("x1", x(mo)); cross.setAttribute("x2", x(mo)); cross.setAttribute("visibility", "visible");
    const rows = years.map((yr) => M.find((r) => r.month === `${yr}-${String(mo).padStart(2, "0")}`)).filter(Boolean)
      .map((r) => tipRow(colOf(+r.month.slice(0, 4)), r.month.slice(0, 4), (S.yoyMode === "kwh" ? Math.round(r.kwh) + " kWh" : r.kwh_per_day.toFixed(1) + " kWh/day") + (r.days < r.days_in_month ? ` (${r.days} days)` : ""))).join("");
    showTip(`<b>${MON[mo - 1]}</b>${rows || "<div>No data</div>"}`, e.clientX, e.clientY);
  };
  ov.addEventListener("pointermove", move); ov.addEventListener("pointerdown", move);
  ov.addEventListener("pointerleave", () => { hideTip(); cross.setAttribute("visibility", "hidden"); });
  const asc = years.slice().reverse();
  setTable("yoy", ["Month", ...asc.map(String)], MON.map((n, i) => [n, ...asc.map((yr) => {
    const r = M.find((q) => q.month === `${yr}-${String(i + 1).padStart(2, "0")}`); return r ? (S.yoyMode === "kwh" ? Math.round(r.kwh) : r.kwh_per_day.toFixed(1)) : ""; })]));
}

/* ---------- 5. plan cost comparison ---------- */
async function loadCosts() { S.cmp = await api("/api/plan-comparison?range=" + encodeURIComponent(S.costRange)); }
function fillCostRanges() {
  const st = S.status; if (!st || !st.first_day) return;
  const ey = +st.data_through.slice(0, 4), years = [];
  for (let y = +st.first_day.slice(0, 4); y <= ey; y++) if (st.first_day <= `${y}-01-01` && st.data_through >= `${y}-12-31`) years.push(y);
  const items = [["12m", "12 months"], ["3m", "3 months"], ["ytd", "Year to date"], ...years.map((y) => [String(y), String(y)]), ["all", "All"]];
  if (!items.some((i) => i[0] === S.costRange)) S.costRange = "12m";
  $("#seg-cost").innerHTML = items.map(([k, t]) => `<button type="button" data-r="${k}" class="${k === S.costRange ? "on" : ""}">${esc(t)}</button>`).join("");
}
const monthLab = (mo) => `${MON[+mo.slice(5) - 1]} ${mo.slice(2, 4)}`;
const monthLong = (mo) => `${MON[+mo.slice(5) - 1]} ${mo.slice(0, 4)}`;
function spread(ys, gap, lo, hi) {   // push label positions apart
  const idx = ys.map((y, i) => i).sort((a, b) => ys[a] - ys[b]), out = ys.slice();
  for (let k = 1; k < idx.length; k++) if (out[idx[k]] - out[idx[k - 1]] < gap) out[idx[k]] = out[idx[k - 1]] + gap;
  const over = out[idx[idx.length - 1]] - hi; if (over > 0) idx.forEach((i) => { out[i] -= over; });
  return out.map((y) => Math.max(lo, y));
}
function drawCost() {
  const c = $("#c-cost"), d = S.cmp, tb = $("#cost-totals");
  if (!d || !d.months.length) { tb.innerHTML = ""; $("#cost-legend").innerHTML = ""; $("#cost-range").textContent = ""; emptyMsg(c, "No data."); $("#c-costdiff").innerHTML = ""; return; }
  const C = d.months, T = d.totals, partial = C.filter((r) => r.days < r.days_in_month);
  $("#cost-range").textContent = `${fmtDay(d.start)} to ${fmtDay(d.end)}: ${C.length} month${C.length === 1 ? "" : "s"}, ${Math.round(d.kwh).toLocaleString()} kWh.` +
    (partial.length ? ` Partial months (${partial.map((r) => monthLab(r.month) + ", " + r.days + " days").join("; ")}) show open dots.` : "");
  tb.innerHTML = `<table><thead><tr><th>Plan</th><th>Total</th><th>vs cheapest</th><th>vs E-23</th></tr></thead><tbody>` +
    PLAN_IDS.map((p) => `<tr class="${p === S.plan ? "sel" : ""}"><td><i class="sw" style="background:${planColor(p)}"></i>${p}${p === S.plan ? " (selected)" : ""}${p === d.cheapest ? " \u2713 cheapest" : ""}</td>
      <td>${money(T[p].total)}</td><td>${T[p].vs_cheapest ? "+" + money(T[p].vs_cheapest) : "-"}</td><td>${T[p].vs_e23 ? sgn(T[p].vs_e23, 2).replace(/([+\u2212])/, "$1$") : "-"}</td></tr>`).join("") +
    (d.billed_total != null ? `<tr class="ref"><td><i class="sw ln"></i>SRP billed (reference)</td><td>${money(d.billed_total)}</td><td colspan="2">includes taxes and fees</td></tr>` : "") +
    `</tbody></table>`;
  $("#cost-e16").textContent = `E-16 total includes ${money(T["E-16"].demand_charge)} of demand charges.`;
  const series = PLAN_IDS.map((p) => ({ k: p, label: p, col: planColor(p), get: (r) => r.cost[p], sel: p === S.plan }))
    .concat([{ k: "billed", label: "Billed", col: css("--ink"), get: (r) => r.billed, ref: true }]);
  legend("#cost-legend", series.map((s) => ({ color: s.col, label: s.ref ? "Billed by SRP (reference)" : s.label + (s.sel ? " (selected)" : ""), dash: s.ref })));
  const { svg, w, h } = mkSvg(c, 300);
  const m = { l: 48, r: 44, t: 14, b: 28 }, pw = w - m.l - m.r, ph = h - m.t - m.b;
  const vals = C.flatMap((r) => series.map((s) => s.get(r))).filter((v) => v != null);
  const nt = niceTicks(Math.max(...vals));
  const x = (i) => m.l + (C.length === 1 ? pw / 2 : i / (C.length - 1) * pw), y = (v) => m.t + ph - v / nt.max * ph;
  yAxis(svg, y, nt.ticks, m.l, w - m.r, (t) => "$" + t);
  const every = Math.ceil(C.length / Math.max(2, Math.floor(pw / 56)));
  C.forEach((r, i) => { if (i % every === 0) svgEl("text", { x: x(i), y: h - 8, "text-anchor": "middle" }, svg, monthLab(r.month)); });
  const ord = series.slice().sort((a, b) => (a.sel ? 1 : 0) - (b.sel ? 1 : 0));   // selected on top
  ord.forEach((s) => { let p = "", on = false;
    C.forEach((r, i) => { const v = s.get(r); if (v == null) { on = false; return; } p += `${on ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`; on = true; });
    svgEl("path", { d: p, fill: "none", stroke: s.col, "stroke-width": s.sel ? 3.25 : 1.75, opacity: s.sel || s.ref ? 1 : 0.85, "stroke-dasharray": s.ref ? "5 4" : "", "stroke-linejoin": "round" }, svg);
    if (C.length <= 16) C.forEach((r, i) => { const v = s.get(r); if (v == null) return; const part = r.days < r.days_in_month;
      svgEl("circle", { cx: x(i), cy: y(v), r: s.sel ? 4 : 3, fill: part ? css("--surface") : s.col, stroke: part ? s.col : css("--surface"), "stroke-width": part ? 2 : 1.5 }, svg); });
  });
  const last = C[C.length - 1], ly = spread(series.map((s) => y(s.get(last) ?? 0) + 4), 13, m.t + 8, m.t + ph);
  series.forEach((s, i) => { if (s.get(last) != null) svgEl("text", { x: w - m.r + 6, y: ly[i], class: "ink", "font-weight": s.sel ? 700 : 400 }, svg, s.label); });
  const ov = svgEl("rect", { class: "overlay", x: m.l, y: m.t, width: pw, height: ph }, svg);
  const cross = svgEl("line", { y1: m.t, y2: y(0), stroke: css("--ink2"), "stroke-dasharray": "3 3", visibility: "hidden" }, svg);
  const move = (e) => {
    const i = Math.max(0, Math.min(C.length - 1, Math.round((e.offsetX - m.l) / pw * (C.length - 1)))), r = C[i];
    cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
    showTip(`<b>${monthLong(r.month)}</b><div>${Math.round(r.kwh)} kWh, ${r.days} of ${r.days_in_month} days</div>` +
      series.map((s) => tipRow(s.col, s.ref ? "Billed" : s.label, money(s.get(r)))).join("") +
      (r.demand_kw != null ? `<div>E-16 demand ${r.demand_kw.toFixed(1)} kW = ${money(r.demand_charge)}</div>` : ""), e.clientX, e.clientY);
  };
  ov.addEventListener("pointermove", move); ov.addEventListener("pointerdown", move);
  ov.addEventListener("pointerleave", () => { hideTip(); cross.setAttribute("visibility", "hidden"); });
  drawCostDiff();
  setTable("cost", ["Month", "kWh", "E-23", "E-28", "E-16", "E-16 demand kW", "Billed"],
    C.slice().reverse().map((r) => [r.month, Math.round(r.kwh), money(r.cost["E-23"]), money(r.cost["E-28"]), money(r.cost["E-16"]), r.demand_kw == null ? "" : r.demand_kw.toFixed(2), money(r.billed)]));
}
/* Monthly difference from E-23: the lines above are close together, so show the gap itself. */
function drawCostDiff() {
  const c = $("#c-costdiff"), C = S.cmp.months, ps = ["E-28", "E-16"];
  legend("#costdiff-legend", ps.map((p) => ({ color: planColor(p), cls: "sq", label: p })));
  const { svg, w, h } = mkSvg(c, 200);
  const m = { l: 48, r: 44, t: 10, b: 28 }, pw = w - m.l - m.r, ph = h - m.t - m.b;
  const df = (r, p) => r.cost[p] - r.cost["E-23"];
  const all = C.flatMap((r) => ps.map((p) => df(r, p))), hi = Math.max(0, ...all), lo = Math.min(0, ...all);
  const nt = niceTicks(Math.max(hi, -lo, 1), 3), top = hi > 0 ? nt.max : 0, bot = lo < 0 ? -nt.max : 0;
  const y = (v) => m.t + (top - v) / ((top - bot) || 1) * ph;
  nt.ticks.flatMap((t) => (t === 0 ? [0] : [t, -t])).filter((t) => t <= top && t >= bot).forEach((t) => {
    svgEl("line", { x1: m.l, x2: w - m.r, y1: y(t), y2: y(t), stroke: css("--grid") }, svg);
    svgEl("text", { x: m.l - 6, y: y(t) + 4, "text-anchor": "end" }, svg, (t < 0 ? "\u2212$" : "$") + Math.abs(t)); });
  const slot = pw / C.length, bw = Math.max(2, Math.min(18, slot / 2 - 1.5));
  C.forEach((r, i) => { const cx = m.l + (i + 0.5) * slot;
    ps.forEach((p, k) => { const v = df(r, p), x0 = cx + (k ? 1 : -bw - 1), a = y(Math.max(v, 0)), b = y(Math.min(v, 0));
      svgEl("rect", { x: x0, y: a, width: bw, height: Math.max(1, b - a), fill: planColor(p), rx: Math.min(2, bw / 2) }, svg); }); });
  svgEl("line", { x1: m.l, x2: w - m.r, y1: y(0), y2: y(0), stroke: css("--axis") }, svg);
  const every = Math.ceil(C.length / Math.max(2, Math.floor(pw / 56)));
  C.forEach((r, i) => { if (i % every === 0) svgEl("text", { x: m.l + (i + 0.5) * slot, y: h - 8, "text-anchor": "middle" }, svg, monthLab(r.month)); });
  const ov = svgEl("rect", { class: "overlay", x: m.l, y: m.t, width: pw, height: ph }, svg);
  const move = (e) => { const i = Math.max(0, Math.min(C.length - 1, Math.floor((e.offsetX - m.l) / slot))), r = C[i];
    showTip(`<b>${monthLong(r.month)}</b><div>vs E-23 (${money(r.cost["E-23"])})</div>` + ps.map((p) => tipRow(planColor(p), p, sgn(df(r, p), 2).replace(/([+\u2212])/, "$1$"))).join(""), e.clientX, e.clientY); };
  ov.addEventListener("pointermove", move); ov.addEventListener("pointerdown", move);
  ov.addEventListener("pointerleave", hideTip);
}

/* ---------- wiring ---------- */
function drawAll() { renderTiles(); renderRateCard(); drawDaily(); drawProfile(); drawHeat(); drawCost(); drawYoy(); }
function setPlan(id, save) {
  if (!PLAN_IDS.includes(id)) return;
  S.plan = id; $("#sel-plan").value = id;
  if (save) { try { localStorage.setItem("plan", id); } catch (e) {}
    const u = new URL(location.href); u.searchParams.set("plan", id); history.replaceState(null, "", u); }
}
function initPlan() {
  const q = new URLSearchParams(location.search).get("plan");
  let saved = null; try { saved = localStorage.getItem("plan"); } catch (e) {}
  S.plan = PLAN_IDS.includes(q) ? q : PLAN_IDS.includes(saved) ? saved : "E-23";
}
async function loadAll(refreshStatus) {
  try {
    if (!refreshStatus || !S.status) await loadStatus();
    if (!S.plans) { const p = await api("/api/plans"); S.plans = p; S.holidays = new Set(p.holidays); fillPlanSelect(); }
    const [ev, sum] = await Promise.all([api("/api/events"), api("/api/summary")]);
    S.events = ev.events; S.summary = sum;
    fillCostRanges();
    await Promise.all([loadProfile(), loadDaily(), loadHourly(), loadMonthly(), loadCosts()]);
    $("#foot").textContent = S.events.some((e) => e.placeholder) ? "Events marked planned use placeholder dates. Edit events.json." : "";
    drawAll();
  } catch (e) { $("#status").textContent = "Error: " + e.message; console.error(e); }
}
function seg(id, key, loader, drawer) {
  $(id).addEventListener("click", async (ev) => {
    const b = ev.target.closest("button"); if (!b) return;
    $(id).querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
    S[key] = b.dataset.r; if (loader) await loader(); drawer();
  });
}
seg("#seg-daily", "dailyRange", loadDaily, drawDaily);
seg("#seg-heat", "heatRange", loadHourly, drawHeat);
seg("#seg-yoy", "yoyMode", null, drawYoy);
seg("#seg-prof", "profRange", loadProfile, drawProfile);
seg("#seg-profday", "profDay", loadProfile, drawProfile);
seg("#seg-cost", "costRange", loadCosts, drawCost);
$("#sel-plan").addEventListener("change", (e) => { setPlan(e.target.value, true); drawAll(); });
document.querySelectorAll(".tbl-btn").forEach((b) => b.addEventListener("click", () => {
  const t = $("#tbl-" + b.dataset.for); t.hidden = !t.hidden;
  b.textContent = t.hidden ? "Show data table" : "Hide data table";
}));
let rz; new ResizeObserver(() => { clearTimeout(rz); rz = setTimeout(() => { if (S.status && S.plans) drawAll(); }, 150); }).observe(document.body);
initPlan(); if (new URLSearchParams(location.search).get("plan")) setPlan(S.plan, true);
loadAll();
