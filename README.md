# Scrapeability Index

Which popular websites refuse automated requests, and what actually gets through.
Every day a GitHub Actions run opens the homepages of 500 of the most visited websites five ways,
from a plain HTTP request to a stealth browser on a residential IP, and publishes the result as open data.

**Browse it:** https://proxyhatcom.github.io/scrapeability-index/ (search a site, see what it takes to open it)

<!-- stats:start -->
**24% of the top 500 websites refuse a plain HTTP request.** 11% still refuse a stealth browser on a datacenter IP; a residential IP opened 36 of the 50 we have retried.

Run of 2026-12-26 · 465 sites reached · 27 skipped by robots.txt · Tranco list 29479

| Method | IP | Refused (challenge or block) |
|---|---|---|
| curl with Chrome headers | datacenter | 109 of 460 (24%) |
| curl_cffi (Chrome TLS fingerprint) | datacenter | 72 of 465 (15%) |
| Headless Chromium (Playwright) | datacenter | 113 of 457 (25%) |
| Stealth Chrome (Patchright) | datacenter | 50 of 464 (11%) |
| Stealth Chrome via ProxyHat | residential | 14 of 50 retried (28%) |

Residential retries run under a daily traffic budget, so the residential numbers are the latest result of each site the datacenter stealth browser could not open; every result carries its date (`as_of`).

Anti-bot vendors seen most: cloudflare 132, akamai 68, datadome 12, aws-waf 11, perimeterx 10, kasada 5.
<!-- stats:end -->

![Share of the top websites that refuse each method](data/chart.svg)

## The five methods

Each method is a rung on a ladder. A site "needs" the cheapest rung that got its real homepage.

| Column | What it is | IP |
|---|---|---|
| `curl` | curl with a Chrome User-Agent and Chrome headers. What a script with requests, axios or fetch looks like. | GitHub runner (datacenter) |
| `curl_cffi` | [curl_cffi](https://github.com/lexiforest/curl_cffi) impersonating Chrome: same TLS and HTTP/2 fingerprint as the browser, no JavaScript. | GitHub runner (datacenter) |
| `chromium` | Playwright's bundled Chromium, headless, no changes. The default a tutorial gives you. | GitHub runner (datacenter) |
| `patchright` | [Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) driving real Google Chrome with a window (under Xvfb). The usual "stealth" setup. | GitHub runner (datacenter) |
| `residential` | The same stealth Chrome through a residential IP from [ProxyHat](https://proxyhat.com/?utm_source=github&utm_medium=referral&utm_campaign=scrapeability-index) (US, one sticky IP per site). | Residential |

The `residential` column only runs on sites the stealth browser could not open from the runner,
so it answers one question: is the datacenter IP the thing that gets you blocked?
It runs under a fixed traffic budget, so on a given day it retries the sites it has never tried first,
then the ones with the oldest result; every residential result carries the date it was taken (`as_of`).
ProxyHat has residential IPs in 150+ countries; this index uses US IPs only.

## How to read the data

Every result has an **outcome**:

| Outcome | Meaning |
|---|---|
| `ok` | The real page: 2xx or 3xx, no challenge or block markers. |
| `challenge` | An interstitial we did not get past: JavaScript check, CAPTCHA, "press and hold". |
| `blocked` | A refusal: 401, 403, 429, 451 or a 5xx block page, "access denied", a geo block. |
| `error` | No usable response: DNS, TLS, timeout, connection reset, redirect loop, 404. Not counted as a refusal. |
| `skipped` | Not opened on purpose: robots.txt disallows it, or the residential traffic budget ran out. |

**Refused** = `challenge` + `blocked`. Every percentage is per method, over the sites that method got an
answer from (`ok`, `challenge` or `blocked`); errors and skips are left out, and a method that did not run
shows no number rather than 0%. In `history.csv`, `ok_pct` uses the same base, so refused = 100 − `ok_pct`.
The residential numbers count the latest residential result of each site (see `as_of`), not only today's.

`vendors` is the anti-bot or WAF product we could see on the response (headers, cookies, script hosts):
Akamai, Cloudflare, DataDome, PerimeterX (HUMAN), Kasada, Imperva, AWS WAF, DDoS-Guard, Qrator and others.
A site counts as Cloudflare when an HTTP client saw it or a browser got a Cloudflare challenge. In the daily
files up to 2026-12-24, browser `vendors` also counted every cookie in the profile, embedded third parties
included, so they can name a vendor the site itself does not use. This applies to the `vendors` column of the
browser rows in the CSV and, in the JSON, to `vendors` of the browser results and of the site as a whole.
Seeing a vendor does not mean the request was blocked: most protected sites serve the real page to clients they trust.
`captcha` names the CAPTCHA widget when one was shown. `resolved` is `true` when a browser saw a challenge
that passed on its own within 15 seconds.

### Files

| File | What is in it |
|---|---|
| [`data/latest.json`](data/latest.json) | The latest result of every site and method. This is what the web page reads. |
| [`data/history.csv`](data/history.csv) | One row per day and method: sites, ok, challenge, blocked, error, skipped, ok_pct. |
| `data/daily/YYYY-MM-DD.csv` | One row per site and method for that day (long format): outcome, reason, vendors, captcha, HTTP status, HTML size, residential traffic, time. |
| `data/daily/YYYY-MM-DD.json` | The same day, one object per site. Only what was measured that day: residential results from earlier days are in `latest.json`. |
| `data/residential-traffic.csv` | Residential bytes per workflow run. The monthly traffic cap is counted from it. |
| [`sites/sites.csv`](sites/sites.csv) | The 500 sites, with Tranco rank and the homepage URL. |
| [`sites/excluded.csv`](sites/excluded.csv) | Sites we left out, with the reason. |

Git history is the archive: every daily run is one commit.

```python
import pandas as pd

hist = pd.read_csv("https://raw.githubusercontent.com/ProxyHatCom/scrapeability-index/main/data/history.csv")
print(hist.pivot(index="date", columns="method", values="ok_pct").tail())
```

## Methodology

What the first five runs showed: [Here is what gets refused](https://proxyhat.com/blog/popular-websites-refuse-scrapers-data?utm_source=github&utm_medium=referral&utm_campaign=scrapeability-index).

- **Site list.** [Tranco](https://tranco-list.eu/) list (the ID is in [`sites/SOURCE.txt`](sites/SOURCE.txt)),
  kept only where the domain's homepage is in the [Chrome UX Report](https://github.com/zakird/crux-top-lists)
  global top list for the same period. That drops API hosts, CDNs and trackers nobody opens as a page,
  and tells us whether the homepage lives on `www.` or the bare domain. Adult, banking, government
  and similar sites are left out, and each brand appears once. The list is rebuilt from the same inputs with
  [`scripts/build_sites.py`](scripts/build_sites.py).
- **Homepages only, robots.txt respected.** Before each run we read every site's robots.txt (RFC 9309, user-agent
  token `ScrapeabilityIndex`). A disallowed homepage is not opened by any method. One homepage visit per site per method per day.
- **Fresh state.** Every browser visit starts with an empty profile. Images, media, fonts and stylesheets are not
  downloaded; anti-bot scripts do not need them. A browser result is judged once the HTML is parsed; a challenge or
  block page gets 15 more seconds to pass on its own.
- **Where it runs.** GitHub-hosted Ubuntu runners, so the first four columns are datacenter IPs (Microsoft Azure or
  AWS, depending on the runner). Runner IPs change between days, which is part of the noise.
- **Classification.** [`scrapeindex/detect.py`](scrapeindex/detect.py) holds every rule, each one covered by
  [`tests/test_detect.py`](tests/test_detect.py). If a site is classified wrong, open an issue with the domain and
  the date.
- **What this is not.** A homepage is the easiest page of a site; search, product and API pages are often
  protected harder. A pass here means the front door opened once, not that a site can be crawled.
  We compare methods and IP types, not proxy providers.

## Run it yourself

```bash
uv sync
uv run playwright install --only-shell chromium   # for the chromium column
uv run python -m scrapeindex prepare --out out/targets.json --limit 20
uv run python -m scrapeindex fetch --method curl_cffi --targets out/targets.json --out out/curl_cffi.jsonl
uv run python -m scrapeindex aggregate --date "$(date -u +%F)" --in out/
```

The `patchright` column needs Google Chrome installed (and a display, or `xvfb-run`).
The `residential` column reads a proxy from `PROXYHAT_PROXY_URL=http://user:pass@gate.proxyhat.com:8080`;
any HTTP proxy in that form works.

## License

Data (`data/`, `sites/`): [CC BY 4.0](LICENSE-DATA). Credit "Scrapeability Index by ProxyHat" with a link to this repository.
Code: [MIT](LICENSE).
