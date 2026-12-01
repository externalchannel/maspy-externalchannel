//
// Data sources (monitor/REQUISITOS.md, section 2): boundary_log.jsonl or log_<process>.jsonl
// (one per ExternalChannel), plan_trace.jsonl and run.json. Nothing is uploaded or written.
//
// Security (RNF01): message payloads come from third parties, and in the crossing scenario
// from a deliberate intruder. Every value taken from a log reaches the page through
// textContent or an SVG text node, never through innerHTML.
"use strict";

// ---------------------------------------------------------------------------
// Small DOM helpers (textContent only)
// ---------------------------------------------------------------------------
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = String(text);
  return n;
}
function svg(tag, attrs, text) {
  const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const k in attrs || {}) n.setAttribute(k, attrs[k]);
  if (text !== undefined) n.textContent = String(text);
  return n;
}
function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); }
const $ = (id) => document.getElementById(id);
const short = (v, n = 70) => {
  const s = typeof v === "string" ? v : JSON.stringify(v);
  return s && s.length > n ? s.slice(0, n - 1) + "…" : s;
};
const pretty = (v) => JSON.stringify(v, null, 2);

// ---------------------------------------------------------------------------
// Display names for peers. The boundary log names agents as agent@system; these are only
// friendlier labels for the systems of the incident scenario.
// ---------------------------------------------------------------------------
const SYSTEM_NAMES = { jade: "JADE", jacamo: "JaCaMo", spade: "SPADE" };
const TRANSPORT_PEERS = { xmpp: "SPADE", "fipa-mtp": "JADE" };

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------
let RUN = null;          // the parsed run
let OPEN = new Set();    // expanded crossing ids

// ---------------------------------------------------------------------------
// Loading
// ---------------------------------------------------------------------------
async function loadFiles(fileList) {
  const files = Array.from(fileList);
  const logs = [];
  let planTrace = null, runJson = null;
  for (const f of files) {
    const name = f.name;
    if (name === "boundary_log.jsonl" || /^log_.+\.jsonl$/.test(name)) {
      logs.push({ name, entries: parseJsonl(await f.text(), name) });
    } else if (name === "plan_trace.jsonl") {
      planTrace = parseJsonl(await f.text(), name);
    } else if (name === "run.json") {
      try { runJson = JSON.parse(await f.text()); } catch (e) { runJson = null; }
    }
  }
  if (!logs.length) {
    alert("No boundary log found. Expected boundary_log.jsonl or log_<process>.jsonl.");
    return;
  }
  stopLive();
  RUN = buildRun(logs, planTrace, runJson, files);
  OPEN = new Set();
  render();
}

function parseLine(line, file, n) {
  try {
    const e = JSON.parse(line);
    Object.defineProperty(e, "_src", { value: `${file}:${n}`, enumerable: false });
    return e;
  } catch (err) { return null; /* a malformed line is skipped; it stays in the file */ }
}

function parseJsonl(text, file) {
  const out = [];
  text.split(/\r?\n/).forEach((line, i) => {
    if (!line.trim()) return;
    const e = parseLine(line, file, i + 1);
    if (e) out.push(e);
  });
  return out;
}

// ---------------------------------------------------------------------------
// ---------------------------------------------------------------------------
let LIVE = null;

async function startLive() {
  let status;
  try {
    const r = await fetch("/api/status", { cache: "no-store" });
    if (!r.ok) return;
    status = await r.json();
  } catch (e) { return; }          // opened as a file, or served by something else: replay only
  if (!status.live) return;
  LIVE = { files: new Map(), runJson: null, info: [], timer: null, source: null, folder: status.folder };
  $("live-badge").classList.remove("hidden");
  $("live-waiting").classList.remove("hidden");
  $("f-newest").checked = true;
  setLiveStatus("connecting", status.folder);
  const es = new EventSource("/api/events");
  LIVE.source = es;
  es.onopen = () => setLiveStatus("live", LIVE && LIVE.folder);
  es.onerror = () => setLiveStatus("disconnected", LIVE && LIVE.folder);
  es.addEventListener("reset", (ev) => {
    const d = JSON.parse(ev.data);
    LIVE.files = new Map(); LIVE.runJson = null; LIVE.info = []; LIVE.folder = d.folder;
    OPEN = new Set();
    setLiveStatus("live", d.folder);
    scheduleLiveRender();
  });
  es.addEventListener("line", (ev) => {
    const d = JSON.parse(ev.data);
    const e = parseLine(d.text, d.file, d.n);
    if (!e) return;
    if (!LIVE.files.has(d.file)) LIVE.files.set(d.file, []);
    LIVE.files.get(d.file).push(e);
    scheduleLiveRender();
  });
  es.addEventListener("runjson", (ev) => { LIVE.runJson = JSON.parse(ev.data); scheduleLiveRender(); });
  es.addEventListener("info", (ev) => { LIVE.info = JSON.parse(ev.data); renderQueues(); });
}

function stopLive() {
  if (!LIVE) return;
  if (LIVE.source) LIVE.source.close();
  clearTimeout(LIVE.timer);
  LIVE = null;
  setLiveStatus("replay", "live mode stopped: showing the files you opened");
  $("queues-section").classList.add("hidden");
}

function setLiveStatus(state, folder) {
  const colors = { live: "bg-emerald-400", connecting: "bg-amber-400", disconnected: "bg-rose-500", replay: "bg-slate-400" };
  $("live-dot").className = "inline-block w-2 h-2 rounded-full mr-1 " + (colors[state] || "bg-slate-400");
  $("live-text").textContent = state === "live" ? "LIVE" : state;
  $("live-folder").textContent = folder || "waiting for a run folder";
}

function scheduleLiveRender() {
  if (!LIVE || LIVE.timer) return;
  LIVE.timer = setTimeout(() => {           // at most ~3 redraws a second
    LIVE.timer = null;
    const logs = [];
    let plan = null;
    LIVE.files.forEach((entries, name) => {
      if (name === "plan_trace.jsonl") plan = entries;
      else logs.push({ name, entries });
    });
    if (!logs.length) {
      $("report").classList.add("hidden");
      $("empty").classList.remove("hidden");
      return;
    }
    RUN = buildRun(logs, plan, LIVE.runJson, []);
    render();
    renderQueues();
  }, 300);
}

function renderQueues() {
  const sec = $("queues-section");
  if (!LIVE || !RUN) { sec.classList.add("hidden"); return; }
  sec.classList.remove("hidden");
  const box = $("queues"); clear(box);
  if (!LIVE.info.length) {
    box.appendChild(el("div", "text-xs text-slate-400", "No channel port declared yet."));
    return;
  }
  LIVE.info.forEach((x) => {
    const proc = RUN.processes.find((p) => p.config.port === x.port);
    const c = el("div", "border rounded p-2 " + (x.ok ? "border-slate-200" : "border-slate-200 bg-slate-50"));
    c.appendChild(el("div", "text-sm font-medium", `${proc ? proc.label : "channel"} · :${x.port}`));
    if (!x.ok) {
      c.appendChild(el("div", "text-xs text-slate-500", `not answering (${x.error}): stopped or not up yet`));
    } else {
      const d = x.data || {};
      const m = d.queue_metrics || {};
      c.appendChild(el("div", "text-xs text-slate-600",
        `queue ${d.queue_size}/${d.queue_max} · routes ${(d.routes || []).length} · agents ${(d.connected_agents || []).join(", ") || "none"}`));
      const keys = Object.keys(m);
      if (keys.length) c.appendChild(el("div", "text-[11px] text-slate-400", keys.map((k) => `${k} ${m[k]}`).join(" · ")));
    }
    box.appendChild(c);
  });
}

// ---------------------------------------------------------------------------
// Model
// ---------------------------------------------------------------------------
function buildRun(logs, planTrace, runJson, files) {
  const warnings = [];
  const processes = logs.map((log) => {
    const cfg = log.entries.find((e) => e.direction === "lifecycle" && e.event === "configuration") || {};
    const fromFile = log.name.startsWith("log_") ? log.name.slice(4, -6) : null;
    const id = fromFile || cfg.system || "maspy";
    const label = fromFile || (cfg.system === "maspy" || !cfg.system ? "MASPY" : cfg.system);
    const p = {
      id, label, file: log.name, config: cfg, entries: log.entries,
      routes: log.entries.filter((e) => e.direction === "lifecycle" && e.event === "route"),
      destinations: log.entries.filter((e) => e.direction === "lifecycle" && e.event === "destination"),
      otherLifecycle: log.entries.filter((e) => e.direction === "lifecycle"
        && !["configuration", "route", "destination"].includes(e.event)),
      claims: fromFile && cfg.system && cfg.system !== fromFile ? cfg.system : null,
    };
    return p;
  });
  const portMap = {};
  processes.forEach((p) => { if (p.config.port) portMap[p.config.port] = p.id; });

  // Group events into crossings.
  const crossings = [];
  const deadlines = [];
  processes.forEach((p) => {
    const byId = new Map();
    p.entries.forEach((e) => {
      if (e.direction && e.direction.startsWith("deadline_")) {
        deadlines.push({ p, e });
        return;
      }
      if (!e.crossing) return;
      let c = byId.get(e.crossing);
      if (!c) {
        c = { uid: `${p.id}:${e.crossing}`, p, cid: e.crossing,
              kind: e.crossing.startsWith("I") ? "in" : "out", ev: {}, all: [] };
        byId.set(e.crossing, c);
        crossings.push(c);
      }
      c.all.push(e);
      if (!c.ev[e.direction]) c.ev[e.direction] = e;
    });
  });
  crossings.forEach((c) => { c.ts = c.all[0].ts; });

  // Link a sender's encoded payload to the receiver's raw payload (crossing scenario).
  const sig = (payload) => {
    if (!payload || typeof payload !== "object") return null;
    if (payload.signature) return "s:" + payload.signature;
    if (payload.conversation_id && payload.timestamp) return "c:" + payload.conversation_id + payload.timestamp;
    return null;
  };
  const sentBySig = new Map();
  crossings.filter((c) => c.kind === "out" && c.ev.encoded).forEach((c) => {
    const k = sig(c.ev.encoded.payload);
    if (k) sentBySig.set(k, c);
  });
  crossings.filter((c) => c.kind === "in" && c.ev.raw).forEach((c) => {
    const k = sig(c.ev.raw.payload);
    const s = k && sentBySig.get(k);
    if (s && s.p !== c.p) { c.link = s; s.link = c; }
  });

  // Peers and outcomes.
  crossings.forEach((c) => {
    if (c.kind === "in") {
      const claimed = (c.ev.inbound && c.ev.inbound.sender)
        || (c.ev.raw && c.ev.raw.payload && c.ev.raw.payload.sender)
        || senderFromDetail(c.ev.discard && c.ev.discard.detail)
        || (c.ev.response && c.ev.response.body && c.ev.response.body.sender) || null;
      c.claimed = claimed;
      c.peer = c.link ? c.link.p.id : peerOfAgent(claimed, processes);
      const status = c.ev.response ? c.ev.response.status : null;
      if (c.ev.discard) c.outcome = { cls: "bad", text: "refused: " + c.ev.discard.reason };
      else if (status && status >= 400) c.outcome = { cls: "bad", text: `refused: HTTP ${status}` };
      else if (c.ev.delivery) c.outcome = { cls: "ok", text: "delivered to " + c.ev.delivery.agent };
      else c.outcome = { cls: "warn", text: status ? `accepted (HTTP ${status}), no delivery logged` : "no outcome logged" };
      c.provenance = c.ev.inbound ? c.ev.inbound.provenance : null;
    } else {
      const o = c.ev.outbound || {};
      c.peer = peerOfDestination(o, c.ev.encoded, p0(processes, o.destination, c.p), portMap);
      const send = c.ev.send, reply = c.ev.reply;
      if (reply && reply.status >= 400) {
        const why = reply.body && reply.body.reason ? ": " + reply.body.reason : "";
        c.outcome = { cls: "bad", text: `rejected by receiver (HTTP ${reply.status}${why})` };
      } else if (send && /fail|error|refused|timeout/i.test(send.outcome + " " + (send.detail || ""))) {
        c.outcome = { cls: "bad", text: `failed: ${send.detail || send.outcome}` };
      } else if (send) {
        c.outcome = { cls: "ok", text: send.outcome };
      } else if (c.ev.discard) {
        c.outcome = { cls: "bad", text: "discarded: " + c.ev.discard.reason };
      } else c.outcome = { cls: "warn", text: "no outcome logged" };
    }
  });

  // Plan fired by each delivery (incident scenario, plan_trace.jsonl).
  const plans = (planTrace || []).filter((x) => x.kind === "plan");
  const llm = (planTrace || []).filter((x) => x.kind === "llm");
  if (plans.length) {
    const used = new Set();
    crossings.filter((c) => c.ev.delivery).sort((a, b) => a.ts < b.ts ? -1 : 1).forEach((c) => {
      const d = c.ev.delivery;
      const vals = JSON.stringify(d.values);
      const i = plans.findIndex((pl, idx) => !used.has(idx) && pl.ts >= d.ts && pl.name === d.name
        && pl.agent === d.agent && JSON.stringify(pl.values) === vals);
      if (i >= 0) { used.add(i); c.plan = plans[i]; }
    });
  }

  const tsAll = crossings.map((c) => c.ts).concat(deadlines.map((d) => d.e.ts)).sort();
  if (processes.length > 1 && !crossings.some((c) => c.link))
    warnings.push("Several processes loaded, but no message could be linked between them.");
  return { processes, crossings, deadlines, plans, llm, runJson, files,
           t0: tsAll.length ? Date.parse(tsAll[0]) : 0, warnings };
}

function p0(processes, dest, p) {
  return p.destinations.find((d) => d.destination === dest) || null;
}
function senderFromDetail(detail) {
  const m = /sender=([^\s]+)/.exec(detail || "");
  return m ? m[1] : null;
}
function peerOfAgent(agentId, processes) {
  if (!agentId || agentId === "(none)") return "No sender";
  if (agentId === "operator") return "Operator";
  const at = agentId.indexOf("@");
  if (at < 0) return agentId;
  const sys = agentId.slice(at + 1);
  if (SYSTEM_NAMES[sys]) return SYSTEM_NAMES[sys];
  const proc = processes.find((p) => p.id === sys);
  return proc ? proc.id : sys;
}
function peerOfDestination(outbound, encoded, destCfg, portMap) {
  const url = outbound.url || (encoded && encoded.url) || "";
  const m = /^[a-z+]+:\/\/(?:[^@/]+@)?([^:/]+)(?::(\d+))?/i.exec(url);
  if (m && m[2] && portMap[m[2]] && /^(127\.0\.0\.1|localhost)$/.test(m[1])) return portMap[m[2]];
  if (destCfg && destCfg.receiver && destCfg.receiver.includes("@")) {
    const sys = destCfg.receiver.split("@")[1];
    if (SYSTEM_NAMES[sys]) return SYSTEM_NAMES[sys];
  }
  const transport = encoded && encoded.transport;
  if (transport && TRANSPORT_PEERS[transport]) return TRANSPORT_PEERS[transport];
  if (outbound.profile === "jacamo-rest") return "JaCaMo";
  return m ? m[1] : (outbound.destination || "?");
}

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------
const fmtTime = (iso) => {
  const d = new Date(iso);
  const pad = (n, w = 2) => String(n).padStart(w, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`;
};
const rel = (iso) => ((Date.parse(iso) - RUN.t0) / 1000).toFixed(3);

function render() {
  $("empty").classList.add("hidden");
  $("report").classList.remove("hidden");
  renderHeader();
  renderCards();
  renderTopology();
  renderAgents();
  renderChannels();
  renderFilters();
  renderTimeline();
  renderGemini();
}

function renderHeader() {
  const r = RUN.runJson;
  const scen = RUN.processes.length > 1 ? "Crossing scenario (MASPY ↔ MASPY)"
    : RUN.plans.length || RUN.llm.length ? "Incident scenario (MASPY ↔ JaCaMo, SPADE, JADE)" : "Run";
  $("run-title").textContent = scen;
  const meta = $("run-meta"); clear(meta);
  const add = (k, v) => { if (v) meta.appendChild(el("span", "", `${k}: ${v}`)); };
  if (r) {
    add("started", r.started_local);
    add("attempt", r.attempt);
    add("channel sha256", r.channel_sha256 ? r.channel_sha256.slice(0, 12) + "…" : null);
    add("JaCaMo address", r.jacamo_ip);
    add("Python", r.python && String(r.python).split(" ")[0]);
  } else if (RUN.t0) {
    add("first event", new Date(RUN.t0).toLocaleString());
  }
  const files = $("files"); clear(files);
  files.textContent = "Files: " + RUN.processes.map((p) => `${p.file} (${p.entries.length} events)`)
    .concat(RUN.plans.length || RUN.llm.length ? [`plan_trace.jsonl (${RUN.plans.length} plans, ${RUN.llm.length} model calls)`] : [])
    .concat(RUN.runJson ? ["run.json"] : []).join(" · ");
  const w = $("warnings"); clear(w);
  RUN.warnings.forEach((t) => w.appendChild(el("div", "text-xs text-amber-700 bg-amber-50 rounded px-2 py-1", t)));
  RUN.processes.filter((p) => p.claims).forEach((p) => w.appendChild(el("div",
    "text-xs text-rose-700 bg-rose-50 rounded px-2 py-1",
    `Process "${p.id}" declares itself as system "${p.claims}" in its channel configuration.`)));
}

function card(label, value, sub, tone) {
  const c = el("div", "bg-white rounded-lg shadow-sm p-3");
  c.appendChild(el("div", "text-xs text-slate-500", label));
  c.appendChild(el("div", `text-2xl font-semibold ${tone || ""}`, value));
  if (sub) c.appendChild(el("div", "text-xs text-slate-400", sub));
  return c;
}

function agentsOf() {
  const map = new Map();
  const get = (p, a) => {
    const k = p.id + "/" + a;
    if (!map.has(k)) map.set(k, { p, name: a, received: 0, sent: 0, plans: 0 });
    return map.get(k);
  };
  RUN.crossings.forEach((c) => {
    if (c.ev.delivery) get(c.p, c.ev.delivery.agent).received++;
    if (c.kind === "out" && c.ev.outbound && c.ev.outbound.sender) get(c.p, c.ev.outbound.sender).sent++;
  });
  RUN.plans.forEach((pl) => {
    const p = RUN.processes[0];
    if (pl.agent) get(p, pl.agent).plans++;
  });
  return Array.from(map.values());
}

function renderCards() {
  const cs = RUN.crossings;
  const ins = cs.filter((c) => c.kind === "in"), outs = cs.filter((c) => c.kind === "out");
  // "No sender" is not a platform: anonymous requests have no identity to count.
  const peers = new Set(cs.map((c) => c.peer)
    .filter((x) => x !== "No sender" && !RUN.processes.some((p) => p.id === x)));
  const box = $("cards"); clear(box);
  box.appendChild(card("MASPY processes", RUN.processes.length, RUN.processes.map((p) => p.label).join(", ")));
  box.appendChild(card("MASPY agents", agentsOf().length, "seen at the boundary"));
  const anon = ins.filter((c) => c.peer === "No sender").length;
  box.appendChild(card("External peers", peers.size,
    [Array.from(peers).join(", "), anon ? `+ ${anon} requests with no sender` : ""].filter(Boolean).join(" · ")));
  box.appendChild(card("Inbound", ins.length, `${ins.filter((c) => c.ev.delivery).length} delivered`));
  box.appendChild(card("Refused inbound", ins.filter((c) => c.outcome.cls === "bad").length,
    "never reached an agent", ins.some((c) => c.outcome.cls === "bad") ? "text-rose-600" : ""));
  box.appendChild(card("Outbound", outs.length, `${outs.filter((c) => c.outcome.cls === "bad").length} failed or rejected`));
  box.appendChild(card("Deadlines expired", RUN.deadlines.filter((d) => d.e.direction === "deadline_expired").length,
    `${RUN.deadlines.length} deadline events`, RUN.deadlines.length ? "text-amber-600" : ""));
}

// --- Topology --------------------------------------------------------------
function renderTopology() {
  const s = $("topology"); clear(s);
  const W = 760, H = 460, cx = W / 2, cy = H / 2;
  const procIds = RUN.processes.map((p) => p.id);
  const edges = new Map();
  const edge = (a, b) => {
    const k = a + "→" + b;
    if (!edges.has(k)) edges.set(k, { a, b, sent: 0, failed: 0, delivered: 0, refused: 0, other: 0, dashed: false, note: "" });
    return edges.get(k);
  };
  RUN.crossings.forEach((c) => {
    if (c.kind === "out") {
      const e = edge(c.p.id, c.peer);
      e.sent++; if (c.outcome.cls === "bad") e.failed++;
    } else {
      const e = edge(c.peer, c.p.id);
      if (c.ev.delivery) e.delivered++;
      else if (c.outcome.cls === "bad") e.refused++;
      else e.other++;
    }
  });
  if (RUN.llm.length) {
    const e = edge(RUN.processes[0].id, "Gemini");
    e.dashed = true; e.note = `${RUN.llm.length} calls, direct HTTPS`;
  }
  const nodes = Array.from(new Set(Array.from(edges.values()).flatMap((e) => [e.a, e.b]).concat(procIds)));
  const pos = {};
  if (procIds.length === 1) {
    pos[procIds[0]] = [cx, cy];
    const others = nodes.filter((n) => n !== procIds[0]);
    others.forEach((n, i) => {
      const ang = -Math.PI / 2 + (2 * Math.PI * i) / others.length;
      pos[n] = [cx + 300 * Math.cos(ang), cy + 175 * Math.sin(ang)];
    });
  } else {
    nodes.forEach((n, i) => {
      const ang = Math.PI + (2 * Math.PI * i) / nodes.length;
      pos[n] = [cx + 270 * Math.cos(ang), cy + 160 * Math.sin(ang)];
    });
  }
  const defs = svg("defs");
  [["arrow", "#64748b"], ["arrow-bad", "#e11d48"]].forEach(([id, color]) => {
    const m = svg("marker", { id, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" });
    m.appendChild(svg("path", { d: "M0,0 L10,5 L0,10 z", fill: color }));
    defs.appendChild(m);
  });
  s.appendChild(defs);

  const NODE_W = 128, NODE_H = 44;
  edges.forEach((e) => {
    const [x1, y1] = pos[e.a], [x2, y2] = pos[e.b];
    const dx = x2 - x1, dy = y2 - y1, len = Math.hypot(dx, dy) || 1;
    const nx = -dy / len, ny = dx / len, off = 22;
    // shorten to the node borders
    const trim = (t) => Math.min(1, t);
    const k1 = trim((NODE_W / 2 + 6) / Math.max(Math.abs(dx) * 1, 1)), k2 = trim((NODE_H / 2 + 6) / Math.max(Math.abs(dy), 1));
    const k = Math.min(k1, k2, 0.4);
    const sx = x1 + dx * k + nx * off * 0.5, sy = y1 + dy * k + ny * off * 0.5;
    const ex = x2 - dx * k + nx * off * 0.5, ey = y2 - dy * k + ny * off * 0.5;
    const mx = (sx + ex) / 2 + nx * off, my = (sy + ey) / 2 + ny * off;
    const bad = e.refused > 0 || e.failed > 0;
    s.appendChild(svg("path", {
      d: `M${sx},${sy} Q${mx},${my} ${ex},${ey}`, fill: "none",
      stroke: bad ? "#e11d48" : "#94a3b8", "stroke-width": 1.6,
      "stroke-dasharray": e.dashed ? "5 4" : "none", "marker-end": `url(#${bad ? "arrow-bad" : "arrow"})`,
    }));
    const parts = [];
    const bothLoaded = procIds.includes(e.a) && procIds.includes(e.b);
    if (e.sent) parts.push(`${e.sent} sent`);
    if (bothLoaded) {
      // Both ends are loaded: the receiver's log says what arrived; the rest never did.
      const notReceived = e.sent - e.delivered - e.refused - e.other;
      if (notReceived > 0) parts.push(`${notReceived} not received`);
    } else if (e.failed) parts.push(`${e.failed} failed`);
    if (e.delivered) parts.push(`${e.delivered} delivered`);
    if (e.refused) parts.push(`${e.refused} refused`);
    if (e.other) parts.push(`${e.other} no outcome`);
    if (e.note) parts.push(e.note);
    const lx = (sx + ex) / 2 + nx * (off * 0.5 + 4), ly = (sy + ey) / 2 + ny * (off * 0.5 + 4);
    const t = svg("text", { x: lx, y: ly, "text-anchor": "middle", class: "edge-label",
      fill: bad ? "#be123c" : "#475569" }, parts.join(" · "));
    const bg = svg("rect", { fill: "white", opacity: 0.85, rx: 3 });
    s.appendChild(bg); s.appendChild(t);
    try { const b = t.getBBox(); bg.setAttribute("x", b.x - 3); bg.setAttribute("y", b.y - 1);
      bg.setAttribute("width", b.width + 6); bg.setAttribute("height", b.height + 2); } catch (err) { /* hidden */ }
  });
  nodes.forEach((n) => {
    const [x, y] = pos[n];
    const proc = RUN.processes.find((p) => p.id === n);
    const fill = proc ? (proc.claims ? "#fecdd3" : "#e0e7ff") : n === "No sender" ? "#ffe4e6" : "#f1f5f9";
    const stroke = proc ? (proc.claims ? "#e11d48" : "#6366f1") : n === "No sender" ? "#e11d48" : "#94a3b8";
    s.appendChild(svg("rect", { x: x - NODE_W / 2, y: y - NODE_H / 2, width: NODE_W, height: NODE_H, rx: 8, fill, stroke, "stroke-width": 1.5 }));
    s.appendChild(svg("text", { x, y: y - 3, "text-anchor": "middle", class: "node-label", fill: "#1e293b" }, proc ? proc.label : n));
    const sub = proc ? (proc.claims ? `claims "${proc.claims}" · :${proc.config.port}` : `MASPY · :${proc.config.port || "?"}`)
      : n === "Gemini" ? "language model" : n === "No sender" ? "anonymous requests" : "external peer";
    s.appendChild(svg("text", { x, y: y + 12, "text-anchor": "middle", class: "node-sub", fill: "#64748b" }, sub));
  });
}

// --- Agents ----------------------------------------------------------------
function table(headers, rows) {
  const t = el("table", "w-full text-sm");
  const th = el("thead", "text-left text-xs text-slate-500 border-b");
  const tr = el("tr");
  headers.forEach((h) => tr.appendChild(el("th", "py-1 pr-3 font-medium", h)));
  th.appendChild(tr); t.appendChild(th);
  const tb = el("tbody");
  rows.forEach((r) => {
    const row = el("tr", "border-b border-slate-100 align-top");
    r.forEach((v) => {
      const td = el("td", "py-1 pr-3");
      if (v instanceof Node) td.appendChild(v); else td.textContent = v === null || v === undefined ? "" : String(v);
      row.appendChild(td);
    });
    tb.appendChild(row);
  });
  t.appendChild(tb);
  return t;
}

function renderAgents() {
  const box = $("agents"); clear(box);
  const list = agentsOf().sort((a, b) => (a.p.id + a.name).localeCompare(b.p.id + b.name));
  // Few agents: the panel goes under the topology at full width instead of leaving a tall
  // empty column beside it.
  const compact = list.length <= 3;
  $("topology-panel").className = "bg-white rounded-lg shadow-sm p-4 " + (compact ? "lg:col-span-5" : "lg:col-span-3");
  $("agents-panel").className = "bg-white rounded-lg shadow-sm p-4 self-start " + (compact ? "lg:col-span-5" : "lg:col-span-2");
  const rows = list.map((a) => [a.name, a.p.label, a.received, a.sent].concat(RUN.plans.length ? [a.plans] : []));
  box.appendChild(table(["Agent", "Process", "Received", "Sent"].concat(RUN.plans.length ? ["Plans started"] : []), rows));
}

// --- Channels --------------------------------------------------------------
function renderChannels() {
  const box = $("channels"); clear(box);
  RUN.processes.forEach((p) => {
    const sec = el("div", "border border-slate-200 rounded p-3");
    const c = p.config;
    sec.appendChild(el("div", "font-medium", `${p.label}${p.claims ? ` (declares system "${p.claims}")` : ""}`));
    sec.appendChild(el("div", "text-xs text-slate-500",
      `channel "${c.channel || "?"}" · port ${c.port || "?"} · transport ${c.transport || "?"} · profiles ${(c.profiles || []).join(", ")} · queue max ${c.queue_max || "?"}`));
    const grid = el("div", "grid md:grid-cols-2 gap-4 mt-2");
    const left = el("div");
    left.appendChild(el("div", "text-xs font-semibold text-slate-600 mb-1", `Inbound routes (${p.routes.length})`));
    left.appendChild(table(["Route", "Becomes", "Target agent", "Verified only"],
      p.routes.map((r) => [r.route, `${r.structure} ${r.name}`, r.target || "", r.verified_only ? "yes" : "no"])));
    const right = el("div");
    right.appendChild(el("div", "text-xs font-semibold text-slate-600 mb-1", `Outbound destinations (${p.destinations.length})`));
    right.appendChild(table(["Destination", "URL", "Profile", "Deadline"],
      p.destinations.map((d) => [d.destination, d.url, d.profile, d.deadline_s ? d.deadline_s + " s" : "—"])));
    grid.appendChild(left); grid.appendChild(right);
    sec.appendChild(grid);
    if (p.otherLifecycle.length) {
      sec.appendChild(el("div", "text-xs text-slate-500 mt-2",
        "Other lifecycle events: " + p.otherLifecycle.map((e) => e.event).join(", ")));
    }
    box.appendChild(sec);
  });
}

// --- Timeline --------------------------------------------------------------
function renderFilters() {
  // Keep what the viewer selected: in live mode the page redraws several times a second.
  const fp = $("f-proc"), keepProc = fp.value; clear(fp);
  fp.appendChild(new Option("All processes", ""));
  RUN.processes.forEach((p) => fp.appendChild(new Option(p.label, p.id)));
  fp.classList.toggle("hidden", RUN.processes.length < 2);
  if (RUN.processes.some((p) => p.id === keepProc)) fp.value = keepProc;
  const fe = $("f-peer"), keepPeer = fe.value; clear(fe);
  fe.appendChild(new Option("All peers", ""));
  const peers = Array.from(new Set(RUN.crossings.map((c) => c.peer))).sort();
  peers.forEach((x) => fe.appendChild(new Option(x, x)));
  if (peers.includes(keepPeer)) fe.value = keepPeer;
}

function rowsToShow() {
  const kind = $("f-kind").value, proc = $("f-proc").value, peer = $("f-peer").value;
  const q = $("f-text").value.trim().toLowerCase();
  let items = RUN.crossings.map((c) => ({ type: "c", ts: c.ts, c }))
    .concat(RUN.deadlines.map((d) => ({ type: "d", ts: d.e.ts, d })));
  items = items.filter((it) => {
    if (it.type === "d") {
      if (kind === "in") return false;
      if (proc && it.d.p.id !== proc) return false;
      if (q && !JSON.stringify(it.d.e).toLowerCase().includes(q)) return false;
      return !peer;
    }
    const c = it.c;
    if (kind === "in" && c.kind !== "in") return false;
    if (kind === "out" && c.kind !== "out") return false;
    if (kind === "problem" && c.outcome.cls === "ok") return false;
    if (proc && c.p.id !== proc) return false;
    if (peer && c.peer !== peer) return false;
    if (q && !JSON.stringify(c.all).toLowerCase().includes(q)) return false;
    return true;
  });
  items.sort((a, b) => (a.ts < b.ts ? -1 : a.ts > b.ts ? 1 : 0));
  return $("f-newest").checked ? items.reverse() : items;
}

function summaryOf(c) {
  const e = c.kind === "in" ? c.ev.inbound : c.ev.outbound;
  if (e) {
    // The plain profile carries no FIPA act: show the profile instead of "null".
    const act = c.kind === "in" ? (e.performative || e.profile) : `${e.act}→${e.performative || e.profile}`;
    return `${act} · ${e.structure} ${e.name}(${short(e.values, 60)})`;
  }
  if (c.ev.raw) return "raw: " + short(c.ev.raw.payload, 80);
  return c.all.map((x) => x.direction).join(", ");
}

const BADGE = { ok: "bg-emerald-50 text-emerald-700", bad: "bg-rose-50 text-rose-700", warn: "bg-amber-50 text-amber-700" };

function renderTimeline() {
  const tb = $("timeline"); clear(tb);
  $("th-plan").classList.toggle("hidden", !RUN.plans.length);
  const items = rowsToShow();
  $("count").textContent = `${items.length} of ${RUN.crossings.length + RUN.deadlines.length} rows`;
  const frag = document.createDocumentFragment();
  items.forEach((it) => {
    if (it.type === "d") {
      const e = it.d.e;
      const tr = el("tr", "border-b border-slate-100 bg-amber-50/50");
      [fmtTime(e.ts), rel(e.ts), it.d.p.label, "⏱", e.destination || "", `${e.direction.replace("deadline_", "deadline ")} · key ${e.key || "-"}`]
        .forEach((v) => tr.appendChild(el("td", "py-1 pr-2 text-xs", v)));
      const td = el("td", "py-1"); td.appendChild(el("span", "text-xs px-2 py-0.5 rounded " + BADGE.warn, e.reason || e.direction));
      tr.appendChild(td);
      if (RUN.plans.length) tr.appendChild(el("td"));
      frag.appendChild(tr);
      return;
    }
    const c = it.c;
    const tr = el("tr", "border-b border-slate-100 hover:bg-slate-50 cursor-pointer");
    tr.id = "row-" + c.uid;
    tr.appendChild(el("td", "py-1 pr-2 font-mono text-xs whitespace-nowrap", fmtTime(c.ts)));
    tr.appendChild(el("td", "pr-2 font-mono text-xs text-slate-400", rel(c.ts)));
    tr.appendChild(el("td", "pr-2 text-xs", c.p.label));
    tr.appendChild(el("td", "pr-2 text-xs font-semibold whitespace-nowrap " + (c.kind === "in" ? "text-sky-700" : "text-violet-700"),
      c.kind === "in" ? "IN ←" : "OUT →"));
    const peerTd = el("td", "pr-2 text-xs", c.peer);
    if (c.kind === "in" && c.link && c.claimed && peerOfAgent(c.claimed, RUN.processes) !== c.peer) {
      peerTd.appendChild(el("div", "text-rose-600", `claims ${c.claimed}`));
    }
    tr.appendChild(peerTd);
    tr.appendChild(el("td", "pr-2 text-xs", summaryOf(c)));
    const td = el("td", "py-1");
    td.appendChild(el("span", "text-xs px-2 py-0.5 rounded whitespace-nowrap " + BADGE[c.outcome.cls], c.outcome.text));
    if (c.provenance) td.appendChild(el("span", "ml-1 text-[10px] text-slate-500", c.provenance));
    tr.appendChild(td);
    if (RUN.plans.length) tr.appendChild(el("td", "py-1 pl-2 text-xs font-mono text-indigo-700", c.plan ? c.plan.plan : ""));
    tr.addEventListener("click", () => { OPEN.has(c.uid) ? OPEN.delete(c.uid) : OPEN.add(c.uid); renderTimeline(); });
    frag.appendChild(tr);
    if (OPEN.has(c.uid)) frag.appendChild(detailRow(c));
  });
  tb.appendChild(frag);
}

function stage(n, title, body, tone) {
  const box = el("div", "border rounded p-2 " + (tone === "bad" ? "border-rose-200 bg-rose-50/40" : "border-slate-200 bg-white"));
  box.appendChild(el("div", "text-xs font-semibold text-slate-600", `[${n}] ${title}`));
  if (body instanceof Node) box.appendChild(body);
  else if (body !== undefined && body !== null) box.appendChild(el("pre", "text-xs mt-1 text-slate-700", body));
  else box.appendChild(el("div", "text-xs text-slate-400 mt-1", "not logged"));
  return box;
}
function kv(obj, keys) {
  const pick = {};
  keys.forEach((k) => { if (obj && obj[k] !== undefined) pick[k] = obj[k]; });
  return pretty(pick);
}

function detailRow(c) {
  const tr = el("tr");
  const td = el("td", "p-3 bg-slate-50"); td.colSpan = RUN.plans.length ? 8 : 7;
  const grid = el("div", "grid md:grid-cols-2 xl:grid-cols-4 gap-2");
  const ev = c.ev;
  if (c.kind === "in") {
    grid.appendChild(stage(1, "Arrived from the network (raw payload)", ev.raw ? pretty(ev.raw.payload) : null));
    if (ev.discard) grid.appendChild(stage(2, "Refused at the boundary: never entered MASPY",
      kv(ev.discard, ["reason", "detail", "where"]), "bad"));
    else grid.appendChild(stage(2, "Admitted: MASPY structure built by the route",
      kv(ev.inbound, ["route", "sender", "provenance", "profile", "performative", "structure", "name", "values", "key"])));
    grid.appendChild(stage(3, "HTTP response to the sender", ev.response ? kv(ev.response, ["status", "body"]) : null,
      ev.response && ev.response.status >= 400 ? "bad" : ""));
    const s4 = ev.delivery ? kv(ev.delivery, ["agent", "name", "values", "priority", "latency_ms"])
      + (c.plan ? `\n\nplan started: ${c.plan.plan}  (${fmtTime(c.plan.ts)}, plan_trace)` : "") : null;
    if (!s4 && c.outcome.cls === "bad") grid.appendChild(stage(4, "Delivered to the agent",
      el("div", "text-xs text-rose-700 mt-1", "Not delivered: the message was refused, so no agent received it."), "bad"));
    else grid.appendChild(stage(4, "Delivered to the agent", s4));
  } else {
    grid.appendChild(stage(1, "The agent sent (MASPY side)",
      kv(ev.outbound, ["sender", "destination", "act", "performative", "structure", "name", "values", "key"])));
    grid.appendChild(stage(2, "Encoded and put on the wire",
      ev.encoded ? `${ev.encoded.transport} · ${ev.encoded.profile}\n${ev.encoded.url}\n\n${pretty(ev.encoded.payload)}` : null));
    grid.appendChild(stage(3, "The receiver replied", ev.reply ? kv(ev.reply, ["status", "body"]) : null,
      ev.reply && ev.reply.status >= 400 ? "bad" : ""));
    grid.appendChild(stage(4, "Outcome", ev.send ? kv(ev.send, ["outcome", "detail", "url"]) : null,
      c.outcome.cls === "bad" ? "bad" : ""));
  }
  td.appendChild(grid);
  const foot = el("div", "flex flex-wrap items-center gap-3 mt-2 text-xs");
  if (c.link) {
    const b = el("button", "text-indigo-700 underline",
      c.kind === "in" ? `Sent by ${c.link.p.label} as ${c.link.cid} →` : `Received by ${c.link.p.label} as ${c.link.cid} →`);
    b.addEventListener("click", (ev2) => {
      ev2.stopPropagation(); OPEN.add(c.link.uid);
      $("f-kind").value = "all"; $("f-proc").value = ""; $("f-peer").value = ""; $("f-text").value = "";
      renderTimeline();
      const row = document.getElementById("row-" + c.link.uid);
      if (row) { row.scrollIntoView({ block: "center" }); row.classList.add("ring-2", "ring-indigo-400"); }
    });
    foot.appendChild(b);
  }
  foot.appendChild(el("span", "text-slate-400", `${c.p.file} · crossing ${c.cid}`));
  const raw = el("details", "w-full");
  raw.appendChild(el("summary", "cursor-pointer text-slate-500", `Raw log lines (${c.all.length})`));
  raw.appendChild(el("pre", "text-[11px] mt-1 bg-white border rounded p-2",
    c.all.map((x) => `${x._src}\n${pretty(x)}`).join("\n\n")));
  foot.appendChild(raw);
  td.appendChild(foot);
  tr.appendChild(td);
  return tr;
}

// --- Gemini ----------------------------------------------------------------
function renderGemini() {
  const sec = $("gemini-section");
  sec.classList.toggle("hidden", !RUN.llm.length);
  if (!RUN.llm.length) return;
  const box = $("gemini"); clear(box);
  box.appendChild(table(["Time", "Text", "Incident", "Urgency", "Model", "Tries", "Latency"],
    RUN.llm.map((x) => [fmtTime(x.ts), short(x.text, 60), x.ok ? (x.is_incident ? "yes" : "no") : "failed",
      x.urgency || "", x.model || "", (x.tries || []).map((t) => `${t.outcome} (${t.s} s)`).join(", ") || x.attempts,
      x.latency_ms ? (x.latency_ms / 1000).toFixed(1) + " s" : ""])));
}

// ---------------------------------------------------------------------------
// Wiring
// ---------------------------------------------------------------------------
$("pick-folder").addEventListener("change", (e) => loadFiles(e.target.files));
$("pick-files").addEventListener("change", (e) => loadFiles(e.target.files));
["f-kind", "f-proc", "f-peer", "f-newest"].forEach((id) => $(id).addEventListener("change", renderTimeline));
startLive();
$("f-text").addEventListener("input", renderTimeline);
document.addEventListener("dragover", (e) => e.preventDefault());
document.addEventListener("drop", (e) => { e.preventDefault(); if (e.dataTransfer.files.length) loadFiles(e.dataTransfer.files); });
