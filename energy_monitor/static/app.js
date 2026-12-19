"use strict";
/* Home energy monitor dashboard. Hand-rolled SVG charts, no external libraries. */
const NS = "http://www.w3.org/2000/svg";
const $ = (s) => document.querySelector(s);
const MON = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
const S = { events: [], status: null, summary: null, cmp: null, daily: null, hourly: null,
            monthly: null, costs: null, dailyRange: "90", heatRange: "90", yoyMode: "kwh" };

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
const money = (v) => (v == null ? "n/a" : `$${v.toFixed(2)}`);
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
    `<span><i class="${i.cls || ""}" style="background:${i.color};${i.dash ? "background:none;border-top:2px dashed " + i.color + ";height:0" : ""}"></i>${esc(i.label)}</span>`).join("");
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
try { const t = localStorage.getItem("theme"); if (t) document.documentElement.dataset.theme = t; } catch (e) {}
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => drawAll());

/* ---------- tiles ---------- */
function deltaText(a, b) { return a == null || b == null || !b ? null : (a - b) / b * 100; }
function renderTiles() {
  const box = $("#tiles"), s = S.summary;
  if (!s || !s.data_end) { box.innerHTML = ""; return; }
  const cur = s.last7, ly = s.last7_last_year, ev = s.event;
  const tiles = [];
  tiles.push({ lab: "Last 7 days, average", val: n1(cur.avg_kwh_per_day), unit: " kWh/day",
               sub: `${fmtDayShort(cur.start)} to ${fmtDay(cur.end)}` });
  const dLy = deltaText(cur.avg_kwh_per_day, ly.avg_kwh_per_day);
  tiles.push({ lab: "vs same days last year", val: sgn(dLy) + (dLy == null ? "" : "%"),
               sub: ly.days ? `${n1(ly.avg_kwh_per_day)} kWh/day then` : "No data for last year" });
  if (ev) {
    const b = ev.before30, dEv = deltaText(cur.avg_kwh_per_day, b.avg_kwh_per_day);
    tiles.push({ lab: "vs 30 days before " + fmtDayShort(ev.event.date), val: sgn(dEv) + (dEv == null ? "" : "%"),
                 sub: `${n1(b.avg_kwh_per_day)} kWh/day before: ${esc(ev.event.label)}` });
    tiles.push({ lab: "In super off-peak, 8 a.m.-3 p.m.", val: pct(cur.super_offpeak_share),
                 sub: `${pct(b.super_offpeak_share)} before the change` });
    tiles.push({ lab: "In on-peak, 6-9 p.m. weekdays", val: pct(cur.onpeak_share),
                 sub: `${pct(b.onpeak_share)} before the change` });
  } else {
    tiles.push({ lab: "In super off-peak, 8 a.m.-3 p.m.", val: pct(cur.super_offpeak_share), sub: "Last 7 days" });
    tiles.push({ lab: "In on-peak, 6-9 p.m. weekdays", val: pct(cur.onpeak_share), sub: "Last 7 days" });
  }
  box.innerHTML = tiles.map((t) => `<div class="tile"><div class="lab">${esc(t.lab)}</div>
    <div class="val">${esc(t.val)}<small>${esc(t.unit || "")}</small></div><div class="sub">${t.sub}</div></div>`).join("");
}

/* ---------- 1. before/after profile ---------- */
function eventTag(e) { return e.placeholder ? " (planned)" : ""; }
const PICK = "__date";
function fillEventSelect() {
  const sel = $("#sel-event"), keep = sel.value;
  sel.innerHTML = S.events.map((e) => `<option value="${esc(e.id)}">${esc(fmtDay(e.date) + " - " + e.label + eventTag(e))}</option>`).join("") +
    `<option value="${PICK}">Pick a date</option>`;
  if (keep && (keep === PICK || S.events.some((e) => e.id === keep))) sel.value = keep;
  else {
    const end = S.status && S.status.data_through;
    const past = S.events.filter((e) => !end || e.date <= end);
    sel.value = (past.length ? past[past.length - 1] : S.events[0] || { id: PICK }).id;
  }
  const inp = $("#in-date");
  if (!inp.value) {
    const end = S.status && S.status.data_through;
    const d = end ? new Date(end + "T00:00:00Z") : new Date();
    d.setUTCDate(d.getUTCDate() - 30);
    inp.value = d.toISOString().slice(0, 10);
  }
  $("#lbl-date").hidden = sel.value !== PICK;
}
async function loadCompare() {
  const id = $("#sel-event").value;
  $("#lbl-date").hidden = id !== PICK;
  const tail = `&days=${$("#sel-days").value}&daytype=${$("#sel-daytype").value}`;
  if (id === PICK) {
    const d = $("#in-date").value;
    S.cmp = d ? await api(`/api/compare?date=${encodeURIComponent(d)}${tail}`) : null;
    return;
  }
  if (!id) { S.cmp = null; return; }
  S.cmp = await api(`/api/compare?event=${encodeURIComponent(id)}${tail}`);
}
function drawProfile() {
  const c = $("#c-profile"), d = S.cmp;
  if (!d) { emptyMsg(c, "Pick a date to compare."); return; }
  const B = d.before, A = d.after, cB = css("--s1"), cA = css("--s2");
  const win = (w) => w.days ? `${fmtDayShort(w.start)} to ${fmtDay(w.end)} (${w.days} d)` : "no data";
  $("#profile-sub").textContent = `${d.event ? d.event.label : "Change"} on ${fmtDay(d.event_date)}` +
    (d.event && d.event.placeholder ? " (planned date, not yet real)" : "") + ". Usage is kWh in each hour, averaged over the days.";
  legend("#profile-legend", [{ color: cB, label: "Before: " + win(B) }, { color: cA, label: "After: " + win(A) }]);
  if (!B.days && !A.days) { emptyMsg(c, "No data in these windows yet."); }
  const { svg, w, h } = mkSvg(c, 300);
  const m = { l: 40, r: 10, t: 26, b: 28 }, pw = w - m.l - m.r, ph = h - m.t - m.b;
  const all = [...B.avg_kwh_by_hour, ...A.avg_kwh_by_hour].filter((v) => v != null);
  const nt = niceTicks(Math.max(0.5, ...all));
  const x = (hr) => m.l + (hr + 0.5) / 24 * pw, y = (v) => m.t + ph - v / nt.max * ph;
  const bandX = (hr) => m.l + hr / 24 * pw;
  svgEl("rect", { x: bandX(8), y: m.t, width: bandX(15) - bandX(8), height: ph, fill: css("--band-a") }, svg);
  svgEl("rect", { x: bandX(18), y: m.t, width: bandX(21) - bandX(18), height: ph, fill: css("--band-b") }, svg);
  svgEl("text", { x: bandX(8) + 4, y: m.t + 12 }, svg, "Super off-peak");
  svgEl("text", { x: bandX(18) + 4, y: m.t + 12 }, svg, "On-peak");
  yAxis(svg, y, nt.ticks, m.l, w - m.r, (t) => t, null);
  svgEl("text", { x: m.l, y: 12 }, svg, "kWh per hour");
  for (let hr = 0; hr < 24; hr += 3) svgEl("text", { x: bandX(hr), y: h - 8, "text-anchor": "middle" }, svg, hourShort(hr));
  svgEl("line", { x1: m.l, x2: w - m.r, y1: y(0), y2: y(0), stroke: css("--axis") }, svg);
  const series = [[B, cB, "Before", true], [A, cA, "After", false]];
  const labelY = [];
  series.forEach(([win_, col, name, area]) => {
    const v = win_.avg_kwh_by_hour; if (!win_.days) return;
    let path = "", started = false;
    v.forEach((val, i) => { if (val == null) { started = false; return; } path += `${started ? "L" : "M"}${x(i)},${y(val)}`; started = true; });
    if (area) svgEl("path", { d: path + `L${x(23)},${y(0)}L${x(0)},${y(0)}Z`, fill: col, opacity: 0.14 }, svg);
    svgEl("path", { d: path, fill: "none", stroke: col, "stroke-width": 2.25, "stroke-linejoin": "round" }, svg);
    let pk = 0; v.forEach((val, i) => { if (val != null && val > v[pk]) pk = i; });
    let ly = y(v[pk]) - 8;
    if (labelY.some((q) => Math.abs(q - ly) < 12)) ly = y(v[pk]) + 16;
    labelY.push(ly);
    svgEl("text", { x: Math.min(Math.max(x(pk), m.l + 24), w - m.r - 24), y: ly, "text-anchor": "middle", class: "ink" }, svg, name);
  });
  const cross = svgEl("line", { y1: m.t, y2: y(0), stroke: css("--ink2"), "stroke-dasharray": "3 3", visibility: "hidden" }, svg);
  const dots = series.map(([, col]) => svgEl("circle", { r: 4.5, fill: col, stroke: css("--surface"), "stroke-width": 2, visibility: "hidden" }, svg));
  const ov = svgEl("rect", { class: "overlay", x: m.l, y: m.t, width: pw, height: ph }, svg);
  const move = (e) => {
    const hr = Math.max(0, Math.min(23, Math.floor((e.offsetX - m.l) / pw * 24)));
    cross.setAttribute("x1", x(hr)); cross.setAttribute("x2", x(hr)); cross.setAttribute("visibility", "visible");
    series.forEach(([win_], i) => {
      const val = win_.days ? win_.avg_kwh_by_hour[hr] : null;
      if (val == null) dots[i].setAttribute("visibility", "hidden");
      else { dots[i].setAttribute("cx", x(hr)); dots[i].setAttribute("cy", y(val)); dots[i].setAttribute("visibility", "visible"); }
    });
    const f = (win_) => (win_.days && win_.avg_kwh_by_hour[hr] != null ? win_.avg_kwh_by_hour[hr].toFixed(2) + " kWh" : "n/a");
    showTip(`<b>${hourLong(hr)} to ${hourLong((hr + 1) % 24)}</b>` + tipRow(cB, "Before", f(B)) + tipRow(cA, "After", f(A)), e.clientX, e.clientY);
  };
  ov.addEventListener("pointermove", move); ov.addEventListener("pointerdown", move);
  ov.addEventListener("pointerleave", () => { hideTip(); cross.setAttribute("visibility", "hidden"); dots.forEach((q) => q.setAttribute("visibility", "hidden")); });

  // comparison table
  const L = d.before_last_year, LA = d.after_last_year, P = (v) => (v == null ? "n/a" : v.toFixed(1) + "%");
  const row = (name, f) => `<tr><td>${name}</td><td>${f(B)}</td><td>${f(A)}</td></tr>`;
  const dd = d.delta_pct;
  $("#profile-table").innerHTML = `<table><thead><tr><th></th><th>Before</th><th>After</th></tr></thead><tbody>
    <tr class="sec"><td colspan="3">Usage</td></tr>
    ${row("kWh per day", (w) => n1(w.avg_kwh_per_day))}
    <tr><td>Change in kWh per day</td><td></td><td>${d.delta_kwh_per_day == null ? "n/a" : sgn(d.delta_kwh_per_day, 1) + " (" + sgn(dd, 1) + "%)"}</td></tr>
    <tr><td>Same dates last year, kWh per day</td><td>${n1(L.avg_kwh_per_day)}</td><td>${n1(LA.avg_kwh_per_day)}</td></tr>
    ${row("Share in super off-peak (8 a.m.-3 p.m.)", (w) => pct(w.super_offpeak_share))}
    ${row("Share in on-peak (6-9 p.m. weekdays)", (w) => pct(w.onpeak_share))}
    <tr class="sec"><td colspan="3">Cost, secondary: the same usage on each plan, $ per day (no taxes or fees)</td></tr>
    ${row("On E-23 Basic", (w) => money(w.plan_cost_per_day["E-23"]))}
    ${row("On E-28", (w) => money(w.plan_cost_per_day["E-28"]))}
    ${row("Billed by SRP", (w) => money(w.actual_cost_per_day))}
    </tbody></table>`;
  const hdr = ["Hour", "Before kWh", "After kWh"], rows = [];
  for (let i = 0; i < 24; i++) rows.push([hourLong(i), B.avg_kwh_by_hour[i] == null ? "" : B.avg_kwh_by_hour[i].toFixed(3), A.avg_kwh_by_hour[i] == null ? "" : A.avg_kwh_by_hour[i].toFixed(3)]);
  setTable("profile", hdr, rows);
}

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
  $("#heat-legend").innerHTML = `<span>0 kWh<i class="grad" style="background:linear-gradient(90deg,${stops})"></i>${vmax.toFixed(1)}+ kWh in one hour</span>` + (S.events.length ? `<span><i style="background:none;border-top:2px dashed ${css("--ink")};height:0"></i>Change</span>` : "");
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

/* ---------- 5. cost ---------- */
async function loadCosts() { S.costs = (await api("/api/costs")).months; }
function drawCost() {
  const c = $("#c-cost"), C = S.costs;
  const ser = [["actual_cost", "Billed by SRP", css("--ink"), false], ["E-23", "Same usage on E-23", css("--s2"), false], ["E-28", "Same usage on E-28", css("--s3"), false]];
  legend("#cost-legend", ser.map((s) => ({ color: s[2], label: s[1] })));
  if (!C || !C.length) { emptyMsg(c, "No data."); return; }
  const { svg, w, h } = mkSvg(c, 280);
  const m = { l: 44, r: 12, t: 14, b: 28 }, pw = w - m.l - m.r, ph = h - m.t - m.b;
  const nt = niceTicks(Math.max(...C.map((r) => Math.max(r["E-23"], r["E-28"], r.actual_cost || 0))));
  const x = (i) => m.l + (C.length === 1 ? pw / 2 : i / (C.length - 1) * pw), y = (v) => m.t + ph - v / nt.max * ph;
  yAxis(svg, y, nt.ticks, m.l, w - m.r, (t) => "$" + t);
  const every = Math.ceil(C.length / Math.max(2, Math.floor(pw / 56)));
  C.forEach((r, i) => { if (i % every === 0) svgEl("text", { x: x(i), y: h - 8, "text-anchor": "middle" }, svg, `${MON[+r.month.slice(5) - 1]} ${r.month.slice(2, 4)}`); });
  ser.forEach(([k, , col]) => { let p = "", on = false;
    C.forEach((r, i) => { if (r[k] == null) { on = false; return; } p += `${on ? "L" : "M"}${x(i)},${y(r[k])}`; on = true; });
    svgEl("path", { d: p, fill: "none", stroke: col, "stroke-width": k === "actual_cost" ? 2.5 : 2, "stroke-dasharray": k === "actual_cost" ? "" : "6 3", "stroke-linejoin": "round" }, svg); });
  const ov = svgEl("rect", { class: "overlay", x: m.l, y: m.t, width: pw, height: ph }, svg);
  const cross = svgEl("line", { y1: m.t, y2: y(0), stroke: css("--ink2"), "stroke-dasharray": "3 3", visibility: "hidden" }, svg);
  const move = (e) => {
    const i = Math.max(0, Math.min(C.length - 1, Math.round((e.offsetX - m.l) / pw * (C.length - 1)))), r = C[i];
    cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
    showTip(`<b>${MON[+r.month.slice(5) - 1]} ${r.month.slice(0, 4)}</b><div>${Math.round(r.kwh)} kWh, ${r.days} days</div>` + ser.map((s) => tipRow(s[2], s[1], money(r[s[0]]))).join(""), e.clientX, e.clientY);
  };
  ov.addEventListener("pointermove", move); ov.addEventListener("pointerdown", move);
  ov.addEventListener("pointerleave", () => { hideTip(); cross.setAttribute("visibility", "hidden"); });
  setTable("cost", ["Month", "kWh", "Billed", "E-23", "E-28"], C.slice().reverse().map((r) => [r.month, Math.round(r.kwh), money(r.actual_cost), money(r["E-23"]), money(r["E-28"])]));
}

/* ---------- wiring ---------- */
function drawAll() { renderTiles(); drawProfile(); drawDaily(); drawHeat(); drawYoy(); drawCost(); }
async function loadAll(refreshStatus) {
  try {
    if (!refreshStatus || !S.status) await loadStatus();
    const [ev, sum] = await Promise.all([api("/api/events"), api("/api/summary")]);
    S.events = ev.events; S.summary = sum;
    fillEventSelect();
    await Promise.all([loadCompare(), loadDaily(), loadHourly(), loadMonthly(), loadCosts()]);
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
["#sel-event", "#sel-days", "#sel-daytype", "#in-date"].forEach((id) => $(id).addEventListener("change", async () => { await loadCompare(); drawProfile(); }));
document.querySelectorAll(".tbl-btn").forEach((b) => b.addEventListener("click", () => {
  const t = $("#tbl-" + b.dataset.for); t.hidden = !t.hidden;
  b.textContent = t.hidden ? "Show data table" : "Hide data table";
}));
let rz; new ResizeObserver(() => { clearTimeout(rz); rz = setTimeout(() => { if (S.status) drawAll(); }, 150); }).observe(document.body);
loadAll();
