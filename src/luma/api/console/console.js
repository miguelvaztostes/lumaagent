"use strict";
/* Luma console. Every value that came from the API is untrusted: it is rendered with
   textContent or as SVG/DOM attributes, never parsed as markup. No storage besides the
   session token in sessionStorage. Works against the JSON API, or against window.LUMA_DEMO. */
{
const $ = (id) => document.getElementById(id);
/* ?embed=1: the console runs inside the Luma panel, which already shows brand, menu and user. */
if (new URLSearchParams(location.search).get("embed") === "1") document.documentElement.dataset.embed = "";
const SVG = "http://www.w3.org/2000/svg";

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = String(v);
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
function s(tag, attrs) {
  const el = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, String(v));
  return el;
}

/* ---------------------------------------------------------------- data access */
const DEMO = window.LUMA_DEMO || null;
let token = "";
try { token = sessionStorage.getItem("luma.token") || ""; } catch (_) { token = ""; }

async function api(path, options = {}) {
  if (DEMO) return DEMO.request(options.method || "GET", path, options.body);
  const headers = { "Authorization": "Bearer " + token, "Accept": "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    method: options.method || "GET",
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    credentials: "omit",
  });
  if (response.status === 401) { logout(); throw new Error("Sessão expirada. Entre de novo."); }
  const type = response.headers.get("content-type") || "";
  const data = type.includes("json") ? await response.json() : await response.text();
  if (!response.ok) {
    const detail = data && typeof data === "object" && typeof data.detail === "string" ? data.detail : "";
    throw new Error(detail || "Erro " + response.status);
  }
  return data;
}

/* ---------------------------------------------------------------- vocabulary */
const ISTATE = {
  received: ["Recebida", "s-run"], enriching: ["Enriquecendo", "s-run"],
  investigating: ["Investigando", "s-run"], reviewing: ["Revisando", "s-run"],
  completed: ["Concluída", "s-ok"], inconclusive: ["Inconclusiva", "s-warn"],
  escalated: ["Escalada", "s-warn"], cancelled: ["Cancelada", "s-idle"], failed: ["Falhou", "s-bad"],
};
const TERMINAL = new Set(["completed", "inconclusive", "escalated", "cancelled", "failed"]);
const FLOW = ["received", "enriching", "investigating", "reviewing"];
const HSTATE = {
  supported: ["Sustentada", "s-ok", "ok"], refuted: ["Refutada", "s-bad", "bad"],
  inconclusive: ["Inconclusiva", "s-warn", "warn"], untested: ["Testando", "s-run", ""],
};
const CONF = { confirmed: "confirmada", probable: "provável", possible: "possível", inconclusive: "inconclusiva" };
const ASTATE = {
  proposed: ["Proposta", "s-violet"], approved: ["Aprovada", "s-run"], executing: ["Executando", "s-run"],
  succeeded: ["Sucesso", "s-ok"], failed: ["Falhou", "s-bad"], verify_failed: ["Verificação falhou", "s-bad"],
  rejected: ["Rejeitada", "s-idle"], expired: ["Expirada", "s-idle"], cancelled: ["Cancelada", "s-idle"],
};
const RISK = { low: "baixo", medium: "médio", high: "alto" };
const VSTATE = { draft: ["Rascunho", "s-violet"], approved: ["Aprovado", "s-ok"], rejected: ["Rejeitado", "s-bad"] };
const QUALITY = { valid: "válida", partial: "parcial", unknown: "qualidade desconhecida" };
const TLKIND = { event: "Alerta", state: "Estado", evidence: "Evidência", feedback: "Feedback" };

const pill = (map, key) => { const [label, cls] = map[key] || [key, "s-idle"]; return h("span", { class: "pill " + cls, text: label }); };
const fmtTime = (iso) => new Date(iso).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
const fmtClock = (iso) => new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
function ago(iso) {
  const sec = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (sec < 60) return "agora";
  if (sec < 3600) return Math.round(sec / 60) + " min atrás";
  if (sec < 86400) return Math.round(sec / 3600) + " h atrás";
  return Math.round(sec / 86400) + " d atrás";
}
function duration(ms) {
  const m = Math.round(ms / 60000);
  return m < 60 ? m + " min" : Math.floor(m / 60) + " h " + (m % 60) + " min";
}
function num(v, unit) {
  if (v === null || v === undefined) return "sem dado";
  const n = Math.abs(v) >= 100 ? Math.round(v) : Math.round(v * 10) / 10;
  return n.toLocaleString("pt-BR") + (unit ? " " + unit : "");
}

/* ---------------------------------------------------------------- shell */
let view = "overview";
let poll = null;
const TITLES = { overview: "Visão geral", investigations: "Investigações", actions: "Ações", build: "Construir" };

function toast(text) {
  const el = $("toast");
  el.textContent = text;
  el.hidden = false;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => { el.hidden = true; }, 3800);
}
function guard(fn) {
  return async (...args) => {
    try { await fn(...args); } catch (error) { toast(error.message || "Algo deu errado"); }
  };
}
function setView(...content) {
  $("view").replaceChildren(...content.flat().filter(Boolean));
}
function loading() { setView(h("div", { class: "empty", text: "Carregando…" })); }
function stopPoll() { if (poll) { clearInterval(poll); poll = null; } }

function navigate(name) {
  stopPoll();
  closeDrawer();
  view = TITLES[name] ? name : "overview";
  $("view-title").textContent = TITLES[view];
  for (const a of document.querySelectorAll("#nav a, #embed-nav a")) a.classList.toggle("on", a.dataset.view === view);
  render();
}
const render = guard(async () => {
  loading();
  if (view === "overview") await renderOverview();
  else if (view === "investigations") await renderInvestigations();
  else if (view === "actions") await renderActions();
  else await renderBuild();
});
function fromHash() { navigate((location.hash || "#overview").slice(1)); }

function openDrawer(title, ...body) {
  $("drawer-title").textContent = title;
  $("drawer-body").replaceChildren(...body.flat().filter(Boolean));
  $("drawer").hidden = false;
  $("drawer-close").focus();
}
function closeDrawer() { $("drawer").hidden = true; }

function logout() {
  try { sessionStorage.removeItem("luma.token"); } catch (_) { /* ignore */ }
  token = "";
  $("shell").hidden = true;
  $("login").hidden = false;
}
function start() {
  $("login").hidden = true;
  $("shell").hidden = false;
  renderWho();
  fromHash();
}
function renderWho() {
  const who = $("who");
  if (DEMO) {
    const select = h("select", { "aria-label": "Pessoa", onchange: (e) => { DEMO.user = e.target.value; toast("Agora você é " + DEMO.user); render(); } },
      DEMO.users.map((u) => h("option", { value: u, selected: u === DEMO.user, text: u })));
    who.replaceChildren(h("span", { class: "demo", text: "demonstração" }), h("b", { text: "Você é" }), select);
  } else {
    who.replaceChildren(h("b", { text: "Conectado" }), "token desta sessão");
  }
}

/* ---------------------------------------------------------------- charts */
const tip = h("div", { class: "tip", hidden: true });
document.body.append(tip);
function showTip(event, text) {
  tip.textContent = text;
  tip.hidden = false;
  tip.style.left = Math.min(event.clientX + 12, innerWidth - 180) + "px";
  tip.style.top = event.clientY - 36 + "px";
}
function hideTip() { tip.hidden = true; }

function barChart(points, label) {
  const svg = s("svg", { class: "chart", role: "img", "aria-label": label });
  const draw = () => {
    const w = svg.clientWidth || 600, hgt = 180, pad = 22, base = hgt - 22;
    svg.setAttribute("viewBox", "0 0 " + w + " " + hgt);
    svg.replaceChildren();
    const max = Math.max(1, ...points.map((p) => p.value));
    for (const frac of [0.5, 1]) {
      const y = base - (base - pad) * frac;
      svg.append(s("line", { class: "grid-l", x1: 0, x2: w, y1: y, y2: y }));
      const t = s("text", { class: "axis", x: 0, y: y - 4 }); t.textContent = String(Math.round(max * frac)); svg.append(t);
    }
    const step = w / points.length, bw = Math.max(4, Math.min(28, step - 6));
    points.forEach((p, i) => {
      const x = i * step + (step - bw) / 2, bh = (base - pad) * (p.value / max);
      const y = base - bh;
      const r = Math.min(4, bw / 2, bh);
      const path = bh <= 0 ? "" : "M" + x + "," + base + "V" + (y + r) + "Q" + x + "," + y + " " + (x + r) + "," + y +
        "H" + (x + bw - r) + "Q" + (x + bw) + "," + y + " " + (x + bw) + "," + (y + r) + "V" + base + "Z";
      const hit = s("rect", { x: i * step, y: pad, width: step, height: base - pad, fill: "transparent" });
      const bar = s("path", { class: "bar", d: path });
      hit.addEventListener("mousemove", (e) => { bar.classList.add("hot"); showTip(e, p.label + ": " + p.value + " investigaç" + (p.value === 1 ? "ão" : "ões")); });
      hit.addEventListener("mouseleave", () => { bar.classList.remove("hot"); hideTip(); });
      svg.append(bar, hit);
      if (i % Math.ceil(points.length / 7) === 0 || i === points.length - 1) {
        const t = s("text", { class: "axis", x: i * step + step / 2, y: hgt - 4, "text-anchor": "middle" });
        t.textContent = p.short; svg.append(t);
      }
    });
  };
  const ro = new ResizeObserver(draw);
  ro.observe(svg);
  return svg;
}

function rangeBar(stats, unit) {
  if (!stats || stats.minimum === null || stats.maximum === null || stats.minimum === undefined) {
    return h("p", { class: "faint", text: "Sem amostras suficientes para estatística." });
  }
  const values = [stats.minimum, stats.maximum, stats.baseline_mean].filter((v) => v !== null && v !== undefined);
  let lo = Math.min(...values), hi = Math.max(...values);
  if (hi === lo) { hi = lo + 1; }
  const pos = (v) => ((v - lo) / (hi - lo)) * 100 + "%";
  const track = h("div", { class: "range", title: "Faixa observada" }, h("div", { class: "track" }));
  const span = h("div", { class: "span" });
  span.style.left = pos(stats.minimum);
  span.style.width = ((stats.maximum - stats.minimum) / (hi - lo)) * 100 + "%";
  track.append(span);
  const marks = [["mean", "", "média"], ["p95", "p95", "p95"], ["baseline_mean", "base", "linha de base"]];
  for (const [key, cls, name] of marks) {
    if (stats[key] === null || stats[key] === undefined) continue;
    const mk = h("div", { class: "mk " + cls, title: name + ": " + num(stats[key], unit) });
    mk.style.left = pos(stats[key]);
    track.append(mk);
  }
  const delta = stats.baseline_delta_pct;
  const legend = h("div", { class: "range-l" },
    h("span", { text: "mín " + num(stats.minimum, unit) }),
    h("span", { text: "média " + num(stats.mean, unit) }),
    h("span", { text: "p95 " + num(stats.p95, unit) }),
    h("span", { text: "máx " + num(stats.maximum, unit) }),
    stats.baseline_mean !== null && stats.baseline_mean !== undefined
      ? h("span", { text: "base " + num(stats.baseline_mean, unit) + (delta !== null && delta !== undefined ? " (" + (delta > 0 ? "+" : "") + Math.round(delta) + "%)" : "") })
      : null);
  return h("div", {}, track, legend);
}

function sparkChart(stats, unit, start, end) {
  const shape = (stats && stats.sparkline) || [];
  if (shape.filter((v) => v !== null && v !== undefined).length < 2) return null;
  const w = 320, hgt = 64, pad = 4;
  const values = shape.filter((v) => v !== null && v !== undefined);
  if (stats.baseline_mean !== null && stats.baseline_mean !== undefined) values.push(stats.baseline_mean);
  let lo = Math.min(...values), hi = Math.max(...values);
  if (hi === lo) { hi = lo + 1; }
  const x = (i) => pad + (i / Math.max(1, shape.length - 1)) * (w - 2 * pad);
  const y = (v) => hgt - pad - ((v - lo) / (hi - lo)) * (hgt - 2 * pad);
  const svg = s("svg", { class: "spark", viewBox: "0 0 " + w + " " + hgt, preserveAspectRatio: "none", role: "img",
    "aria-label": "Forma da série no intervalo da evidência" });
  let d = "", area = "", open = false, first = 0, last = 0;
  const closeArea = () => { if (open) area += "L" + x(last) + "," + (hgt - pad) + "L" + x(first) + "," + (hgt - pad) + "Z"; };
  shape.forEach((v, i) => {
    if (v === null || v === undefined) { closeArea(); open = false; return; }
    if (!open) { d += "M" + x(i) + "," + y(v); area += "M" + x(i) + "," + y(v); first = i; open = true; }
    else { d += "L" + x(i) + "," + y(v); area += "L" + x(i) + "," + y(v); }
    last = i;
  });
  closeArea();
  svg.append(s("path", { class: "spark-area", d: area }));
  if (stats.baseline_mean !== null && stats.baseline_mean !== undefined) {
    svg.append(s("line", { class: "spark-base", x1: pad, x2: w - pad, y1: y(stats.baseline_mean), y2: y(stats.baseline_mean) }));
  }
  svg.append(s("path", { class: "spark-line", d }));
  const dot = s("circle", { class: "spark-dot", r: 3.5, cx: -10, cy: -10 });
  svg.append(dot);
  const t0 = new Date(start).getTime(), t1 = new Date(end).getTime();
  svg.addEventListener("mousemove", (e) => {
    const box = svg.getBoundingClientRect();
    const i = Math.round(((e.clientX - box.left) / box.width) * (shape.length - 1));
    const v = shape[Math.max(0, Math.min(shape.length - 1, i))];
    const at = new Date(t0 + ((t1 - t0) * i) / Math.max(1, shape.length - 1));
    if (v === null || v === undefined) { dot.setAttribute("cx", -10); showTip(e, fmtClock(at.toISOString()) + ": sem amostra"); return; }
    dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(v));
    showTip(e, fmtClock(at.toISOString()) + ": " + num(v, unit));
  });
  svg.addEventListener("mouseleave", () => { dot.setAttribute("cx", -10); hideTip(); });
  return svg;
}

/* ---------------------------------------------------------------- overview */
async function renderOverview() {
  const [items, plans] = await Promise.all([
    api("/v1/investigations?limit=100"),
    api("/v1/actions?limit=100").catch(() => []),
  ]);
  const running = items.filter((i) => !TERMINAL.has(i.state));
  const finished = items.filter((i) => TERMINAL.has(i.state) && i.state !== "cancelled");
  const conclusive = finished.filter((i) => i.state === "completed");
  const waiting = plans.filter((p) => p.state === "proposed" || p.state === "approved");
  const times = finished.map((i) => new Date(i.updated_at) - new Date(i.created_at)).filter((t) => t > 0);
  const avg = times.length ? times.reduce((a, b) => a + b, 0) / times.length : null;
  const week = items.filter((i) => Date.now() - new Date(i.created_at) < 7 * 86400000);

  const headline = running.length
    ? running.length + (running.length === 1 ? " investigação em andamento" : " investigações em andamento")
    : "Nenhuma investigação em andamento";
  const sub = [
    waiting.length ? waiting.length + (waiting.length === 1 ? " ação espera" : " ações esperam") + " revisão humana." : "Nenhuma ação esperando aprovação.",
    items.length ? "Última investigação " + ago(items[0].created_at) + "." : "Ainda não chegou nenhum alerta.",
  ].join(" ");

  const days = [];
  for (let d = 13; d >= 0; d--) {
    const day = new Date(); day.setHours(0, 0, 0, 0); day.setDate(day.getDate() - d);
    const next = new Date(day); next.setDate(day.getDate() + 1);
    days.push({
      label: day.toLocaleDateString("pt-BR", { weekday: "short", day: "2-digit", month: "2-digit" }),
      short: day.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" }),
      value: items.filter((i) => { const t = new Date(i.created_at); return t >= day && t < next; }).length,
    });
  }
  const stat = (v, l, d) => h("div", { class: "card stat" }, h("div", { class: "v", text: v }), h("div", { class: "l", text: l }), d ? h("div", { class: "d", text: d }) : null);
  const recent = items.slice(0, 7);
  setView(
    h("section", { class: "hero" },
      h("h2", { text: headline }),
      h("p", { text: sub }),
      h("div", { class: "row" },
        running[0] ? h("button", { class: "primary", type: "button", onclick: () => openInvestigation(running[0].investigation_id), text: "Acompanhar agora" }) : null,
        waiting[0] ? h("button", { type: "button", onclick: () => { location.hash = "#actions"; }, text: "Revisar ações" }) : null)),
    h("div", { class: "grid g4" },
      stat(String(week.length), "investigações em 7 dias"),
      stat(finished.length ? Math.round((conclusive.length / finished.length) * 100) + "%" : "–", "com causa sustentada", finished.length + " finalizadas"),
      stat(avg ? duration(avg) : "–", "tempo médio até concluir", "do alerta ao fim da investigação"),
      stat(String(waiting.length), "ações aguardando pessoas", "aprovação a quatro olhos")),
    h("div", { class: "split" },
      h("div", { class: "card" }, h("h2", { text: "Investigações por dia" }), barChart(days, "Investigações por dia nos últimos 14 dias")),
      h("div", { class: "card" }, h("h2", { text: "Mais recentes" }),
        recent.length ? h("ul", { class: "list" }, recent.map(invItem)) : h("div", { class: "empty", text: "Sem investigações ainda." }))),
  );
  poll = setInterval(guard(async () => { if (view === "overview" && $("drawer").hidden) await renderOverview(); }), 15000);
}
function invItem(i) {
  return h("li", {}, h("button", { class: "item", type: "button", onclick: () => openInvestigation(i.investigation_id) },
    h("span", { class: "t", text: i.resource_name || "Recurso sem nome" }),
    pill(ISTATE, i.state),
    h("span", { class: "m", text: (i.incident_id ? i.incident_id + " · " : "") + ago(i.created_at) }),
    h("span", { class: "m", text: fmtTime(i.created_at) })));
}

/* ---------------------------------------------------------------- investigations */
const GROUPS = [
  ["Todas", () => true], ["Em andamento", (i) => !TERMINAL.has(i.state)],
  ["Concluídas", (i) => i.state === "completed"], ["Inconclusivas", (i) => i.state === "inconclusive" || i.state === "escalated"],
  ["Falhas e canceladas", (i) => i.state === "failed" || i.state === "cancelled"],
];
let group = 0, query = "";
async function renderInvestigations() {
  const items = await api("/v1/investigations?limit=100");
  const list = h("ul", { class: "list" });
  const paint = () => {
    const q = query.trim().toLowerCase();
    const shown = items.filter(GROUPS[group][1]).filter((i) => !q || (i.resource_name || "").toLowerCase().includes(q) || (i.incident_id || "").toLowerCase().includes(q));
    list.replaceChildren(...(shown.length ? shown.map(invItem) : [h("li", {}, h("div", { class: "empty", text: "Nada com esse filtro." }))]));
  };
  const chips = h("div", { class: "chips" }, GROUPS.map(([name], idx) => h("button", {
    class: "chip" + (idx === group ? " on" : ""), type: "button", text: name,
    onclick: (e) => { group = idx; for (const c of chips.children) c.classList.remove("on"); e.target.classList.add("on"); paint(); },
  })));
  const search = h("input", { type: "search", placeholder: "Buscar por recurso ou incidente", value: query, "aria-label": "Buscar", oninput: (e) => { query = e.target.value; paint(); } });
  setView(h("div", { class: "card" }, h("div", { class: "row between" }, chips, h("div", { class: "row" }, search)), list));
  paint();
}

/* ---------------------------------------------------------------- investigation detail */
function openInvestigation(id) {
  if (location.hash !== "#investigations") history.replaceState(null, "", "#investigations");
  stopPoll();
  view = "investigations";
  $("view-title").textContent = "Investigação";
  for (const a of document.querySelectorAll("#nav a, #embed-nav a")) a.classList.toggle("on", a.dataset.view === "investigations");
  loading();
  const load = guard(async () => {
    const [detail, timeline, evidence] = await Promise.all([
      api("/v1/investigations/" + id), api("/v1/investigations/" + id + "/timeline"), api("/v1/investigations/" + id + "/evidence"),
    ]);
    renderDetail(detail, timeline, evidence);
    if (TERMINAL.has(detail.summary.state)) stopPoll();
  });
  load();
  poll = setInterval(() => { if ($("drawer").hidden) load(); }, 5000);
}

function renderDetail(d, timeline, evidence) {
  const sum = d.summary;
  const state = sum.state;
  const byId = new Map(evidence.map((e) => [e.evidence_id, e]));
  const idx = FLOW.indexOf(state);
  const pct = TERMINAL.has(state) ? 100 : Math.round(((idx + 1) / (FLOW.length + 1)) * 100);
  const bar = h("div", { class: "progress", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 }, h("span", {}));
  bar.firstChild.style.width = pct + "%";
  const steps = h("div", { class: "steps" }, [...FLOW, "final"].map((st, i) => {
    const done = TERMINAL.has(state) || i < idx;
    const now = !TERMINAL.has(state) && i === idx;
    const label = st === "final" ? (TERMINAL.has(state) ? ISTATE[state][0] : "Conclusão") : ISTATE[st][0];
    return h("span", { class: "step" + (done ? " done" : now ? " now" : ""), text: label });
  }));
  const firstEvent = timeline.find((t) => t.kind === "event");

  const tl = h("ol", { class: "tl" }, timeline.map((t) => h("li", { class: "k-" + t.kind },
    h("div", { class: "when", text: fmtClock(t.at) + " · " + (TLKIND[t.kind] || t.kind) + (t.actor ? " · " + t.actor : "") }),
    h("div", { class: "what", text: t.kind === "state" ? (ISTATE[t.title] ? ISTATE[t.title][0] : t.title) : t.title }))));

  const evCard = (e) => h("div", { class: "ev", "data-ev": e.evidence_id },
    h("div", { class: "row between" }, h("span", { class: "src", text: e.source + " · " + e.source_ref }), h("span", { class: "tag", text: QUALITY[e.quality] || e.quality })),
    h("div", { text: e.summary }),
    e.statistics ? sparkChart(e.statistics, e.unit, e.interval_start, e.interval_end) : null,
    e.statistics ? rangeBar(e.statistics, e.unit) : null,
    h("div", { class: "faint", text: fmtClock(e.interval_start) + " a " + fmtClock(e.interval_end) }));

  const hyps = d.hypotheses.map((hy) => {
    const [label, cls, tone] = HSTATE[hy.status] || [hy.status, "s-idle", ""];
    const body = h("div", { class: "body", hidden: hy.status !== "supported" },
      hy.summary ? h("p", { class: "muted", text: hy.summary }) : null,
      hy.supports.length ? h("h3", { text: "Evidências a favor" }) : null,
      hy.supports.map((id) => byId.get(id)).filter(Boolean).map(evCard),
      hy.refutes.length ? h("h3", { text: "Evidências contra" }) : null,
      hy.refutes.map((id) => byId.get(id)).filter(Boolean).map(evCard),
      hy.missing.length ? h("h3", { text: "O que faltou verificar" }) : null,
      hy.missing.length ? h("ul", { class: "bul" }, hy.missing.map((m) => h("li", { text: m }))) : null);
    const head = h("button", { type: "button", "aria-expanded": String(!body.hidden), onclick: () => { body.hidden = !body.hidden; head.setAttribute("aria-expanded", String(!body.hidden)); } },
      h("div", { class: "row between" }, h("span", { class: "pill " + cls, text: label }), h("span", { class: "faint", text: "confiança " + (CONF[hy.confidence] || hy.confidence) })),
      h("span", { class: "claim", text: hy.claim }),
      h("span", { class: "faint", text: hy.supports.length + " a favor · " + hy.refutes.length + " contra" }));
    return h("div", { class: "hyp " + tone }, head, body);
  });
  const tree = h("div", { class: "tree" },
    h("div", { class: "root" }, h("span", { class: "pill s-warn", text: "Alerta" }), h("span", { text: firstEvent ? firstEvent.title : "Investigação de " + (sum.resource_name || "recurso") })),
    hyps.length ? h("div", { class: "branch" }, hyps) : h("div", { class: "empty", text: TERMINAL.has(state) ? "Nenhuma hipótese registrada." : "Formulando hipóteses…" }));

  const best = d.hypotheses.find((x) => x.status === "supported");
  const human = d.feedback.find((f) => (f.verdict === "confirmed" || f.verdict === "partially_correct") && f.actual_cause);
  const conclusion = h("div", { class: "card concl" },
    h("h2", { text: "Conclusão" }),
    human ? h("div", {}, h("span", { class: "pill s-ok", text: "Confirmada pelo time" }), h("p", { class: "big", text: human.actual_cause }))
      : best ? h("div", {}, h("span", { class: "pill s-ok", text: "Causa provável" }), h("p", { class: "big", text: best.claim }), h("p", { class: "faint", text: "Confiança " + (CONF[best.confidence] || best.confidence) + ". Confirme com o time antes de agir." }))
      : TERMINAL.has(state) ? h("div", {}, h("span", { class: "pill s-warn", text: "INCONCLUSIVO" }), h("p", { class: "muted", text: "As evidências não sustentaram uma causa. Veja as lacunas abaixo." }))
      : h("div", {}, h("span", { class: "pill s-run", text: "Em andamento" }), h("p", { class: "muted", text: "A Luma está coletando evidências." })),
    d.gaps.length || d.limitations.length ? h("div", {}, h("h3", { text: "Lacunas e limites" }), h("ul", { class: "bul" }, [...d.gaps, ...d.limitations].map((g) => h("li", { text: g })))) : null,
    askBox(sum.investigation_id, byId),
    h("div", {}, h("h3", { text: "Próximos passos" }),
      h("div", { class: "row" },
        h("button", { class: "primary", type: "button", text: "Propor ação", onclick: () => actionForm({ resource_id: sum.resource_id, investigation_id: sum.investigation_id }) }),
        TERMINAL.has(state) ? h("button", { type: "button", text: "Gerar postmortem", onclick: guard(() => makePostmortem(sum)) }) : null,
        d.can_give_feedback ? h("button", { type: "button", text: "Dar feedback", onclick: () => feedbackForm(sum.investigation_id) }) : null,
        d.can_cancel ? h("button", { class: "danger", type: "button", text: "Cancelar", onclick: guard(async () => { await api("/v1/investigations/" + sum.investigation_id + "/cancel", { method: "POST" }); toast("Investigação cancelada"); openInvestigation(sum.investigation_id); }) }) : null)),
    d.feedback.length ? h("div", {}, h("h3", { text: "Feedback do time" }), h("ul", { class: "bul" }, d.feedback.map((f) => h("li", { text: f.verdict + " · " + f.outcome + (f.action_taken ? " · " + f.action_taken : "") })))) : null,
    h("dl", { class: "kv" },
      h("dt", { text: "Modelo" }), h("dd", { text: d.model_version || "–" }),
      h("dt", { text: "Rodadas" }), h("dd", { text: d.rounds_used ?? "–" }),
      h("dt", { text: "Ferramentas" }), h("dd", { text: d.tool_calls_used ?? "–" })));

  setView(
    h("button", { class: "ghost back", type: "button", text: "← Investigações", onclick: () => navigate("investigations") }),
    h("section", { class: "card ihead" },
      h("div", { class: "row between" }, h("h2", { text: sum.resource_name || "Recurso sem nome" }), pill(ISTATE, state)),
      h("div", { class: "row muted" }, h("span", { text: "Aberta " + fmtTime(sum.created_at) }), sum.incident_id ? h("span", { class: "tag", text: sum.incident_id }) : null, h("span", { text: evidence.length + " evidências · " + d.hypotheses.length + " hipóteses" })),
      bar, steps),
    h("div", { class: "cols" },
      h("div", { class: "card" }, h("h2", { text: "Linha do tempo" }), timeline.length ? tl : h("div", { class: "empty", text: "Sem eventos." })),
      h("div", { class: "card" }, h("h2", { text: "Hipóteses" }), tree),
      conclusion));
}

function askBox(id, byId) {
  const input = h("textarea", { id: "ask-q", maxlength: 500, rows: 2, placeholder: "Ex.: o que mudou antes do pico de CPU?" });
  const out = h("div", { class: "ask-out", "aria-live": "polite" });
  const send = h("button", { class: "primary", type: "submit", text: "Perguntar" });
  const form = h("form", { class: "ask", onsubmit: async (e) => {
    e.preventDefault();
    const question = input.value.trim();
    if (question.length < 3) return;
    send.disabled = true;
    out.replaceChildren(h("p", { class: "faint", text: "A Luma está lendo as evidências…" }));
    try {
      const a = await api("/v1/investigations/" + id + "/ask", { method: "POST", body: { question } });
      out.replaceChildren(
        h("div", { class: "row" }, a.inconclusive ? h("span", { class: "pill s-warn", text: "Inconclusivo" }) : h("span", { class: "pill s-ok", text: "Com evidência" }),
          h("span", { class: "faint", text: a.model })),
        h("p", { class: "ask-a", text: a.answer }),
        a.cited_evidence.length ? h("div", { class: "chips" }, a.cited_evidence.map((ev) => {
          const item = byId.get(ev);
          return h("button", { class: "chip", type: "button", text: item ? item.source + " · " + item.source_ref : "evidência",
            onclick: () => focusEvidence(ev) });
        })) : null);
    } catch (error) {
      out.replaceChildren(h("p", { class: "error", text: /not configured|não está/.test(error.message)
        ? "A pergunta livre não está ligada neste ambiente. Configure o modelo para usar." : error.message }));
    } finally { send.disabled = false; }
  } },
  h("label", { for: "ask-q", text: "Pergunte à Luma sobre esta investigação" }), input,
  h("div", { class: "row between" }, h("span", { class: "faint", text: "Responde só com as evidências daqui. Não executa nada." }), send));
  return h("div", { class: "ask-wrap" }, form, out);
}
function focusEvidence(id) {
  const card = document.querySelector('[data-ev="' + CSS.escape(id) + '"]');
  if (!card) return;
  const body = card.closest(".body");
  if (body && body.hidden) { body.hidden = false; const head = body.previousElementSibling; if (head) head.setAttribute("aria-expanded", "true"); }
  card.scrollIntoView({ behavior: "smooth", block: "center" });
  card.classList.remove("flash"); void card.offsetWidth; card.classList.add("flash");
}

function feedbackForm(id) {
  const f = {
    verdict: h("select", { id: "fb-verdict" }, [["confirmed", "Confirmada"], ["partially_correct", "Parcialmente correta"], ["incorrect", "Incorreta"], ["false_positive", "Falso positivo"]].map(([v, t]) => h("option", { value: v, text: t }))),
    outcome: h("select", { id: "fb-outcome" }, [["resolved", "Resolvido"], ["mitigated", "Mitigado"], ["unresolved", "Não resolvido"], ["unknown", "Desconhecido"]].map(([v, t]) => h("option", { value: v, text: t }))),
    cause: h("textarea", { id: "fb-cause", maxlength: 2000 }),
    action: h("textarea", { id: "fb-action", maxlength: 2000 }),
  };
  const form = h("form", { onsubmit: guard(async (e) => {
    e.preventDefault();
    await api("/v1/investigations/" + id + "/feedback", { method: "POST", body: {
      verdict: f.verdict.value, outcome: f.outcome.value,
      actual_cause: f.cause.value.trim() || null, action_taken: f.action.value.trim() || null } });
    closeDrawer(); toast("Feedback registrado"); openInvestigation(id);
  }) },
  h("label", { for: "fb-verdict", text: "A conclusão da Luma estava" }), f.verdict,
  h("label", { for: "fb-outcome", text: "Resultado" }), f.outcome,
  h("label", { for: "fb-cause", text: "Causa real (opcional)" }), f.cause,
  h("label", { for: "fb-action", text: "O que foi feito (opcional)" }), f.action,
  h("div", { class: "row" }, h("button", { class: "primary", type: "submit", text: "Registrar" })));
  openDrawer("Feedback da investigação", h("p", { class: "muted", text: "O feedback alimenta o postmortem e o inventário de toil." }), form);
}

async function makePostmortem(sum) {
  const session = await api("/v1/sessions", { method: "POST", body: { mode: "postmortem", title: "Postmortem " + (sum.resource_name || "") } });
  const drafts = await api("/v1/sessions/" + session.session_id + "/postmortem", { method: "POST", body: { investigation_id: sum.investigation_id } });
  toast("Rascunhos criados");
  openArtifact(drafts[0].artifact_id);
}

/* ---------------------------------------------------------------- actions */
const LANES = [
  ["Propostas", ["proposed"]], ["Aprovadas", ["approved"]],
  ["Execução", ["executing", "succeeded", "failed", "verify_failed"]], ["Encerradas", ["rejected", "expired", "cancelled"]],
];
async function renderActions() {
  const plans = await api("/v1/actions?limit=100");
  setView(
    h("div", { class: "row between" },
      h("p", { class: "muted", text: "Toda ação passa por proposta, aprovação de outra pessoa e verificação. O executor atual é simulado." }),
      h("button", { class: "primary", type: "button", text: "Nova ação", onclick: () => actionForm({}) })),
    h("div", { class: "board" }, LANES.map(([name, states]) => {
      const mine = plans.filter((p) => states.includes(p.state));
      return h("section", { class: "lane" }, h("h3", {}, h("span", { text: name }), h("span", { text: String(mine.length) })),
        mine.length ? mine.map(actionCard) : h("p", { class: "faint", text: "Vazio" }));
    })));
  poll = setInterval(guard(async () => { if (view === "actions" && $("drawer").hidden) await renderActions(); }), 10000);
}
function actionCard(p) {
  return h("button", { class: "acard", type: "button", onclick: () => openAction(p.plan_id) },
    h("div", { class: "row between" }, pill(ASTATE, p.state), h("span", { class: "risk-" + p.risk, text: "risco " + (RISK[p.risk] || p.risk) })),
    h("span", { class: "t", text: p.title }),
    h("span", { class: "muted", text: p.reason }),
    h("span", { class: "faint", text: "por " + p.proposed_by + " · " + ago(p.created_at) }));
}
async function openAction(id) {
  const p = await api("/v1/actions/" + id);
  const act = (verb, body) => guard(async () => {
    await api("/v1/actions/" + id + "/" + verb, { method: "POST", body });
    toast({ approve: "Plano aprovado", execute: "Execução concluída", reject: "Plano rejeitado", cancel: "Plano cancelado" }[verb]);
    await openAction(id);
    if (view === "actions") renderActions();
  });
  const buttons = [];
  if (p.state === "proposed") {
    buttons.push(h("button", { class: "primary", type: "button", text: "Aprovar este plano", onclick: act("approve", { plan_hash: p.plan_hash }) }));
    buttons.push(h("button", { class: "danger", type: "button", text: "Rejeitar", onclick: act("reject", { note: "" }) }));
  }
  if (p.state === "approved") buttons.push(h("button", { class: "primary", type: "button", text: "Executar", onclick: act("execute", { plan_hash: p.plan_hash }) }));
  if (p.state === "proposed" || p.state === "approved") buttons.push(h("button", { class: "ghost", type: "button", text: "Cancelar", onclick: act("cancel") }));
  openDrawer(p.title,
    h("div", { class: "row" }, pill(ASTATE, p.state), h("span", { class: "risk-" + p.risk, text: "risco " + (RISK[p.risk] || p.risk) }), h("span", { class: "tag", text: p.executor })),
    h("p", { text: p.reason }),
    h("dl", { class: "kv" },
      Object.entries(p.params).flatMap(([k, v]) => [h("dt", { text: k }), h("dd", { text: String(v) })]),
      h("dt", { text: "Recurso" }), h("dd", { class: "hash", text: p.resource_id }),
      h("dt", { text: "Hash do plano" }), h("dd", { class: "hash", text: p.plan_hash }),
      h("dt", { text: "Expira" }), h("dd", { text: fmtTime(p.expires_at) }),
      h("dt", { text: "Como desfazer" }), h("dd", { text: p.undo })),
    h("div", { class: "card" }, h("h3", { text: "Dry-run" }), h("ul", { class: "bul" }, (p.dry_run.would || []).map((w) => h("li", { text: w })))),
    p.result ? h("div", { class: "card" }, h("h3", { text: "Resultado" }), h("pre", { class: "code", text: JSON.stringify(p.result, null, 2) })) : null,
    buttons.length ? h("div", { class: "row" }, buttons) : null,
    h("div", { class: "card" }, h("h3", { text: "Trilha de auditoria" }),
      h("ol", { class: "tl" }, (p.events || []).map((e) => h("li", { class: "k-state" }, h("div", { class: "when", text: fmtClock(e.at) + " · " + e.actor }), h("div", { class: "what", text: e.kind + ": " + e.detail }))))));
}
async function actionForm(prefill) {
  const catalog = await api("/v1/actions/catalog");
  const select = h("select", { id: "af-action" }, catalog.map((c) => h("option", { value: c.action, text: c.title + " (risco " + (RISK[c.risk] || c.risk) + ")" })));
  const fields = h("div", {});
  const inputs = {};
  const paint = () => {
    const spec = catalog.find((c) => c.action === select.value);
    const props = (spec && spec.params && spec.params.properties) || {};
    const required = new Set((spec && spec.params && spec.params.required) || []);
    fields.replaceChildren();
    for (const key of Object.keys(inputs)) delete inputs[key];
    for (const [key, def] of Object.entries(props)) {
      if (key === "kind") continue;
      const id = "af-" + key;
      const input = def.type === "boolean"
        ? h("select", { id }, h("option", { value: "true", text: "sim" }), h("option", { value: "false", text: "não" }))
        : h("input", { id, type: def.type === "integer" ? "number" : "text", required: required.has(key), placeholder: def.default !== undefined ? String(def.default) : "" });
      inputs[key] = [input, def.type];
      fields.append(h("label", { for: id, text: key + (required.has(key) ? "" : " (opcional)") }), input);
    }
  };
  select.addEventListener("change", paint);
  paint();
  const resource = h("input", { id: "af-resource", required: true, value: prefill.resource_id || "", placeholder: "id do recurso" });
  const reason = h("textarea", { id: "af-reason", required: true, minlength: 5, maxlength: 600 });
  const form = h("form", { onsubmit: guard(async (e) => {
    e.preventDefault();
    const params = {};
    for (const [key, [input, type]] of Object.entries(inputs)) {
      if (input.value === "") continue;
      params[key] = type === "integer" ? Number(input.value) : type === "boolean" ? input.value === "true" : input.value;
    }
    const plan = await api("/v1/actions", { method: "POST", body: {
      resource_id: resource.value.trim(), action: select.value, params, reason: reason.value.trim(),
      investigation_id: prefill.investigation_id || null } });
    toast("Plano proposto. Outra pessoa precisa aprovar.");
    await openAction(plan.plan_id);
  }) },
  h("label", { for: "af-action", text: "Ação do catálogo" }), select,
  h("label", { for: "af-resource", text: "Recurso" }), resource,
  fields,
  h("label", { for: "af-reason", text: "Por que esta ação" }), reason,
  h("div", { class: "row" }, h("button", { class: "primary", type: "submit", text: "Propor" })));
  openDrawer("Propor ação", h("p", { class: "muted", text: "Só ações do catálogo fechado. O dry-run mostra o que mudaria antes de alguém aprovar." }), form);
}

/* ---------------------------------------------------------------- build */
const MODE_FORMS = {
  discovery: { needs: "snapshot", path: "discovery", hint: "Envie o snapshot.json gerado com python -m luma.discovery.snapshot." },
  observability: { needs: "service_map", path: "observability", key: "service_map_artifact_id" },
  slo: { needs: "journey_map", path: "slo", key: "journey_map_artifact_id" },
  business_observability: { needs: "journey_map", path: "business", key: "journey_map_artifact_id" },
  postmortem: { needs: "investigation", path: "postmortem" },
  automation: { needs: "days", path: "automation/toil" },
  cicd: { needs: "service_map", path: "cicd/pipeline", key: "service_map_artifact_id", alt: { needs: "snapshot", path: "cicd/review", label: "Revisar pipelines existentes" } },
  iac: { needs: "cloud", path: "iac/baseline", alt: { needs: "snapshot", path: "iac/review", label: "Revisar Terraform e Ansible" } },
};
const CLOUDS = [["azure", "Azure"], ["aws", "AWS"], ["gcp", "Google Cloud"], ["oci", "Oracle Cloud (OCI)"], ["custom", "Outra ou customizada"]];
const STAGE_CLS = { done: "done", not_applicable: "na", in_progress: "now" };

async function allArtifacts(sessions) {
  const lists = await Promise.all(sessions.map((x) => api("/v1/sessions/" + x.session_id + "/artifacts").catch(() => [])));
  return lists.flat();
}
async function renderBuild() {
  const [catalog, sessions] = await Promise.all([api("/v1/modes"), api("/v1/sessions")]);
  const modes = catalog.modes;
  const artifacts = await allArtifacts(sessions);
  const withService = sessions.find((x) => x.service_id);
  let trail = null;
  if (withService) trail = await api("/v1/services/" + withService.service_id + "/trail").catch(() => null);
  const trailCard = h("div", { class: "card" },
    h("div", { class: "row between" }, h("h2", { text: "Trilha de maturidade SRE" }), trail ? h("span", { class: "muted", text: trail.done + " de " + trail.stages.length + " etapas" }) : null),
    trail
      ? h("div", { class: "trail" }, trail.stages.map((st) => h("div", { class: "stage " + (STAGE_CLS[st.status] || ""), title: st.done_when }, h("div", { class: "b" }), h("span", { text: st.title }))))
      : h("p", { class: "muted", text: "Ligue uma sessão a um serviço do mapa para acompanhar as 10 etapas: inventário, jornadas, instrumentação, coleta, SLO, alertas, runbooks, postmortem, automação e entrega." }));
  const modeCards = modes.filter((m) => m.mode !== "diagnosis" && m.mode !== "readiness").map((m) => h("button", { class: "mode", type: "button", onclick: () => modeForm(m, artifacts) },
    h("span", { class: "t", text: m.title }), h("span", { class: "m", text: m.goal }),
    h("span", { class: "faint", text: m.artifacts.length + " tipos de artefato" })));
  const byKind = (a) => a.sort((x, y) => new Date(y.created_at) - new Date(x.created_at));
  const recent = byKind(artifacts).slice(0, 12);
  setView(
    trailCard,
    h("div", {}, h("h2", { text: "Modos" }), h("div", { class: "grid g4" }, modeCards)),
    h("div", { class: "card" }, h("h2", { text: "Artefatos recentes" }),
      recent.length ? h("ul", { class: "list" }, recent.map((a) => h("li", {}, h("button", { class: "item", type: "button", onclick: () => openArtifact(a.artifact_id) },
        h("span", { class: "t", text: a.name }), pill(VSTATE, a.status),
        h("span", { class: "m", text: a.kind + " · v" + a.version + " · " + a.author }), h("span", { class: "m", text: ago(a.created_at) })))))
        : h("div", { class: "empty", text: "Nenhum artefato ainda. Comece pela descoberta do repositório." })));
}

async function modeForm(mode, artifacts) {
  const spec = MODE_FORMS[mode.mode];
  const title = h("input", { id: "mf-title", required: true, value: mode.title });
  const body = h("div", {});
  const approved = (kind) => artifacts.filter((a) => a.kind === kind && a.status === "approved");
  let current = spec;
  const choose = (which) => {
    current = which;
    body.replaceChildren();
    if (which.hint) body.append(h("p", { class: "faint", text: which.hint }));
    if (which.needs === "snapshot") body.append(h("label", { for: "mf-file", text: "Snapshot do repositório (.json)" }), h("input", { id: "mf-file", type: "file", accept: ".json,application/json", required: true }));
    if (which.needs === "service_map" || which.needs === "journey_map") {
      const options = approved(which.needs);
      body.append(h("label", { for: "mf-input", text: which.needs === "service_map" ? "Mapa de serviços aprovado" : "Mapa de jornadas aprovado" }),
        options.length ? h("select", { id: "mf-input" }, options.map((a) => h("option", { value: a.artifact_id, text: a.name + " v" + a.version }))) : h("p", { class: "error", text: "Aprove um mapa na descoberta antes." }));
      if (mode.mode === "business_observability") {
        const slos = approved("slo_spec");
        body.append(h("label", { for: "mf-slo", text: "SLO aprovado (opcional)" }), h("select", { id: "mf-slo" }, h("option", { value: "", text: "sem SLO" }), slos.map((a) => h("option", { value: a.artifact_id, text: a.name }))));
      }
    }
    if (which.needs === "investigation") body.append(h("label", { for: "mf-inv", text: "Id da investigação finalizada" }), h("input", { id: "mf-inv", required: true }));
    if (which.needs === "days") body.append(h("label", { for: "mf-days", text: "Período (dias)" }), h("input", { id: "mf-days", type: "number", min: 1, max: 90, value: 30 }));
    if (which.needs === "cloud") body.append(h("label", { for: "mf-cloud", text: "Nuvem" }), h("select", { id: "mf-cloud" }, CLOUDS.map(([v, t]) => h("option", { value: v, text: t }))));
  };
  choose(spec);
  const tabs = spec.alt ? h("div", { class: "chips" },
    h("button", { class: "chip on", type: "button", text: "Gerar proposta", onclick: (e) => { tabs.querySelectorAll(".chip").forEach((c) => c.classList.remove("on")); e.target.classList.add("on"); choose(spec); } }),
    h("button", { class: "chip", type: "button", text: spec.alt.label, onclick: (e) => { tabs.querySelectorAll(".chip").forEach((c) => c.classList.remove("on")); e.target.classList.add("on"); choose(spec.alt); } })) : null;
  const form = h("form", { onsubmit: guard(async (e) => {
    e.preventDefault();
    let payload = {};
    if (current.needs === "snapshot") {
      const file = $("mf-file").files[0];
      if (!file) throw new Error("Escolha o arquivo do snapshot");
      payload = JSON.parse(await file.text());
    } else if (current.needs === "service_map" || current.needs === "journey_map") {
      const sel = $("mf-input");
      if (!sel) throw new Error("Falta um mapa aprovado");
      payload[current.key] = sel.value;
      const slo = $("mf-slo");
      if (slo && slo.value) payload.slo_spec_artifact_id = slo.value;
    } else if (current.needs === "investigation") payload.investigation_id = $("mf-inv").value.trim();
    else if (current.needs === "days") payload.days = Number($("mf-days").value);
    else if (current.needs === "cloud") payload.cloud = $("mf-cloud").value;
    const session = await api("/v1/sessions", { method: "POST", body: { mode: mode.mode, title: title.value.trim() } });
    const out = await api("/v1/sessions/" + session.session_id + "/" + current.path, { method: "POST", body: payload });
    const list = Array.isArray(out) ? out : [out.service_map, out.journey_map].filter(Boolean);
    toast(list.length + " rascunho(s) criado(s)");
    closeDrawer();
    await renderBuild();
    if (list[0]) openArtifact(list[0].artifact_id);
  }) },
  tabs,
  h("label", { for: "mf-title", text: "Nome da sessão" }), title,
  body,
  h("div", { class: "row" }, h("button", { class: "primary", type: "submit", text: "Gerar rascunhos" })));
  openDrawer(mode.title, h("p", { class: "muted", text: mode.goal + " Tudo sai como rascunho para revisão; nada é aplicado." }), form);
}

async function openArtifact(id) {
  const a = await api("/v1/artifacts/" + id);
  const review = (approve) => guard(async () => {
    await api("/v1/artifacts/" + id + "/versions/" + a.version + "/review", { method: "POST", body: { approve } });
    toast(approve ? "Aprovado" : "Rejeitado");
    await openArtifact(id);
    if (view === "build") renderBuild();
  });
  const copy = guard(async () => { await navigator.clipboard.writeText(a.content || ""); toast("Copiado"); });
  const download = DEMO ? null : guard(async () => {
    const blob = new Blob([a.content || ""], { type: a.media_type });
    const link = h("a", { href: URL.createObjectURL(blob), download: a.name.split("/").pop() });
    document.body.append(link); link.click(); link.remove();
  });
  openDrawer(a.name,
    h("div", { class: "row" }, pill(VSTATE, a.status), h("span", { class: "tag", text: a.kind }), h("span", { class: "tag", text: "v" + a.version }), h("span", { class: "faint", text: "por " + a.author })),
    a.gaps.length ? h("div", { class: "card" }, h("h3", { text: "Lacunas para o time" }), h("ul", { class: "bul" }, a.gaps.map((g) => h("li", { text: g })))) : null,
    h("div", { class: "row" },
      a.status === "draft" ? h("button", { class: "primary", type: "button", text: "Aprovar", onclick: review(true) }) : null,
      a.status === "draft" ? h("button", { class: "danger", type: "button", text: "Rejeitar", onclick: review(false) }) : null,
      download ? h("button", { type: "button", text: "Baixar", onclick: download }) : null,
      h("button", { class: "ghost", type: "button", text: "Copiar", onclick: copy })),
    h("pre", { class: "code", text: a.content || "" }),
    h("dl", { class: "kv" },
      h("dt", { text: "Fontes" }), h("dd", { text: a.sources.join(", ") || "–" }),
      h("dt", { text: "SHA-256" }), h("dd", { class: "hash", text: a.sha256 }),
      a.reviewed_by ? h("dt", { text: "Revisado por" }) : null, a.reviewed_by ? h("dd", { text: a.reviewed_by }) : null));
}

/* ---------------------------------------------------------------- boot */
$("login-form").addEventListener("submit", guard(async (e) => {
  e.preventDefault();
  token = $("token").value.trim();
  $("login-error").textContent = "";
  try {
    await api("/v1/investigations?limit=1");
  } catch (error) {
    $("login-error").textContent = "Token recusado.";
    return;
  }
  try { sessionStorage.setItem("luma.token", token); } catch (_) { /* session only */ }
  $("token").value = "";
  start();
}));
$("logout").addEventListener("click", () => { if (DEMO) { toast("Modo demonstração"); return; } logout(); });
$("refresh").addEventListener("click", () => render());
$("drawer-close").addEventListener("click", closeDrawer);
$("drawer").addEventListener("click", (e) => { if (e.target === $("drawer")) closeDrawer(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });
window.addEventListener("hashchange", fromHash);
if (DEMO || token) start(); else logout();
}
