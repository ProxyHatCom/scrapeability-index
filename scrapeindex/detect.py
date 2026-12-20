"""Classify one homepage response: which anti-bot vendor is on it, and did it let us in.

Pure functions only, so every rule is covered by tests/test_detect.py.

Vendor = the anti-bot or WAF product we can see (headers, cookies, script hosts).
Seeing a vendor does not mean we were blocked: most protected sites serve the real
page to clients they trust. Outcome says what actually happened:

    ok         the real page (2xx/3xx, no challenge or block markers)
    challenge  an interstitial we did not get past: JS check, CAPTCHA, "press and hold"
    blocked    a refusal: 401/403/429/451/5xx with a block page, "access denied", geo block
    error      no usable response: DNS, TLS, timeout, connection reset
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

OK, CHALLENGE, BLOCKED, ERROR = "ok", "challenge", "blocked", "error"

# How far into the body we look. Block pages are small; real pages put markers in <head>.
BODY_SCAN = 400_000


@dataclass
class Observation:
    status: int | None
    headers: dict[str, str] = field(default_factory=dict)  # lower-case names, joined values
    cookies: list[str] = field(default_factory=list)  # cookie names
    body: str = ""
    final_url: str = ""
    error: str | None = None


@dataclass
class Verdict:
    outcome: str
    vendors: list[str]
    reason: str  # short machine-readable why: e.g. "cloudflare-js-challenge", "http-403"
    captcha: str | None = None  # recaptcha, hcaptcha, turnstile, datadome, px-press-hold, ...


def _h(obs: Observation, name: str) -> str:
    return obs.headers.get(name, "").lower()


def _has_cookie(obs: Observation, *prefixes: str) -> bool:
    return any(c.lower().startswith(p) for c in obs.cookies for p in prefixes)


def _title(body: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", body[:200_000], re.I | re.S)
    return re.sub(r"\s+", " ", m.group(1)).strip().lower() if m else ""


# --- vendor fingerprints -------------------------------------------------------------


def vendors(obs: Observation) -> list[str]:
    b = obs.body[:BODY_SCAN]
    bl = b.lower()
    found: list[str] = []

    def add(name: str) -> None:
        if name not in found:
            found.append(name)

    server = _h(obs, "server")
    if "cloudflare" in server or "cf-ray" in obs.headers or _has_cookie(obs, "__cf_bm", "cf_clearance"):
        add("cloudflare")
    if (
        "x-datadome" in obs.headers
        or "x-dd-b" in obs.headers
        or _has_cookie(obs, "datadome")
        or "captcha-delivery.com" in bl
        or "js.datadome.co" in bl
    ):
        add("datadome")
    if (
        "akamaighost" in server
        or "akamai-grn" in obs.headers
        or _has_cookie(obs, "_abck", "bm_sz", "ak_bmsc", "bm_sv")
        or "errors.edgesuite.net" in bl
    ):
        add("akamai")
    if (
        _has_cookie(obs, "_px3", "_pxhd", "_pxvid", "pxcts", "_px2")
        or "px-captcha" in bl
        or "px-cdn.net" in bl
        or "perimeterx" in bl
        or "window._pxappid" in bl
    ):
        add("perimeterx")
    if any(k.startswith("x-kpsdk") for k in obs.headers) or "kpsdk" in bl:
        add("kasada")
    if (
        _has_cookie(obs, "visid_incap_", "incap_ses_", "nlbi_", "reese84")
        or "x-iinfo" in obs.headers
        or "imperva" in _h(obs, "x-cdn")
        or "incapsula" in _h(obs, "x-cdn")
        or "_incapsula_resource" in bl
        or "incapsula incident id" in bl
    ):
        add("imperva")
    if (
        "x-amzn-waf-action" in obs.headers
        or _has_cookie(obs, "aws-waf-token")
        or "awswaf.com" in bl
        or "awswafintegration" in bl
    ):
        add("aws-waf")
    if "x-vercel-mitigated" in obs.headers or "vercel security checkpoint" in bl:
        add("vercel")
    if "qrator" in server or _has_cookie(obs, "qrator_"):
        add("qrator")
    if "ddos-guard" in server or _has_cookie(obs, "__ddg"):
        add("ddos-guard")
    if "_____tmd_____" in bl or "x5sec" in bl or _has_cookie(obs, "x5sec"):
        add("alibaba")
    return found


# --- challenge and block markers -----------------------------------------------------

_CAPTCHAS = [
    ("turnstile", ("challenges.cloudflare.com/turnstile", "cf-turnstile")),
    ("hcaptcha", ("hcaptcha.com/1/api.js", "h-captcha")),
    ("recaptcha", ("google.com/recaptcha", "recaptcha/api.js", "g-recaptcha")),
    ("geetest", ("geetest",)),
    ("arkose", ("arkoselabs.com", "funcaptcha")),
    ("yandex-smartcaptcha", ("smartcaptcha", "showcaptcha")),
]


def _captcha(bl: str, url: str) -> str | None:
    for name, needles in _CAPTCHAS:
        if any(n in bl or n in url for n in needles):
            return name
    return None


_BLOCK_TITLES = (
    "access denied",
    "attention required! | cloudflare",
    "request rejected",
    "request blocked",
    "403 forbidden",
    "forbidden",
    "blocked",
    "you have been blocked",
    "error 1020",
    "pardon our interruption",  # Imperva / Distil
)
_CHALLENGE_TITLES = (
    "just a moment",
    "one moment, please",
    "checking your browser",
    "please wait",
    "are you a robot",
    "are you human",
    "verify you are human",
    "security check",
    "vercel security checkpoint",
    "human verification",
    "bot verification",
    "captcha",
    "робот",  # Yandex, Russian sites
    "проверка",
    "доступ ограничен",
)
_CHALLENGE_TEXT = (
    "verify you are human",
    "are you a robot",
    "unusual traffic from your computer network",
    "press & hold",
    "press and hold",
    "please enable js and disable any ad blocker",
    "enable javascript and cookies to continue",
    "checking if the site connection is secure",
    "confirm you are not a robot",
    "please complete the security check",
)
_BLOCK_TEXT = (
    "access to this page has been denied",
    "you don't have permission to access",
    "you do not have permission to access",
    "the requested url was rejected",
    "request unsuccessful. incapsula",
    "sorry, you have been blocked",
    "your request has been blocked",
    "this website is using a security service to protect itself",
    "not available in your country",
    "not available in your region",
    "is not available in your location",
)

BLOCK_STATUSES = {401, 403, 405, 406, 429, 451, 503, 999}


def classify(obs: Observation) -> Verdict:
    """Decide outcome for one response. Order: errors, vendor-specific, generic."""
    found = vendors(obs)
    if obs.error or obs.status is None:
        return Verdict(ERROR, found, obs.error or "no-response")

    b = obs.body[:BODY_SCAN]
    bl = b.lower()
    url = obs.final_url.lower()
    title = _title(b)
    status = obs.status
    small = len(b) < 60_000  # interstitials are small; real homepages rarely are
    cap = _captcha(bl, url)

    def challenge(reason: str, captcha: str | None = None) -> Verdict:
        return Verdict(CHALLENGE, found, reason, captcha or cap)

    def blocked(reason: str) -> Verdict:
        return Verdict(BLOCKED, found, reason)

    # Cloudflare
    if _h(obs, "cf-mitigated") == "challenge" or "window._cf_chl_opt" in bl:
        return challenge("cloudflare-challenge")
    if "cloudflare" in found and ("error code: 1020" in bl or "attention required! | cloudflare" in title):
        return blocked("cloudflare-block")
    # DataDome: blocked responses carry a captcha-delivery iframe
    if "datadome" in found and ("captcha-delivery.com" in bl and (status >= 400 or small)):
        return challenge("datadome-captcha", "datadome")
    # PerimeterX / HUMAN
    if "perimeterx" in found and ("px-captcha" in bl or "press & hold" in bl) and (status >= 400 or small):
        return challenge("perimeterx-captcha", "px-press-hold")
    # Kasada answers 429 with a tiny script page
    if "kasada" in found and status in (403, 429):
        return challenge("kasada-challenge")
    # Imperva / Incapsula interstitial
    if "imperva" in found and small and ("_incapsula_resource" in bl or "incapsula incident id" in bl):
        return blocked("imperva-block") if "incident id" in bl else challenge("imperva-challenge")
    # Akamai
    if "akamai" in found and status >= 400 and ("errors.edgesuite.net" in bl or "reference #" in bl):
        return blocked("akamai-block")
    if small and ("/_sec/cp_challenge" in bl or "bm-verify" in bl):
        return challenge("akamai-challenge")
    # AWS WAF
    action = _h(obs, "x-amzn-waf-action")
    if action in ("challenge", "captcha"):
        return challenge(f"aws-waf-{action}", "aws-waf" if action == "captcha" else None)
    # Vercel
    if _h(obs, "x-vercel-mitigated") == "challenge":
        return challenge("vercel-challenge")
    if _h(obs, "x-vercel-mitigated") == "deny":
        return blocked("vercel-deny")
    # Alibaba "punish" slider
    if "alibaba" in found and ("_____tmd_____/punish" in url or "_____tmd_____/punish" in bl):
        return challenge("alibaba-slider")
    # Google "sorry" page and Yandex captcha
    if "/sorry/" in url and "google." in url:
        return challenge("google-unusual-traffic", "recaptcha")
    if "showcaptcha" in url or "/checkcaptcha" in url:
        return challenge("yandex-captcha", "yandex-smartcaptcha")
    # DDoS-Guard / Qrator interstitials
    if "ddos-guard" in found and small and ("ddos-guard" in title or "checking your browser" in bl):
        return challenge("ddos-guard-challenge")
    if "qrator" in found and status in (401, 403, 429):
        return blocked("qrator-block")

    # Generic rules for everything else
    if small and any(t in title for t in _CHALLENGE_TITLES):
        return challenge("challenge-page")
    if small and any(t in bl for t in _CHALLENGE_TEXT):
        return challenge("challenge-text")
    if 300 <= status < 400:  # still a redirect after following ten of them: a loop. Browsers report
        # the same thing as ERR_TOO_MANY_REDIRECTS, so it is an error (no verdict) for every method.
        return Verdict(ERROR, found, "redirect-loop")
    if status in (404, 410, 500, 502, 504):
        return Verdict(ERROR, found, f"http-{status}")
    if status in BLOCK_STATUSES or status >= 500:
        if status == 451 or any(t in bl for t in ("not available in your country", "not available in your region")):
            return blocked("geo-block")
        return blocked(f"http-{status}")
    if status >= 400:
        return blocked(f"http-{status}")
    if small and (any(t == title or title.startswith(t) for t in _BLOCK_TITLES) or any(t in bl for t in _BLOCK_TEXT)):
        return blocked("block-page")
    return Verdict(OK, found, f"http-{status}")
