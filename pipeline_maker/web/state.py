"""The JSON the UI reads. Shared by the live app (/api/*) and the static export (docs/demo.html)."""

from __future__ import annotations

from collections import Counter

from ..scheduler import jobs as schedule_jobs
from ..skills import SKILLS
from ..store import loads
from ..workflows import GROUPS, WORKFLOWS


def state(agent) -> dict:
    st = agent.store
    sig = st.get("signal_scores", {})
    last = {r["workflow"]: r for r in st.query(
        "SELECT r.* FROM runs r JOIN (SELECT workflow, MAX(id) id FROM runs GROUP BY workflow) m USING (id)")}
    workflows = [{"id": w.id, "group": w.group, "title": w.title, "summary": w.summary, "inputs": w.inputs,
                  "skills": [{"name": s, "title": SKILLS[s].title, "llm": SKILLS[s].uses_llm} for s in w.skills],
                  "last_run": ({k: last[w.id][k] for k in ("id", "status", "mode", "started", "summary", "trigger")}
                               if w.id in last else None)} for w in WORKFLOWS.values()]
    accounts = []
    for c in st.query("SELECT * FROM companies ORDER BY icp_score DESC, name"):
        s = sig.get(c["domain"], {})
        accounts.append({"domain": c["domain"], "name": c["name"], "segment": c["industry"], "tier": c["tier"],
                         "score": c["icp_score"], "owner": c["owner"], "signal": s.get("score", 0),
                         "why": s.get("top", ""), "why_type": s.get("top_type")})
    q = lambda sql, p=(): st.one(sql, p)["n"]
    jobs_n = q("SELECT COUNT(*) n FROM jobs")
    counts = {"watched": q("SELECT COUNT(*) n FROM watchlist"), "jobs": jobs_n,
              "pain_jobs": q("SELECT COUNT(*) n FROM jobs WHERE pain = 1"),
              "signals": q("SELECT COUNT(*) n FROM signals"),
              "news_signals": q("SELECT COUNT(*) n FROM signals WHERE source LIKE 'news%'"),
              "hiring_signals": q("SELECT COUNT(*) n FROM signals WHERE source = 'job board'"),
              "tier": dict(Counter(a["tier"] for a in accounts if a["tier"])),
              "approvals": q("SELECT COUNT(*) n FROM approvals WHERE status = 'pending'"),
              "runs": q("SELECT COUNT(*) n FROM runs"),
              "cost": round(st.one("SELECT COALESCE(SUM(cost),0) n FROM runs")["n"], 4)}
    sig_types = Counter(r["type"] for r in st.query("SELECT type FROM signals"))
    runs = st.query("SELECT id, workflow, trigger, mode, status, started, finished, summary, cost, parent_run "
                    "FROM runs ORDER BY id DESC LIMIT 30")
    for r in runs:
        r["title"] = WORKFLOWS[r["workflow"]].title
    return {
        "status": agent.settings.status(), "live": agent.llm.live, "seller": agent.settings.yaml("icp")["seller"],
        "groups": GROUPS, "workflows": workflows, "accounts": accounts, "counts": counts,
        "signal_types": [{"type": k, "label": agent.settings.yaml("icp")["signals"].get(k, {}).get("label", k), "n": v}
                         for k, v in sig_types.most_common()],
        "funnel": st.get("funnel"), "tests": st.get("conversion_tests"), "report": st.get("last_report"),
        "schedules": schedule_jobs(agent.settings), "runs": runs,
        "triggers": {"webhooks": [f"/hooks/{w}" for w in ("data_cleanup", "reply_triage", "signal_watchlist")]},
    }


def run_detail(agent, run_id: int) -> dict | None:
    r = agent.store.one("SELECT * FROM runs WHERE id = ?", (run_id,))
    if not r:
        return None
    r["title"] = WORKFLOWS[r["workflow"]].title
    r["group"] = WORKFLOWS[r["workflow"]].group
    r["inputs"] = loads(r["inputs"], {})
    r["steps"] = agent.store.query("SELECT idx, skill, args, preview, ms, mode FROM steps WHERE run_id = ? ORDER BY idx",
                                   (run_id,))
    for s in r["steps"]:
        s["title"] = SKILLS[s["skill"]].title
    r["children"] = agent.store.query("SELECT id, workflow, status FROM runs WHERE parent_run = ?", (run_id,))
    return r


def account_detail(agent, domain: str) -> dict | None:
    st = agent.store
    c = st.one("SELECT * FROM companies WHERE domain = ?", (domain,))
    if not c:
        return None
    c["score_reasons"] = loads(c["score_reasons"], [])
    b = st.one("SELECT brief FROM briefs WHERE domain = ?", (domain,))
    seq = st.one("SELECT * FROM sequences WHERE domain = ? ORDER BY id DESC LIMIT 1", (domain,))
    if seq:
        seq["steps"], seq["checks"] = loads(seq["steps"], []), loads(seq["checks"], [])
    return {"company": c, "brief": loads(b["brief"]) if b else None, "sequence": seq,
            "signals": st.query("SELECT type, detail, date, url, source, points FROM signals WHERE domain = ? "
                                "ORDER BY points DESC LIMIT 12", (domain,)),
            "roles": st.query("SELECT category, COUNT(*) n FROM jobs WHERE domain = ? GROUP BY category ORDER BY n DESC",
                              (domain,)),
            "pain_roles": st.query("SELECT title, location, posted_at, url FROM jobs WHERE domain = ? AND pain = 1 "
                                   "ORDER BY posted_at DESC LIMIT 8", (domain,))}


def approvals(agent) -> list[dict]:
    rows = agent.store.query("SELECT id, kind, title, payload, status, created_at FROM approvals ORDER BY id DESC LIMIT 200")
    for r in rows:
        r["payload"] = loads(r["payload"], {})
    return rows
