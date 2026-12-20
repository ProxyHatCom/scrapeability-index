"""robots.txt check for each homepage, following RFC 9309.

- 2xx: parse it; skip the site if our token or "*" may not fetch "/".
- 4xx (including a WAF's 403): "unavailable", so everything is allowed.
- 5xx or no answer: "unreachable", so we must assume everything is disallowed and skip.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from curl_cffi import requests
from protego import Protego

TOKEN = "ScrapeabilityIndex"


def check(url: str) -> tuple[bool, str]:
    """Return (allowed, reason)."""
    parts = urlsplit(url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    last_err = ""
    for _ in range(2):
        try:
            r = requests.get(robots_url, impersonate="chrome", timeout=20, allow_redirects=True)
        except Exception as e:  # network, TLS, timeout
            last_err = type(e).__name__
            continue
        if 200 <= r.status_code < 300:
            # Parsed whatever the Content-Type says (servers mislabel robots.txt as text/html);
            # an HTML soft-404 has no directives, so it allows everything.
            rp = Protego.parse(r.text)
            if rp.can_fetch(url, TOKEN):
                return True, "robots-allow"
            return False, "robots-disallow"
        if 400 <= r.status_code < 500:
            return True, f"robots-{r.status_code}"
        last_err = f"robots-{r.status_code}"
    return False, f"robots-unreachable:{last_err}"


def check_all(sites: list[dict], workers: int = 24) -> list[dict]:
    with ThreadPoolExecutor(workers) as ex:
        verdicts = list(ex.map(lambda s: check(s["url"]), sites))
    out = []
    for s, (ok, reason) in zip(sites, verdicts):
        out.append({**s, "robots_allowed": ok, "robots_reason": reason})
    return out
