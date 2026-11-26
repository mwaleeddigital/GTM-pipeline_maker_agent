"""Helpers the skills share: config access, signal decay, title classification, the fetcher."""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timezone
from functools import lru_cache

from ..sources import Fetcher


def today() -> date:
    return datetime.now(timezone.utc).date()


def days_ago(d: str | None) -> int | None:
    if not d:
        return None
    try:
        return (today() - date.fromisoformat(d[:10])).days
    except ValueError:
        return None


def decayed(weight: float, half_life: float, age_days: int | None) -> float:
    """Points left after `age_days`, halving every `half_life` days."""
    if age_days is None:
        return 0.0
    return round(weight * math.pow(0.5, max(0, age_days) / half_life), 1)


def fetcher(ctx) -> Fetcher:
    f = getattr(ctx, "_fetcher", None)
    if f is None:
        f = Fetcher(ctx.settings.cache_dir, offline=ctx.settings.offline)
        ctx._fetcher = f
    return f


def icp(ctx) -> dict:
    return ctx.settings.yaml("icp")


def watchlist(ctx) -> list[dict]:
    return ctx.settings.yaml("watchlist").get("companies", [])


def company(ctx, domain: str) -> dict | None:
    return ctx.store.one("SELECT * FROM companies WHERE domain = ?", (domain,))


def targets(ctx, domains: list[str] | None) -> list[dict]:
    """Companies to work on: the given domains, or every company on the watchlist."""
    if domains:
        marks = ",".join("?" for _ in domains)
        return ctx.store.query(f"SELECT * FROM companies WHERE domain IN ({marks})", list(domains))
    rows = ctx.store.query("SELECT c.* FROM companies c JOIN watchlist w USING (domain) ORDER BY c.name")
    if not rows:
        from .signals import watchlist_sync
        watchlist_sync(ctx)
        rows = ctx.store.query("SELECT c.* FROM companies c JOIN watchlist w USING (domain) ORDER BY c.name")
    return rows


@lru_cache(maxsize=None)
def _patterns(items: tuple) -> list[tuple[str, re.Pattern]]:
    out = []
    for bucket, kws in items:
        if kws:
            out.append((bucket, re.compile(r"\b(" + "|".join(re.escape(k) for k in kws) + r")\b", re.I)))
    return out


def classify_title(cfg: dict, title: str) -> str:
    tax = cfg["role_taxonomy"]
    for bucket, pat in _patterns(tuple((b, tuple(v.get("keywords", []))) for b, v in tax.items())):
        if pat.search(title):
            return bucket
    return "other"


US_HINT = re.compile(r"\b(united states|usa|u\.s\.|remote[ -/(]*us|new york|san francisco|seattle|chicago|austin|"
                     r"denver|boston|miami|atlanta|los angeles|salt lake|nyc|sf|charlotte|dallas|"
                     r"[A-Z][a-z]+, (?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|"
                     r"MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC))\b", re.I)


def is_us(location: str) -> bool:
    return bool(US_HINT.search(location or ""))


def short(text: str, n: int = 160) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0] + "…"


def pain_roles(ctx, domain: str, days: int = 90) -> list[dict]:
    """Open compliance, risk and operations roles in the US posted in the last `days` days, newest first.
    Every skill that quotes a hiring number uses this, so a brief and a sequence never disagree."""
    rows = ctx.store.query("SELECT title, category, location, posted_at, url FROM jobs WHERE domain = ? AND pain = 1 "
                           "ORDER BY posted_at DESC", (domain,))
    return [r for r in rows if is_us(r["location"]) and (days_ago(r["posted_at"]) or 0) <= days]
