"""MCP server: the 12 workflows plus the approval queue, as tools for Claude Desktop, claude.ai or any MCP client.

When Claude is the client, it does the reasoning in the conversation, so this server needs no API key of its own:
the workflows run their skills in rules mode and hand Claude the results. Set ANTHROPIC_API_KEY as well if you
want each workflow to run as its own agent.
"""

from __future__ import annotations

import json

from mcp.server.mcpserver import MCPServer

from .store import loads
from .workflows import WORKFLOWS

INSTRUCTIONS = ("Pipeline Maker Agent builds outbound pipeline for a B2B seller whose buyers are US fintech companies. "
                "Start with run_signal_watchlist and run_hiring_signals to collect signals, run_lead_scoring to tier "
                "accounts, then research, sequences and routing. Nothing is sent or changed in a CRM until a person "
                "approves it with decide_approval.")


def build(agent=None) -> MCPServer:
    if agent is None:
        from .orchestrator import Agent
        agent = Agent()
    server = MCPServer("pipeline-maker", title="Pipeline Maker Agent", instructions=INSTRUCTIONS, version="1.0")

    def make(wf_id: str):
        wf = WORKFLOWS[wf_id]

        def run_workflow(domains: list[str] | None = None, options: dict | None = None) -> dict:
            inputs = dict(options or {})
            if domains:
                inputs["domains"] = domains
            res = agent.run(wf_id, inputs, trigger="prompt")
            return {"run_id": res["run_id"], "status": res["status"], "summary": res["summary"],
                    "output": res["output"], "follow_on": res.get("next", {}).get("summary")}
        server.add_tool(run_workflow, name=f"run_{wf_id}", title=wf.title,
                        description=f"{wf.summary} Skills: {', '.join(wf.skills)}. Optional `domains` limits it to "
                                    f"those companies; `options` takes {json.dumps(wf.inputs) if wf.inputs else 'nothing'}.")

    for wf_id in WORKFLOWS:
        make(wf_id)

    @server.tool(description="Top accounts by ICP score with tier, owner, signal score and the strongest signal.")
    def top_accounts(limit: int = 15) -> list[dict]:
        sig = agent.store.get("signal_scores", {})
        rows = agent.store.query("SELECT domain, name, industry, tier, icp_score, owner FROM companies "
                                 "ORDER BY icp_score DESC LIMIT ?", (limit,))
        return [{**r, "signal_score": sig.get(r["domain"], {}).get("score", 0),
                 "why_now": sig.get(r["domain"], {}).get("top", "")} for r in rows]

    @server.tool(description="The saved account brief and recent signals for one company domain.")
    def account(domain: str) -> dict:
        c = agent.store.one("SELECT * FROM companies WHERE domain = ?", (domain,))
        if not c:
            return {"error": f"{domain} is not in the database"}
        b = agent.store.one("SELECT brief FROM briefs WHERE domain = ?", (domain,))
        return {"company": c, "brief": loads(b["brief"]) if b else None,
                "signals": agent.store.query("SELECT type, detail, date, url FROM signals WHERE domain = ? "
                                             "ORDER BY points DESC LIMIT 10", (domain,))}

    @server.tool(description="Items waiting for a person: sequences to send, replies, champion notes, new companies, CRM fixes.")
    def pending_approvals(kind: str | None = None) -> list[dict]:
        where, params = ("AND kind = ?", (kind,)) if kind else ("", ())
        return [{**r, "payload": loads(r["payload"])} for r in agent.store.query(
            f"SELECT id, kind, title, payload, created_at FROM approvals WHERE status = 'pending' {where} "
            "ORDER BY id DESC LIMIT 50", params)]

    @server.tool(description="Approve or reject an item from pending_approvals. Only do this when the user says so.")
    def decide_approval(approval_id: int, approve: bool) -> dict:
        from .approvals import decide
        return decide(agent.store, approval_id, approve)

    @server.tool(description="Recent workflow runs with trigger, mode, summary and cost.")
    def recent_runs(limit: int = 10) -> list[dict]:
        return agent.store.query("SELECT id, workflow, trigger, mode, status, summary, cost, started FROM runs "
                                 "ORDER BY id DESC LIMIT ?", (limit,))

    return server
