"""Command line.

    python -m scrapeindex prepare   --out out/targets.json [--limit N]
    python -m scrapeindex fetch     --method curl --targets out/targets.json --out out/curl.jsonl
    python -m scrapeindex fetch     --method residential --targets out/targets.json \
                                    --only-failed out/patchright.jsonl --out out/residential.jsonl
    python -m scrapeindex aggregate --date 2026-12-21 --in out/
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from .common import METHODS, ROOT, load_sites, read_jsonl, write_jsonl
from .detect import OK


def cmd_prepare(a) -> int:
    from .robots import check_all

    sites = load_sites()
    if a.limit:
        sites = sites[: a.limit]
    if a.domains:
        want = set(a.domains.split(","))
        sites = [s for s in sites if s["domain"] in want]
    targets = check_all(sites)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(targets, indent=1))
    skipped = [t for t in targets if not t["robots_allowed"]]
    print(f"{len(targets)} sites, {len(skipped)} skipped by robots.txt", file=sys.stderr)
    return 0


def cmd_fetch(a) -> int:
    targets = json.loads(Path(a.targets).read_text())
    sites = [t for t in targets if t["robots_allowed"]]
    if a.only_failed:
        ok = {r["domain"] for r in read_jsonl(Path(a.only_failed)) if r["outcome"] == OK}
        sites = [s for s in sites if s["domain"] not in ok]
    if a.method in ("curl", "curl_cffi"):
        from .http_methods import run

        results = run(a.method, sites, a.concurrency or 16)
        write_jsonl(Path(a.out), [asdict(r) for r in results])
    else:
        from .browser_methods import run

        budget = int(a.budget_mb * 1e6) if a.budget_mb is not None else None
        if a.month_budget_mb is not None:
            from datetime import datetime, timezone

            from .aggregate import month_spent

            month = datetime.now(timezone.utc).strftime("%Y-%m")
            left = int(a.month_budget_mb * 1e6) - month_spent(Path(a.data), month)
            print(f"residential: {left / 1e6:.0f} MB left of {a.month_budget_mb:.0f} MB for {month}",
                  file=sys.stderr)
            budget = max(0, min(budget, left) if budget is not None else left)
        if a.method == "residential":
            from .aggregate import residential_order

            sites = residential_order(sites, Path(a.data) / "latest.json")
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w") as stream:

            def save(r):
                stream.write(json.dumps(asdict(r), ensure_ascii=False) + "\n")
                stream.flush()

            results = asyncio.run(run(a.method, sites, a.concurrency or 4, budget, save))
    c = Counter(r.outcome for r in results)
    spent = sum(r.transfer_bytes or 0 for r in results)
    print(f"{a.method}: {len(results)} sites {dict(c)}; transfer {spent / 1e6:.1f} MB", file=sys.stderr)
    return 0


def cmd_aggregate(a) -> int:
    from .aggregate import aggregate

    return aggregate(a.date, Path(a.inp))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="scrapeindex")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("prepare", help="robots.txt check, writes the day's target list")
    p.add_argument("--out", required=True)
    p.add_argument("--limit", type=int)
    p.add_argument("--domains", help="comma-separated subset, for testing")
    p.set_defaults(fn=cmd_prepare)

    p = sub.add_parser("fetch", help="open every target with one method")
    p.add_argument("--method", required=True, choices=METHODS)
    p.add_argument("--targets", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--only-failed", help="results file: skip sites that method opened")
    p.add_argument("--concurrency", type=int)
    p.add_argument("--budget-mb", type=float, help="stop starting new sites after this much traffic")
    p.add_argument("--month-budget-mb", type=float,
                   help="cap for the calendar month (UTC), counted from data/residential-traffic.csv")
    p.add_argument("--data", default=str(ROOT / "data"), help="data folder (for the month budget and order)")
    p.set_defaults(fn=cmd_fetch)

    p = sub.add_parser("aggregate", help="merge method results into data/")
    p.add_argument("--date", required=True)
    p.add_argument("--in", dest="inp", required=True, help="folder with targets.json and <method>.jsonl")
    p.set_defaults(fn=cmd_aggregate)

    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
