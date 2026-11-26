"""Signals group: Signal Watchlist, Champion Tracker, Hiring Signals."""

from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

from . import skill
from .common import classify_title, company, days_ago, decayed, fetcher, icp, is_us, short, targets, today, watchlist
from ..config import ROOT
from ..sources import jobs as board_jobs, news as news_search
from ..store import now

# ------------------------------------------------------------------ Signal Watchlist
NEWS_RULES = [
    ("regulatory_news", r"\b(CFPB|OCC|FDIC|Federal Reserve|consent order|fined|penalt|settles (with|over|charges)|settlement (with|over)|lawsuit|litigation|sued|regulator|"
                        r"SEC charges|FTC|attorney general|bank charter|charter approval|licen[cs]e|money transmitter|"
                        r"enforcement|probe|investigation)"),
    ("funding", r"\b(raises|raised|funding|Series [A-H]\b|seed round|valuation|secures \$|lands \$|tender offer|IPO)"),
    ("leadership_change", r"\b(appoints|appointed|names .{0,40}(CEO|CFO|CRO|COO|chief|head)|hires .{0,30}(chief|head|president)|"
                          r"joins as|new (CEO|CFO|chief)|steps down|promoted to)"),
    ("product_launch", r"\b(launch|launches|launched|introduces|unveils|debuts|rolls out|expands (into|to)|partners with|"
                       r"partnership|acquires|acquisition)"),
]
NOISE = re.compile(r"\b(stock|shares|price target|analyst|rating|buy or sell|earnings call|dividend|short interest|"
                   r"options|ETF|top \d+|best .* app|review:|coupon|promo code|outperform|initiates coverage|coverage launch|why I|I am (adding|buying|selling))\b|\((NASDAQ|NYSE)\s*:", re.I)


INVESTOR = re.compile(r"\b(co-?leads?|leads .{0,20}round|backs|invests in|backed|participates in)\b", re.I)
LAUNCH_VERB = re.compile(r"\b(launch(es|ed)?|introduces|unveils|debuts|rolls out)\b", re.I)


def _rule_type(headline: str) -> str | None:
    if NOISE.search(headline):
        return None
    if LAUNCH_VERB.search(" ".join(headline.split()[:6])):
        return "product_launch"
    for t, pat in NEWS_RULES:
        if t == "funding" and INVESTOR.search(headline):
            continue  # the company is investing, not raising
        if re.search(pat, headline, re.I):
            return t
    return None


def _mentions(name: str, headline: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", headline) is not None


def _is_subject(name: str, headline: str) -> bool:
    """Rules mode only trusts headlines where the company is the subject: named in the first five words."""
    head = " ".join(re.split(r"\s+", re.sub(r"^.{0,40}?[-:|]\s+", "", headline))[:5])
    return _mentions(name, head) or _mentions(name, " ".join(headline.split()[:5]))


@skill("signal_watchlist", "Add to watchlist",
       "Load the watchlist from config and optionally add companies to it. Returns how many companies are watched.",
       {"add": {"type": "array", "description": "Companies to add: objects with name, domain, segment, and optionally "
                "kind (greenhouse|ashby) and token for their job board.", "items": {"type": "object"}}})
def watchlist_sync(ctx, add: list | None = None) -> dict:
    added = []
    for c in watchlist(ctx) + list(add or []):
        if not c.get("domain"):
            continue
        ctx.store.upsert("companies", {"domain": c["domain"], "name": c.get("name") or c["domain"],
                                       "website": "https://" + c["domain"], "industry": c.get("segment"),
                                       "hq": c.get("hq", "US"), "source": c.get("source", "watchlist"),
                                       "board_kind": c.get("kind"), "board_token": c.get("token"),
                                       "updated_at": now()}, "domain")
        new = ctx.store.one("SELECT 1 FROM watchlist WHERE domain = ?", (c["domain"],)) is None
        ctx.store.upsert("watchlist", {"domain": c["domain"], "added_at": now(),
                                       "reason": c.get("reason", "config")}, "domain")
        if new:
            added.append(c["domain"])
    n = ctx.store.one("SELECT COUNT(*) n FROM watchlist")["n"]
    return {"watched": n, "added": added}


@skill("signal_watchlist", "Scan the news",
       "Search recent news for watched companies and record funding, regulatory, leadership and launch signals.",
       {"domains": {"type": "array", "items": {"type": "string"}, "description": "Limit to these domains (default: all)."},
        "days": {"type": "integer", "description": "How far back to look, in days (default 60)."}}, uses_llm=True)
def scan_news(ctx, domains: list | None = None, days: int = 60) -> dict:
    f = fetcher(ctx)
    cfg = icp(ctx)
    wl = {c["domain"]: c for c in watchlist(ctx)}
    candidates = []
    for c in targets(ctx, domains):
        w = wl.get(c["domain"], {})
        q, name = w.get("news") or f'"{c["name"]}"', w.get("match") or c["name"]
        seen = set()
        for item in news_search(f, q, days):
            key = item["title"].lower()[:80]
            if key in seen or not _mentions(name, item["title"]):
                continue
            seen.add(key)
            candidates.append({"domain": c["domain"], "company": c["name"], **item})

    # Claude reads the headlines when a key is set; otherwise keyword rules decide.
    labels = None
    if candidates:
        batch = [{"i": i, "company": x["company"], "headline": x["title"]} for i, x in enumerate(candidates[:150])]
        labels = ctx.ask(
            "Classify each headline about a US fintech company. Types: regulatory_news, funding, leadership_change, "
            "product_launch, or none (stock chatter, listicles, unrelated companies with the same name). "
            f"Return a JSON list of {{i, type}}.\n\n{batch}", tier="fast", as_json=True, max_tokens=4000)
    by_i = {x.get("i"): x.get("type") for x in labels} if isinstance(labels, list) else {}

    counts, added = Counter(), 0
    for i, x in enumerate(candidates):
        if i in by_i:
            t = by_i[i]
        else:
            w = wl.get(x["domain"], {})
            bad = w.get("exclude") and re.search(w["exclude"], x["title"], re.I)
            t = None if bad or not _is_subject(w.get("match") or x["company"], x["title"]) else _rule_type(x["title"])
        if not t or t == "none" or t not in cfg["signals"]:
            continue
        s = cfg["signals"][t]
        rid = ctx.store.insert("signals", {"domain": x["domain"], "type": t, "detail": x["title"], "url": x["url"],
                                           "date": x["date"], "weight": s["weight"], "half_life": s["half_life"],
                                           "source": f"news: {x['source']}", "created_at": now()}, ignore=True)
        counts[t] += 1
        added += 1 if rid else 0
    return {"headlines_checked": len(candidates), "signals_found": sum(counts.values()), "new": added,
            "by_type": dict(counts), "classifier": "claude" if by_i else "rules"}


@skill("signal_watchlist", "Score the signals",
       "Score every watched company by its signals, with older signals counting for less. Flags accounts that just "
       "became hot so other workflows can act on them.",
       {"threshold": {"type": "integer", "description": "Signal score that makes an account hot (default 35)."}})
def score_signals(ctx, threshold: int = 35) -> dict:
    scores = compute_signal_scores(ctx)
    before = set(ctx.store.get("hot_accounts", []))
    hot = {d for d, s in scores.items() if s["score"] >= threshold}
    newly = sorted(hot - before, key=lambda d: -scores[d]["score"])
    ctx.store.set("hot_accounts", sorted(hot))
    ranked = sorted(scores.items(), key=lambda kv: -kv[1]["score"])
    return {"scored": len(scores), "hot": len(hot), "newly_hot": newly,
            "top": [{"domain": d, "company": s["name"], "score": s["score"], "why": short(s["top"], 110)}
                    for d, s in ranked[:10]]}


def compute_signal_scores(ctx) -> dict:
    """Decay every signal to today and sum each company's three strongest signal types (capped at 60)."""
    rows = ctx.store.query("SELECT s.*, c.name FROM signals s JOIN companies c USING (domain)")
    per = defaultdict(list)
    for r in rows:
        pts = decayed(r["weight"], r["half_life"], days_ago(r["date"]))
        ctx.store.execute("UPDATE signals SET points = ? WHERE id = ?", (pts, r["id"]))
        per[r["domain"]].append((pts, r))
    scores = {}
    for d, items in per.items():
        best_by_type = {}
        for pts, r in items:
            if pts > best_by_type.get(r["type"], (0, None))[0]:
                best_by_type[r["type"]] = (pts, r)
        top = sorted(best_by_type.values(), key=lambda x: -x[0])
        scores[d] = {"score": round(min(60, sum(p for p, _ in top[:3])), 1),
                     "top": top[0][1]["detail"] if top else "", "top_type": top[0][1]["type"] if top else None,
                     "name": items[0][1]["name"]}
    ctx.store.set("signal_scores", scores)
    return scores


# ------------------------------------------------------------------ Champion Tracker
@skill("champion_tracker", "Import champions",
       "Load past champions (people who bought or backed the product before) from a CSV with name, email, title, company.",
       {"path": {"type": "string", "description": "CSV path (default: data/fixtures/champions.csv)."}})
def import_champions(ctx, path: str | None = None) -> dict:
    p = Path(path) if path else ROOT / "data" / "fixtures" / "champions.csv"
    n = 0
    for r in csv.DictReader(p.open()):
        if ctx.store.one("SELECT 1 FROM champions WHERE email = ?", (r["email"],)):
            continue
        ctx.store.insert("champions", {"name": r["name"], "email": r["email"], "title": r["title"],
                                       "old_company": r["company"], "status": "watching"})
        n += 1
    return {"imported": n, "watching": ctx.store.one("SELECT COUNT(*) n FROM champions")["n"]}


@skill("champion_tracker", "Detect job changes",
       "Compare each champion with the latest refresh of their profile data and flag anyone who moved company.",
       {"refresh_path": {"type": "string", "description": "CSV from an enrichment refresh: email, current_company, "
                         "current_domain, current_title, source (default: data/fixtures/champion_refresh.csv)."}})
def detect_job_changes(ctx, refresh_path: str | None = None) -> dict:
    p = Path(refresh_path) if refresh_path else ROOT / "data" / "fixtures" / "champion_refresh.csv"
    latest = {r["email"]: r for r in csv.DictReader(p.open())}
    moved = []
    for ch in ctx.store.query("SELECT * FROM champions WHERE status = 'watching'"):
        r = latest.get(ch["email"])
        if r and r["current_company"] and r["current_company"] != ch["old_company"]:
            ctx.store.execute("UPDATE champions SET new_company=?, new_domain=?, new_title=?, status='moved', "
                              "evidence=?, detected_at=? WHERE id=?",
                              (r["current_company"], r["current_domain"], r["current_title"], r.get("source", ""),
                               today().isoformat(), ch["id"]))
            moved.append({"id": ch["id"], "name": ch["name"], "from": ch["old_company"],
                          "to": r["current_company"], "new_title": r["current_title"]})
    return {"checked": len(latest), "moved": moved}


@skill("champion_tracker", "Draft a re-engage note",
       "Write a short congratulations-and-reconnect note to a champion who changed company, and queue it for approval.",
       {"champion_id": {"type": "integer", "description": "Champion id (default: every champion who moved and has no note)."}},
       uses_llm=True)
def draft_reengage(ctx, champion_id: int | None = None) -> dict:
    seller = icp(ctx)["seller"]
    where = "id = ?" if champion_id else "status = 'moved' AND note IS NULL"
    rows = ctx.store.query(f"SELECT * FROM champions WHERE {where}", (champion_id,) if champion_id else ())
    out = []
    for ch in rows:
        first = ch["name"].split()[0]
        note = ctx.ask(
            f"Write a 3-sentence note from an account executive at {seller['name']} to {first}, who used "
            f"{seller['name']} at {ch['old_company']} and just became {ch['new_title']} at {ch['new_company']}. "
            "Congratulate them, mention one thing that often matters in a new role, ask for 15 minutes. No hype, "
            "no invented facts.", tier="fast")
        if note is None:
            note = (f"Hi {first}, congratulations on the new role as {ch['new_title']} at {ch['new_company']}. "
                    f"When you used {seller['name']} at {ch['old_company']}, the team got evidence packs out of "
                    f"the review queue without the spreadsheet chase. If that's on the list at {ch['new_company']}, "
                    "worth 15 minutes in your first month?")
        ctx.store.execute("UPDATE champions SET note = ? WHERE id = ?", (note, ch["id"]))
        ctx.store.insert("approvals", {"kind": "champion_note", "ref": str(ch["id"]),
                                       "title": f"Note to {ch['name']} ({ch['new_company']})",
                                       "payload": {"to": ch["email"], "body": note}, "run_id": ctx.run_id,
                                       "created_at": now()})
        out.append({"champion": ch["name"], "company": ch["new_company"], "note": note})
    return {"drafted": len(out), "notes": out}


# ------------------------------------------------------------------ Hiring Signals
@skill("hiring_signals", "Fetch open roles",
       "Pull every open role from the watched companies' public job boards (Greenhouse, Ashby).",
       {"domains": {"type": "array", "items": {"type": "string"}, "description": "Limit to these domains (default: all)."}})
def fetch_open_roles(ctx, domains: list | None = None) -> dict:
    f = fetcher(ctx)
    total, per = 0, {}
    for c in targets(ctx, domains):
        if not c["board_kind"]:
            continue
        roles = board_jobs(f, c["board_kind"], c["board_token"])
        for j in roles:
            ctx.store.insert("jobs", {"domain": c["domain"], "title": j["title"], "department": j["department"],
                                      "location": j["location"], "url": j["url"], "posted_at": j["posted_at"],
                                      "source": c["board_kind"]}, ignore=True)
        per[c["name"]] = len(roles)
        total += len(roles)
    return {"companies": len(per), "open_roles": total,
            "largest": sorted(per.items(), key=lambda kv: -kv[1])[:5]}


@skill("hiring_signals", "Classify roles",
       "Sort job titles into buckets (compliance, risk and fraud, operations, engineering, go-to-market, other) and mark "
       "which ones show a problem the seller solves.", uses_llm=True)
def classify_roles(ctx) -> dict:
    cfg = icp(ctx)
    tax = cfg["role_taxonomy"]
    rows = ctx.store.query("SELECT id, title, department FROM jobs WHERE category IS NULL")
    unsure = []
    for r in rows:
        cat = classify_title(cfg, r["title"])
        if cat == "other" and r["department"]:
            # a department name only decides non-pain buckets; a pain signal has to come from the title itself
            dep = classify_title(cfg, r["department"])
            cat = dep if not tax[dep].get("pain") else "other"
        if cat == "other":
            unsure.append(r)
        ctx.store.execute("UPDATE jobs SET category = ?, pain = ? WHERE id = ?",
                          (cat, int(bool(tax[cat].get("pain"))), r["id"]))
    # Claude takes a second look at titles the keyword rules could not place.
    relabelled = 0
    for i in range(0, min(len(unsure), 240), 80):
        chunk = unsure[i:i + 80]
        out = ctx.ask("Put each fintech job title in one bucket: compliance, risk_fraud, operations, engineering, "
                      "go_to_market, other. Return JSON list of {id, bucket}.\n\n" +
                      str([{"id": r["id"], "title": r["title"], "dept": r["department"]} for r in chunk]),
                      tier="fast", as_json=True, max_tokens=3000)
        for x in out if isinstance(out, list) else []:
            b = x.get("bucket")
            if b in tax and b != "other":
                ctx.store.execute("UPDATE jobs SET category = ?, pain = ? WHERE id = ?",
                                  (b, int(bool(tax[b].get("pain"))), x.get("id")))
                relabelled += 1
    mix = ctx.store.query("SELECT category, COUNT(*) n FROM jobs GROUP BY category ORDER BY n DESC")
    return {"classified": len(rows), "relabelled_by_claude": relabelled, "mix": {m["category"]: m["n"] for m in mix}}


@skill("hiring_signals", "Summarise hiring",
       "Turn recent pain-role hiring into signals: one per company and bucket, naming the roles.",
       {"days": {"type": "integer", "description": "Only roles posted in the last N days count (default 90)."}})
def hiring_summary(ctx, days: int = 90) -> dict:
    cfg = icp(ctx)
    tax = cfg["role_taxonomy"]
    rows = ctx.store.query("SELECT j.*, c.name FROM jobs j JOIN companies c USING (domain) WHERE j.pain = 1")
    groups = defaultdict(list)
    for r in rows:
        age = days_ago(r["posted_at"])
        if age is not None and age <= days and is_us(r["location"]):
            groups[(r["domain"], r["category"])].append(r)
    made = []
    for (domain, cat), roles in groups.items():
        sig = tax[cat]["signal"]
        s = cfg["signals"][sig]
        roles.sort(key=lambda r: r["posted_at"] or "", reverse=True)
        titles = list(dict.fromkeys(r["title"] for r in roles))
        detail = f"{len(roles)} {cat.replace('_', ' and ')} role{'s' if len(roles) > 1 else ''} posted in the US in {days} days: " + \
                 "; ".join(titles[:3]) + ("…" if len(titles) > 3 else "")
        ctx.store.execute("DELETE FROM signals WHERE domain = ? AND type = ? AND source = 'job board'", (domain, sig))
        # more roles = stronger signal, up to 1.5× the base weight
        w = round(s["weight"] * min(1.5, 0.8 + 0.1 * len(roles)), 1)
        ctx.store.insert("signals", {"domain": domain, "type": sig, "detail": detail, "url": roles[0]["url"],
                                     "date": roles[0]["posted_at"], "weight": w, "half_life": s["half_life"],
                                     "source": "job board", "created_at": now()})
        made.append({"company": roles[0]["name"], "bucket": cat, "roles": len(roles), "latest": roles[0]["title"]})
    made.sort(key=lambda m: -m["roles"])
    return {"signals": len(made), "companies": len({m["company"] for m in made}), "top": made[:10]}
