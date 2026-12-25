"""The three browser methods.

chromium     Playwright's bundled Chromium, headless, no changes. The default a tutorial gives you.
patchright   Patchright (a Playwright fork that hides automation leaks) driving real Google
             Chrome with a window (under Xvfb on CI). The usual "stealth" setup.
residential  The same Patchright setup through a ProxyHat residential IP (US, one sticky IP
             per site). Run only on sites that `patchright` could not open, so it answers one
             question: is the datacenter IP the thing that gets you blocked?

Every site gets a fresh browser profile. Images, media, fonts and stylesheets are not downloaded: it keeps
the run fast and the residential traffic small, and anti-bot scripts do not need them.
We judge the page once its HTML is parsed (plus SETTLE_S for an instant script redirect).
If it is a challenge or a block we keep watching for CHALLENGE_WAIT_S: many challenges
(Cloudflare, Akamai, AWS WAF) pass on their own in a real browser within a few seconds.
If one did, the result says resolved=True. We do not wait for the full page load: a site that
served its real HTML has let us in, and the rest is traffic we would only pay for.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import sys
import tempfile
import time
from urllib.parse import unquote, urlsplit

from .common import TIMEOUT_S, Result
from .detect import CHALLENGE, OK, Observation, classify

BLOCKED_TYPES = {"image", "media", "font", "stylesheet"}
SETTLE_S = 0.5  # after DOMContentLoaded, for an instant script redirect
CHALLENGE_WAIT_S = 15.0  # how long we give an interstitial to clear itself
POLL_S = 2.5
QUOTA_ERROR = "proxy-quota-exhausted"
SKIP_BUDGET = "skipped-budget"
SITE_CAP_BYTES = 6_000_000  # residential: a site past this is cut off (budget guard)
MIN_START_BYTES = 1_000_000  # do not start a residential visit with less allowance than this


def proxy_from_env() -> dict | None:
    """PROXYHAT_PROXY_URL=http://<sub-user>:<password>@gate.proxyhat.com:8080"""
    raw = os.environ.get("PROXYHAT_PROXY_URL", "").strip()
    if not raw:
        return None
    u = urlsplit(raw)
    if not (u.hostname and u.username and u.password):
        raise SystemExit("PROXYHAT_PROXY_URL must look like http://user:pass@host:port")
    country = os.environ.get("RESIDENTIAL_COUNTRY", "us")
    return {
        "server": f"{u.scheme}://{u.hostname}:{u.port or 8080}",
        "username": unquote(u.username),
        "password": unquote(u.password),
        "country": country,
    }


class CountingRelay:
    """A TCP pipe from 127.0.0.1 to the proxy gateway that counts every byte, both ways.

    Chrome talks to the gateway through it unchanged (CONNECT, proxy auth, TLS), so the count
    is what the proxy sees: page requests plus Chrome's own background traffic. One relay per
    site gives the exact residential traffic of that site, and the budget uses it.
    """

    def __init__(self, upstream: str, limit: int | None = None):
        u = urlsplit(upstream)
        self.up_host, self.up_port = u.hostname, u.port or 8080
        self.bytes = 0
        self.limit = limit  # past this many bytes every connection is cut
        self.over = False
        self.quota_exhausted = False  # the gateway answered 402: the sub-user's traffic is used up
        self._writers: set[asyncio.StreamWriter] = set()
        self._server = None
        self.port = 0

    async def start(self) -> str:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{self.port}"

    async def _handle(self, r: asyncio.StreamReader, w: asyncio.StreamWriter):
        try:
            ur, uw = await asyncio.wait_for(asyncio.open_connection(self.up_host, self.up_port), 15)
        except Exception:
            w.close()
            return
        self._writers.update((w, uw))

        async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter, from_gateway: bool):
            # Until the gateway answers CONNECT with 200, its replies are plain HTTP: a 407 for the
            # first unauthenticated CONNECT, then (same connection) 200 or 402. After 200 it is TLS.
            tunnel = False
            try:
                while data := await src.read(65536):
                    if from_gateway and not tunnel:
                        if data[:12] in (b"HTTP/1.1 402", b"HTTP/1.0 402"):
                            self.quota_exhausted = True
                        elif data[:12] in (b"HTTP/1.1 200", b"HTTP/1.0 200"):
                            tunnel = True
                    self.bytes += len(data)
                    if self.limit is not None and self.bytes > self.limit:
                        self.over = True
                        self._cut()
                        return
                    dst.write(data)
                    await dst.drain()
            except Exception:
                pass
            finally:
                dst.close()

        await asyncio.gather(pipe(r, uw, False), pipe(ur, w, True))
        self._writers.difference_update((w, uw))

    def _cut(self):
        for w in list(self._writers):
            w.close()

    async def close(self):
        if self._server:
            self._server.close()
        self._cut()


class _Tracker:
    """Main-frame document responses and transferred bytes for one page."""

    def __init__(self, page):
        self.page = page
        self.main_response = None
        self.transfer = 0
        self._pending: list[asyncio.Task] = []
        page.on("response", self._on_response)
        page.on("requestfinished", self._on_finished)

    def _on_response(self, resp):
        req = resp.request
        if req.resource_type == "document" and req.frame == self.page.main_frame:
            self.main_response = resp

    def _on_finished(self, req):
        self._pending.append(asyncio.ensure_future(self._size(req)))

    async def _size(self, req):
        try:
            s = await req.sizes()
            self.transfer += s["requestHeadersSize"] + s["responseHeadersSize"] + max(s["responseBodySize"], 0)
        except Exception:
            pass

    async def settle(self):
        if self._pending:
            await asyncio.gather(*self._pending, return_exceptions=True)
            self._pending.clear()


async def _observe(ctx, page, tracker: _Tracker) -> Observation:
    resp = tracker.main_response
    headers: dict[str, str] = {}
    status = None
    if resp is not None:
        status = resp.status
        try:
            headers = {k.lower(): v.replace("\n", ", ") for k, v in (await resp.all_headers()).items()}
        except Exception:
            headers = {k.lower(): v for k, v in resp.headers.items()}
    try:
        body = await page.content()
    except Exception:  # navigating right now; try once more
        await asyncio.sleep(1)
        body = await page.content()
    # Only the cookies this page's own URL gets: an embedded widget on another domain sets its
    # vendor's cookies too (__cf_bm above all), and those say nothing about the site.
    cookies = [c["name"] for c in await ctx.cookies(page.url)]
    return Observation(status=status, headers=headers, cookies=cookies, body=body, final_url=page.url)


async def _visit(launch, site: dict, method: str, proxy: dict | None,
                 cap: int = SITE_CAP_BYTES) -> Result:
    url = site["url"]
    t0 = time.monotonic()
    relay = CountingRelay(proxy["server"], cap) if proxy else None
    res: Result | None = None
    with tempfile.TemporaryDirectory(prefix="si-") as profile:
        ctx = None
        try:
            ctx = await launch(profile, await relay.start() if relay else None)
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()

            async def block(route):
                if route.request.resource_type in BLOCKED_TYPES:
                    await route.abort()
                else:
                    await route.continue_()

            await page.route("**/*", block)
            tracker = _Tracker(page)
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=TIMEOUT_S * 1000)
            except Exception as e:
                if tracker.main_response is None:
                    raise
                _ = e  # got a document but load stalled: still judge what we have
            await asyncio.sleep(SETTLE_S)  # let an instant script redirect happen
            obs = await _observe(ctx, page, tracker)
            first = classify(obs)
            resolved = False
            if first.outcome != OK:
                deadline = time.monotonic() + CHALLENGE_WAIT_S
                while time.monotonic() < deadline:
                    await asyncio.sleep(POLL_S)
                    obs = await _observe(ctx, page, tracker)
                    if classify(obs).outcome == OK:
                        resolved = first.outcome == CHALLENGE
                        break
            await tracker.settle()
            if relay and relay.quota_exhausted:
                raise RuntimeError(QUOTA_ERROR)
            ms = int((time.monotonic() - t0) * 1000)
            sent = relay.bytes if relay else tracker.transfer  # the context closes in finally, with a timeout
            res = Result.from_observation(site["domain"], url, method, obs, ms, sent, resolved)
            return res
        except Exception as e:
            ms = int((time.monotonic() - t0) * 1000)
            msg = str(e).split("\n")[0]
            if "ERR_TOO_MANY_REDIRECTS" in msg:
                err = "redirect-loop"
            else:
                err = "timeout" if "Timeout" in msg else (msg.split(" at ")[0][:80] or type(e).__name__)
            if relay and relay.quota_exhausted:
                err = QUOTA_ERROR
            obs = Observation(status=None, final_url=url, error=err)
            res = Result.from_observation(site["domain"], url, method, obs, ms, relay.bytes if relay else None)
            return res
        finally:
            if ctx is not None:
                try:
                    await asyncio.wait_for(ctx.close(), 15)
                except Exception:
                    pass
            if relay:
                await relay.close()
                if res is not None:
                    res.transfer_bytes = relay.bytes  # include what the browser sent while closing


async def run(method: str, sites: list[dict], concurrency: int = 4,
              budget_bytes: int | None = None, on_result=None) -> list[Result]:
    """on_result(result) is called as each site finishes, so a run that is killed half-way
    still leaves the results (and the residential traffic) it got so far."""
    if method == "chromium":
        from playwright.async_api import async_playwright
    else:
        from patchright.async_api import async_playwright

    proxy = proxy_from_env() if method == "residential" else None
    if method == "residential" and proxy is None:
        raise SystemExit("residential needs PROXYHAT_PROXY_URL")

    results: list[Result | None] = [None] * len(sites)
    spent = 0
    reserved = 0  # allowance held by visits in flight, so parallel visits cannot overshoot the budget
    quota_gone = False
    sem = asyncio.Semaphore(concurrency)

    async with async_playwright() as pw:

        async def launch(profile: str, proxy_server: str | None):
            if method == "chromium":
                return await pw.chromium.launch_persistent_context(profile, headless=True)
            kwargs = dict(channel="chrome", headless=False, no_viewport=True)
            if proxy:
                sid = secrets.token_hex(8)
                kwargs["proxy"] = {
                    "server": proxy_server,
                    "username": f"{proxy['username']}-country-{proxy['country']}-sid-{sid}-ttl-10m",
                    "password": proxy["password"],
                }
            return await pw.chromium.launch_persistent_context(profile, **kwargs)

        async def one(i: int, site: dict):
            nonlocal spent, reserved, quota_gone
            async with sem:
                cap = SITE_CAP_BYTES
                if budget_bytes is not None:
                    # Visits in flight usually spend far less than they hold: wait for them
                    # before calling the budget spent.
                    while reserved and budget_bytes - spent - reserved < MIN_START_BYTES and not quota_gone:
                        await asyncio.sleep(0.2)
                    cap = min(cap, budget_bytes - spent - reserved)
                if quota_gone or cap < MIN_START_BYTES:
                    obs = Observation(status=None, final_url=site["url"], error=SKIP_BUDGET)
                    results[i] = Result.from_observation(site["domain"], site["url"], method, obs, 0)
                    return
                reserved += cap
                try:
                    r = await _visit(launch, site, method, proxy, cap)
                finally:
                    reserved -= cap
                spent += r.transfer_bytes or 0
                if r.reason == QUOTA_ERROR:
                    quota_gone = True
                    print("::warning::ProxyHat gateway answered 402: the sub-user's traffic is used up. "
                          "Residential stopped for today.", file=sys.stderr)
                results[i] = r
                if on_result:
                    on_result(r)

        await asyncio.gather(*(one(i, s) for i, s in enumerate(sites)))
    return [r for r in results if r is not None]
