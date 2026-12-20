"""Build sites/sites.csv from a Tranco list and a CrUX top list.

Usage:
    python scripts/build_sites.py --tranco-id 29479 --crux-month 202611 [--count 500]

Steps (all deterministic, so anyone can rebuild the list):
1. Walk the Tranco list (https://tranco-list.eu/list/<id>) in rank order.
2. Keep a domain only if https://<domain> or https://www.<domain> is in the
   Chrome UX Report global top list for that month (github.com/zakird/crux-top-lists).
   That drops API hosts, CDNs and trackers that real people never open as a page,
   and tells us which origin (www or bare) the homepage really lives on.
3. Drop government, adult, bank and other sites by rule, then by
   sites/manual-exclusions.csv. Keep one domain per brand (google.com, not google.de).
4. Take the first --count domains.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

GOV = re.compile(
    r"(\.gov(\.[a-z]{2})?$|\.mil$|\.gouv\.|\.gob\.|\.go\.(jp|kr|id|th|ke)$|\.gc\.ca$"
    r"|^europa\.eu$|\.govt\.|\.gv\.at$|\.bund\.de$|\.nhs\.uk$|^gov\.)"
)
ADULT = re.compile(
    r"(porn|xxx|xnxx|xvideo|xhamster|sex|hentai|nsfw|onlyfans|chaturbate|stripchat|bongacam"
    r"|livejasmin|cam4|redtube|youporn|spankbang|brazzers|fapello|erome|rule34|motherless"
    r"|eporner|tnaflix|txxx|upornia|camsoda|myfreecams|fansly|escort|adult|nude|milf|tube8"
    r"|beeg|hclips|hdzog|jav|literotica|imagefap|manyvids|clips4sale|iwara|kemono|coomer"
    r"|camwhores|xozilla|thothub)"
)
BANK = re.compile(
    r"(bank|chase\.com|wellsfargo|capitalone|citi\.com|hsbc|barclays|santander|tinkoff|tbank"
    r"|vtb\.ru|bbva|natwest|lloyds|usaa|schwab|fidelity|vanguard|americanexpress|bnpparibas"
    r"|creditagricole|societegenerale|scotiabank|commbank|westpac|icici|hdfc|itau|bradesco"
    r"|nubank|revolut|monzo|sparkasse|commerzbank|unicredit|intesasanpaolo|raiffeisen)"
)


# The brand key is the first label (google.de -> google). These share a first label with a
# higher-ranked site but are a different brand, so they are kept.
DISTINCT_BRANDS = {
    "archive.org",  # Internet Archive, not archive.today (archive.ph)
    "t.co",  # X's link shortener, not Telegram (t.me)
    "yahoo.co.jp",  # Yahoo! JAPAN, run by LY Corporation, not Yahoo
}


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "scrapeability-index list builder"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def load_tranco(list_id: str) -> list[tuple[int, str]]:
    raw = fetch(f"https://tranco-list.eu/download_daily/{list_id}")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        text = z.read(z.namelist()[0]).decode()
    return [(int(r), d) for r, d in csv.reader(io.StringIO(text))]


def load_crux(month: str) -> dict[str, int]:
    url = f"https://raw.githubusercontent.com/zakird/crux-top-lists/main/data/global/{month}.csv.gz"
    text = gzip.decompress(fetch(url)).decode()
    reader = csv.reader(io.StringIO(text))
    next(reader)
    return {origin: int(rank) for origin, rank in reader}


def rule_reason(domain: str) -> str | None:
    if GOV.search(domain):
        return "government"
    if ADULT.search(domain):
        return "adult"
    if BANK.search(domain):
        return "bank"
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tranco-id", required=True)
    ap.add_argument("--crux-month", required=True, help="YYYYMM")
    ap.add_argument("--count", type=int, default=500)
    args = ap.parse_args()

    manual = {
        row["domain"]: row["reason"]
        for row in csv.DictReader(open(ROOT / "sites" / "manual-exclusions.csv"))
    }
    crux = load_crux(args.crux_month)
    kept: list[dict] = []
    excluded: list[dict] = []
    brands: set[str] = set()

    for rank, domain in load_tranco(args.tranco_id):
        if len(kept) >= args.count:
            break
        origins = [o for o in (f"https://{domain}", f"https://www.{domain}") if o in crux]
        if not origins:
            continue  # not a page people open in Chrome: infrastructure, API host, tracker
        origin = min(origins, key=lambda o: crux[o])
        brand = domain.split(".")[0]
        reason = rule_reason(domain) or manual.get(domain)
        if not reason and brand in brands and domain not in DISTINCT_BRANDS:
            reason = "duplicate-brand"
        if reason:
            excluded.append({"tranco_rank": rank, "domain": domain, "reason": reason})
            continue
        if domain not in DISTINCT_BRANDS:
            brands.add(brand)
        kept.append(
            {"tranco_rank": rank, "domain": domain, "url": origin + "/", "crux_bucket": crux[origin]}
        )

    out = ROOT / "sites"
    with open(out / "sites.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["tranco_rank", "domain", "url", "crux_bucket"])
        w.writeheader()
        w.writerows(kept)
    with open(out / "excluded.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["tranco_rank", "domain", "reason"])
        w.writeheader()
        w.writerows(excluded)
    with open(out / "SOURCE.txt", "w") as f:
        f.write(
            f"tranco_list_id={args.tranco_id}\n"
            f"tranco_url=https://tranco-list.eu/list/{args.tranco_id}\n"
            f"crux_month={args.crux_month}\n"
            f"crux_url=https://github.com/zakird/crux-top-lists/blob/main/data/global/{args.crux_month}.csv.gz\n"
            f"count={len(kept)}\n"
        )
    print(f"kept {len(kept)}, excluded {len(excluded)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
