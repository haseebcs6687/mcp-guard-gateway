"use strict";
// Agents choose tool names and arguments, so everything is written with textContent.
const REFUSED = ["denied", "rate_limited"];
const LABELS = {
  ok: "Allowed", denied: "Denied", rate_limited: "Rate limited", tool_error: "Tool error",
  timeout: "Timed out", unavailable: "Server down", upstream_error: "Rejected by server",
  gateway_error: "Gateway error", cancelled: "Cancelled", started: "Running",
};
const $ = (id) => document.getElementById(id);
const kind = (status) => (status === "ok" || status === "started" ? "ok" : REFUSED.includes(status) ? "refused" : "failed");
const short = (tool) => tool.slice(tool.indexOf("__") + 2);
let key = sessionStorage.getItem("mcp-guard-key") || "";
let timer = 0;
let request = 0;

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function lock(message) {
  clearTimeout(timer);
  request += 1;
  key = "";
  sessionStorage.removeItem("mcp-guard-key");
  $("app").hidden = true;
  $("login").hidden = false;
  $("login-error").textContent = message || "";
  $("key").value = "";
  $("key").focus();
}

function showSummary(counts) {
  const totals = { ok: 0, refused: 0, failed: 0 };
  for (const row of counts) totals[kind(row.status)] += row.calls;
  const all = totals.ok + totals.refused + totals.failed;
  $("total").textContent = `${all.toLocaleString("en")} ${all === 1 ? "call" : "calls"} in the last 24 hours`;
  const names = { ok: "allowed", refused: "refused", failed: "failed" };
  const groups = Object.keys(names);
  $("bar").replaceChildren(...groups.filter((g) => totals[g]).map((g) => {
    const part = el("i", undefined, g);
    part.style.flexGrow = totals[g];
    return part;
  }));
  $("legend").replaceChildren(...groups.map((g) => {
    const item = el("li", undefined, g);
    item.append(el("b", totals[g].toLocaleString("en")), ` ${names[g]}`);
    return item;
  }));
}

function showMatrix({ servers, tools, agents, counts }) {
  const head = el("thead");
  const top = el("tr", undefined, "server");
  top.append(el("td"));
  top.firstChild.style.height = "auto";
  for (const server of servers.filter((s) => s.tools)) {
    const cell = el("th", server.name);
    cell.colSpan = server.tools;
    top.append(cell);
  }
  const names = el("tr", undefined, "tool");
  names.append(el("th", "Agent"));
  for (const tool of tools) {
    const cell = el("th");
    cell.scope = "col";
    cell.append(el("span", short(tool)));
    names.append(cell);
  }
  head.append(top, names);

  const body = el("tbody");
  for (const agent of agents) {
    const row = el("tr");
    const name = el("th", agent.name);
    name.scope = "row";
    row.append(name);
    for (const tool of tools) {
      const allowed = agent.allowed.includes(tool);
      const refused = counts
        .filter((c) => c.agent === agent.name && c.tool === tool && REFUSED.includes(c.status))
        .reduce((sum, c) => sum + c.calls, 0);
      const cell = el("td", refused || "", allowed ? "yes" : refused ? "no hit" : "no");
      const text = `${agent.name}, ${tool}: ${allowed ? "allowed" : "blocked"}${refused ? `, ${refused} refused` : ""}`;
      cell.title = text;
      cell.setAttribute("aria-label", text);
      row.append(cell);
    }
    body.append(row);
  }
  $("matrix").replaceChildren(head, body);
}

function showLimits(agents) {
  $("limits").replaceChildren(...agents.map((agent) => {
    const item = el("li");
    const meter = el("meter");
    meter.max = agent.burst;
    meter.low = agent.burst / 4;
    meter.optimum = agent.burst;
    meter.value = agent.available;
    meter.setAttribute("aria-label", `Calls left for ${agent.name}`);
    item.append(el("b", agent.name), meter, el("span", `${agent.available} of ${agent.burst}, refills ${agent.per_minute}/min`));
    return item;
  }));
}

function showCalls(calls) {
  $("calls").replaceChildren(...calls.map((call) => {
    const item = el("li");
    const when = new Date(call.time);
    const time = el("time", when.toLocaleTimeString("en-GB"));
    time.dateTime = call.time;
    time.title = when.toLocaleString();
    const label = LABELS[call.status] || call.status;
    const took = call.duration_ms === null ? "" : `, ${call.duration_ms} ms`;
    item.append(time, el("span", call.agent, "agent"), el("span", call.tool, "tool mono"),
      el("span", label + took, `result ${kind(call.status)}`), el("span", call.arguments, "args mono"));
    return item;
  }));
  const filtered = $("agent").value || $("status").value;
  $("empty").hidden = calls.length > 0;
  $("empty").textContent = filtered ? "No calls match these filters." : "No calls yet. They appear here as soon as an agent makes one.";
}

function fillAgents(agents) {
  const select = $("agent");
  if (select.options.length === agents.length + 1) return;
  for (const { name } of agents) select.append(new Option(name, name));
}

async function refresh() {
  clearTimeout(timer);
  const mine = ++request;
  const query = new URLSearchParams({ agent: $("agent").value, status: $("status").value });
  try {
    const response = await fetch(`/dashboard/data?${query}`, { headers: { Authorization: `Bearer ${key}` } });
    if (mine !== request) return;
    if (response.status === 401) return lock("That key was not accepted.");
    const data = await response.json();
    if (mine !== request) return;
    if (!response.ok) throw new Error(data.error);
    sessionStorage.setItem("mcp-guard-key", key);
    $("login").hidden = true;
    $("app").hidden = false;
    $("servers").replaceChildren(...data.servers.map((server) => {
      const item = el("li", server.name, server.connected ? "" : "down");
      item.append(el("small", server.connected ? `${server.tools} tools` : "not connected"));
      return item;
    }));
    showSummary(data.counts);
    showMatrix(data);
    showLimits(data.agents);
    showCalls(data.calls);
    fillAgents(data.agents);
    $("live").className = "";
    $("live").textContent = "Live";
  } catch (error) {
    if (mine !== request) return;
    const text = error instanceof TypeError ? "Gateway not reachable, retrying" : `${error.message}, retrying`;
    $("live").className = "lost";
    $("live").textContent = text;
    $("login-error").textContent = text;
  }
  timer = setTimeout(refresh, 3000);
}

for (const [value, label] of Object.entries(LABELS)) $("status").append(new Option(label, value));
$("agent").addEventListener("change", refresh);
$("status").addEventListener("change", refresh);
$("leave").addEventListener("click", () => lock());
$("login").addEventListener("submit", (event) => {
  event.preventDefault();
  key = $("key").value.trim();
  refresh();
});
if (key) refresh();
else lock();
