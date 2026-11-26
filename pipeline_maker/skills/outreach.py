"""Outreach group: Account Research, Personalised Sequences, Reply Triage."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path

from . import skill
from .common import company, days_ago, fetcher, icp, pain_roles, short
from ..config import ROOT
from ..sources import news as news_search, website
from ..store import loads, now

# ------------------------------------------------------------------ Account Research
@skill("account_research", "Read the website",
       "Read a company's home page: title, description and main headings.",
       {"domain": {"type": "string", "description": "Company domain, e.g. ramp.com"}})
def read_website(ctx, domain: str) -> dict:
    w = website(fetcher(ctx), domain)
    return {k: w.get(k) for k in ("url", "ok", "title", "description", "headings")}


@skill("account_research", "News digest",
       "Recent news and recorded signals for one company, newest first.",
       {"domain": {"type": "string"}, "days": {"type": "integer", "description": "Look-back window (default 90)."}})
def news_digest(ctx, domain: str, days: int = 90) -> dict:
    c = company(ctx, domain) or {"name": domain}
    sigs = ctx.store.query("SELECT type, detail, date, url, source FROM signals WHERE domain = ? ORDER BY date DESC",
                           (domain,))
    fresh = [n for n in news_search(fetcher(ctx), f'"{c["name"]}"', days)[:8]
             if re.search(rf"\b{re.escape(c['name'])}\b", n["title"])]
    return {"company": c["name"], "signals": sigs[:10], "headlines": fresh[:6]}


@skill("account_research", "Write the account brief",
       "Write a one-page brief for an account: what they do, why now, likely pains, an angle, and discovery "
       "questions. Every claim cites a signal, a job post or the website.",
       {"domain": {"type": "string"}}, uses_llm=True)
def write_brief(ctx, domain: str) -> dict:
    c = company(ctx, domain)
    if not c:
        return {"error": f"{domain} is not in the database"}
    seller = icp(ctx)["seller"]
    site = read_website(ctx, domain)
    sigs = ctx.store.query("SELECT type, detail, date, url FROM signals WHERE domain = ? ORDER BY points DESC LIMIT 6",
                           (domain,))
    recent = pain_roles(ctx, domain)
    mix = dict(Counter(r["category"] for r in recent))
    facts = {"company": c["name"], "segment": c["industry"], "description": c["description"] or site.get("description"),
             "signals": sigs, "us_pain_roles_last_90_days_by_bucket": mix,
             "pain_roles": [r["title"] for r in recent[:6]],
             "score": c["icp_score"], "score_reasons": loads(c["score_reasons"], [])}
    brief = ctx.ask(
        f"Write an account brief for a rep at {seller['name']} ({seller['offering'].strip()}). Use only these facts; "
        "cite the fact behind each point in brackets. JSON: {summary, why_now, pains: [..], angle, questions: [..]}"
        f"\n\nFacts: {json.dumps(facts, default=str)}", tier="smart", as_json=True, max_tokens=1800)
    if not isinstance(brief, dict):
        top = sigs[0] if sigs else None
        pains = []
        if mix.get("compliance"):
            pains.append(f"Compliance team is growing ({mix['compliance']} US roles posted in 90 days), so review queues "
                         "and evidence requests scale with headcount [job board]")
        if mix.get("risk_fraud"):
            pains.append(f"{mix['risk_fraud']} US risk or fraud roles in 90 days point to rising alert volume [job board]")
        if mix.get("operations"):
            pains.append(f"{mix['operations']} US operations roles in 90 days: onboarding and case work [job board]")
        if any(s["type"] == "regulatory_news" for s in sigs):
            pains.append("Recent regulatory news raises partner-bank and examiner scrutiny [news]")
        brief = {"summary": f"{c['name']}: {short(facts['description'], 180)}" if facts["description"] else
                            f"{c['name']}, {c['industry']} (US).",
                 "why_now": f"{top['detail']} ({top['date']}) [{top['type']}]" if top else "No live signal yet.",
                 "pains": pains or ["No pain signal yet; keep on watch."],
                 "angle": pick_angle(ctx, domain)["angle"],
                 "questions": ["How are KYC/KYB reviews and AML alerts worked today, and where do they queue?",
                               "What does a partner-bank or examiner evidence request cost the team in hours?",
                               "Which of the open roles is meant to absorb that work?"]}
    ctx.store.upsert("briefs", {"domain": domain, "brief": brief, "created_at": now()}, "domain")
    return {"company": c["name"], "brief": brief}


# ------------------------------------------------------------------ Personalised Sequences
ANGLES = {
    "hiring_compliance": "Your compliance team is hiring: give the new analysts a queue that writes its own evidence.",
    "hiring_risk_fraud": "Risk and fraud hiring usually follows alert volume: triage first, then hire.",
    "hiring_ops": "Operations hiring for onboarding and case work: automate the KYB back-and-forth.",
    "regulatory_news": "Regulatory attention means more evidence requests: have them ready before they are asked for.",
    "funding": "New funding brings partner-bank diligence and launch reviews; get compliance ahead of it.",
    "product_launch": "A new product means new KYC/KYB flows and new monitoring rules to evidence.",
    "leadership_change": "A new leader is reviewing how compliance runs: bring numbers on review time.",
}


@skill("personalised_sequences", "Pick the angle",
       "Choose the outreach angle for an account from its strongest live signal.",
       {"domain": {"type": "string"}})
def pick_angle(ctx, domain: str) -> dict:
    s = ctx.store.one("SELECT type, detail, date FROM signals WHERE domain = ? ORDER BY points DESC LIMIT 1", (domain,))
    if not s:
        return {"signal": None, "angle": "No live signal: lead with a benchmark of review time for similar fintechs."}
    return {"signal": s, "angle": ANGLES.get(s["type"], "Lead with the signal.")}


SPAM = re.compile(r"\b(guarantee[sd]?|free|act now|limited time|100%|risk-free|click here|no obligation|best in class)\b", re.I)


def _facts(ctx, domain: str) -> dict:
    c = company(ctx, domain)
    sigs = ctx.store.query("SELECT type, detail, date FROM signals WHERE domain = ? ORDER BY points DESC LIMIT 3",
                           (domain,))
    recent = pain_roles(ctx, domain)
    return {"company": c["name"], "segment": c["industry"], "signals": sigs,
            "pain_roles": [r["title"] for r in recent[:3]], "pain_role_count": len(recent),
            "pain_role_window": "US roles posted in the last 90 days"}


@skill("personalised_sequences", "Write the sequence",
       "Write a three-step sequence (email day 1, follow-up day 4, last note day 9) for one account and persona, "
       "using only verified facts about the account.",
       {"domain": {"type": "string"}, "persona": {"type": "string", "description": "e.g. Head of Compliance"}},
       uses_llm=True)
def write_sequence(ctx, domain: str, persona: str | None = None) -> dict:
    cfg = icp(ctx)
    seller = cfg["seller"]
    persona = persona or cfg["icp"]["personas"][0]["title"]
    facts = _facts(ctx, domain)
    angle = pick_angle(ctx, domain)
    steps = ctx.ask(
        f"Write a 3-step cold sequence from {seller['name']} ({seller['offering'].strip()}) to the {persona} at "
        f"{facts['company']}. Angle: {angle['angle']}. Use only these facts and quote at least one exactly: "
        f"{json.dumps(facts, default=str)}. Plain, specific, under 90 words per step, one question per step, "
        "use {first_name} as the greeting token. JSON list of {day, channel, subject, body}.",
        tier="smart", as_json=True, max_tokens=1800)
    if not isinstance(steps, list):
        s = angle["signal"]
        hook = (f"saw {facts['company']} posted {facts['pain_role_count']} compliance, risk and operations roles in "
                f"the US over the last three months, including {facts['pain_roles'][0]}" if facts["pain_roles"] else
                f"saw the news: \"{short(s['detail'], 90)}\"" if s else f"have been following {facts['company']}")
        steps = [
            {"day": 1, "channel": "email", "subject": f"{facts['company']} compliance queue",
             "body": f"Hi {{first_name}},\n\nI {hook}. When a team grows like that, review queues and evidence "
                     f"requests usually grow faster than headcount.\n\n{seller['name']} automates evidence collection "
                     "and case notes for KYC, KYB and AML alerts, so analysts spend their time on decisions.\n\n"
                     "How is the review queue handled today?"},
            {"day": 4, "channel": "email", "subject": "Re: " + f"{facts['company']} compliance queue",
             "body": "Hi {first_name},\n\nOne number worth knowing before the new hires start: how many hours a week "
                     "go into assembling evidence for partner-bank requests. Teams we work with track it first. "
                     "Is that something you measure?"},
            {"day": 9, "channel": "email", "subject": "Closing the loop",
             "body": "Hi {first_name},\n\nI'll stop here. If evidence packs or alert triage move up the list this "
                     f"quarter, I'm glad to show how other {facts['segment'] or 'fintech'} teams set it up. "
                     "Worth a 20-minute look?"},
        ]
    sid = ctx.store.insert("sequences", {"domain": domain, "persona": persona, "angle": angle["angle"],
                                         "steps": steps, "status": "draft", "created_at": now()})
    return {"sequence_id": sid, "company": facts["company"], "persona": persona, "angle": angle["angle"], "steps": steps}


@skill("personalised_sequences", "Quality-check and queue",
       "Check a sequence before anyone sends it: length, one question per step, no spam phrases, no unresolved "
       "tokens, and every number in the copy traceable to a fact. Passing sequences go to the approval queue.",
       {"sequence_id": {"type": "integer"}})
def check_sequence(ctx, sequence_id: int) -> dict:
    s = ctx.store.one("SELECT * FROM sequences WHERE id = ?", (sequence_id,))
    if not s:
        return {"error": "no such sequence"}
    steps = loads(s["steps"], [])
    facts_text = json.dumps(_facts(ctx, s["domain"]), default=str)
    issues = []
    for st in steps:
        body = st.get("body", "")
        words = len(body.split())
        if words > 120:
            issues.append(f"day {st.get('day')}: {words} words (max 120)")
        if body.count("?") == 0:
            issues.append(f"day {st.get('day')}: no question to reply to")
        if SPAM.search(body):
            issues.append(f"day {st.get('day')}: spam phrase '{SPAM.search(body).group(0)}'")
        if re.search(r"\{(?!first_name\})[^}]+\}", body):
            issues.append(f"day {st.get('day')}: unresolved token")
        for num in re.findall(r"\b\d[\d,.]*%?", body):
            if num.rstrip(".,") not in facts_text and num not in {"20", "15", "1", "2", "3"}:
                issues.append(f"day {st.get('day')}: number {num} not found in the facts")
    status = "ready" if not issues else "needs_edit"
    ctx.store.execute("UPDATE sequences SET checks = ?, status = ? WHERE id = ?", (json.dumps(issues), status, sequence_id))
    if status == "ready":
        c = company(ctx, s["domain"])
        title = f"Send sequence to {s['persona']} at {c['name']}?"
        # a newer sequence for the same person replaces the one still waiting
        ctx.store.execute("UPDATE approvals SET status = 'superseded', decided_at = ? WHERE kind = 'sequence' "
                          "AND status = 'pending' AND title = ?", (now(), title))
        ctx.store.insert("approvals", {"kind": "sequence", "ref": str(sequence_id),
                                       "title": title,
                                       "payload": {"steps": steps, "angle": s["angle"]}, "run_id": ctx.run_id,
                                       "created_at": now()})
    return {"sequence_id": sequence_id, "status": status, "issues": issues}


# ------------------------------------------------------------------ Reply Triage
REPLY_RULES = [
    ("unsubscribe", r"\b(unsubscribe|remove me|stop emailing|take me off|do not contact)\b"),
    ("out_of_office", r"\b(out of (the )?office|ooo|on leave|parental leave|back on|limited access to email|vacation)\b"),
    ("referral", r"\b(reach out to|talk to|speak with|better person|cc'?ing|looping in|forwarding (this|to))\b"),
    ("interested", r"\b(interested|let'?s (talk|chat|set up)|send (over )?(some )?times|happy to (chat|talk|connect)|"
                   r"sounds (good|interesting)|book a time|calendar|demo)\b"),
    ("objection", r"\b(already (use|have|working with)|no budget|not a priority|bad timing|next (quarter|year)|"
                  r"built (it )?in-house|too expensive|not (the right )?time)\b"),
    ("not_interested", r"\b(not interested|no thanks|no thank you|pass on this|not a fit)\b"),
]


def _rule_category(text: str) -> str:
    for cat, pat in REPLY_RULES:
        if re.search(pat, text, re.I):
            return cat
    return "needs_human"


@skill("reply_triage", "Classify replies",
       "Read new replies and sort each into interested, objection, referral, out of office, unsubscribe, not "
       "interested, or needs a human.",
       {"path": {"type": "string", "description": "CSV with lead_email, body (default: data/fixtures/replies.csv)."},
        "rows": {"type": "array", "items": {"type": "object"}, "description": "Replies sent directly as "
                 "{lead_email, body}, e.g. from a sequencer webhook."}},
       uses_llm=True)
def classify_reply(ctx, path: str | None = None, rows: list | None = None) -> dict:
    if rows is None:
        p = Path(path) if path else ROOT / "data" / "fixtures" / "replies.csv"
        rows = list(csv.DictReader(p.open()))
    rows = [r for r in rows if not ctx.store.one(
        "SELECT 1 FROM replies WHERE lead_email = ? AND body = ?", (r["lead_email"], r["body"]))]
    claude = ctx.ask("Classify each sales reply: interested, objection, referral, out_of_office, unsubscribe, "
                     "not_interested, needs_human. JSON list of {i, category, confidence}.\n\n" +
                     json.dumps([{"i": i, "reply": r["body"]} for i, r in enumerate(rows)]),
                     tier="fast", as_json=True) if rows else None
    by_i = {x["i"]: x for x in claude} if isinstance(claude, list) else {}
    counts = Counter()
    for i, r in enumerate(rows):
        cat = by_i.get(i, {}).get("category") or _rule_category(r["body"])
        conf = by_i.get(i, {}).get("confidence") or (0.9 if cat != "needs_human" else 0.4)
        ctx.store.insert("replies", {"lead_email": r["lead_email"], "body": r["body"], "category": cat,
                                     "confidence": conf, "created_at": now()})
        counts[cat] += 1
    return {"new_replies": len(rows), "by_category": dict(counts), "classifier": "claude" if by_i else "rules"}


@skill("reply_triage", "Extract the next step",
       "For each classified reply, pull out the concrete next step: book a meeting, contact the referred person, "
       "follow up after a return date, answer an objection, or suppress.")
def extract_next_step(ctx) -> dict:
    out = Counter()
    for r in ctx.store.query("SELECT * FROM replies WHERE next_step IS NULL"):
        b, cat = r["body"], r["category"]
        if cat == "interested":
            step = "Book a meeting: send two time slots this week"
        elif cat == "referral":
            m = re.search(r"([A-Z][a-z]+(?: [A-Z][a-z]+)?)\s*\(?([\w.+-]+@[\w.-]+)?", b.split("reach out to")[-1]
                          if "reach out to" in b else b)
            step = f"Contact the referred person{': ' + m.group(0).strip() if m else ''}; mention who referred you"
        elif cat == "out_of_office":
            m = re.search(r"back (on|from)?\s*([A-Z][a-z]+ \d{1,2}|\d{1,2}/\d{1,2})", b)
            step = f"Pause and follow up after {m.group(2)}" if m else "Pause the sequence for 10 days"
        elif cat == "objection":
            kind = ("timing" if re.search(r"quarter|year|timing|time", b, re.I) else
                    "incumbent" if re.search(r"already|in-house", b, re.I) else "budget")
            step = f"Answer the {kind} objection, then set a reminder"
        elif cat in ("unsubscribe", "not_interested"):
            step = "Suppress: remove from all sequences"
        else:
            step = "Needs a person to read it"
        ctx.store.execute("UPDATE replies SET next_step = ? WHERE id = ?", (step, r["id"]))
        out[step.split(":")[0]] += 1
    return {"next_steps": dict(out)}


@skill("reply_triage", "Draft the response",
       "Draft a short response for replies that need one (interested, referral, objection) and queue it for approval.",
       uses_llm=True)
def draft_response(ctx) -> dict:
    seller = icp(ctx)["seller"]
    rows = ctx.store.query("SELECT * FROM replies WHERE draft IS NULL AND category IN ('interested','referral','objection')")
    for r in rows:
        draft = ctx.ask(f"Draft a 2-4 sentence reply from a {seller['name']} rep. Their message: \"{r['body']}\". "
                        f"Next step: {r['next_step']}. Be direct, no fluff, no invented facts.", tier="fast")
        if draft is None:
            draft = {
                "interested": "Thanks, glad it's useful. Would Tuesday at 11:00 or Thursday at 15:00 ET work for 25 "
                              "minutes? I'll bring a short walkthrough of how evidence packs get built.",
                "referral": "Thank you, I appreciate the pointer. I'll reach out and mention you suggested it.",
                "objection": "Understood, thanks for saying so. Most teams start by timing one evidence request end "
                             "to end; if that number looks fine, we stop there. Can I check back next quarter?",
            }[r["category"]]
        ctx.store.execute("UPDATE replies SET draft = ? WHERE id = ?", (draft, r["id"]))
        ctx.store.insert("approvals", {"kind": "reply", "ref": str(r["id"]), "title": f"Reply to {r['lead_email']}",
                                       "payload": {"their_message": r["body"], "draft": draft,
                                                   "next_step": r["next_step"]},
                                       "run_id": ctx.run_id, "created_at": now()})
    return {"drafted": len(rows)}
