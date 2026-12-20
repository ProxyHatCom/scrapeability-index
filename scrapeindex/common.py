"""Shared types and helpers: the result record every method writes."""

from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .detect import Observation, classify

ROOT = Path(__file__).resolve().parent.parent

# The HTTP methods send the same headers a desktop Chrome sends, so they differ from the
# browsers only in TLS/HTTP2 fingerprint and in not running JavaScript.
CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/154.0.0.0 Safari/537.36"
)
BROWSER_HEADERS = {
    "User-Agent": CHROME_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Upgrade-Insecure-Requests": "1",
}

# Every method in the order a scraper would try them: cheapest first.
METHODS = ["curl", "curl_cffi", "chromium", "patchright", "residential"]
IP_TYPE = {m: ("residential" if m == "residential" else "datacenter") for m in METHODS}

TIMEOUT_S = 25


@dataclass
class Result:
    domain: str
    url: str
    method: str
    ip_type: str
    outcome: str
    reason: str
    vendors: str  # "|"-joined
    captcha: str
    status: int | None
    html_bytes: int
    transfer_bytes: int | None
    time_ms: int
    final_url: str
    resolved: bool = False  # a browser saw a challenge first and got through it by waiting

    @classmethod
    def from_observation(
        cls,
        domain: str,
        url: str,
        method: str,
        obs: Observation,
        time_ms: int,
        transfer_bytes: int | None = None,
        resolved: bool = False,
    ) -> "Result":
        v = classify(obs)
        return cls(
            domain=domain,
            url=url,
            method=method,
            ip_type=IP_TYPE[method],
            outcome=v.outcome,
            reason=v.reason,
            vendors="|".join(v.vendors),
            captcha=v.captcha or "",
            status=obs.status,
            html_bytes=len(obs.body.encode("utf-8", "ignore")),
            transfer_bytes=transfer_bytes,
            time_ms=time_ms,
            final_url=obs.final_url,
            resolved=resolved,
        )


def load_sites(path: Path | None = None) -> list[dict]:
    with open(path or ROOT / "sites" / "sites.csv") as f:
        return list(csv.DictReader(f))


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with open(path) as f:
        for line in f:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass  # blank, or the torn last line of a run that was killed
    return rows
