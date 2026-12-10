"""Minimal workspace UI: static HTML, CSS and JS served by the API under a strict CSP.

The page holds no data of its own. It calls the authenticated JSON API with a bearer token kept
in ``sessionStorage`` and renders every value with ``textContent`` (never ``innerHTML``), so
untrusted text from alerts, logs or model output cannot become markup or script.
"""

from fastapi import APIRouter
from fastapi.responses import Response

router = APIRouter(prefix="/workspace", include_in_schema=False)

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

HTML = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Luma · Investigações</title>
<link rel="stylesheet" href="/workspace/app.css">
<script src="/workspace/app.js" defer></script>
</head>
<body>
<header>
  <h1>Luma <span>investigações</span></h1>
  <form id="auth">
    <label for="token">Token</label>
    <input id="token" type="password" autocomplete="off" placeholder="Bearer token">
    <button type="submit">Entrar</button>
  </form>
</header>
<main>
  <section id="list-panel">
    <div class="toolbar">
      <select id="state-filter" aria-label="Filtrar por estado">
        <option value="">Todos os estados</option>
        <option>received</option><option>enriching</option><option>investigating</option>
        <option>reviewing</option><option>completed</option><option>inconclusive</option>
        <option>escalated</option><option>cancelled</option><option>failed</option>
      </select>
      <button id="refresh" type="button">Atualizar</button>
    </div>
    <ul id="investigations"></ul>
  </section>
  <section id="detail-panel" hidden>
    <h2 id="detail-title"></h2>
    <p id="detail-meta" class="muted"></p>
    <div class="actions">
      <button id="cancel" type="button" class="danger" hidden>Cancelar investigação</button>
    </div>
    <h3>Hipóteses</h3><ul id="hypotheses"></ul>
    <h3>Lacunas e limitações</h3><ul id="gaps"></ul>
    <h3>Linha do tempo</h3><ol id="timeline"></ol>
    <h3>Evidências</h3><ul id="evidence"></ul>
    <h3>Feedback</h3><ul id="feedback-list"></ul>
    <form id="feedback" hidden>
      <label>Veredito
        <select id="verdict">
          <option value="confirmed">Confirmado</option>
          <option value="partially_correct">Parcialmente correto</option>
          <option value="incorrect">Incorreto</option>
          <option value="false_positive">Falso positivo</option>
        </select>
      </label>
      <label>Resultado
        <select id="outcome">
          <option value="unknown">Desconhecido</option>
          <option value="resolved">Resolvido</option>
          <option value="mitigated">Mitigado</option>
          <option value="unresolved">Não resolvido</option>
        </select>
      </label>
      <label>Causa real<textarea id="actual-cause" maxlength="2000"></textarea></label>
      <label>Ação tomada<textarea id="action-taken" maxlength="2000"></textarea></label>
      <button type="submit">Registrar feedback</button>
    </form>
  </section>
</main>
<p id="status" role="status" class="muted"></p>
</body>
</html>
"""

CSS = """
:root{--bg:#06111F;--surface:#0A1728;--panel:#0E1E33;--border:#1F3148;--green:#35CA83;
--lime:#9DFFBF;--white:#FFFFFF;--muted:#9FB0C8;--danger:#FF6B6B;--warn:#F5C26B}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--white);
font:14px/1.5 Inter,system-ui,-apple-system,"Segoe UI",sans-serif}
header{display:flex;justify-content:space-between;align-items:center;padding:12px 20px;
background:var(--surface);border-bottom:1px solid var(--border)}
h1{margin:0;font-size:18px;color:var(--green)}h1 span{color:var(--white);font-weight:400}
h2{margin:0 0 4px;font-size:18px}h3{margin:20px 0 6px;font-size:14px;color:var(--lime)}
main{display:grid;grid-template-columns:minmax(260px,360px) 1fr;gap:16px;padding:16px 20px}
section{background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:14px}
ul,ol{margin:0;padding-left:18px}li{margin:4px 0}
#investigations{list-style:none;padding:0}
#investigations li{padding:8px;border-radius:6px;cursor:pointer;border:1px solid transparent}
#investigations li:hover,#investigations li:focus{border-color:var(--green);outline:none}
.toolbar,.actions{display:flex;gap:8px;margin-bottom:10px}
input,select,textarea,button{font:inherit;color:var(--white);background:var(--surface);
border:1px solid var(--border);border-radius:6px;padding:6px 8px}
textarea{width:100%;min-height:60px}label{display:block;margin:6px 0}
button{cursor:pointer;border-color:var(--green)}button.danger{border-color:var(--danger)}
.muted{color:var(--muted)}.state{font-weight:600}
.state-completed{color:var(--green)}.state-failed,.state-cancelled{color:var(--danger)}
.state-inconclusive,.state-escalated{color:var(--warn)}
#status{padding:0 20px}
@media (max-width:800px){main{grid-template-columns:1fr}}
"""

JS = """
"use strict";
const $ = (id) => document.getElementById(id);
let current = null;

function token() { return sessionStorage.getItem("luma.token") || ""; }
function say(text) { $("status").textContent = text; }

async function api(path, options = {}) {
  const headers = { "Authorization": "Bearer " + token(), "Accept": "application/json" };
  if (options.body) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { ...options, headers, credentials: "omit" });
  if (!response.ok) throw new Error(response.status + " " + response.statusText);
  return response.json();
}

function item(parent, text, className) {
  const li = document.createElement("li");
  li.textContent = text;
  if (className) li.className = className;
  parent.appendChild(li);
  return li;
}

function clear(...ids) { for (const id of ids) $(id).replaceChildren(); }

async function loadList() {
  const state = $("state-filter").value;
  const query = state ? "?state=" + encodeURIComponent(state) : "";
  try {
    const items = await api("/v1/investigations" + query);
    clear("investigations");
    for (const inv of items) {
      const li = item($("investigations"), "");
      li.tabIndex = 0;
      const name = document.createElement("strong");
      name.textContent = inv.resource_name || inv.resource_id;
      const state = document.createElement("span");
      state.className = "state state-" + inv.state;
      state.textContent = " " + inv.state;
      const when = document.createElement("div");
      when.className = "muted";
      when.textContent = new Date(inv.created_at).toLocaleString();
      li.append(name, state, when);
      li.addEventListener("click", () => loadDetail(inv.investigation_id));
      li.addEventListener("keydown", (e) => {
        if (e.key === "Enter") loadDetail(inv.investigation_id);
      });
    }
    say(items.length + " investigação(ões)");
  } catch (error) { say("Falha ao listar: " + error.message); }
}

async function loadDetail(id) {
  try {
    const [detail, timeline, evidence] = await Promise.all([
      api("/v1/investigations/" + id),
      api("/v1/investigations/" + id + "/timeline"),
      api("/v1/investigations/" + id + "/evidence"),
    ]);
    current = id;
    $("detail-panel").hidden = false;
    const s = detail.summary;
    $("detail-title").textContent = (s.resource_name || s.resource_id) + " · " + s.state;
    $("detail-meta").textContent = "Rodadas " + (detail.rounds_used ?? "-") + " · consultas " +
      (detail.tool_calls_used ?? "-") + " · prazo " + new Date(detail.deadline).toLocaleString() +
      (detail.stop_reason ? " · parada: " + detail.stop_reason : "");
    $("cancel").hidden = !detail.can_cancel;
    $("feedback").hidden = !detail.can_give_feedback;
    clear("hypotheses", "gaps", "timeline", "evidence", "feedback-list");
    for (const h of detail.hypotheses) {
      item($("hypotheses"),
        "[" + h.status + " / " + h.confidence + "] " + h.claim + " — " + h.summary);
    }
    if (!detail.hypotheses.length) item($("hypotheses"), "Nenhuma hipótese registrada.", "muted");
    for (const g of detail.gaps) item($("gaps"), "Lacuna: " + g);
    for (const l of detail.limitations) item($("gaps"), "Limitação: " + l);
    if (!detail.gaps.length && !detail.limitations.length) item($("gaps"), "Nenhuma.", "muted");
    for (const t of timeline) {
      item($("timeline"), new Date(t.at).toLocaleString() + " · " + t.kind + " · " + t.title +
        (t.actor ? " (" + t.actor + ")" : ""));
    }
    for (const e of evidence) {
      item($("evidence"),
        "[" + e.quality + "] " + e.source + " — " + e.summary + " (" + e.evidence_id + ")");
    }
    if (!evidence.length) item($("evidence"), "Nenhuma evidência.", "muted");
    for (const f of detail.feedback) {
      item($("feedback-list"), f.author + ": " + f.verdict + " / " + f.outcome +
        (f.actual_cause ? " — causa: " + f.actual_cause : ""));
    }
    say("");
  } catch (error) { say("Falha ao abrir: " + error.message); }
}

async function cancelCurrent() {
  if (!current) return;
  try {
    await api("/v1/investigations/" + current + "/cancel", { method: "POST" });
    await loadDetail(current); await loadList();
  } catch (error) { say("Falha ao cancelar: " + error.message); }
}

async function sendFeedback(event) {
  event.preventDefault();
  if (!current) return;
  const body = { verdict: $("verdict").value, outcome: $("outcome").value };
  const cause = $("actual-cause").value.trim();
  const action = $("action-taken").value.trim();
  if (cause) body.actual_cause = cause;
  if (action) body.action_taken = action;
  try {
    await api("/v1/investigations/" + current + "/feedback",
      { method: "POST", body: JSON.stringify(body) });
    $("actual-cause").value = ""; $("action-taken").value = "";
    await loadDetail(current);
  } catch (error) { say("Falha ao registrar feedback: " + error.message); }
}

document.addEventListener("DOMContentLoaded", () => {
  $("auth").addEventListener("submit", (e) => {
    e.preventDefault();
    sessionStorage.setItem("luma.token", $("token").value.trim());
    $("token").value = "";
    loadList();
  });
  $("refresh").addEventListener("click", loadList);
  $("state-filter").addEventListener("change", loadList);
  $("cancel").addEventListener("click", cancelCurrent);
  $("feedback").addEventListener("submit", sendFeedback);
  if (token()) loadList();
});
"""


@router.get("")
def page() -> Response:
    return Response(HTML, media_type="text/html; charset=utf-8", headers=SECURITY_HEADERS)


@router.get("/app.css")
def stylesheet() -> Response:
    return Response(CSS, media_type="text/css; charset=utf-8", headers=SECURITY_HEADERS)


@router.get("/app.js")
def script() -> Response:
    return Response(JS, media_type="text/javascript; charset=utf-8", headers=SECURITY_HEADERS)
