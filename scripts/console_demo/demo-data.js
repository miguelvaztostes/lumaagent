"use strict";
/* In-memory stand-in for the Luma API, used only by the standalone demo page.
   All data below is invented sample data. Never shipped with the product. */
(() => {
const now = Date.now();
const min = 60000, hour = 3600000, day = 86400000;
const iso = (t) => new Date(t).toISOString();
let n = 0;
const uid = () => { n += 1; return "00000000-0000-4000-8000-" + String(n).padStart(12, "0"); };
const clone = (v) => JSON.parse(JSON.stringify(v));

const RESOURCES = [
  ["checkout-api", "INC-4821"], ["pagamentos-db", "INC-4817"], ["srv-web-03", null], ["fila-pedidos", "INC-4809"],
  ["gateway-pix", null], ["catalogo-api", null], ["srv-erp-01", "INC-4790"], ["redis-sessao", null],
];
const resIds = Object.fromEntries(RESOURCES.map(([r]) => [r, uid()]));

const investigations = [];
const details = {};
const timelines = {};
const evidences = {};

function ev(source, ref, summary, unit, stats, quality = "valid") {
  const id = uid();
  return { evidence_id: id, source, source_ref: ref, quality, redaction: "none",
    interval_start: iso(now - 45 * min), interval_end: iso(now - 5 * min), retrieved_at: iso(now - 4 * min),
    summary, unit, statistics: stats };
}
function shapeFor(minimum, maximum, base) {
  const out = [];
  const start = base !== null && base !== undefined ? base : minimum;
  for (let i = 0; i < 48; i++) {
    const wobble = Math.sin(i * 1.7) * 0.04 * (maximum - minimum);
    const v = i < 14 ? start + wobble : i < 22 ? start + ((maximum - start) * (i - 13)) / 9 + wobble : maximum - Math.abs(wobble) * 1.5;
    out.push(i === 30 ? null : Math.round(Math.max(minimum, Math.min(maximum, v)) * 10) / 10);
  }
  return out;
}
function stats(minimum, mean, p95, maximum, base) {
  return { sparkline: shapeFor(minimum, maximum, base), points: 60, samples: 60, missing: 0, minimum, maximum, mean, p95, last: maximum,
    last_sample_at: iso(now - 5 * min), stale: false, baseline_mean: base,
    baseline_delta_pct: base ? ((mean - base) / base) * 100 : null };
}

function addInvestigation(resource, incident, created, state, story) {
  const id = uid();
  const summary = { investigation_id: id, resource_id: resIds[resource], resource_name: resource, state,
    incident_id: incident, created_at: iso(created), updated_at: iso(created + (story ? story.took : 9) * min) };
  investigations.push(summary);
  const e = story ? story.evidence : [];
  evidences[id] = e;
  details[id] = {
    summary, deadline: iso(created + 30 * min), model_version: "openai:gpt-5.2", budget: {},
    rounds_used: story ? story.rounds : 3, tool_calls_used: story ? story.tools : 6, stop_reason: null,
    gaps: story ? story.gaps : [], limitations: story ? story.limitations || [] : [],
    hypotheses: story ? story.hypotheses : [], feedback: [],
    can_cancel: !["completed", "inconclusive", "escalated", "cancelled", "failed"].includes(state),
    can_give_feedback: ["completed", "inconclusive", "escalated"].includes(state),
  };
  const t = created;
  timelines[id] = story ? story.timeline(t) : [
    { at: iso(t), kind: "event", title: "Alerta: uso alto em " + resource, actor: "zabbix" },
    { at: iso(t + 20000), kind: "state", title: "enriching", actor: "worker" },
    { at: iso(t + 60000), kind: "state", title: "investigating", actor: "luma" },
    { at: iso(t + 9 * min), kind: "state", title: state, actor: "luma" },
  ];
  return id;
}

/* ------- a rich, finished investigation ------- */
const cpu = ev("zabbix", "system.cpu.util[srv-web-03]", "CPU de srv-web-03 subiu para 97% às 14:02 e ficou acima de 90% por 18 minutos.", "%", stats(41, 88.4, 96.8, 97.3, 38.2));
const p95 = ev("prometheus", "checkout_p95_latency", "Latência p95 do checkout passou de 320 ms para 2,4 s no mesmo intervalo.", "ms", stats(310, 1720, 2380, 2410, 330));
const deploy = ev("prometheus", "deploy_info{service=checkout-api}", "Versão 2.31.0 do checkout-api entrou às 13:58, quatro minutos antes do pico.", null, null);
const gc = ev("prometheus", "jvm_gc_pause_seconds", "Pausas de GC subiram 6x depois do deploy, coerente com vazamento de memória.", "ms", stats(12, 184, 420, 455, 30));
const disk = ev("zabbix", "vfs.fs.size[/,pused]", "Disco raiz estável em 61%, sem relação com o pico.", "%", stats(60.8, 61, 61.2, 61.3, 60.9));
const db = ev("prometheus", "pg_stat_activity_count", "Conexões ao banco normais (média 42, base 40).", "conn", stats(35, 42, 51, 53, 40), "partial");
const rich = addInvestigation("checkout-api", "INC-4821", now - 2 * hour, "completed", {
  took: 11, rounds: 4, tools: 9,
  evidence: [cpu, p95, deploy, gc, disk, db],
  gaps: ["Logs de aplicação do checkout-api não estão ligados à Luma."],
  limitations: ["Tráfego de entrada não foi medido; sem métrica de requisições por segundo."],
  hypotheses: [
    { hypothesis_id: uid(), claim: "O deploy 2.31.0 do checkout-api introduziu um vazamento de memória que saturou a CPU por GC.", status: "supported", confidence: "probable",
      supports: [deploy.evidence_id, gc.evidence_id, cpu.evidence_id, p95.evidence_id], refutes: [], missing: ["Heap dump da versão 2.31.0"],
      summary: "Pico começa 4 minutos após o deploy; pausas de GC e CPU sobem juntas." },
    { hypothesis_id: uid(), claim: "Saturação de conexões no pagamentos-db travou o checkout.", status: "refuted", confidence: "probable",
      supports: [], refutes: [db.evidence_id], missing: [], summary: "Conexões ficaram dentro da linha de base." },
    { hypothesis_id: uid(), claim: "Disco cheio no srv-web-03 degradou o serviço.", status: "refuted", confidence: "confirmed",
      supports: [], refutes: [disk.evidence_id], missing: [], summary: "Disco estável em 61%." },
    { hypothesis_id: uid(), claim: "Pico de tráfego de campanha de marketing.", status: "inconclusive", confidence: "possible",
      supports: [], refutes: [], missing: ["Métrica de requisições por segundo", "Calendário de campanhas"], summary: "Sem dado de tráfego para confirmar ou descartar." },
  ],
  timeline: (t) => [
    { at: iso(t), kind: "event", title: "Zabbix: CPU acima de 90% em srv-web-03 (alta)", actor: "zabbix" },
    { at: iso(t + 15000), kind: "state", title: "enriching", actor: "worker" },
    { at: iso(t + 50000), kind: "evidence", title: "CPU de srv-web-03 nos últimos 45 min", actor: "zabbix" },
    { at: iso(t + 70000), kind: "state", title: "investigating", actor: "luma" },
    { at: iso(t + 2 * min), kind: "evidence", title: "Latência p95 do checkout", actor: "prometheus" },
    { at: iso(t + 3 * min), kind: "evidence", title: "Deploys recentes do checkout-api", actor: "prometheus" },
    { at: iso(t + 4 * min), kind: "evidence", title: "Pausas de GC da JVM", actor: "prometheus" },
    { at: iso(t + 5 * min), kind: "evidence", title: "Uso de disco e conexões ao banco", actor: "zabbix" },
    { at: iso(t + 9 * min), kind: "state", title: "reviewing", actor: "luma" },
    { at: iso(t + 11 * min), kind: "state", title: "completed", actor: "luma" },
  ],
});

/* ------- a live investigation that advances on its own ------- */
const lcpu = ev("zabbix", "system.cpu.load[srv-erp-01]", "Load average do srv-erp-01 em 14, com 8 núcleos.", "load", stats(2.1, 9.8, 13.6, 14.2, 2.4));
const lio = ev("zabbix", "vfs.dev.read.await[sda]", "Espera de leitura em disco subiu de 4 ms para 180 ms.", "ms", stats(4, 96, 172, 181, 4.5));
const lbk = ev("zabbix", "proc.num[pg_dump]", "Um processo de backup (pg_dump) começou às 15:00.", null, null);
const live = addInvestigation("srv-erp-01", "INC-4790", now - 3 * min, "enriching", {
  took: 0, rounds: 0, tools: 0, evidence: [], gaps: [], hypotheses: [],
  timeline: (t) => [
    { at: iso(t), kind: "event", title: "Zabbix: load alto em srv-erp-01 (média)", actor: "zabbix" },
    { at: iso(t + 15000), kind: "state", title: "enriching", actor: "worker" },
  ],
});
const LIVE_STEPS = [
  (d, tl, e) => { e.push(lcpu); tl.push({ at: iso(Date.now()), kind: "evidence", title: "Load do srv-erp-01", actor: "zabbix" }); },
  (d, tl) => { d.summary.state = "investigating"; tl.push({ at: iso(Date.now()), kind: "state", title: "investigating", actor: "luma" });
    d.hypotheses = [
      { hypothesis_id: uid(), claim: "Backup noturno fora de horário está disputando disco com o ERP.", status: "untested", confidence: "possible", supports: [], refutes: [], missing: [], summary: "" },
      { hypothesis_id: uid(), claim: "Consulta pesada de relatório no ERP.", status: "untested", confidence: "possible", supports: [], refutes: [], missing: [], summary: "" },
    ]; },
  (d, tl, e) => { e.push(lio); tl.push({ at: iso(Date.now()), kind: "evidence", title: "Latência de disco sda", actor: "zabbix" }); d.hypotheses[0].supports = [lio.evidence_id]; },
  (d, tl, e) => { e.push(lbk); tl.push({ at: iso(Date.now()), kind: "evidence", title: "Processos de backup ativos", actor: "zabbix" });
    d.hypotheses[0].supports.push(lbk.evidence_id, lcpu.evidence_id); d.hypotheses[0].status = "supported"; d.hypotheses[0].confidence = "probable";
    d.hypotheses[0].summary = "pg_dump iniciou às 15:00 e a espera de disco subiu 40x no mesmo minuto.";
    d.hypotheses[1].status = "inconclusive"; d.hypotheses[1].missing = ["Log de consultas lentas do ERP"]; },
  (d, tl) => { d.summary.state = "reviewing"; tl.push({ at: iso(Date.now()), kind: "state", title: "reviewing", actor: "luma" }); },
  (d, tl) => { d.summary.state = "completed"; d.can_cancel = false; d.can_give_feedback = true; d.rounds_used = 3; d.tool_calls_used = 7;
    d.gaps = ["Log de consultas lentas do ERP não está disponível."]; tl.push({ at: iso(Date.now()), kind: "state", title: "completed", actor: "luma" }); },
];
let liveStep = 0;
setInterval(() => {
  if (liveStep >= LIVE_STEPS.length) return;
  const d = details[live];
  if (d.summary.state === "cancelled") return;
  LIVE_STEPS[liveStep](d, timelines[live], evidences[live]);
  d.summary.updated_at = iso(Date.now());
  liveStep += 1;
}, 7000);

/* ------- history for the chart ------- */
const STATES = ["completed", "completed", "completed", "inconclusive", "completed", "escalated", "completed", "failed", "completed", "cancelled"];
for (let i = 0; i < 46; i++) {
  const [r, inc] = RESOURCES[(i * 5 + 3) % RESOURCES.length];
  const t = now - ((i * 7.3) % 14) * day - (i % 9) * hour - 5 * hour;
  addInvestigation(r, i % 4 === 0 ? inc : null, t, STATES[i % STATES.length], null);
}
investigations.sort((a, b) => new Date(b.created_at) - new Date(a.created_at));

/* ------- actions ------- */
const CATALOG = [
  { action: "restart_service", title: "Reiniciar serviço", risk: "medium", params: { properties: { service: { type: "string" } }, required: ["service"] } },
  { action: "scale_deployment", title: "Escalar deployment", risk: "medium", params: { properties: { namespace: { type: "string" }, deployment: { type: "string" }, replicas: { type: "integer" } }, required: ["namespace", "deployment", "replicas"] } },
  { action: "rollback_deployment", title: "Voltar versão do deployment", risk: "high", params: { properties: { namespace: { type: "string" }, deployment: { type: "string" }, revision: { type: "integer" } }, required: ["namespace", "deployment"] } },
  { action: "clear_old_files", title: "Limpar arquivos antigos", risk: "low", params: { properties: { path: { type: "string" }, older_than_days: { type: "integer", default: 14 } }, required: ["path"] } },
  { action: "toggle_feature_flag", title: "Ligar ou desligar feature flag", risk: "low", params: { properties: { flag: { type: "string" }, enabled: { type: "boolean" } }, required: ["flag", "enabled"] } },
];
const UNDO = { restart_service: "Sem desfazer: o serviço volta ao estado anterior sozinho.", scale_deployment: "Escalar de volta para o número anterior de réplicas.",
  rollback_deployment: "Reaplicar a revisão anterior.", clear_old_files: "Restaurar do backup.", toggle_feature_flag: "Inverter a flag." };
const plans = [];
function hash() { let s = ""; for (let i = 0; i < 64; i++) s += "0123456789abcdef"[Math.floor(Math.random() * 16)]; return s; }
function propose(body, by, at) {
  const spec = CATALOG.find((c) => c.action === body.action);
  if (!spec) throw new Error("Ação fora do catálogo");
  for (const k of spec.params.required) if (body.params[k] === undefined) throw new Error("Falta o parâmetro " + k);
  const would = {
    restart_service: ["systemctl restart " + body.params.service, "checar se o serviço voltou ativo"],
    scale_deployment: ["escalar " + body.params.deployment + " para " + body.params.replicas + " réplicas"],
    rollback_deployment: ["voltar " + body.params.deployment + " para a revisão " + (body.params.revision || "anterior")],
    clear_old_files: ["apagar arquivos com mais de " + (body.params.older_than_days || 14) + " dias em " + body.params.path],
    toggle_feature_flag: [(body.params.enabled ? "ligar " : "desligar ") + body.params.flag],
  }[spec.action];
  const p = { plan_id: uid(), resource_id: body.resource_id, investigation_id: body.investigation_id || null, action: spec.action,
    title: spec.title + (body.params.service ? ": " + body.params.service : body.params.deployment ? ": " + body.params.deployment : body.params.flag ? ": " + body.params.flag : ""),
    params: body.params, reason: body.reason, risk: spec.risk, undo: UNDO[spec.action], plan_hash: hash(), state: "proposed",
    executor: "simulado", dry_run: { would }, result: null, proposed_by: by, approved_by: null,
    created_at: iso(at), expires_at: iso(at + 30 * min), events: [{ kind: "proposed", actor: by, detail: body.reason, at: iso(at) }] };
  plans.unshift(p);
  return p;
}
propose({ resource_id: resIds["checkout-api"], action: "rollback_deployment", params: { namespace: "loja", deployment: "checkout-api", revision: 41 },
  reason: "Voltar para 2.30.4 enquanto o vazamento de memória da 2.31.0 é corrigido.", investigation_id: rich }, "admin@lab", now - 20 * min);
propose({ resource_id: resIds["srv-web-03"], action: "clear_old_files", params: { path: "/var/log/app", older_than_days: 14 }, reason: "Logs antigos ocupando 30 GB." }, "revisor@lab", now - 3 * hour);
const done = propose({ resource_id: resIds["fila-pedidos"], action: "scale_deployment", params: { namespace: "loja", deployment: "fila-pedidos", replicas: 6 }, reason: "Fila acumulando na Black Friday." }, "admin@lab", now - 2 * day);
Object.assign(done, { state: "succeeded", approved_by: "revisor@lab", result: { ok: true, verified: "6 réplicas prontas" } });
done.events.push({ kind: "approved", actor: "revisor@lab", detail: "ok", at: iso(now - 2 * day + 6 * min) }, { kind: "succeeded", actor: "executor", detail: "simulado", at: iso(now - 2 * day + 8 * min) });
const rej = propose({ resource_id: resIds["redis-sessao"], action: "restart_service", params: { service: "redis" }, reason: "Memória alta." }, "admin@lab", now - 3 * day);
Object.assign(rej, { state: "rejected" }); rej.events.push({ kind: "rejected", actor: "revisor@lab", detail: "Derruba as sessões; investigar antes.", at: iso(now - 3 * day + 10 * min) });

/* ------- build / modes ------- */
const MODES = [
  ["discovery", "Descoberta do repositório", "Mapear serviços, dependências e jornadas a partir do código."],
  ["observability", "Observabilidade técnica", "Propor métricas, alertas e painéis por serviço."],
  ["business_observability", "Observabilidade de negócio", "Ligar jornadas a KPIs de negócio sem dado pessoal."],
  ["slo", "SLO e disponibilidade", "Definir SLIs, SLOs e alertas de error budget."],
  ["postmortem", "Postmortem", "Escrever postmortem sem culpa a partir da investigação."],
  ["automation", "Automação e toil", "Achar trabalho repetitivo e gerar runbook e playbook Ansible."],
  ["cicd", "CI/CD", "Revisar pipelines e propor deploy com canário e rollback."],
  ["iac", "Infraestrutura como código", "Revisar Terraform e Ansible e propor uma base por nuvem."],
];
const sessions = [];
const artifacts = [];
const serviceId = uid();
function addArtifact(session, kind, name, content, status, gaps = [], at = now - day) {
  const a = { artifact_id: uid(), session_id: session.session_id, kind, name, media_type: name.endsWith(".json") ? "application/json" : name.endsWith(".md") ? "text/markdown" : "application/yaml",
    version: 1, sha256: hash(), sources: ["repo:loja@main"], gaps, author: "luma", status, reviewed_by: status === "draft" ? null : "admin@lab",
    reviewed_at: status === "draft" ? null : iso(at + hour), review_note: null, created_at: iso(at), content };
  artifacts.push(a);
  return a;
}
function addSession(mode, title, at) {
  const s = { session_id: uid(), mode, title, service_id: serviceId, state: "open", created_by: "admin@lab", created_at: iso(at) };
  sessions.push(s);
  return s;
}
const s1 = addSession("discovery", "Descoberta loja", now - 3 * day);
addArtifact(s1, "service_map", "discovery/service-map.yaml", "services:\n  - name: checkout-api\n    language: java\n    depends_on: [pagamentos-db, redis-sessao, gateway-pix]\n  - name: catalogo-api\n    language: python\n    depends_on: [postgres-catalogo]\n", "approved", [], now - 3 * day);
addArtifact(s1, "journey_map", "discovery/journeys.yaml", "journeys:\n  - name: compra\n    steps: [catalogo-api, checkout-api, gateway-pix]\n  - name: login\n    steps: [auth-api, redis-sessao]\n", "approved", ["Confirmar se o login passa pelo gateway."], now - 3 * day);
const s2 = addSession("slo", "SLO da compra", now - 2 * day);
addArtifact(s2, "slo_spec", "slo/compra.yaml", "slos:\n  - journey: compra\n    sli: disponibilidade\n    objective: 99.5%\n    window: 30d\n  - journey: compra\n    sli: latencia_p99 < 500ms\n    objective: 99%\n", "draft", ["Confirmar o objetivo com o time de produto."], now - 2 * day);
const s3 = addSession("postmortem", "Postmortem checkout 2.31.0", now - hour);
addArtifact(s3, "postmortem", "postmortem/checkout-2.31.0.md", "# Postmortem: lentidão no checkout\n\n## Resumo\nO deploy 2.31.0 do checkout-api introduziu um vazamento de memória.\n\n## Linha do tempo\n- 13:58 deploy 2.31.0\n- 14:02 CPU de srv-web-03 a 97%\n- 14:20 rollback para 2.30.4\n\n## O que funcionou\n- Alerta do Zabbix disparou em 2 minutos.\n\n## Ações\n- [ ] Teste de carga com perfil de memória no pipeline\n", "draft", [], now - hour);
const TRAIL = [["inventory", "Inventário", "done"], ["journeys", "Jornadas", "done"], ["instrumentation", "Instrumentação", "in_progress"],
  ["collection", "Coleta", "not_started"], ["slo", "SLO", "in_progress"], ["alerting", "Alertas", "not_started"], ["runbooks", "Runbooks", "not_started"],
  ["postmortem", "Postmortem", "in_progress"], ["automation", "Automação", "not_started"], ["delivery", "Entrega", "not_applicable"]];

const GENERATED = {
  observability: [["alert_rules", "observability/alerts.yaml", "groups:\n  - name: checkout-api\n    rules:\n      - alert: CheckoutErrorRatioHigh\n        expr: sum(rate(http_server_request_duration_seconds_count{service=\"checkout-api\",status=~\"5..\"}[5m])) / sum(rate(http_server_request_duration_seconds_count{service=\"checkout-api\"}[5m])) > 0.05\n        for: 10m\n"]],
  slo: [["slo_spec", "slo/journeys.yaml", "slos:\n  - journey: compra\n    objective: 99.5%\n"]],
  business_observability: [["business_kpis", "business/kpis.yaml", "kpis:\n  - name: pedidos_por_minuto\n    journey: compra\n    source: counter luma_business_orders_total\n"]],
  postmortem: [["postmortem", "postmortem/rascunho.md", "# Postmortem\n\n## Resumo\nINCONCLUSIVO até o time confirmar a causa.\n"]],
  automation: [["toil_inventory", "automation/toil.md", "# Inventário de toil (30 dias)\n\n| Assinatura | Vezes | Minutos |\n|---|---|---|\n| disco cheio /var/log | 14 | 210 |\n| restart redis | 6 | 90 |\n"]],
  cicd: [["pipeline", "cicd/deploy.yml", "name: deploy\non: { push: { branches: [main] } }\njobs:\n  canary:\n    runs-on: ubuntu-latest\n    steps:\n      - run: ./deploy.sh --canary 10%\n"]],
  iac: [["terraform_baseline", "iac/main.tf", "# Base Terraform gerada pela Luma\n"]],
  discovery: [["service_map", "discovery/service-map.yaml", "services: []\n"]],
};
const CLOUD_TF = {
  azure: 'terraform {\n  required_providers { azurerm = { source = "hashicorp/azurerm", version = "~> 4.0" } }\n  backend "azurerm" {}\n}\nprovider "azurerm" { features {} }\n',
  aws: 'terraform {\n  required_providers { aws = { source = "hashicorp/aws", version = "~> 6.0" } }\n  backend "s3" {}\n}\n',
  gcp: 'terraform {\n  required_providers { google = { source = "hashicorp/google", version = "~> 7.0" } }\n  backend "gcs" {}\n}\n',
  oci: 'terraform {\n  required_providers { oci = { source = "oracle/oci", version = "~> 7.0" } }\n  backend "oci" {}\n}\n',
  custom: 'terraform {\n  # Escolha o provider e o backend da sua nuvem aqui.\n}\n',
};

/* ------- router ------- */
const demo = {
  users: ["admin@lab", "revisor@lab"],
  user: "admin@lab",
  async request(method, path, body) {
    await new Promise((r) => setTimeout(r, 120));
    const url = new URL(path, "https://demo.invalid");
    const p = url.pathname.split("/").filter(Boolean).slice(1);
    const fail = (m) => { throw new Error(m); };
    if (p[0] === "investigations") {
      if (p.length === 1) return clone(investigations.slice(0, Number(url.searchParams.get("limit") || 50)));
      const d = details[p[1]] || fail("Investigação não encontrada");
      if (p.length === 2) return clone(d);
      if (p[2] === "timeline") return clone(timelines[p[1]]);
      if (p[2] === "evidence") return clone(evidences[p[1]]);
      if (p[2] === "ask") {
        await new Promise((r) => setTimeout(r, 900));
        const e = evidences[p[1]] || [];
        const q = (body.question || "").toLowerCase();
        if (!e.length) return { answer: "Ainda não há evidência coletada para responder.", cited_evidence: [], inconclusive: true, model: "demo" };
        if (q.includes("tráfego") || q.includes("trafego") || q.includes("campanha")) {
          return { answer: "Não dá para afirmar. A Luma não tem métrica de requisições por segundo deste serviço, então o pico de tráfego não foi confirmado nem descartado.", cited_evidence: [], inconclusive: true, model: "demo" };
        }
        const cite = e.filter((x) => x.statistics).slice(0, 3);
        return { answer: "O pico começou logo depois da mudança registrada. " + cite.map((x) => x.summary).join(" ") + " O que não aparece nas evidências não foi verificado.",
          cited_evidence: cite.map((x) => x.evidence_id), inconclusive: false, model: "demo" };
      }
      if (p[2] === "cancel") { d.summary.state = "cancelled"; d.can_cancel = false; timelines[p[1]].push({ at: iso(Date.now()), kind: "state", title: "cancelled", actor: demo.user }); return clone(d.summary); }
      if (p[2] === "feedback") { const f = { feedback_id: uid(), investigation_id: p[1], author: demo.user, ...body, created_at: iso(Date.now()) }; d.feedback.push(f);
        timelines[p[1]].push({ at: f.created_at, kind: "feedback", title: "Feedback: " + body.verdict, actor: demo.user }); return clone(f); }
    }
    if (p[0] === "actions") {
      if (p.length === 1 && method === "GET") return clone(plans);
      if (p.length === 1) return clone(propose(body, demo.user, Date.now()));
      if (p[1] === "catalog") return clone(CATALOG);
      const plan = plans.find((x) => x.plan_id === p[1]) || fail("Plano não encontrado");
      if (p.length === 2) return clone(plan);
      const at = iso(Date.now());
      if (p[2] === "approve") {
        if (plan.state !== "proposed") fail("O plano não está esperando aprovação");
        if (plan.proposed_by === demo.user) fail("Quem propôs não pode aprovar. Troque para outra pessoa no menu ao lado.");
        Object.assign(plan, { state: "approved", approved_by: demo.user }); plan.events.push({ kind: "approved", actor: demo.user, detail: "hash conferido", at });
      } else if (p[2] === "reject") { plan.state = "rejected"; plan.events.push({ kind: "rejected", actor: demo.user, detail: "rejeitado no console", at }); }
      else if (p[2] === "cancel") { plan.state = "cancelled"; plan.events.push({ kind: "cancelled", actor: demo.user, detail: "cancelado", at }); }
      else if (p[2] === "execute") {
        if (plan.state !== "approved") fail("Só planos aprovados podem ser executados");
        plan.events.push({ kind: "executing", actor: demo.user, detail: "executor simulado", at });
        Object.assign(plan, { state: "succeeded", result: { ok: true, simulated: true, verified: "checagem pós-ação passou" } });
        plan.events.push({ kind: "succeeded", actor: "executor", detail: "verificação ok", at: iso(Date.now() + 1000) });
      }
      return clone(plan);
    }
    if (p[0] === "modes") return clone({ modes: MODES.map(([mode, title, goal]) => ({ mode, title, goal, artifacts: ["a", "b"] })), trail: [] });
    if (p[0] === "services") return clone({ service_id: p[1], next_stage: "instrumentation", done: TRAIL.filter((t) => t[2] === "done").length,
      stages: TRAIL.map(([stage, title, status], i) => ({ stage, order: i + 1, title, done_when: "Critério de pronto da etapa " + title, mode: "discovery", status, note: null, evidence: [], updated_by: null, updated_at: null })) });
    if (p[0] === "sessions") {
      if (p.length === 1 && method === "GET") return clone(sessions);
      if (p.length === 1) return clone(addSession(body.mode, body.title, Date.now()));
      const s = sessions.find((x) => x.session_id === p[1]) || fail("Sessão não encontrada");
      if (p[2] === "artifacts") return clone(artifacts.filter((a) => a.session_id === s.session_id).map((a) => ({ ...a, content: null })));
      const mode = s.mode;
      const made = (GENERATED[mode] || []).map(([kind, name, content]) => addArtifact(s, kind, name,
        mode === "iac" && body.cloud ? CLOUD_TF[body.cloud] : content, "draft", ["Rascunho de exemplo gerado no modo demonstração."], Date.now()));
      return clone(mode === "discovery" ? { service_map: made[0], journey_map: made[0], gaps: [], model_used: false } : made);
    }
    if (p[0] === "artifacts") {
      const a = artifacts.find((x) => x.artifact_id === p[1]) || fail("Artefato não encontrado");
      if (p[2] === "versions") { Object.assign(a, { status: body.approve ? "approved" : "rejected", reviewed_by: demo.user, reviewed_at: iso(Date.now()) }); }
      return clone(a);
    }
    fail("Rota não existe na demonstração");
  },
};
window.LUMA_DEMO = demo;
})();
