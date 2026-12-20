"""The two non-browser methods.

curl       the curl binary on the runner (OpenSSL TLS), Chrome's headers. What a quick
           script with requests/axios/undici looks like to a server: the right User-Agent,
           the wrong TLS and HTTP/2 fingerprint, no JavaScript.
curl_cffi  curl-impersonate via curl_cffi, impersonate="chrome": Chrome's TLS and HTTP/2
           fingerprint and headers. Still no JavaScript.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from curl_cffi import requests

from .common import BROWSER_HEADERS, TIMEOUT_S, Result
from .detect import Observation


def _parse_header_dump(text: str) -> tuple[dict[str, str], list[str]]:
    """curl -D writes one header block per response in a redirect chain.
    Headers come from the last block; cookie names from all of them."""
    blocks = [b for b in text.replace("\r\n", "\n").split("\n\n") if b.strip().startswith("HTTP/")]
    cookies: list[str] = []
    headers: dict[str, str] = {}
    for i, block in enumerate(blocks):
        current: dict[str, str] = {}
        for line in block.split("\n")[1:]:
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            k, v = k.strip().lower(), v.strip()
            if k == "set-cookie":
                cookies.append(v.split("=", 1)[0].strip())
            current[k] = f"{current[k]}, {v}" if k in current else v
        if i == len(blocks) - 1:
            headers = current
    return headers, cookies


def fetch_curl(site: dict) -> Result:
    url = site["url"]
    with tempfile.TemporaryDirectory() as d:
        hdr, body = Path(d) / "h", Path(d) / "b"
        cmd = ["curl", "-sS", "-L", "--max-redirs", "10", "--max-time", str(TIMEOUT_S), "--compressed",
               "-b", "", "-D", str(hdr), "-o", str(body), "-w", "%{json}"]
        for k, v in BROWSER_HEADERS.items():
            cmd += ["-H", f"{k}: {v}"]
        cmd.append(url)
        t0 = time.monotonic()
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=TIMEOUT_S + 10)
            try:
                info = json.loads(p.stdout or "{}")
            except json.JSONDecodeError:
                info = {}
            headers, cookies = _parse_header_dump(hdr.read_text(errors="replace") if hdr.exists() else "")
            text = body.read_bytes().decode("utf-8", "replace") if body.exists() else ""
            status = info.get("http_code") or None
            err = None
            if p.returncode == 47:  # --max-redirs reached: same verdict as the other methods
                err = "redirect-loop"
            elif p.returncode != 0 and not status:
                err = f"curl-{p.returncode}"
            elif p.returncode == 28:  # timed out mid-body
                err = "timeout"
            obs = Observation(status=status, headers=headers, cookies=cookies, body=text,
                              final_url=info.get("url_effective") or url, error=err)
        except subprocess.TimeoutExpired:
            obs = Observation(status=None, final_url=url, error="timeout")
        except Exception as e:  # one odd site must not cost the whole column its results
            obs = Observation(status=None, final_url=url, error=type(e).__name__)
        ms = int((time.monotonic() - t0) * 1000)
    return Result.from_observation(site["domain"], url, "curl", obs, ms)


def fetch_curl_cffi(site: dict) -> Result:
    url = site["url"]
    t0 = time.monotonic()
    s = requests.Session(impersonate="chrome")
    try:
        r = s.get(url, timeout=TIMEOUT_S, allow_redirects=True, max_redirects=10)
        obs = Observation(
            status=r.status_code,
            headers={k.lower(): v for k, v in r.headers.items()},
            cookies=list({c.name for c in s.cookies.jar}),
            body=r.text,
            final_url=str(r.url),
        )
    except Exception as e:
        msg = str(e).lower()
        if "timed out" in msg or "timeout" in msg:
            err = "timeout"
        elif "redirect" in msg and ("maximum" in msg or "too many" in msg) or type(e).__name__ == "TooManyRedirects":
            err = "redirect-loop"
        else:
            err = type(e).__name__
        obs = Observation(status=None, final_url=url, error=err)
    finally:
        s.close()
    ms = int((time.monotonic() - t0) * 1000)
    return Result.from_observation(site["domain"], url, "curl_cffi", obs, ms)


FETCHERS = {"curl": fetch_curl, "curl_cffi": fetch_curl_cffi}


def run(method: str, sites: list[dict], concurrency: int = 16) -> list[Result]:
    fn = FETCHERS[method]
    with ThreadPoolExecutor(concurrency) as ex:
        return list(ex.map(fn, sites))
