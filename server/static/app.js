// Live dashboard: initial state from the REST API, then updates pushed over a WebSocket.
const state = { nodes: new Map(), series: new Map(), alerts: [], selected: null };
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const ago = (iso) => {
  if (!iso) return "never";
  const s = Math.max(0, (Date.now() - new Date(iso)) / 1000);
  return s < 60 ? `${Math.round(s)} s ago` : s < 3600 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`;
};
const time = (iso) => (iso ? new Date(iso).toLocaleTimeString() : "");

async function api(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

function renderNodes() {
  const nodes = [...state.nodes.values()];
  const activeByNode = new Set(state.alerts.filter((a) => a.active).map((a) => a.node_id));
  $("k-online").textContent = `${nodes.filter((n) => n.online).length}/${nodes.length}`;
  $("k-alerts").textContent = state.alerts.filter((a) => a.active).length;
  $("nodes").innerHTML = nodes.length ? nodes.map((n) => {
    const last = (state.series.get(n.id) || []).at(-1);
    return `<div class="node ${state.selected === n.id ? "sel" : ""} ${activeByNode.has(n.id) ? "alarm" : ""}" data-id="${esc(n.id)}">
      <div class="top"><span class="name"><i class="dot ${n.online ? "on" : ""}"></i>${esc(n.id)}</span>
        <span class="meta">${n.rssi != null ? n.rssi + " dBm" : ""}</span></div>
      <div class="vals"><div><b>${last ? last.temp_c.toFixed(1) : "–"}</b><span>°C</span></div>
        <div><b>${last ? last.rh_pct.toFixed(0) : "–"}</b><span>%RH</span></div></div>
      <div class="meta">${n.online ? "online" : "offline"} · last data ${ago(n.last_seen)}${n.firmware ? " · fw " + esc(n.firmware) : ""}</div>
    </div>`;
  }).join("") : `<p class="meta">No nodes yet. Start a device or the simulator.</p>`;
  document.querySelectorAll(".node").forEach((el) => (el.onclick = () => select(el.dataset.id)));
}

function renderAlerts() {
  $("alerts").innerHTML = state.alerts.slice(0, 50).map((a) => `<tr>
    <td><span class="badge ${a.active ? "act" : "clr"}">${a.active ? "ACTIVE" : "cleared"}</span></td>
    <td>${esc(a.node_id)}</td><td>${esc(a.kind)}</td><td>${esc(a.message)}</td>
    <td>${time(a.started_at)}</td><td>${time(a.cleared_at)}</td></tr>`).join("") ||
    `<tr><td colspan="6" class="meta">No alerts.</td></tr>`;
}

function chart(svg, points, key, limits) {
  const W = 600, H = 180, L = 38, R = 8, T = 10, B = 22;
  if (!points.length) { svg.innerHTML = `<text class="lbl" x="${W / 2}" y="${H / 2}" text-anchor="middle">no data</text>`; return; }
  const xs = points.map((p) => new Date(p.ts).getTime()), ys = points.map((p) => p[key]);
  const lims = limits.filter((v) => v != null);
  let lo = Math.min(...ys, ...lims), hi = Math.max(...ys, ...lims);
  if (hi - lo < 1) { hi += 0.5; lo -= 0.5; }
  const pad = (hi - lo) * 0.1; lo -= pad; hi += pad;
  const x0 = Math.min(...xs), x1 = Math.max(...xs, x0 + 1);
  const X = (t) => L + ((t - x0) / (x1 - x0)) * (W - L - R), Y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  let g = "";
  for (let i = 0; i <= 4; i++) {
    const v = lo + ((hi - lo) * i) / 4, y = Y(v);
    g += `<line class="grid" x1="${L}" x2="${W - R}" y1="${y}" y2="${y}"/><text class="lbl" x="${L - 4}" y="${y + 4}" text-anchor="end">${v.toFixed(1)}</text>`;
  }
  lims.forEach((v) => (g += `<line class="limit" x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}"/>`));
  g += `<text class="lbl" x="${L}" y="${H - 6}">${new Date(x0).toLocaleTimeString()}</text>
        <text class="lbl" x="${W - R}" y="${H - 6}" text-anchor="end">${new Date(x1).toLocaleTimeString()}</text>`;
  g += `<polyline class="line" points="${points.map((p, i) => `${X(xs[i]).toFixed(1)},${Y(ys[i]).toFixed(1)}`).join(" ")}"/>`;
  svg.innerHTML = g;
}

function renderDetail() {
  const n = state.nodes.get(state.selected);
  $("detail").hidden = !n;
  if (!n) return;
  $("d-title").textContent = n.id;
  const pts = state.series.get(n.id) || [];
  chart($("c-temp"), pts, "temp_c", [n.limits.temp_high, n.limits.temp_low]);
  chart($("c-rh"), pts, "rh_pct", [n.limits.rh_high]);
}

async function select(id) {
  state.selected = id;
  const n = state.nodes.get(id);
  const f = $("limits");
  f.temp_high.value = n.limits.temp_high; f.temp_low.value = n.limits.temp_low; f.rh_high.value = n.limits.rh_high;
  const [site, name] = id.split("/");
  state.series.set(id, await api(`/api/nodes/${site}/${name}/readings?minutes=30`));
  renderNodes(); renderDetail();
}

$("limits").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target, [site, name] = state.selected.split("/");
  try {
    const n = await api(`/api/nodes/${site}/${name}/limits`, { method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ temp_high: +f.temp_high.value, temp_low: +f.temp_low.value, rh_high: +f.rh_high.value }) });
    state.nodes.set(n.id, n); $("l-msg").textContent = " saved"; renderDetail();
  } catch (err) { $("l-msg").textContent = " " + err.message; }
};

function onEvent(e) {
  if (e.type === "node") state.nodes.set(e.node.id, e.node);
  if (e.type === "reading") {
    const s = state.series.get(e.reading.node_id) || [];
    s.push(e.reading);
    const cutoff = Date.now() - 30 * 60 * 1000;
    state.series.set(e.reading.node_id, s.filter((p) => new Date(p.ts) >= cutoff));
  }
  if (e.type === "alert") {
    const i = state.alerts.findIndex((a) => a.id === e.alert.id);
    if (i >= 0) state.alerts[i] = e.alert; else state.alerts.unshift(e.alert);
    renderAlerts();
  }
  renderNodes();
  if (state.selected && (e.type === "reading" || e.type === "node")) renderDetail();
}

function connect() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.onopen = () => { $("k-link").textContent = "live"; $("k-link").className = "pill ok"; };
  ws.onmessage = (m) => onEvent(JSON.parse(m.data));
  ws.onclose = () => { $("k-link").textContent = "reconnecting…"; $("k-link").className = "pill bad"; setTimeout(connect, 2000); };
}

async function init() {
  (await api("/api/nodes")).forEach((n) => state.nodes.set(n.id, n));
  state.alerts = await api("/api/alerts?limit=50");
  await Promise.all([...state.nodes.keys()].map(async (id) => {
    const [site, name] = id.split("/");
    state.series.set(id, await api(`/api/nodes/${site}/${name}/readings?minutes=30`));
  }));
  renderNodes(); renderAlerts();
  if (state.nodes.size) await select([...state.nodes.keys()][0]);
  connect();
  setInterval(renderNodes, 5000);   // keep "last data … ago" fresh
}
init();
