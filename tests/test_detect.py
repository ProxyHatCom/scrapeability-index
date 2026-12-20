"""The classifier on synthetic responses, one per vendor and rule. Bodies are minimal stand-ins
for what each vendor serves; the markers are the ones detect.py looks for."""

import pytest

from scrapeindex.detect import BLOCKED, CHALLENGE, ERROR, OK, Observation, classify

BIG = "<html><head><title>Shop</title></head><body>" + "x" * 80_000 + "</body></html>"


def obs(status=200, body="<html><title>Home</title><body>hello</body></html>", headers=None, cookies=None,
        url="https://example.org/", error=None):
    return Observation(status=status, headers=headers or {}, cookies=cookies or [], body=body,
                       final_url=url, error=error)


CASES = [
    # name, observation, outcome, reason, vendor
    ("plain ok", obs(), OK, "http-200", None),
    ("big page with challenge words is still ok",
     obs(body=BIG + "<p>please verify you are human</p>"), OK, "http-200", None),
    ("network error", obs(status=None, error="timeout"), ERROR, "timeout", None),
    ("cloudflare managed challenge",
     obs(403, "<html><title>Just a moment...</title><script>window._cf_chl_opt={}</script>",
         {"server": "cloudflare", "cf-mitigated": "challenge", "cf-ray": "1"}),
     CHALLENGE, "cloudflare-challenge", "cloudflare"),
    ("cloudflare 1020",
     obs(403, "<title>Access denied | x used Cloudflare</title>error code: 1020", {"server": "cloudflare"}),
     BLOCKED, "cloudflare-block", "cloudflare"),
    ("datadome captcha",
     obs(403, '<iframe src="https://geo.captcha-delivery.com/captcha/?x"></iframe>', {"x-datadome": "protected"},
         ["datadome"]),
     CHALLENGE, "datadome-captcha", "datadome"),
    ("datadome on a normal page", obs(200, BIG, {"x-datadome": "protected"}, ["datadome"]), OK, "http-200",
     "datadome"),
    ("perimeterx press and hold",
     obs(403, '<div id="px-captcha"></div>Press & Hold', cookies=["_pxhd"]),
     CHALLENGE, "perimeterx-captcha", "perimeterx"),
    ("kasada 429", obs(429, "<script>KPSDK</script>", {"x-kpsdk-ct": "a"}), CHALLENGE, "kasada-challenge", "kasada"),
    ("imperva incident",
     obs(200, "<html>Request unsuccessful. Incapsula incident ID: 123</html>", cookies=["visid_incap_1"]),
     BLOCKED, "imperva-block", "imperva"),
    ("akamai reference block",
     obs(403, "<H1>Access Denied</H1>Reference #18.abc https://errors.edgesuite.net/18", {"server": "AkamaiGHost"}),
     BLOCKED, "akamai-block", "akamai"),
    ("akamai bm-verify",
     obs(200, '<html><script>var bm-verify="x"</script></html>', cookies=["_abck", "bm_sz"]),
     CHALLENGE, "akamai-challenge", "akamai"),
    ("aws waf challenge", obs(202, "<html></html>", {"x-amzn-waf-action": "challenge"}),
     CHALLENGE, "aws-waf-challenge", "aws-waf"),
    ("vercel checkpoint", obs(429, "<title>Vercel Security Checkpoint</title>", {"x-vercel-mitigated": "challenge"}),
     CHALLENGE, "vercel-challenge", "vercel"),
    ("google sorry", obs(429, "<html>unusual traffic</html>", url="https://www.google.com/sorry/index?continue=x"),
     CHALLENGE, "google-unusual-traffic", None),
    ("yandex captcha", obs(200, "<title>Вы не робот?</title>", url="https://ya.ru/showcaptcha?x"),
     CHALLENGE, "yandex-captcha", None),
    ("generic challenge title", obs(200, "<title>Checking your browser</title>"), CHALLENGE, "challenge-page", None),
    ("redirect loop", obs(307, ""), ERROR, "redirect-loop", None),
    ("vercel deny", obs(403, "", {"x-vercel-mitigated": "deny"}), BLOCKED, "vercel-deny", "vercel"),
    ("404 is an error, not a block", obs(404, "<title>Not found</title>"), ERROR, "http-404", None),
    ("502 is an error", obs(502, ""), ERROR, "http-502", None),
    ("403 plain", obs(403, "<title>Nope</title>"), BLOCKED, "http-403", None),
    ("451 geo", obs(451, "<html></html>"), BLOCKED, "geo-block", None),
    ("geo text on 403", obs(403, "<p>This service is not available in your country</p>"), BLOCKED, "geo-block", None),
    ("custom status 498", obs(498, ""), BLOCKED, "http-498", None),
    ("200 block page", obs(200, "<title>Access Denied</title>"), BLOCKED, "block-page", None),
]


@pytest.mark.parametrize("name,o,outcome,reason,vendor", CASES, ids=[c[0] for c in CASES])
def test_classify(name, o, outcome, reason, vendor):
    v = classify(o)
    assert (v.outcome, v.reason) == (outcome, reason)
    if vendor:
        assert vendor in v.vendors


def test_captcha_kind_is_reported():
    v = classify(obs(403, '<title>Just a moment</title><div class="cf-turnstile"></div>', {"cf-mitigated": "challenge"}))
    assert v.captcha == "turnstile"
    v = classify(obs(200, '<title>Security check</title><script src="https://www.google.com/recaptcha/api.js">'))
    assert (v.outcome, v.captcha) == (CHALLENGE, "recaptcha")


def test_vendor_from_cookie_only_does_not_block():
    v = classify(obs(200, BIG, cookies=["__cf_bm", "_abck", "_px3"]))
    assert v.outcome == OK
    assert {"cloudflare", "akamai", "perimeterx"} <= set(v.vendors)
