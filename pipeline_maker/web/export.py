"""Static export: docs/demo.html is the same UI with this run's data baked in, read-only. Good for GitHub Pages."""

from __future__ import annotations

from ..config import ROOT
from ..orchestrator import Agent
from . import state as S
from .app import page


def export(path=None) -> str:
    agent = Agent()
    snap = {"/api/state": S.state(agent), "/api/approvals": S.approvals(agent)}
    for r in agent.store.query("SELECT id FROM runs"):
        snap[f"/api/runs/{r['id']}"] = S.run_detail(agent, r["id"])
    for c in agent.store.query("SELECT domain FROM companies"):
        snap[f"/api/accounts/{c['domain']}"] = S.account_detail(agent, c["domain"])
    out = path or ROOT / "docs" / "demo.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(page(snap), encoding="utf-8")
    return str(out)
