"""Public data sources. None of them needs an API key.

- Job boards: Greenhouse and Ashby publish every open role as JSON.
- News: Google News RSS search.
- Websites: the company's own home page (title, description, visible text).

Every response is cached on disk, so a re-run is fast and a run can be replayed offline (PMA_OFFLINE=1).
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
from urllib.parse import quote_plus

import httpx

UA = "PipelineMakerAgent/1.0 (+https://github.com/; research bot, respects robots.txt)"
TTL = 6 * 3600


class Fetcher:
    def __init__(self, cache_dir: Path, offline: bool = False, ttl: int = TTL):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.offline = offline
        self.ttl = ttl
        self.client = None if offline else httpx.Client(headers={"User-Agent": UA}, timeout=15, follow_redirects=True)
        self.hits = 0
        self.fetches = 0

    def _path(self, url: str) -> Path:
        return self.cache_dir / (hashlib.sha1(url.encode()).hexdigest()[:20] + ".json")

    def get(self, url: str) -> dict:
        """Returns {"status": int, "text": str, "url": final_url}. Cached; offline mode reads the cache only."""
        p = self._path(url)
        if p.exists():
            cached = json.loads(p.read_text())
            if self.offline or time.time() - cached.get("t", 0) < self.ttl:
                self.hits += 1
                return cached
        if self.offline:
            return {"status": 0, "text": "", "url": url}
        try:
            r = self.client.get(url)
            out = {"status": r.status_code, "text": r.text[:8_000_000], "url": str(r.url), "t": time.time()}
        except httpx.HTTPError as e:
            out = {"status": 0, "text": "", "url": url, "error": str(e), "t": time.time()}
        self.fetches += 1
        p.write_text(json.dumps(out))
        return out

    def json(self, url: str):
        r = self.get(url)
        if r["status"] != 200:
            return None
        try:
            return json.loads(r["text"])
        except ValueError:
            return None


# ---------------- job boards ----------------
def _iso(s: str | None) -> str | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc).date().isoformat()
    except ValueError:
        return None


def jobs(f: Fetcher, kind: str, token: str) -> list[dict]:
    """Open roles from a public job board, normalised."""
    out = []
    if kind == "greenhouse":
        # The departments endpoint lists every job under its department without the (large) descriptions.
        d = f.json(f"https://boards-api.greenhouse.io/v1/boards/{token}/departments") or {}
        seen = set()
        for dep in d.get("departments", []):
            for j in dep.get("jobs") or []:
                if j.get("id") in seen:
                    continue
                seen.add(j.get("id"))
                out.append({"title": (j.get("title") or "").strip(), "department": dep.get("name") or "",
                            "location": (j.get("location") or {}).get("name", ""),
                            "url": j.get("absolute_url"),
                            "posted_at": _iso(j.get("first_published") or j.get("updated_at")),
                            "company": j.get("company_name")})
    elif kind == "ashby":
        d = f.json(f"https://api.ashbyhq.com/posting-api/job-board/{token}") or {}
        for j in d.get("jobs", []):
            if j.get("isListed") is False:
                continue
            out.append({"title": (j.get("title") or "").strip(),
                        "department": " / ".join(x for x in (j.get("department"), j.get("team")) if x),
                        "location": j.get("location") or "",
                        "url": j.get("jobUrl"),
                        "posted_at": _iso(j.get("publishedAt")),
                        "company": None})
    return out


# ---------------- news ----------------
def news(f: Fetcher, query: str, days: int = 60) -> list[dict]:
    """Google News RSS search. Returns title, source, url and date for recent items."""
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}+when:{days}d&hl=en-US&gl=US&ceid=US:en"
    r = f.get(url)
    if r["status"] != 200 or not r["text"]:
        return []
    try:
        root = ET.fromstring(r["text"])
    except ET.ParseError:
        return []
    items = []
    for it in root.iter("item"):
        title = unescape(it.findtext("title") or "")
        src = it.find("source")
        source = src.text if src is not None else ""
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3]
        try:
            date = parsedate_to_datetime(it.findtext("pubDate")).date().isoformat()
        except (TypeError, ValueError):
            date = None
        items.append({"title": title.strip(), "source": source, "url": it.findtext("link"), "date": date})
    return items


# ---------------- websites ----------------
_TAG = re.compile(r"<[^>]+>")


def _meta(html: str, name: str) -> str:
    for pat in (rf'<meta[^>]+(?:name|property)=["\']{name}["\'][^>]+content=["\']([^"\']*)',
                rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:name|property)=["\']{name}["\']'):
        m = re.search(pat, html, re.I)
        if m:
            return unescape(m.group(1)).strip()
    return ""


def website(f: Fetcher, url: str) -> dict:
    """Title, description and a slice of visible text from a home page."""
    if not url.startswith("http"):
        url = "https://" + url
    r = f.get(url)
    html = r.get("text", "")
    if r["status"] != 200 or not html:
        return {"url": url, "ok": False}
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    body = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html, flags=re.I | re.S)
    heads = [unescape(_TAG.sub(" ", h)).strip() for h in re.findall(r"<h[12][^>]*>(.*?)</h[12]>", body, re.I | re.S)]
    text = re.sub(r"\s+", " ", unescape(_TAG.sub(" ", body))).strip()
    return {"url": r.get("url", url), "ok": True,
            "title": re.sub(r"\s+", " ", unescape(title.group(1))).strip() if title else "",
            "description": _meta(html, "description") or _meta(html, "og:description"),
            "headings": [re.sub(r"\s+", " ", h) for h in heads if 3 < len(h) < 140][:8],
            "text": text[:4000]}


# ---------------- email domains ----------------
_DNS_OK: bool | None = None


def dns_works() -> bool:
    """Some networks (sandboxes, proxies) answer A records but not MX. Probe once with a domain that has MX."""
    global _DNS_OK
    if _DNS_OK is None:
        try:
            import dns.resolver
            _DNS_OK = bool(dns.resolver.resolve("gmail.com", "MX", lifetime=4))
        except Exception:
            _DNS_OK = False
    return _DNS_OK


def mx(domain: str, offline: bool = False) -> bool | None:
    """True/False when a DNS answer comes back; None when MX lookups can't be done from here."""
    if offline or not dns_works():
        return None
    try:
        import dns.resolver
        return bool(dns.resolver.resolve(domain, "MX", lifetime=4))
    except ImportError:
        return None
    except Exception as e:  # NXDOMAIN / NoAnswer mean no mail server; timeouts mean we don't know
        name = type(e).__name__
        return False if name in ("NXDOMAIN", "NoAnswer", "NoNameservers") else None
