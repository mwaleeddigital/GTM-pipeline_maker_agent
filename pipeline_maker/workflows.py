"""The 12 workflows. Each owns three skills, a brief for Claude, a default plan for rules mode, and follow-ons."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


@dataclass
class Workflow:
    id: str
    group: str
    title: str
    summary: str
    skills: list[str]
    brief: str
    keywords: list[str]
    plan: Callable  # (ctx, inputs) -> list[(skill, args)] executed in order without Claude
    inputs: dict = field(default_factory=dict)  # name -> description, for the UI, CLI and MCP


def top_accounts(ctx, inputs: dict, n: int = 5) -> list[str]:
    if inputs.get("domains"):
        return list(inputs["domains"])
    rows = ctx.store.query("SELECT domain FROM companies WHERE tier = 'A' ORDER BY icp_score DESC LIMIT ?", (n,))
    if not rows:
        rows = ctx.store.query("SELECT domain FROM companies ORDER BY icp_score DESC LIMIT ?", (n,))
    return [r["domain"] for r in rows]


def _seq_plan(ctx, inputs):
    steps = []
    for d in top_accounts(ctx, inputs, inputs.get("limit", 5)):
        steps += [("pick_angle", {"domain": d}), ("write_sequence", {"domain": d, "persona": inputs.get("persona")}),
                  ("check_sequence", {"sequence_id": "$last.sequence_id"})]
    return steps


W = [
    Workflow("signal_watchlist", "Signals", "Signal Watchlist",
             "Watch target accounts and catch funding, regulatory, leadership and launch news as it happens.",
             ["watchlist_sync", "scan_news", "score_signals"],
             "Sync the watchlist, scan recent news for every watched company, then score the signals. Report the "
             "accounts that just became hot and the single strongest signal for each.",
             ["watch", "news", "funding", "signal", "regulatory", "watchlist"],
             lambda ctx, i: [("watchlist_sync", {}), ("scan_news", {"days": i.get("days", 60)}), ("score_signals", {})],
             {"days": "How many days of news to scan (default 60)"}),
    Workflow("champion_tracker", "Signals", "Champion Tracker",
             "Notice when a past champion joins a new company, and reach out while they set their priorities.",
             ["import_champions", "detect_job_changes", "draft_reengage"],
             "Import champions, detect who changed company, and draft a re-engage note for each person who moved.",
             ["champion", "job change", "moved", "alumni", "former customer"],
             lambda ctx, i: [("import_champions", {}), ("detect_job_changes", {}), ("draft_reengage", {})]),
    Workflow("hiring_signals", "Signals", "Hiring Signals",
             "Read every open role at target accounts and turn compliance, risk and ops hiring into buying signals.",
             ["fetch_open_roles", "classify_roles", "hiring_summary"],
             "Fetch open roles from the public job boards, classify them, and summarise which companies are hiring "
             "for the problems the seller solves.",
             ["hiring", "jobs", "roles", "job board", "headcount"],
             lambda ctx, i: [("fetch_open_roles", {"domains": i.get("domains")}), ("classify_roles", {}),
                             ("hiring_summary", {"days": i.get("days", 90)})],
             {"days": "Only roles posted in the last N days count (default 90)"}),
    Workflow("icp_list_builder", "Data", "ICP List Builder",
             "Turn the offering into an ICP, find companies that fit, and enrich them from their websites.",
             ["icp_from_offering", "find_companies", "enrich_company"],
             "Draft the ICP from the offering, find new US fintech companies from recent funding news, and enrich "
             "the watched companies from their websites.",
             ["icp", "list", "find companies", "prospects", "target accounts", "build a list"],
             lambda ctx, i: [("icp_from_offering", {"offering": i.get("offering")}), ("find_companies", {}),
                             ("enrich_company", {})],
             {"offering": "What the seller sells (default: config/icp.yaml)"}),
    Workflow("data_cleanup", "Data", "Data Clean-up",
             "Normalise messy lead files, merge duplicates and validate every email before it reaches a sequence.",
             ["normalize_leads", "dedupe_leads", "validate_emails"],
             "Import and normalise the lead file, merge duplicates, then validate emails.",
             ["clean", "dedupe", "duplicates", "validate", "csv", "import"],
             lambda ctx, i: [("normalize_leads", {"path": i.get("path"), "rows": i.get("rows")}), ("dedupe_leads", {}),
                             ("validate_emails", {})],
             {"path": "CSV of leads (default: the sample inbound file)", "rows": "Records sent by a webhook"}),
    Workflow("lead_scoring", "Data", "Lead Scoring",
             "Score accounts and leads against the ICP with a reason for every point, then tier them.",
             ["score_accounts", "review_scores", "assign_tiers"],
             "Score accounts and leads, review the top scores against their evidence, then assign tiers.",
             ["score", "scoring", "tier", "prioritise", "prioritize", "rank"],
             lambda ctx, i: [("score_accounts", {}), ("review_scores", {}), ("assign_tiers", {})]),
    Workflow("account_research", "Outreach", "Account Research",
             "A one-page brief per account: what they do, why now, likely pains and the questions to ask.",
             ["read_website", "news_digest", "write_brief"],
             "Research each account: read the website and the news digest, then write the brief. Cite every claim.",
             ["research", "brief", "account brief", "tell me about"],
             lambda ctx, i: [s for d in top_accounts(ctx, i, i.get("limit", 5))
                             for s in (("read_website", {"domain": d}), ("news_digest", {"domain": d}),
                                       ("write_brief", {"domain": d}))],
             {"domains": "Accounts to research (default: top tier A)", "limit": "How many (default 5)"}),
    Workflow("personalised_sequences", "Outreach", "Personalised Sequences",
             "Three-step sequences built on each account's own signal, checked for facts before they are queued.",
             ["pick_angle", "write_sequence", "check_sequence"],
             "For each account: pick the angle from its strongest signal, write the sequence, then check it. Fix and "
             "re-check any sequence that fails.",
             ["sequence", "email", "outreach", "write emails", "cadence", "personalised", "personalized"],
             _seq_plan,
             {"domains": "Accounts (default: top tier A)", "persona": "Who to write to (default: Head of Compliance)",
              "limit": "How many accounts (default 5)"}),
    Workflow("reply_triage", "Outreach", "Reply Triage",
             "Sort replies, pull out the next step, and draft the response for a person to approve.",
             ["classify_reply", "extract_next_step", "draft_response"],
             "Classify new replies, extract each next step, and draft responses where one is needed.",
             ["reply", "replies", "inbox", "triage", "responses"],
             lambda ctx, i: [("classify_reply", {"path": i.get("path"), "rows": i.get("rows")}), ("extract_next_step", {}),
                             ("draft_response", {})],
             {"path": "CSV of replies (default: the sample file)", "rows": "Replies sent by a webhook"}),
    Workflow("lead_routing", "Pipeline", "Lead Routing",
             "Match rules, assign owners fairly, and push every routed account to the CRM.",
             ["match_rule", "assign_owner", "push_to_crm"],
             "Match routing rules for tier A and B accounts, assign owners, then push them to the CRM.",
             ["route", "routing", "assign", "owner", "crm push", "hubspot"],
             lambda ctx, i: [("match_rule", {}), ("assign_owner", {}), ("push_to_crm", {})]),
    Workflow("crm_hygiene", "Pipeline", "CRM Hygiene",
             "Find duplicates and stale deals, and propose fixes that only apply after approval.",
             ["find_duplicate_records", "find_stale_deals", "propose_fixes"],
             "Find duplicates and stale deals, then propose a fix plan.",
             ["hygiene", "stale", "clean crm", "duplicates in crm", "pipeline hygiene"],
             lambda ctx, i: [("find_duplicate_records", {}), ("find_stale_deals", {}), ("propose_fixes", {})]),
    Workflow("funnel_report", "Pipeline", "Funnel Report",
             "Count every stage, test which differences are real, and write the weekly report.",
             ["funnel_metrics", "conversion_tests", "write_report"],
             "Count the funnel, run the conversion tests, then write the report.",
             ["funnel", "report", "conversion", "weekly", "metrics", "how are we doing"],
             lambda ctx, i: [("funnel_metrics", {}), ("conversion_tests", {}), ("write_report", {})]),
]
WORKFLOWS = {w.id: w for w in W}
GROUPS = ["Signals", "Data", "Outreach", "Pipeline"]

# Follow-on runs: a workflow's result can trigger another workflow (the "Signal" trigger).
CHAINS = {
    "signal_watchlist": lambda res: ("account_research", {"domains": res.get("newly_hot", [])[:5]})
    if res.get("newly_hot") else None,
    "account_research": lambda res: ("personalised_sequences", {"domains": res.get("domains", [])})
    if res.get("domains") else None,
}

# The full pipeline, in order, used by `pipeline-maker demo` and the "Run everything" button.
PIPELINE = ["signal_watchlist", "hiring_signals", "icp_list_builder", "data_cleanup", "lead_scoring",
            "account_research", "personalised_sequences", "reply_triage", "lead_routing", "champion_tracker",
            "crm_hygiene", "funnel_report"]
