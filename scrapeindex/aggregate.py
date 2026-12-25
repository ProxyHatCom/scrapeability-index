"""Merge one day's method results into data/.

Input folder: targets.json (from `prepare`) and <method>.jsonl for every method that ran.
Output (all under data/):

    daily/YYYY-MM-DD.csv   one row per site and method (long format), plus robots skips
    daily/YYYY-MM-DD.json  the same day, one object per site
    latest.json            what the Pages site reads: the latest result of every site
    history.csv            per day and method: how many sites were ok / challenge / blocked
    residential-traffic.csv  residential bytes per workflow run: the ledger the monthly cap reads
    chart.svg              the README chart (latest run)

and the numbers block in README.md between <!-- stats:start --> and <!-- stats:end -->.

The residential column only runs on sites the stealth browser could not open, under a traffic
budget. A site it did not reach today keeps its last residential result in latest.json, with
the date it was taken (`as_of`). The daily files hold only what was measured that day.

Refusal rates are per method: (challenge + blocked) / (ok + challenge + blocked), so errors,
skips and a method that did not run do not count as "let in". The README, the chart, the
Pages tiles and the trend (100 - ok_pct in history.csv) all use this same definition.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from .common import IP_TYPE, METHODS, ROOT, read_jsonl
from .detect import BLOCKED, CHALLENGE, ERROR, OK

SKIPPED = "skipped"  # not opened on purpose: robots.txt or the traffic budget
OUTCOMES = [OK, CHALLENGE, BLOCKED, ERROR, SKIPPED]

HTTP_METHODS = ("curl", "curl_cffi")

# What it takes to open the site, by the cheapest method that got the real page.
NEEDS = {
    "curl": "plain HTTP",
    "curl_cffi": "browser TLS fingerprint",
    "chromium": "headless browser",
    "patchright": "stealth browser",
    "residential": "residential IP",
}

CSV_FIELDS = [
    "date", "tranco_rank", "domain", "url", "method", "ip_type", "outcome", "reason", "vendors",
    "captcha", "status", "html_bytes", "transfer_bytes", "time_ms", "resolved", "final_url",
]
HISTORY_FIELDS = ["date", "method", "sites", *OUTCOMES, "ok_pct"]
RESULT_KEYS = ["outcome", "reason", "vendors", "captcha", "status", "time_ms", "resolved"]


def _norm(r: dict) -> dict:
    """Budget skips come out of `fetch` as errors; they are skips."""
    if r["outcome"] == ERROR and r["reason"] in ("skipped-budget", "proxy-quota-exhausted"):
        r = {**r, "outcome": SKIPPED, "reason": "traffic-budget"}
    return r


def _short(r: dict) -> dict:
    out = {k: r.get(k) for k in RESULT_KEYS}
    out["vendors"] = [v for v in (r.get("vendors") or "").split("|") if v]
    return out


def needs(results: dict[str, dict]) -> str:
    for m in METHODS:
        if results.get(m, {}).get("outcome") == OK:
            return NEEDS[m]
    if not any(r["outcome"] in (CHALLENGE, BLOCKED) for r in results.values()):
        return "no response"  # every method failed to connect: no verdict
    res = results.get("residential")
    if res is None or res.get("outcome") in (SKIPPED, ERROR):
        return "not tested yet"
    return "none of our methods"


def site_vendors(results: dict[str, dict]) -> list[str]:
    """Vendors seen on the site by any method. Cloudflare sits in front of the whole site, so an HTTP
    client sees it too; seen by a browser alone, it was a cookie of an embedded third party, unless
    the browser got Cloudflare's own challenge or block page."""
    found = {v for r in results.values() for v in r["vendors"]}
    if not any("cloudflare" in r["vendors"] and (m in HTTP_METHODS or r["reason"].startswith("cloudflare-"))
               for m, r in results.items()):
        found.discard("cloudflare")
    return sorted(found)


def build_sites(date: str, targets: list[dict], by_method: dict[str, dict[str, dict]],
                previous: dict[str, dict], carry: bool = True) -> list[dict]:
    """carry=True (latest.json): a site residential did not reach today keeps its last result."""
    sites = []
    for t in targets:
        d = t["domain"]
        site = {
            "rank": int(t["tranco_rank"]),
            "domain": d,
            "url": t["url"],
            "robots": t["robots_reason"],
        }
        results: dict[str, dict] = {}
        if t["robots_allowed"]:
            for m in METHODS:
                r = by_method.get(m, {}).get(d)
                if r is None:
                    continue
                results[m] = {**_short(r), "as_of": date}
            # Residential did not reach this site today: keep the last real result.
            prev = previous.get(d, {}).get("results", {}).get("residential")
            cur = results.get("residential")
            dc_failed = results.get("patchright", {}).get("outcome") != OK  # missing counts: keep history
            if carry and dc_failed and (cur is None or cur["outcome"] == SKIPPED) and prev and prev["outcome"] != SKIPPED:
                results["residential"] = prev
        site["results"] = results
        site["vendors"] = site_vendors(results)
        if t["robots_allowed"]:
            site["needs"] = needs(results)
        else:
            site["needs"] = "skipped (robots.txt)" if t["robots_reason"] == "robots-disallow" else "skipped (unreachable)"
        sites.append(site)
    return sites


def summarize(date: str, sites: list[dict]) -> list[dict]:
    rows = []
    for m in METHODS:
        c = Counter(s["results"][m]["outcome"] for s in sites
                    if m in s["results"] and s["results"][m].get("as_of") == date)
        n = sum(c.values())
        if not n:
            continue
        judged = n - c[ERROR] - c[SKIPPED]
        rows.append({
            "date": date, "method": m, "sites": n, **{o: c[o] for o in OUTCOMES},
            "ok_pct": round(100 * c[OK] / judged, 1) if judged else "",
        })
    return rows


def headline(sites: list[dict]) -> dict:
    """The README numbers. A method's refusal rate is over the sites that method got an answer
    from (ok, challenge or blocked): an error or a method that did not run is not a pass.
    Residential numbers come from the latest result of every site (see build_sites)."""
    answered = (OK, CHALLENGE, BLOCKED)
    reached = [s for s in sites if any(r["outcome"] in answered for r in s["results"].values())]
    n = len(reached)

    def refused(m):
        return sum(1 for s in reached if s["results"].get(m, {}).get("outcome") in (CHALLENGE, BLOCKED))

    def judged(m):
        return sum(1 for s in reached if s["results"].get(m, {}).get("outcome") in answered)

    dc_refused = [s for s in reached if s["results"].get("patchright", {}).get("outcome") in (CHALLENGE, BLOCKED)]
    res_tested = [s for s in dc_refused if s["results"].get("residential", {}).get("outcome") in (OK, CHALLENGE, BLOCKED)]
    res_ok = [s for s in res_tested if s["results"]["residential"]["outcome"] == OK]
    vendors = Counter(v for s in reached for v in s["vendors"])
    return {
        "sites": len(sites),
        "reached": n,
        "robots_skipped": sum(1 for s in sites if s["robots"] == "robots-disallow"),
        "refused": {m: refused(m) for m in METHODS[:4]},
        "judged": {m: judged(m) for m in METHODS[:4]},
        "dc_refused": len(dc_refused),
        "residential_tested": len(res_tested),
        "residential_ok": len(res_ok),
        "vendors": dict(vendors.most_common()),
        "needs": dict(Counter(s["needs"] for s in sites)),
    }


def pct(a: int, b: int) -> str:
    return f"{100 * a / b:.0f}%" if b else "–"


def stats_markdown(date: str, h: dict, tranco: str) -> str:
    n = h["reached"]
    r = h["refused"]
    j = h["judged"]
    lines = [
        f"**{pct(r['curl'], j['curl'])} of the top {h['sites']} websites refuse a plain HTTP request.** "
        f"{pct(r['patchright'], j['patchright'])} still refuse a stealth browser on a datacenter IP"
        + (f"; a residential IP opened {h['residential_ok']} of the {h['residential_tested']} we have retried."
           if h["residential_tested"] else "."),
        "",
        f"Run of {date} · {n} sites reached · {h['robots_skipped']} skipped by robots.txt · Tranco list {tranco}",
        "",
        "| Method | IP | Refused (challenge or block) |",
        "|---|---|---|",
    ]
    names = {
        "curl": "curl with Chrome headers", "curl_cffi": "curl_cffi (Chrome TLS fingerprint)",
        "chromium": "Headless Chromium (Playwright)", "patchright": "Stealth Chrome (Patchright)",
    }
    for m in METHODS[:4]:
        cell = f"{r[m]} of {j[m]} ({pct(r[m], j[m])})" if j[m] else "no results in this run"
        lines.append(f"| {names[m]} | datacenter | {cell} |")
    if h["residential_tested"]:
        lines.append(
            f"| Stealth Chrome via ProxyHat | residential | "
            f"{h['residential_tested'] - h['residential_ok']} of {h['residential_tested']} retried "
            f"({pct(h['residential_tested'] - h['residential_ok'], h['residential_tested'])}) |")
        lines += ["", "Residential retries run under a daily traffic budget, so the residential numbers are "
                  "the latest result of each site the datacenter stealth browser could not open; "
                  "every result carries its date (`as_of`)."]
    top = ", ".join(f"{v} {c}" for v, c in list(h["vendors"].items())[:6])
    if top:
        lines += ["", f"Anti-bot vendors seen most: {top}."]
    return "\n".join(lines)


def update_readme(md: str, path: Path) -> None:
    if not path.exists():
        return
    text = path.read_text()
    start, end = "<!-- stats:start -->", "<!-- stats:end -->"
    if start not in text or end not in text:
        return
    head, rest = text.split(start, 1)
    _, tail = rest.split(end, 1)
    path.write_text(f"{head}{start}\n{md}\n{end}{tail}")


def write_history(path: Path, rows: list[dict], date: str) -> list[dict]:
    old = []
    if path.exists():
        with open(path) as f:
            old = [r for r in csv.DictReader(f) if r["date"] != date]
    allrows = sorted(old + rows, key=lambda r: (r["date"], METHODS.index(r["method"])))
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, HISTORY_FIELDS)
        w.writeheader()
        w.writerows(allrows)
    return allrows


def aggregate(date: str, inp: Path, data: Path | None = None, readme: Path | None = None) -> int:
    data = data or ROOT / "data"
    readme = readme or ROOT / "README.md"
    targets = json.loads((inp / "targets.json").read_text())
    rank = {t["domain"]: t["tranco_rank"] for t in targets}

    by_method: dict[str, dict[str, dict]] = {}
    for m in METHODS:
        f = inp / f"{m}.jsonl"
        if f.exists():
            by_method[m] = {r["domain"]: _norm(r) for r in read_jsonl(f)}
    if not by_method:
        print("no results to aggregate", file=sys.stderr)
        return 1

    latest_path = data / "latest.json"
    previous = {}
    if latest_path.exists():
        previous = {s["domain"]: s for s in json.loads(latest_path.read_text())["sites"]}

    # Long CSV: every result row, plus one row per robots.txt skip.
    (data / "daily").mkdir(parents=True, exist_ok=True)
    rows = []
    for t in targets:
        if not t["robots_allowed"]:
            rows.append({"date": date, "tranco_rank": t["tranco_rank"], "domain": t["domain"], "url": t["url"],
                         "method": "", "ip_type": "", "outcome": SKIPPED, "reason": t["robots_reason"]})
            continue
        for m in METHODS:
            r = by_method.get(m, {}).get(t["domain"])
            if r:
                rows.append({**{k: r.get(k) for k in CSV_FIELDS if k in r}, "date": date,
                             "tranco_rank": rank[t["domain"]], "ip_type": IP_TYPE[m]})
    with open(data / "daily" / f"{date}.csv", "w", newline="") as f:
        w = csv.DictWriter(f, CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    source = _source()
    meta = {"date": date, "tranco_list": source.get("tranco_list_id"), "methods": METHODS}
    today = build_sites(date, targets, by_method, previous, carry=False)
    (data / "daily" / f"{date}.json").write_text(
        json.dumps({**meta, "sites": today}, ensure_ascii=False, indent=0))
    record_traffic(data / TRAFFIC_LEDGER, date, by_method.get("residential", {}).values())

    sites = build_sites(date, targets, by_method, previous, carry=True)
    h = headline(sites)
    latest = {**meta, "sites": sites, "summary": h}
    latest_path.write_text(json.dumps(latest, ensure_ascii=False, indent=0))

    write_history(data / "history.csv", summarize(date, sites), date)

    from .chart import render

    (data / "chart.svg").write_text(render(h, date))
    update_readme(stats_markdown(date, h, source.get("tranco_list_id", "?")), readme)

    print(f"{date}: {len(sites)} sites, {h['reached']} reached, refused {h['refused']}, "
          f"residential {h['residential_ok']}/{h['residential_tested']}", file=sys.stderr)
    return 0


def _source() -> dict:
    p = ROOT / "sites" / "SOURCE.txt"
    if not p.exists():
        return {}
    return dict(line.split("=", 1) for line in p.read_text().splitlines() if "=" in line)


def residential_order(sites: list[dict], latest: Path | None) -> list[dict]:
    """Residential budget goes first to sites with no residential result yet, then the stalest."""
    if latest is None or not latest.exists():
        return sites
    prev = {s["domain"]: s for s in json.loads(latest.read_text())["sites"]}

    def key(s):
        r = prev.get(s["domain"], {}).get("results", {}).get("residential")
        as_of = r["as_of"] if r and r["outcome"] != SKIPPED else ""
        return (as_of, int(s["tranco_rank"]))

    return sorted(sites, key=key)


TRAFFIC_LEDGER = "residential-traffic.csv"
TRAFFIC_FIELDS = ["run", "date", "bytes"]


def record_traffic(path: Path, date: str, results) -> None:
    """Add one residential run's bytes to the ledger. The key is a hash of that run's results, so
    aggregating the same results again (a re-run of the aggregate job) replaces its row, and a
    second residential run on the same day adds one (the daily CSV is replaced, the ledger is not)."""
    results = sorted(results, key=lambda r: r["domain"])
    spent = sum(int(r.get("transfer_bytes") or 0) for r in results)
    if not spent:
        return
    blob = json.dumps(results, sort_keys=True, ensure_ascii=False).encode()
    run = hashlib.sha256(blob).hexdigest()[:16]
    rows = []
    if path.exists():
        with open(path) as f:
            rows = [r for r in csv.DictReader(f) if r["run"] != run]
    rows.append({"run": run, "date": date, "bytes": spent})
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, TRAFFIC_FIELDS)
        w.writeheader()
        w.writerows(rows)


def month_spent(data: Path, month: str) -> int:
    """Residential bytes already spent in this month (YYYY-MM), from the traffic ledger."""
    path = data / TRAFFIC_LEDGER
    if not path.exists():
        return 0
    with open(path) as f:
        return sum(int(r["bytes"]) for r in csv.DictReader(f) if r["date"].startswith(month))
