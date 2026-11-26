"""Data group: ICP List Builder, Data Clean-up, Lead Scoring."""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from . import skill
from .common import company, fetcher, icp, is_us, pain_roles, short, targets, watchlist
from ..config import ROOT
from ..sources import mx, news as news_search, website
from ..store import loads, now

# ------------------------------------------------------------------ ICP List Builder
PLAYBOOK = {
    "compliance": ["banking and BaaS", "lending", "crypto and stablecoins", "payments"],
    "fraud": ["payments", "card issuing", "banking and BaaS", "identity and fraud"],
    "payments": ["payments", "spend management", "banking and BaaS"],
    "lending": ["lending", "banking and BaaS"],
    "treasury": ["banking and BaaS", "payments", "spend management"],
}


@skill("icp_list_builder", "Draft an ICP",
       "Turn a description of what the seller offers into a draft ICP: which fintech segments to target and why, "
       "personas, and the buying signals to watch. Queued for a person to approve; config is not changed.",
       {"offering": {"type": "string", "description": "What the seller sells (default: the offering in config/icp.yaml)."}},
       uses_llm=True)
def icp_from_offering(ctx, offering: str | None = None) -> dict:
    cfg = icp(ctx)
    offering = offering or cfg["seller"]["offering"]
    draft = ctx.ask(
        "You draft ICPs for B2B sellers whose buyers are US fintech companies. For this offering, return JSON with "
        "segments (list of {segment, weight 0-30, why}), personas (list of {title, why}), signals (list of "
        "{signal, why}), disqualifiers (list of strings).\n\nOffering: " + offering, tier="smart", as_json=True)
    if not isinstance(draft, dict):
        hits = [seg for kw, segs in PLAYBOOK.items() if kw in offering.lower() for seg in segs]
        order = list(dict.fromkeys(hits)) or list(cfg["icp"]["segments"])
        draft = {"segments": [{"segment": s, "weight": cfg["icp"]["segments"].get(s, 10),
                               "why": "matched the offering's keywords"} for s in order],
                 "personas": [{"title": p["title"], "why": "owns the problem"} for p in cfg["icp"]["personas"]],
                 "signals": [{"signal": v["label"], "why": f"weight {v['weight']}, half-life {v['half_life']} days"}
                             for v in cfg["signals"].values()],
                 "disqualifiers": ["Not headquartered in the US", "No regulated product (no money movement or lending)"]}
    ctx.store.insert("approvals", {"kind": "icp_draft", "ref": "icp", "title": "ICP draft for review",
                                   "payload": draft, "run_id": ctx.run_id, "created_at": now()})
    return {"offering": short(offering, 140), "draft": draft}


DISCOVERY_QUERIES = ['US fintech raises Series', 'New York fintech startup raises', 'San Francisco fintech raises',
                     'US payments startup raises', 'US lending startup raises', 'US compliance fintech raises seed']
NON_US = re.compile(r"(£|€|₹|\b(mn|mln|crore|lakh)\b|\b(UK|U\.K\.|London|Europe|European|German|Berlin|Paris|France|"
                    r"India|Indian|Nigeria|Kenya|Egypt|Africa|African|Singapore|Hong Kong|Dubai|UAE|Saudi|Brazil|"
                    r"Mexico|LatAm|Australia|Canada|Canadian|Japan|Korea|Indonesia|Philippines|Pakistan|Israel|Spain|"
                    r"Netherlands|Dutch|Nordic|Swedish|Turkey|Vietnam)\b)", re.I)
NAME_AT_START = re.compile(r"^([A-Z][\w.&'’-]*(?:\s(?:[A-Z][\w.&'’-]*|AI|Pay|Labs|Bank)){0,3})\s"
                           r"(?:raises|secures|lands|closes|nabs|gets|announces)\b")


@skill("icp_list_builder", "Find new companies",
       "Find US fintech companies that are not on the watchlist yet, from recent funding news. Each candidate is "
       "queued for approval before it joins the watchlist.",
       {"queries": {"type": "array", "items": {"type": "string"}, "description": "News searches to run."},
        "limit": {"type": "integer", "description": "Most candidates to return (default 15)."}}, uses_llm=True)
def find_companies(ctx, queries: list | None = None, limit: int = 15) -> dict:
    f = fetcher(ctx)
    known = {c["name"].lower() for c in watchlist(ctx)}
    known |= {r["name"].lower() for r in ctx.store.query("SELECT name FROM companies")}
    items = []
    for q in queries or DISCOVERY_QUERIES:
        items += news_search(f, q, days=45)
    seen, found = set(), []
    claude = ctx.ask("From these headlines, list US-based fintech companies that raised money. JSON list of "
                     "{name, headline_index, why}. Skip non-US and non-fintech companies.\n\n" +
                     json.dumps([{"i": i, "h": x["title"]} for i, x in enumerate(items[:120])]),
                     tier="fast", as_json=True, max_tokens=2500)
    if isinstance(claude, list):
        picks = [(x.get("name"), items[x["headline_index"]]) for x in claude
                 if isinstance(x.get("headline_index"), int) and x["headline_index"] < len(items)]
    else:
        picks = []
        for it in items:
            if NON_US.search(it["title"]) or NON_US.search(it.get("source") or ""):
                continue
            head = re.sub(r"^(?:Fintech|Startup|Exclusive:?|Payments firm|Neobank)\s+", "", it["title"])
            if m := NAME_AT_START.match(head):
                picks.append((m.group(1), it))
    for name, it in picks:
        if not name or name.lower() in known or name.lower() in seen or len(name) < 3:
            continue
        seen.add(name.lower())
        found.append({"name": name, "headline": it["title"], "url": it["url"], "date": it["date"],
                      "source": it["source"]})
        ctx.store.insert("approvals", {"kind": "new_company", "ref": name, "title": f"Add {name} to the watchlist?",
                                       "payload": found[-1], "run_id": ctx.run_id, "created_at": now()})
        if len(found) >= limit:
            break
    return {"headlines_read": len(items), "candidates": found, "picked_by": "claude" if isinstance(claude, list) else "rules"}


SEGMENT_WORDS = {
    "banking and BaaS": ["bank", "banking", "checking", "deposit", "baas", "fdic"],
    "lending": ["loan", "lending", "credit", "borrow", "heloc", "mortgage"],
    "payments": ["payment", "payouts", "money movement", "ach", "invoic"],
    "card issuing": ["card issuing", "issuing", "card program"],
    "spend management": ["expense", "spend", "corporate card"],
    "crypto and stablecoins": ["crypto", "stablecoin", "bitcoin", "blockchain"],
    "wealth and brokerage": ["invest", "brokerage", "retirement", "wealth"],
    "identity and fraud": ["identity", "fraud", "kyc", "verification"],
}


@skill("icp_list_builder", "Enrich from the website",
       "Read each company's home page for a one-line description, and fill in the segment when it is missing.",
       {"domains": {"type": "array", "items": {"type": "string"}, "description": "Domains to enrich (default: all watched)."}})
def enrich_company(ctx, domains: list | None = None) -> dict:
    f = fetcher(ctx)
    done, failed = 0, []
    for c in targets(ctx, domains):
        w = website(f, c["website"] or c["domain"])
        if not w.get("ok"):
            failed.append(c["domain"])
            continue
        desc = w.get("description") or (w.get("headings") or [""])[0]
        seg = c["industry"]
        if not seg:
            text = (desc + " " + w.get("text", "")).lower()
            seg = max(SEGMENT_WORDS, key=lambda s: sum(text.count(k) for k in SEGMENT_WORDS[s]))
        ctx.store.execute("UPDATE companies SET description = ?, industry = ?, updated_at = ? WHERE domain = ?",
                          (short(desc, 220), seg, now(), c["domain"]))
        done += 1
    return {"enriched": done, "unreachable": failed}


# ------------------------------------------------------------------ Data Clean-up
ALIASES = {"email": ["email", "e-mail", "email address", "work email"],
           "first_name": ["first_name", "first name", "firstname", "given name"],
           "last_name": ["last_name", "last name", "lastname", "surname"],
           "full_name": ["name", "full name", "full_name", "contact"],
           "title": ["title", "job title", "jobtitle", "role"],
           "company": ["company", "company name", "organization", "account"],
           "website": ["website", "company website", "domain", "url"],
           "source": ["source", "lead source", "utm_source"]}
FREE = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "aol.com", "proton.me", "protonmail.com"}
DISPOSABLE = {"mailinator.com", "10minutemail.com", "guerrillamail.com", "tempmail.com", "yopmail.com"}
ROLE = {"info", "sales", "admin", "support", "hello", "contact", "team", "billing", "noreply", "no-reply"}
EMAIL_RE = re.compile(r"^[a-z0-9._%+'-]+@[a-z0-9.-]+\.[a-z]{2,}$")


def _canon_company(name: str) -> str:
    n = re.sub(r"\b(inc|llc|ltd|corp|co|n\.a|technologies|technology)\b\.?", "", (name or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", n).strip()


@skill("data_cleanup", "Normalise records",
       "Import a messy lead CSV (any common header names) and normalise names, emails, titles, companies and domains.",
       {"path": {"type": "string", "description": "CSV path (default: data/fixtures/inbound_leads.csv)."},
        "rows": {"type": "array", "items": {"type": "object"}, "description": "Records sent directly, e.g. from a "
                 "form webhook, instead of a file."}})
def normalize_leads(ctx, path: str | None = None, rows: list | None = None) -> dict:
    if rows is None:
        p = Path(path) if path else ROOT / "data" / "fixtures" / "inbound_leads.csv"
        rows = list(csv.DictReader(p.open(encoding="utf-8-sig")))
    rows = [{str(k): ("" if v is None else str(v)) for k, v in r.items()} for r in rows]
    header = {h: h.strip().lower() for h in rows[0]} if rows else {}
    pick = {field: next((h for h, low in header.items() if low in alts), None) for field, alts in ALIASES.items()}
    inserted, fixed = 0, 0
    before = ctx.store.one("SELECT COUNT(*) n FROM leads")["n"]
    for r in rows:
        g = lambda k: (r.get(pick[k]) or "").strip() if pick[k] else ""
        email = g("email").lower().replace(" ", "")
        first, last = g("first_name"), g("last_name")
        if not first and g("full_name"):
            parts = g("full_name").split()
            first, last = parts[0], " ".join(parts[1:])
        site = g("website").lower()
        domain = re.sub(r"^(https?://)?(www\.)?", "", site).split("/")[0] if site else ""
        if not domain and "@" in email and email.split("@")[1] not in FREE:
            domain = email.split("@")[1]
        clean = {"email": email or None, "first_name": first.title(), "last_name": last.title(),
                 "title": re.sub(r"\s+", " ", g("title")).strip(), "company": g("company").strip(),
                 "domain": domain, "source": g("source") or "import", "raw": json.dumps(r), "created_at": now()}
        if email:
            fixed += int(clean["first_name"] != first or clean["email"] != g("email"))
            ctx.store.insert("leads", clean, ignore=True)
            inserted += 1
    added = ctx.store.one("SELECT COUNT(*) n FROM leads")["n"] - before
    return {"rows": len(rows), "imported": added, "same_email_dropped": inserted - added, "skipped_no_email": len(rows) - inserted, "fixed_case_or_spacing": fixed,
            "header_map": {k: v for k, v in pick.items() if v}}


@skill("data_cleanup", "Merge duplicates",
       "Find duplicate people (same email, or same name at the same company) and merge them, keeping the most "
       "complete value for each field.")
def dedupe_leads(ctx) -> dict:
    leads = ctx.store.query("SELECT * FROM leads WHERE merged_from = 0 ORDER BY id")
    groups = defaultdict(list)
    for l in leads:
        key = (l["first_name"].lower(), l["last_name"].lower(), _canon_company(l["company"]) or l["domain"])
        groups[key].append(l)
    merged = []
    for key, ls in groups.items():
        if len(ls) < 2:
            continue
        keep = max(ls, key=lambda l: sum(bool(l[k]) for k in ("title", "company", "domain", "email")))
        for other in ls:
            if other["id"] == keep["id"]:
                continue
            for k in ("title", "company", "domain"):
                if not keep[k] and other[k]:
                    ctx.store.execute(f"UPDATE leads SET {k} = ? WHERE id = ?", (other[k], keep["id"]))
            ctx.store.execute("UPDATE leads SET merged_from = ? WHERE id = ?", (keep["id"], other["id"]))
            merged.append({"kept": keep["email"], "merged": other["email"]})
    # unify company spellings at the same domain
    unified = 0
    for d in ctx.store.query("SELECT domain, COUNT(DISTINCT company) n FROM leads WHERE domain <> '' AND merged_from = 0 "
                             "GROUP BY domain HAVING n > 1"):
        names = [r["company"] for r in ctx.store.query("SELECT company FROM leads WHERE domain = ?", (d["domain"],))]
        best = max(set(names), key=lambda n: (names.count(n), len(n)))
        for n in set(names) - {best}:
            if SequenceMatcher(None, _canon_company(n), _canon_company(best)).ratio() > 0.6:
                ctx.store.execute("UPDATE leads SET company = ? WHERE domain = ? AND company = ?", (best, d["domain"], n))
                unified += 1
    return {"duplicates_merged": len(merged), "company_names_unified": unified, "examples": merged[:5]}


@skill("data_cleanup", "Validate emails",
       "Check each email: syntax, disposable and free-mail domains, role addresses, and whether the domain accepts mail (MX).")
def validate_emails(ctx) -> dict:
    out = defaultdict(int)
    mx_cache: dict[str, bool | None] = {}
    for l in ctx.store.query("SELECT id, email FROM leads WHERE merged_from = 0"):
        e = l["email"] or ""
        local, _, dom = e.partition("@")
        if not EMAIL_RE.match(e):
            status = "invalid_syntax"
        elif dom in DISPOSABLE:
            status = "disposable"
        elif local in ROLE:
            status = "role_address"
        elif dom in FREE:
            status = "free_mail"
        else:
            if dom not in mx_cache:
                mx_cache[dom] = True if dom.endswith(".example") else mx(dom, ctx.settings.offline)
            status = {True: "valid", False: "no_mail_server", None: "valid_syntax_mx_unchecked"}[mx_cache[dom]]
        ctx.store.execute("UPDATE leads SET email_status = ? WHERE id = ?", (status, l["id"]))
        out[status] += 1
    return {"checked": sum(out.values()), "by_status": dict(out)}


# ------------------------------------------------------------------ Lead Scoring
SENIOR = re.compile(r"\b(chief|vp|vice president|head|director|svp|evp|founder|ceo|cfo|coo|cro)\b", re.I)


def _account_parts(ctx, c: dict, sig: dict, cfg: dict) -> tuple[int, list[str]]:
    reasons, pts = [], 0
    seg_w = cfg["icp"]["segments"].get(c["industry"] or "", 0)
    if seg_w:
        pts += seg_w; reasons.append(f"+{seg_w} segment: {c['industry']}")
    s = sig.get(c["domain"], {})
    if s.get("score"):
        v = round(s["score"] / 60 * 40)
        pts += v; reasons.append(f"+{v} signals: {short(s['top'], 70)}")
    pain = len(pain_roles(ctx, c["domain"]))
    if pain:
        v = min(15, 3 * pain)
        pts += v; reasons.append(f"+{v} hiring: {pain} US compliance, risk or ops roles in 90 days")
    if (c["hq"] or "US") == "US":
        pts += 10; reasons.append("+10 US headquarters")
    return min(100, pts), reasons


@skill("lead_scoring", "Score accounts and leads",
       "Score every company 0-100 against the ICP (segment, live signals, hiring, US) with a written reason for each "
       "point, then score leads from their company plus persona and seniority.")
def score_accounts(ctx) -> dict:
    from .signals import compute_signal_scores
    cfg = icp(ctx)
    sig = compute_signal_scores(ctx)
    scored = []
    for c in ctx.store.query("SELECT * FROM companies"):
        pts, reasons = _account_parts(ctx, c, sig, cfg)
        ctx.store.execute("UPDATE companies SET icp_score = ?, score_reasons = ? WHERE domain = ?",
                          (pts, json.dumps(reasons), c["domain"]))
        scored.append((pts, c["name"]))
    personas = cfg["icp"]["personas"]
    n_leads = 0
    for l in ctx.store.query("SELECT * FROM leads WHERE merged_from = 0"):
        c = company(ctx, l["domain"])
        base = c["icp_score"] if c else 20
        reasons = [f"+{base} company fit" + ("" if c else " (unknown company)")]
        t = (l["title"] or "").lower()
        if any(k in t for p in personas for k in p["keywords"]):
            base += 15; reasons.append("+15 persona match")
        if SENIOR.search(l["title"] or ""):
            base += 10; reasons.append("+10 seniority")
        if (l["email_status"] or "").startswith(("invalid", "disposable", "no_mail")):
            base -= 30; reasons.append("-30 unusable email")
        ctx.store.execute("UPDATE leads SET score = ?, reasons = ? WHERE id = ?",
                          (max(0, min(100, base)), json.dumps(reasons), l["id"]))
        n_leads += 1
    scored.sort(reverse=True)
    return {"accounts": len(scored), "leads": n_leads, "top": [{"company": n, "score": s} for s, n in scored[:8]]}


@skill("lead_scoring", "Review scores with Claude",
       "Have Claude review the highest-scoring accounts against their evidence and adjust each by up to 15 points, "
       "with a reason. Skipped without an API key.",
       {"limit": {"type": "integer", "description": "How many accounts to review (default 12)."}}, uses_llm=True)
def review_scores(ctx, limit: int = 12) -> dict:
    rows = ctx.store.query("SELECT domain, name, industry, icp_score, score_reasons FROM companies "
                           "ORDER BY icp_score DESC LIMIT ?", (limit,))
    evidence = []
    for r in rows:
        sigs = ctx.store.query("SELECT type, detail, date FROM signals WHERE domain = ? ORDER BY points DESC LIMIT 4",
                               (r["domain"],))
        evidence.append({"domain": r["domain"], "company": r["name"], "segment": r["industry"], "score": r["icp_score"],
                         "reasons": loads(r["score_reasons"], []), "signals": sigs})
    seller = icp(ctx)["seller"]
    out = ctx.ask(f"You review lead scores for {seller['name']} ({seller['offering'].strip()}). For each account, "
                  "decide if the evidence supports the score. Adjust by -15..+15 only when a signal is stronger or "
                  "weaker than the rules assume. JSON list of {domain, adjust, reason}.\n\n" + json.dumps(evidence),
                  tier="smart", as_json=True, max_tokens=3000)
    if not isinstance(out, list):
        return {"reviewed": 0, "note": "Skipped: no Claude key, scores stay rule-based."}
    changed = []
    for x in out:
        adj = max(-15, min(15, int(x.get("adjust") or 0)))
        r = next((e for e in evidence if e["domain"] == x.get("domain")), None)
        if r and adj:
            reasons = r["reasons"] + [f"{adj:+d} Claude review: {short(x.get('reason', ''), 90)}"]
            ctx.store.execute("UPDATE companies SET icp_score = ?, score_reasons = ? WHERE domain = ?",
                              (max(0, min(100, r["score"] + adj)), json.dumps(reasons), r["domain"]))
            changed.append({"company": r["company"], "adjust": adj, "reason": x.get("reason")})
    return {"reviewed": len(evidence), "changed": changed}


@skill("lead_scoring", "Assign tiers",
       "Put accounts and leads into tiers A, B and C from their scores (A needs a live signal).")
def assign_tiers(ctx) -> dict:
    t = icp(ctx)["tiers"]
    sig = ctx.store.get("signal_scores", {})
    counts = defaultdict(int)
    for c in ctx.store.query("SELECT domain, icp_score FROM companies"):
        s = c["icp_score"] or 0
        tier = "A" if s >= t["A"] and sig.get(c["domain"], {}).get("score", 0) > 0 else "B" if s >= t["B"] else "C"
        ctx.store.execute("UPDATE companies SET tier = ? WHERE domain = ?", (tier, c["domain"]))
        counts[f"accounts_{tier}"] += 1
    for l in ctx.store.query("SELECT id, score FROM leads WHERE merged_from = 0"):
        s = l["score"] or 0
        tier = "A" if s >= t["A"] else "B" if s >= t["B"] else "C"
        ctx.store.execute("UPDATE leads SET tier = ? WHERE id = ?", (tier, l["id"]))
        counts[f"leads_{tier}"] += 1
    return dict(counts)
