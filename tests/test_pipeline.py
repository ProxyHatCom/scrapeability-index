"""robots.txt rules, curl header parsing, the proxy relay's limits, and the aggregator."""

import asyncio
import csv
import json
from types import SimpleNamespace

import pytest

from scrapeindex import aggregate as agg
from scrapeindex import robots
from scrapeindex.browser_methods import CountingRelay
from scrapeindex.common import read_jsonl
from scrapeindex.http_methods import _parse_header_dump


# --- robots.txt ---------------------------------------------------------------------------

def fake_get(status, text="", ctype="text/plain"):
    def get(*a, **kw):
        if isinstance(status, Exception):
            raise status
        return SimpleNamespace(status_code=status, text=text, headers={"content-type": ctype})
    return get


@pytest.mark.parametrize("status,text,ctype,expected", [
    (200, "User-agent: *\nDisallow: /\n", "text/plain", (False, "robots-disallow")),
    (200, "User-agent: *\nDisallow: /admin\n", "text/plain", (True, "robots-allow")),
    (200, "User-agent: ScrapeabilityIndex\nDisallow: /\n\nUser-agent: *\nAllow: /\n", "text/plain",
     (False, "robots-disallow")),
    (200, "User-agent: *\nDisallow: /\n", "text/html", (False, "robots-disallow")),  # mislabelled robots.txt
    (200, "<html><body>Not found</body></html>", "text/html", (True, "robots-allow")),  # HTML soft-404
    (404, "", "text/html", (True, "robots-404")),
    (403, "", "text/html", (True, "robots-403")),
    (503, "", "text/html", (False, "robots-unreachable:robots-503")),
])
def test_robots(monkeypatch, status, text, ctype, expected):
    monkeypatch.setattr(robots.requests, "get", fake_get(status, text, ctype))
    assert robots.check("https://www.example.org/") == expected


def test_robots_network_error_skips(monkeypatch):
    monkeypatch.setattr(robots.requests, "get", fake_get(ConnectionError("x")))
    assert robots.check("https://example.org/") == (False, "robots-unreachable:ConnectionError")


# --- curl header dump ------------------------------------------------------------------------

def test_header_dump_takes_last_block_and_all_cookies():
    dump = ("HTTP/1.1 301 Moved\r\nLocation: https://www.x.org/\r\nSet-Cookie: a=1; Path=/\r\n\r\n"
            "HTTP/2 200\r\nServer: cloudflare\r\nSet-Cookie: __cf_bm=z\r\nVary: A\r\nVary: B\r\n\r\n")
    headers, cookies = _parse_header_dump(dump)
    assert headers["server"] == "cloudflare"
    assert headers["vary"] == "A, B"
    assert "location" not in headers
    assert cookies == ["a", "__cf_bm"]


# --- proxy relay ---------------------------------------------------------------------------

async def _relay_roundtrip(reply: bytes, limit=None):
    async def upstream(r, w):
        await r.read(100)
        w.write(reply)
        await w.drain()
        w.close()

    server = await asyncio.start_server(upstream, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    relay = CountingRelay(f"http://127.0.0.1:{port}", limit)
    local = await relay.start()
    lport = int(local.rsplit(":", 1)[1])
    r, w = await asyncio.open_connection("127.0.0.1", lport)
    w.write(b"CONNECT example.org:443 HTTP/1.1\r\n\r\n")
    await w.drain()
    got = await r.read()
    w.close()
    await relay.close()
    server.close()
    return relay, got


def test_relay_counts_both_ways():
    relay, got = asyncio.run(_relay_roundtrip(b"HTTP/1.1 200 Connection established\r\n\r\n"))
    assert got.startswith(b"HTTP/1.1 200")
    assert relay.bytes == len(b"CONNECT example.org:443 HTTP/1.1\r\n\r\n") + len(got)
    assert not relay.quota_exhausted


def test_relay_flags_gateway_402():
    relay, _ = asyncio.run(_relay_roundtrip(b"HTTP/1.1 402 Payment Required\r\n\r\n"))
    assert relay.quota_exhausted


async def _relay_conversation(replies: list[bytes]):
    """The gateway answers each client request with the next reply, on one connection."""
    async def upstream(r, w):
        for reply in replies:
            await r.read(100)
            w.write(reply)
            await w.drain()
        w.close()

    server = await asyncio.start_server(upstream, "127.0.0.1", 0)
    relay = CountingRelay(f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", None)
    lport = int((await relay.start()).rsplit(":", 1)[1])
    r, w = await asyncio.open_connection("127.0.0.1", lport)
    for _ in replies:
        w.write(b"CONNECT example.org:443 HTTP/1.1\r\n\r\n")
        await w.drain()
        await r.read(100)
    w.close()
    await relay.close()
    server.close()
    return relay


def test_relay_flags_402_after_407_on_same_connection():
    relay = asyncio.run(_relay_conversation([b"HTTP/1.1 407 Proxy Authentication Required\r\n\r\n",
                                             b"HTTP/1.1 402 Payment Required\r\n\r\n"]))
    assert relay.quota_exhausted


def test_relay_ignores_402_inside_the_tunnel():
    relay = asyncio.run(_relay_conversation([b"HTTP/1.1 200 Connection established\r\n\r\n",
                                             b"HTTP/1.1 402 Payment Required\r\n\r\n"]))
    assert not relay.quota_exhausted


def test_read_jsonl_skips_torn_last_line(tmp_path):
    f = tmp_path / "x.jsonl"
    f.write_text('{"a": 1}\n\n{"a": 2}\n{"a": 3, "b"')
    assert read_jsonl(f) == [{"a": 1}, {"a": 2}]


def test_relay_cuts_past_limit():
    relay, got = asyncio.run(_relay_roundtrip(b"HTTP/1.1 200 OK\r\n\r\n" + b"x" * 200_000, limit=10_000))
    assert relay.over
    assert len(got) < 200_000


# --- aggregator ----------------------------------------------------------------------------

def res(domain, method, outcome, reason="http-200", vendors="", transfer=None):
    return {"domain": domain, "url": f"https://{domain}/", "method": method,
            "ip_type": "residential" if method == "residential" else "datacenter",
            "outcome": outcome, "reason": reason, "vendors": vendors, "captcha": "", "status": 200,
            "html_bytes": 100, "transfer_bytes": transfer, "time_ms": 10, "final_url": f"https://{domain}/",
            "resolved": False}


def write_day(folder, targets, results):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "targets.json").write_text(json.dumps(targets))
    by = {}
    for r in results:
        by.setdefault(r["method"], []).append(r)
    for m, rows in by.items():
        (folder / f"{m}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def target(rank, domain, allowed=True, reason="robots-allow"):
    return {"tranco_rank": str(rank), "domain": domain, "url": f"https://{domain}/", "crux_bucket": "1000",
            "robots_allowed": allowed, "robots_reason": reason}


TARGETS = [target(1, "open.com"), target(2, "tls.com"), target(3, "hard.com"), target(4, "wall.com"),
           target(5, "nobots.com", False, "robots-disallow")]


def day1_results():
    out = []
    for m in ("curl", "curl_cffi", "chromium", "patchright"):
        out.append(res("open.com", m, "ok"))
        out.append(res("tls.com", m, "challenge" if m == "curl" else "ok", vendors="cloudflare"))
        out.append(res("hard.com", m, "blocked", "http-403", "akamai"))
        out.append(res("wall.com", m, "challenge", "datadome-captcha", "datadome"))
    out.append(res("hard.com", "residential", "ok", transfer=2_000_000))
    out.append(res("wall.com", "residential", "challenge", "datadome-captcha", "datadome", 1_000_000))
    return out


def test_aggregate_day(tmp_path):
    readme = tmp_path / "README.md"
    readme.write_text("top\n<!-- stats:start -->\nold\n<!-- stats:end -->\nbottom\n")
    write_day(tmp_path / "in", TARGETS, day1_results())
    assert agg.aggregate("2026-12-20", tmp_path / "in", tmp_path / "data", readme) == 0

    latest = json.loads((tmp_path / "data" / "latest.json").read_text())
    needs = {s["domain"]: s["needs"] for s in latest["sites"]}
    assert needs == {"open.com": "plain HTTP", "tls.com": "browser TLS fingerprint",
                     "hard.com": "residential IP", "wall.com": "none of our methods",
                     "nobots.com": "skipped (robots.txt)"}
    s = latest["summary"]
    assert (s["reached"], s["refused"]["curl"], s["refused"]["patchright"]) == (4, 3, 2)
    assert (s["residential_tested"], s["residential_ok"]) == (2, 1)

    text = readme.read_text()
    assert text.startswith("top\n") and text.endswith("bottom\n") and "old" not in text
    assert "75% of the top 5 websites refuse a plain HTTP request" in text

    rows = list(csv.DictReader(open(tmp_path / "data" / "daily" / "2026-12-20.csv")))
    assert {r["outcome"] for r in rows if r["domain"] == "nobots.com"} == {"skipped"}
    assert len(rows) == 4 * 4 + 2 + 1
    assert (tmp_path / "data" / "chart.svg").read_text().startswith("<svg")
    assert agg.month_spent(tmp_path / "data", "2026-12") == 3_000_000
    assert s["judged"]["curl"] == 4


def test_residential_carried_forward_and_rerun_idempotent(tmp_path):
    data = tmp_path / "data"
    write_day(tmp_path / "d1", TARGETS, day1_results())
    agg.aggregate("2026-12-20", tmp_path / "d1", data, tmp_path / "none.md")

    # Next day the budget ran out before hard.com: it keeps yesterday's residential result.
    day2 = [r for r in day1_results() if r["method"] != "residential"]
    day2.append(res("hard.com", "residential", "error", "skipped-budget"))
    write_day(tmp_path / "d2", TARGETS, day2)
    agg.aggregate("2026-12-21", tmp_path / "d2", data, tmp_path / "none.md")
    agg.aggregate("2026-12-21", tmp_path / "d2", data, tmp_path / "none.md")  # rerun replaces, not duplicates

    latest = json.loads((data / "latest.json").read_text())
    hard = next(s for s in latest["sites"] if s["domain"] == "hard.com")
    assert hard["results"]["residential"]["as_of"] == "2026-12-20"
    assert hard["needs"] == "residential IP"
    hist = list(csv.DictReader(open(data / "history.csv")))
    assert [(r["date"], r["method"]) for r in hist].count(("2026-12-21", "curl")) == 1

    # Order for the next residential run: never-tested first, then the stalest.
    order = agg.residential_order([target(4, "wall.com"), target(3, "hard.com"), target(9, "new.com")],
                                  data / "latest.json")
    assert [s["domain"] for s in order] == ["new.com", "hard.com", "wall.com"]


def test_daily_json_holds_only_todays_residential(tmp_path):
    data = tmp_path / "data"
    write_day(tmp_path / "d1", TARGETS, day1_results())
    agg.aggregate("2026-12-20", tmp_path / "d1", data, tmp_path / "none.md")
    day2 = [r for r in day1_results() if r["method"] != "residential"]
    day2.append(res("hard.com", "residential", "error", "skipped-budget"))
    write_day(tmp_path / "d2", TARGETS, day2)
    agg.aggregate("2026-12-21", tmp_path / "d2", data, tmp_path / "none.md")

    daily = json.loads((data / "daily" / "2026-12-21.json").read_text())
    hard = next(s for s in daily["sites"] if s["domain"] == "hard.com")
    assert hard["results"]["residential"]["outcome"] == "skipped"
    assert hard["needs"] == "not tested yet"


def test_no_response_and_missing_method(tmp_path):
    targets = [target(1, "open.com"), target(2, "down.com")]
    results = [res("open.com", m, "ok") for m in ("curl", "curl_cffi", "chromium")]  # patchright never ran
    results += [res("down.com", m, "error", "connect-timeout") for m in ("curl", "curl_cffi", "chromium")]
    write_day(tmp_path / "in", targets, results)
    agg.aggregate("2026-12-20", tmp_path / "in", tmp_path / "data", tmp_path / "none.md")

    latest = json.loads((tmp_path / "data" / "latest.json").read_text())
    assert {s["domain"]: s["needs"] for s in latest["sites"]}["down.com"] == "no response"
    s = latest["summary"]
    assert s["judged"]["patchright"] == 0 and s["refused"]["patchright"] == 0
    assert "no data" in (tmp_path / "data" / "chart.svg").read_text()


def test_traffic_ledger_survives_same_day_reruns(tmp_path):
    data = tmp_path / "data"
    write_day(tmp_path / "a", TARGETS, day1_results())
    agg.aggregate("2026-12-20", tmp_path / "a", data, tmp_path / "none.md")
    agg.aggregate("2026-12-20", tmp_path / "a", data, tmp_path / "none.md")  # same run re-aggregated
    assert agg.month_spent(data, "2026-12") == 3_000_000

    # A second workflow run the same day replaces the daily CSV but must still count both runs.
    second = [r for r in day1_results() if r["method"] != "residential"]
    second.append(res("wall.com", "residential", "challenge", "datadome-captcha", "datadome", 500_000))
    write_day(tmp_path / "b", TARGETS, second)
    agg.aggregate("2026-12-20", tmp_path / "b", data, tmp_path / "none.md")
    assert agg.month_spent(data, "2026-12") == 3_500_000
    assert agg.month_spent(data, "2027-01") == 0


def test_residential_kept_when_patchright_missing(tmp_path):
    data = tmp_path / "data"
    write_day(tmp_path / "d1", TARGETS, day1_results())
    agg.aggregate("2026-12-20", tmp_path / "d1", data, tmp_path / "none.md")
    # The patchright job failed: no patchright and no residential results today.
    day2 = [r for r in day1_results() if r["method"] not in ("patchright", "residential")]
    write_day(tmp_path / "d2", TARGETS, day2)
    agg.aggregate("2026-12-21", tmp_path / "d2", data, tmp_path / "none.md")

    latest = json.loads((data / "latest.json").read_text())
    kept = {s["domain"]: s["results"].get("residential", {}).get("as_of") for s in latest["sites"]}
    assert kept["hard.com"] == kept["wall.com"] == "2026-12-20"
    assert kept["open.com"] is None


def test_cloudflare_seen_only_by_a_browser_is_not_the_sites_vendor(tmp_path):
    targets = [target(1, "embed.com"), target(2, "own.com"), target(3, "walled.com")]
    results = [res("embed.com", "curl", "ok"), res("embed.com", "chromium", "ok", vendors="cloudflare|perimeterx"),
               res("own.com", "curl", "ok", vendors="cloudflare"), res("own.com", "chromium", "ok"),
               res("walled.com", "curl", "error", "connect-timeout"),
               res("walled.com", "chromium", "challenge", "cloudflare-challenge", "cloudflare")]
    write_day(tmp_path / "in", targets, results)
    agg.aggregate("2026-12-20", tmp_path / "in", tmp_path / "data", tmp_path / "none.md")

    latest = json.loads((tmp_path / "data" / "latest.json").read_text())
    assert {s["domain"]: s["vendors"] for s in latest["sites"]} == {
        "embed.com": ["perimeterx"], "own.com": ["cloudflare"], "walled.com": ["cloudflare"]}
    assert latest["summary"]["vendors"] == {"cloudflare": 2, "perimeterx": 1}
