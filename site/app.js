"use strict";
// Scrapeability Index page. Reads data/latest.json and data/history.csv; no dependencies.
// Every value from the data goes into the DOM through textContent.

const METHODS = [
  { id: "curl", name: "curl", detail: "Chrome headers", ip: "datacenter" },
  { id: "curl_cffi", name: "curl_cffi", detail: "Chrome TLS fingerprint", ip: "datacenter" },
  { id: "chromium", name: "Headless Chromium", detail: "Playwright, unmodified", ip: "datacenter" },
  { id: "patchright", name: "Stealth Chrome", detail: "Patchright", ip: "datacenter" },
  { id: "residential", name: "Stealth Chrome", detail: "ProxyHat residential IP", ip: "residential" },
];
const TREND = ["curl", "curl_cffi", "chromium", "patchright"];
const OUTCOME = {
  ok: { icon: "✓", label: "real page" },
  challenge: { icon: "?", label: "challenge" },
  blocked: { icon: "✕", label: "blocked" },
  error: { icon: "!", label: "error" },
  skipped: { icon: "·", label: "not run" },
};

const $ = (s) => document.querySelector(s);
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
};
const pct = (a, b) => (b ? Math.round((100 * a) / b) + "%" : "–");

let DATA = null;
let BY_DOMAIN = new Map();

async function main() {
  const [latest, history] = await Promise.all([
    fetch("data/latest.json", { cache: "no-cache" }).then((r) => r.json()),
    fetch("data/history.csv", { cache: "no-cache" }).then((r) => (r.ok ? r.text() : "")),
  ]);
  DATA = latest;
  BY_DOMAIN = new Map(latest.sites.map((s) => [s.domain, s]));
  renderHeader(latest);
  renderFilters(latest);
  renderTable();
  renderTrend(parseCsv(history));
  const dl = $("#domains");
  latest.sites.forEach((s) => dl.appendChild(Object.assign(document.createElement("option"), { value: s.domain })));
  window.addEventListener("hashchange", fromHash);
  fromHash();
}

function renderHeader(d) {
  const h = d.summary;
  document.querySelectorAll('[data-k="sites"]').forEach((n) => (n.textContent = h.sites));
  $("#meta").textContent =
    `Run of ${d.date} · ${h.reached} of ${h.sites} sites reached · ${h.robots_skipped} skipped by robots.txt · Tranco list ${d.tranco_list || "?"}`;
  $("#t-curl").textContent = pct(h.refused.curl, h.judged.curl);
  $("#t-stealth").textContent = pct(h.refused.patchright, h.judged.patchright);
  if (h.residential_tested) {
    $("#t-res").textContent = `${h.residential_ok} of ${h.residential_tested}`;
    $("#t-res-cap").textContent = "sites the stealth browser could not open, opened with a residential IP (latest result per site)";
  } else {
    $("#t-res").textContent = "–";
    $("#t-res-cap").textContent = "residential retry: no data in this run";
  }
  const top = Object.entries(h.vendors || {})[0];
  if (top) {
    $("#t-vendor").textContent = top[0];
    $("#t-vendor-cap").textContent = `most common anti-bot vendor, on ${top[1]} of ${h.reached} sites`;
  }
  if (d.tranco_list) $("#tranco-link").href = `https://tranco-list.eu/list/${encodeURIComponent(d.tranco_list)}`;
  $("#daily-csv").href = `data/daily/${d.date}.csv`;
}

function renderFilters(d) {
  const vendors = Object.keys(d.summary.vendors || {}).sort();
  vendors.forEach((v) => $("#f-vendor").appendChild(Object.assign(document.createElement("option"), { value: v, textContent: v })));
  const order = ["plain HTTP", "browser TLS fingerprint", "headless browser", "stealth browser", "residential IP",
    "none of our methods", "not tested yet", "no response", "skipped (robots.txt)", "skipped (unreachable)"];
  const present = new Set(d.sites.map((s) => s.needs));
  order.filter((n) => present.has(n)).forEach((n) =>
    $("#f-needs").appendChild(Object.assign(document.createElement("option"), { value: n, textContent: n })));
  ["#q", "#f-vendor", "#f-needs"].forEach((s) => $(s).addEventListener("input", renderTable));
}

function outcomeBadge(r) {
  const o = r ? r.outcome : "skipped";
  const meta = OUTCOME[o] || OUTCOME.error;
  const i = el("i", `o ${o}`, meta.icon);
  i.setAttribute("aria-hidden", "true");
  return { node: i, label: meta.label };
}

function cell(site, m) {
  const td = el("td");
  const r = site.results[m.id];
  if (!r && m.id === "residential" && site.results.patchright && site.results.patchright.outcome === "ok") {
    td.appendChild(el("small", "", "not needed")).style.color = "var(--ink-2)";
    return td;
  }
  const { node, label } = outcomeBadge(r);
  const wrap = el("span", "cell");
  wrap.appendChild(node);
  const why = r ? (r.outcome === "ok" ? "" : shortReason(r)) : "";
  wrap.appendChild(el("small", "", why));
  td.title = r ? `${label} · ${r.reason}${r.status ? " · HTTP " + r.status : ""}` : label;
  wrap.setAttribute("aria-label", td.title);
  td.appendChild(wrap);
  return td;
}

function shortReason(r) {
  const x = r.reason || "";
  if (x.startsWith("http-")) return x.slice(5);
  if (x === "traffic-budget") return "budget";
  return x.replace(/-(challenge|captcha|block)$/, "").replace(/^error:/, "");
}

function renderTable() {
  const q = $("#q").value.trim().toLowerCase();
  const vendor = $("#f-vendor").value;
  const needs = $("#f-needs").value;
  const rows = DATA.sites.filter((s) =>
    (!q || s.domain.includes(q)) && (!vendor || s.vendors.includes(vendor)) && (!needs || s.needs === needs));
  const tb = $("#table tbody");
  const frag = document.createDocumentFragment();
  for (const s of rows) {
    const tr = el("tr");
    tr.appendChild(el("td", "num", s.rank));
    const td = el("td");
    const a = el("a", "", s.domain);
    a.href = `#site=${encodeURIComponent(s.domain)}`;
    td.appendChild(a);
    tr.appendChild(td);
    if (s.needs.startsWith("skipped")) {
      const sk = el("td", "", s.needs);
      sk.colSpan = 5;
      sk.style.color = "var(--ink-2)";
      tr.appendChild(sk);
    } else {
      METHODS.forEach((m) => tr.appendChild(cell(s, m)));
    }
    tr.appendChild(el("td", "vendors", s.vendors.join(", ")));
    tr.appendChild(el("td", "", s.needs));
    frag.appendChild(tr);
  }
  tb.replaceChildren(frag);
  $("#count").textContent = `${rows.length} of ${DATA.sites.length} sites`;
}

// --- "What does it take" card ---------------------------------------------------------------

$("#lookup-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const d = normalize($("#lookup").value);
  if (d) location.hash = `site=${encodeURIComponent(d)}`;
});

function normalize(v) {
  let d = v.trim().toLowerCase().replace(/^https?:\/\//, "").replace(/\/.*$/, "");
  if (!BY_DOMAIN.has(d) && d.startsWith("www.")) d = d.slice(4);
  return d;
}

function fromHash() {
  const m = location.hash.match(/^#site=(.+)$/);
  if (!m) return;
  const d = decodeURIComponent(m[1]);
  $("#lookup").value = d;
  showCard(d);
}

function showCard(domain) {
  const card = $("#card");
  card.hidden = false;
  card.replaceChildren();
  const s = BY_DOMAIN.get(domain);
  if (!s) {
    card.appendChild(el("p", "", `${domain} is not in the top ${DATA.summary.sites} list we test.`));
    card.scrollIntoView({ block: "nearest", behavior: "smooth" });
    return;
  }
  card.appendChild(el("h3", "", s.domain));
  card.appendChild(el("p", "hint", `Tranco rank ${s.rank} · ${s.url}`));
  const v = el("p", "verdict");
  v.appendChild(el("span", "", "Needs: "));
  v.appendChild(el("strong", "", s.needs));
  card.appendChild(v);
  if (!s.needs.startsWith("skipped")) {
    const ol = el("ol");
    for (const m of METHODS) {
      const r = s.results[m.id];
      const li = el("li");
      if (!r && m.id === "residential") {
        const opened = s.results.patchright && s.results.patchright.outcome === "ok";
        li.appendChild(el("span", "", ""));
        li.appendChild(el("span", "", `${m.name}, ${m.ip} IP`));
        li.appendChild(el("span", "why", opened ? "not needed: the datacenter stealth browser got in" : "not run"));
        ol.appendChild(li);
        continue;
      }
      const { node, label } = outcomeBadge(r);
      li.appendChild(node);
      const name = el("span", "", `${m.name}, ${m.ip} IP`);
      li.appendChild(name);
      const bits = [label];
      if (r) {
        if (r.reason && r.outcome !== "ok") bits.push(r.reason);
        if (r.status) bits.push(`HTTP ${r.status}`);
        if (r.captcha) bits.push(`captcha: ${r.captcha}`);
        if (r.resolved) bits.push("passed after waiting");
        if (r.time_ms) bits.push(`${(r.time_ms / 1000).toFixed(1)} s`);
        if (r.as_of && r.as_of !== DATA.date) bits.push(`result of ${r.as_of}`);
      }
      li.appendChild(el("span", "why", bits.join(" · ")));
      ol.appendChild(li);
    }
    card.appendChild(ol);
  }
  card.appendChild(el("p", "foot", s.vendors.length ? `Anti-bot seen: ${s.vendors.join(", ")}.` : "No anti-bot vendor detected."));
  card.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

// --- Trend chart --------------------------------------------------------------------------------

function parseCsv(text) {
  const lines = text.trim().split(/\r?\n/).filter(Boolean);
  if (lines.length < 2) return [];
  const head = lines[0].split(",");
  return lines.slice(1).map((l) => Object.fromEntries(l.split(",").map((v, i) => [head[i], v])));
}

function renderTrend(rows) {
  const box = $("#trend");
  const dates = [...new Set(rows.map((r) => r.date))].sort();
  const val = new Map(); // `${date}|${method}` -> refused %
  rows.forEach((r) => {
    if (TREND.includes(r.method) && r.ok_pct !== "") val.set(`${r.date}|${r.method}`, 100 - parseFloat(r.ok_pct));
  });
  renderTrendTable(dates, val);
  if (dates.length < 2) {
    box.appendChild(el("p", "empty", "The trend line appears after the second daily run."));
    return;
  }
  const colors = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)"];
  const names = { curl: "curl", curl_cffi: "curl_cffi", chromium: "Headless Chromium", patchright: "Stealth Chrome" };
  const legend = el("div", "chart-legend");
  TREND.forEach((m, i) => {
    const s = el("span");
    const k = el("i");
    k.style.background = colors[i];
    s.append(k, document.createTextNode(names[m]));
    legend.appendChild(s);
  });
  box.appendChild(legend);

  const W = 1080, H = 300, L = 44, R = 32, T = 12, B = 28;
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Refusal rate by method per day; the numbers are in the table below");
  const x = (i) => L + ((W - L - R) * i) / (dates.length - 1);
  const y = (v) => T + ((H - T - B) * (100 - v)) / 100;
  const mk = (tag, attrs) => {
    const n = document.createElementNS(NS, tag);
    Object.entries(attrs).forEach(([k, v]) => n.setAttribute(k, v));
    return n;
  };
  for (const g of [0, 25, 50, 75, 100]) {
    svg.appendChild(mk("line", { x1: L, x2: W - R, y1: y(g), y2: y(g), stroke: g ? "var(--line)" : "var(--axis)", "stroke-width": 1 }));
    const t = mk("text", { x: L - 8, y: y(g) + 4, "text-anchor": "end", "font-size": 11, fill: "var(--ink-2)" });
    t.textContent = `${g}%`;
    svg.appendChild(t);
  }
  const ticks = Math.min(dates.length, 6);
  for (let k = 0; k < ticks; k++) {
    const i = Math.round((k * (dates.length - 1)) / Math.max(ticks - 1, 1));
    const t = mk("text", { x: x(i), y: H - 8, "text-anchor": k === 0 ? "start" : k === ticks - 1 ? "end" : "middle", "font-size": 11, fill: "var(--ink-2)" });
    t.textContent = dates[i].slice(5);
    svg.appendChild(t);
  }
  TREND.forEach((m, mi) => {
    let d = "";
    let pen = false;
    dates.forEach((dt, i) => {
      const v = val.get(`${dt}|${m}`);
      if (v === undefined) { pen = false; return; }
      d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
      pen = true;
    });
    svg.appendChild(mk("path", { d, fill: "none", stroke: colors[mi], "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
  });
  const cross = mk("line", { y1: T, y2: H - B, stroke: "var(--axis)", "stroke-width": 1, visibility: "hidden" });
  svg.appendChild(cross);
  const dots = TREND.map((m, mi) => {
    const c = mk("circle", { r: 4, fill: colors[mi], stroke: "var(--surface)", "stroke-width": 2, visibility: "hidden" });
    svg.appendChild(c);
    return c;
  });
  const hit = mk("rect", { x: L, y: T, width: W - L - R, height: H - T - B, fill: "transparent", tabindex: 0 });
  svg.appendChild(hit);
  box.appendChild(svg);

  const tip = $("#tip");
  const show = (i, clientX, clientY) => {
    cross.setAttribute("x1", x(i));
    cross.setAttribute("x2", x(i));
    cross.setAttribute("visibility", "visible");
    tip.replaceChildren(el("div", "d", dates[i]));
    TREND.forEach((m, mi) => {
      const v = val.get(`${dates[i]}|${m}`);
      const c = dots[mi];
      if (v === undefined) { c.setAttribute("visibility", "hidden"); return; }
      c.setAttribute("cx", x(i));
      c.setAttribute("cy", y(v));
      c.setAttribute("visibility", "visible");
      const row = el("div", "r");
      const k = el("i");
      k.style.background = colors[mi];
      row.append(k, el("b", "", `${v.toFixed(0)}%`), el("span", "", names[m]));
      tip.appendChild(row);
    });
    tip.hidden = false;
    const r = tip.getBoundingClientRect();
    tip.style.left = `${Math.min(clientX + 14, window.innerWidth - r.width - 8)}px`;
    tip.style.top = `${Math.max(clientY - r.height - 10, 8)}px`;
  };
  const hide = () => {
    tip.hidden = true;
    cross.setAttribute("visibility", "hidden");
    dots.forEach((c) => c.setAttribute("visibility", "hidden"));
  };
  let focusIdx = dates.length - 1;
  hit.addEventListener("pointermove", (e) => {
    const p = svg.createSVGPoint();
    p.x = e.clientX;
    p.y = e.clientY;
    const loc = p.matrixTransform(svg.getScreenCTM().inverse());
    const i = Math.max(0, Math.min(dates.length - 1, Math.round(((loc.x - L) / (W - L - R)) * (dates.length - 1))));
    show(i, e.clientX, e.clientY);
  });
  hit.addEventListener("pointerleave", hide);
  hit.addEventListener("blur", hide);
  hit.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    focusIdx = Math.max(0, Math.min(dates.length - 1, focusIdx + (e.key === "ArrowRight" ? 1 : -1)));
    const b = svg.getBoundingClientRect();
    show(focusIdx, b.left + (b.width * x(focusIdx)) / W, b.top + (b.height * T) / H + 40);
    e.preventDefault();
  });
}

function renderTrendTable(dates, val) {
  const t = $("#trend-table");
  const head = el("tr");
  head.appendChild(el("th", "", "Date"));
  TREND.forEach((m) => head.appendChild(el("th", "num", m)));
  const thead = el("thead");
  thead.appendChild(head);
  const tb = el("tbody");
  [...dates].reverse().forEach((d) => {
    const tr = el("tr");
    tr.appendChild(el("td", "", d));
    TREND.forEach((m) => {
      const v = val.get(`${d}|${m}`);
      tr.appendChild(el("td", "num", v === undefined ? "–" : `${v.toFixed(0)}%`));
    });
    tb.appendChild(tr);
  });
  t.replaceChildren(thead, tb);
}

main().catch((e) => {
  $("#meta").textContent = "Could not load the data: " + e.message;
});
