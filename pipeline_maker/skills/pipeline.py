"""Pipeline group: Lead Routing, CRM Hygiene, Funnel Report."""

from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from datetime import date

from . import skill
from .common import days_ago, icp, short, today
from ..crm import CRM
from ..store import loads, now

# ------------------------------------------------------------------ Lead Routing
def _routing(ctx) -> dict:
    return ctx.settings.yaml("routing")


def _matches(rule: dict, row: dict) -> bool:
    w = rule.get("when") or {}
    if "tier" in w and row.get("tier") != w["tier"]:
        return False
    if "segment_in" in w and row.get("industry") not in w["segment_in"]:
        return False
    return True


@skill("lead_routing", "Match routing rules",
       "Find the routing rule for every tier A and B account that has no owner yet (first matching rule wins).")
def match_rule(ctx) -> dict:
    rules = _routing(ctx)["rules"]
    out = Counter()
    for c in ctx.store.query("SELECT * FROM companies WHERE tier IN ('A','B') AND owner IS NULL"):
        rule = next((r for r in rules if _matches(r, c)), None)
        if rule:
            ctx.store.execute("UPDATE companies SET routing_rule = ? WHERE domain = ?", (rule["name"], c["domain"]))
            out[rule["name"]] += 1
    owned = ctx.store.one("SELECT COUNT(*) n FROM companies WHERE owner IS NOT NULL")["n"]
    return {"matched": sum(out.values()), "by_rule": dict(out), "already_owned": owned}


@skill("lead_routing", "Assign owners",
       "Give each matched account an owner, taking turns inside each rule so the split stays fair across runs.")
def assign_owner(ctx) -> dict:
    cfg = _routing(ctx)
    reps = {r["key"]: r for r in cfg["reps"]}
    rules = {r["name"]: r for r in cfg["rules"]}
    ptr = ctx.store.get("rr_pointers", {})
    assigned = []
    for c in ctx.store.query("SELECT * FROM companies WHERE routing_rule IS NOT NULL AND owner IS NULL "
                             "ORDER BY icp_score DESC"):
        owners = rules[c["routing_rule"]]["owners"]
        i = ptr.get(c["routing_rule"], 0)
        rep = reps[owners[i % len(owners)]]
        ptr[c["routing_rule"]] = i + 1
        ctx.store.execute("UPDATE companies SET owner = ? WHERE domain = ?", (rep["name"], c["domain"]))
        assigned.append({"company": c["name"], "tier": c["tier"], "owner": rep["name"], "rule": c["routing_rule"]})
    ctx.store.set("rr_pointers", ptr)
    load = Counter(a["owner"] for a in assigned)
    return {"assigned": len(assigned), "per_owner": dict(load), "examples": assigned[:6]}


@skill("lead_routing", "Push to the CRM",
       "Create or update each owned account in the CRM (HubSpot when HUBSPOT_TOKEN is set, otherwise the local "
       "database) with tier, score, owner and the why-now line.")
def push_to_crm(ctx) -> dict:
    crm = CRM(ctx.settings, ctx.store)
    sig = ctx.store.get("signal_scores", {})
    pushed = 0
    for c in ctx.store.query("SELECT * FROM companies WHERE owner IS NOT NULL"):
        crm_id = crm.upsert_company(c, why_now=sig.get(c["domain"], {}).get("top", ""))
        ctx.store.execute("UPDATE companies SET crm_id = ? WHERE domain = ?", (crm_id, c["domain"]))
        if c["tier"] == "A" and not ctx.store.one("SELECT 1 FROM deals WHERE domain = ? AND source = 'routing'",
                                                  (c["domain"],)):
            ctx.store.insert("deals", {"domain": c["domain"], "name": f"{c['name']}: new business", "stage": "prospecting",
                                       "owner": c["owner"], "source": "routing", "created_at": today().isoformat(),
                                       "last_activity": today().isoformat()})
        pushed += 1
    return {"pushed": pushed, "crm": crm.kind}


# ------------------------------------------------------------------ CRM Hygiene
OPEN = ("prospecting", "discovery", "evaluation", "proposal", "negotiation")


def _canon(n: str) -> str:
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(inc|llc|corp|co|ltd)\b", "", (n or "").lower()))


@skill("crm_hygiene", "Find duplicates",
       "Find duplicate open deals for the same company and companies stored twice under different spellings.")
def find_duplicate_records(ctx) -> dict:
    dupes = []
    for r in ctx.store.query(f"SELECT domain, COUNT(*) n, GROUP_CONCAT(id) ids FROM deals WHERE stage IN "
                             f"({','.join('?' for _ in OPEN)}) GROUP BY domain HAVING n > 1", OPEN):
        dupes.append({"kind": "deal", "domain": r["domain"], "ids": [int(x) for x in r["ids"].split(",")]})
    names = defaultdict(list)
    for r in ctx.store.query("SELECT DISTINCT domain, name FROM deals"):
        names[_canon(r["name"].split(":")[0])].append(r["domain"])
    for k, ds in names.items():
        if len(set(ds)) > 1:
            dupes.append({"kind": "company", "name": k, "domains": sorted(set(ds))})
    ctx.store.set("hygiene_dupes", dupes)
    return {"duplicates": len(dupes), "items": dupes[:10]}


@skill("crm_hygiene", "Find stale deals",
       "Find open deals with no activity for 21+ days, deals stuck in one stage for 45+ days, and deals missing an "
       "amount or owner.",
       {"stale_days": {"type": "integer", "description": "Days without activity before a deal is stale (default 21)."}})
def find_stale_deals(ctx, stale_days: int = 21) -> dict:
    found = []
    # Prospecting rows are accounts being worked, not deals yet; only routed ones are checked at that stage.
    for d in ctx.store.query(f"SELECT * FROM deals WHERE stage IN ({','.join('?' for _ in OPEN)}) "
                             "AND (stage <> 'prospecting' OR source = 'routing')", OPEN):
        problems = []
        idle = days_ago(d["last_activity"])
        if idle is not None and idle >= stale_days:
            problems.append(f"no activity for {idle} days")
        age = days_ago(d["created_at"])
        if age is not None and age >= 45 and d["stage"] in ("prospecting", "discovery"):
            problems.append(f"{age} days old and still in {d['stage']}")
        if d["stage"] != "prospecting" and not d["amount"]:
            problems.append("no amount")
        if not d["owner"]:
            problems.append("no owner")
        if problems:
            found.append({"id": d["id"], "deal": d["name"], "stage": d["stage"], "owner": d["owner"], "problems": problems})
    ctx.store.set("hygiene_stale", found)
    return {"open_deals_with_problems": len(found), "items": found[:12]}


@skill("crm_hygiene", "Propose fixes",
       "Turn the findings into a fix plan (merge duplicates, close or re-date stale deals, ask owners for missing "
       "amounts) and queue it for approval. Nothing changes in the CRM until a person approves.")
def propose_fixes(ctx) -> dict:
    plan = []
    for d in ctx.store.get("hygiene_dupes", []):
        if d["kind"] == "deal":
            plan.append({"action": "merge_deals", "keep": d["ids"][0], "merge": d["ids"][1:],
                         "why": f"{len(d['ids'])} open deals for {d['domain']}"})
    for s in ctx.store.get("hygiene_stale", []):
        if any("no activity" in p for p in s["problems"]):
            idle = int(re.search(r"(\d+) days", s["problems"][0]).group(1)) if re.search(r"(\d+) days", s["problems"][0]) else 0
            act = "close_lost" if idle >= 60 else "task_owner"
            plan.append({"action": act, "deal": s["id"], "why": f"{s['deal']}: " + "; ".join(s["problems"])})
        elif "no amount" in s["problems"]:
            plan.append({"action": "task_owner", "deal": s["id"], "why": f"{s['deal']}: no amount"})
    if plan:
        ctx.store.insert("approvals", {"kind": "crm_fixes", "ref": "hygiene", "title": f"Apply {len(plan)} CRM fixes?",
                                       "payload": {"plan": plan}, "run_id": ctx.run_id, "created_at": now()})
    return {"fixes": len(plan), "by_action": dict(Counter(p["action"] for p in plan)), "plan": plan[:10]}


# ------------------------------------------------------------------ Funnel Report
def wilson(k: int, n: int, z: float = 1.645) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(max(0, c - h), 3), round(min(1, c + h), 3))


def two_prop(k1: int, n1: int, k2: int, n2: int) -> float:
    """Two-sided p-value for a difference in proportions."""
    if not n1 or not n2:
        return 1.0
    p = (k1 + k2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2)) or 1e-9
    z = abs(k1 / n1 - k2 / n2) / se
    return round(math.erfc(z / math.sqrt(2)), 4)


@skill("funnel_report", "Count the funnel",
       "Count each stage: watched accounts, accounts with live signals, tier A and B, routed, sequences ready, then "
       "replies, meetings, opportunities and wins from CRM history.")
def funnel_metrics(ctx) -> dict:
    q = lambda sql, p=(): ctx.store.one(sql, p)["n"]
    built = [
        {"stage": "Watched accounts", "n": q("SELECT COUNT(*) n FROM watchlist")},
        {"stage": "With a live signal", "n": len([1 for s in ctx.store.get("signal_scores", {}).values() if s["score"] > 0])},
        {"stage": "Tier A or B", "n": q("SELECT COUNT(*) n FROM companies WHERE tier IN ('A','B')")},
        {"stage": "Routed to an owner", "n": q("SELECT COUNT(*) n FROM companies WHERE owner IS NOT NULL")},
        {"stage": "Sequence ready", "n": q("SELECT COUNT(DISTINCT domain) n FROM sequences WHERE status = 'ready'")},
    ]
    hist = ctx.store.query("SELECT * FROM deals WHERE source IN ('signal','list')")
    outcomes = [
        {"stage": "Accounts contacted", "n": len(hist)},
        {"stage": "Meetings", "n": sum(1 for d in hist if d["stage"] != "prospecting")},
        {"stage": "Opportunities", "n": sum(1 for d in hist if d["stage"] in ("proposal", "negotiation", "closed_won", "closed_lost") and d["amount"])},
        {"stage": "Won", "n": sum(1 for d in hist if d["won"] == 1)},
    ]
    won_value = sum(d["amount"] or 0 for d in hist if d["won"] == 1)
    open_value = sum(d["amount"] or 0 for d in hist if d["stage"] in OPEN)
    out = {"built_this_run": built, "crm_history": outcomes, "won_value": won_value, "open_pipeline": open_value}
    ctx.store.set("funnel", out)
    return out


@skill("funnel_report", "Test conversion",
       "Compare signal-sourced accounts with list-sourced ones at each step, with 90% intervals and p-values, so the "
       "report says which differences are real.")
def conversion_tests(ctx) -> dict:
    hist = ctx.store.query("SELECT * FROM deals WHERE source IN ('signal','list')")
    res = []
    for label, num, den in (("Meeting rate", lambda d: d["stage"] != "prospecting", lambda d: True),
                            ("Meeting to opportunity", lambda d: d["stage"] in ("proposal", "negotiation", "closed_won", "closed_lost") and d["amount"],
                             lambda d: d["stage"] != "prospecting"),
                            ("Win rate (closed)", lambda d: d["won"] == 1, lambda d: d["stage"] in ("closed_won", "closed_lost"))):
        g = {}
        for src in ("signal", "list"):
            pool = [d for d in hist if d["source"] == src and den(d)]
            k = sum(1 for d in pool if num(d))
            g[src] = {"k": k, "n": len(pool), "rate": round(k / len(pool), 3) if pool else 0, "ci": wilson(k, len(pool))}
        p = two_prop(g["signal"]["k"], g["signal"]["n"], g["list"]["k"], g["list"]["n"])
        res.append({"metric": label, "signal": g["signal"], "list": g["list"], "p": p, "conclusive": p < 0.05})
    ctx.store.set("conversion_tests", res)
    return {"tests": res}


@skill("funnel_report", "Write the report",
       "Write the weekly funnel report: what was built, what converted, which differences are proven and which are "
       "not yet, and the next action.", uses_llm=True)
def write_report(ctx) -> dict:
    f = ctx.store.get("funnel") or funnel_metrics(ctx)
    t = ctx.store.get("conversion_tests") or conversion_tests(ctx)["tests"]
    top = sorted(ctx.store.get("signal_scores", {}).values(), key=lambda s: -s["score"])[:3]
    text = ctx.ask("Write a weekly GTM funnel report (under 180 words, plain sentences, no headers) for a sales "
                   "leader. Say which differences are conclusive (p < 0.05) and which are not. Facts: " +
                   json.dumps({"funnel": f, "tests": t, "hottest_accounts": top}, default=str), tier="smart")
    if text is None:
        b = {x["stage"]: x["n"] for x in f["built_this_run"]}
        lines = [f"This run watched {b['Watched accounts']} accounts; {b['With a live signal']} have a live signal, "
                 f"{b['Tier A or B']} are tier A or B, {b['Routed to an owner']} are routed and "
                 f"{b['Sequence ready']} have a sequence ready for approval."]
        if top:
            lines.append("Hottest: " + "; ".join(f"{s['name']} ({short(s['top'], 70)})" for s in top) + ".")
        for x in t:
            s, l = x["signal"], x["list"]
            verdict = "a real difference" if x["conclusive"] else "not conclusive yet"
            lines.append(f"{x['metric']}: signal-sourced {s['rate']:.0%} ({s['k']}/{s['n']}) against list "
                         f"{l['rate']:.0%} ({l['k']}/{l['n']}), p = {x['p']}, {verdict}.")
        lines.append("Next: approve the ready sequences for tier A, and keep list-sourced outreach running as the "
                     "control until the win-rate test is conclusive.")
        text = " ".join(lines)
    ctx.store.set("last_report", {"text": text, "at": now()})
    return {"report": text}
