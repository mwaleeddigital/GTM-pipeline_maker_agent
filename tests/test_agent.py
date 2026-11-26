from __future__ import annotations

import csv
import json
from types import SimpleNamespace

import pytest

from pipeline_maker.config import Settings
from pipeline_maker.llm import LLM, parse_json
from pipeline_maker.orchestrator import SKILLS, Agent
from pipeline_maker.skills import Context
from pipeline_maker.skills.common import classify_title, decayed
from pipeline_maker.skills.outreach import _rule_category
from pipeline_maker.skills.pipeline import two_prop, wilson
from pipeline_maker.skills.signals import _rule_type
from pipeline_maker.store import Store, loads
from pipeline_maker.workflows import GROUPS, PIPELINE, WORKFLOWS


# ---------------------------------------------------------------- structure
def test_twelve_workflows_three_skills_each():
    assert len(WORKFLOWS) == 12 and len(PIPELINE) == 12
    assert {w.group for w in WORKFLOWS.values()} == set(GROUPS)
    used = [s for w in WORKFLOWS.values() for s in w.skills]
    assert len(used) == 36 == len(set(used))
    for s in used:
        sk = SKILLS[s]
        assert sk.workflow in WORKFLOWS and s in WORKFLOWS[sk.workflow].skills
        assert sk.description and sk.params["type"] == "object"


# ---------------------------------------------------------------- rules
def test_decay_halves_at_half_life():
    assert decayed(30, 45, 0) == 30
    assert decayed(30, 45, 45) == 15
    assert decayed(30, 45, None) == 0


def test_title_classification():
    cfg = Settings().yaml("icp")
    assert classify_title(cfg, "BSA/AML Officer") == "compliance"
    assert classify_title(cfg, "Fraud Strategy Lead") == "risk_fraud"
    assert classify_title(cfg, "Technical Operations Engineer") == "engineering"
    assert classify_title(cfg, "People Operations Partner") == "people"
    assert classify_title(cfg, "Payments Operations Associate") == "operations"
    assert classify_title(cfg, "Senior Recruiter - Compliance") == "people"
    assert classify_title(cfg, "Machine Learning Engineer, Fraud") == "engineering"


def test_news_rules():
    assert _rule_type("Ramp raises $500M at a $32B valuation") == "funding"
    assert _rule_type("Robinhood co-leads $5 million seed round for Rialto") is None or \
        _rule_type("Robinhood co-leads $5 million seed round for Rialto") != "funding"
    assert _rule_type("Chime settles with CFPB over account closures") == "regulatory_news"
    assert _rule_type("Mercury launches AI-native payroll") == "product_launch"
    assert _rule_type("Coinbase stock price target raised by analyst") is None
    assert _rule_type("Coinbase: Why I Am Adding Near Trough Valuation (NASDAQ:COIN)") is None


def test_reply_rules():
    assert _rule_category("Please remove me from your list") == "unsubscribe"
    assert _rule_category("I'm out of the office until Dec 8") == "out_of_office"
    assert _rule_category("Not the right person, reach out to Dana") == "referral"
    assert _rule_category("Sounds interesting, send some times") == "interested"
    assert _rule_category("We already use an in-house tool") == "objection"


def test_stats():
    lo, hi = wilson(5, 10)
    assert 0.2 < lo < 0.5 < hi < 0.8
    assert two_prop(30, 100, 30, 100) == 1.0
    assert two_prop(40, 100, 15, 100) < 0.001


def test_parse_json_from_prose():
    assert parse_json('Here you go:\n```json\n[{"i": 1, "type": "funding"}]\n```') == [{"i": 1, "type": "funding"}]
    assert parse_json('{"a": 2} trailing') == {"a": 2}
    assert parse_json("no json") is None


# ---------------------------------------------------------------- end to end, rules mode
def test_full_pipeline_rules_mode(agent):
    results = agent.run_pipeline()
    assert [r["status"] for r in results] == ["done"] * 12, [r["summary"] for r in results if r["status"] != "done"]
    st = agent.store
    # signals: funding for Ramp, regulatory for Chime, analyst chatter ignored, hiring signals from US roles only
    types = {(r["domain"], r["type"]) for r in st.query("SELECT domain, type FROM signals")}
    assert ("ramp.com", "funding") in types and ("chime.com", "regulatory_news") in types
    assert ("ramp.com", "hiring_compliance") in types and ("chime.com", "hiring_compliance") in types
    assert ("stripe.com", "hiring_risk_fraud") not in types  # Dublin role does not count
    # every account scored with reasons; Ramp ends up tier A
    ramp = st.one("SELECT * FROM companies WHERE domain = 'ramp.com'")
    assert ramp["tier"] == "A" and ramp["owner"] and loads(ramp["score_reasons"])
    # sequences were written and checked, and wait for approval
    assert st.one("SELECT COUNT(*) n FROM approvals WHERE kind = 'sequence' AND status = 'pending'")["n"] >= 1
    # discovery keeps US candidates and skips the London one
    names = [loads(a["payload"])["name"] for a in st.query("SELECT payload FROM approvals WHERE kind = 'new_company'")]
    assert "Brightledger" in names and not any("Payflo" in n for n in names)
    # data clean-up merged duplicates and flagged bad emails
    statuses = {r["email_status"] for r in st.query("SELECT email_status FROM leads WHERE merged_from = 0")}
    assert {"disposable", "role_address", "free_mail", "invalid_syntax"} <= statuses
    assert st.one("SELECT COUNT(*) n FROM leads WHERE merged_from > 0")["n"] >= 1
    # every step was logged
    assert st.one("SELECT COUNT(*) n FROM steps")["n"] >= 36


def test_signal_trigger_chains_research_then_sequences(agent):
    agent.run("hiring_signals", chain=False)
    res = agent.run("signal_watchlist", trigger="schedule")
    assert res["output"]["newly_hot"], "expected at least one hot account"
    nxt = res["next"]
    assert nxt["workflow"] == "account_research" and nxt["status"] == "done"
    assert nxt["next"]["workflow"] == "personalised_sequences"
    runs = agent.store.query("SELECT workflow, trigger, parent_run FROM runs ORDER BY id")
    assert runs[-1]["trigger"] == "signal" and runs[-1]["parent_run"] == runs[-2]["parent_run"] + 1 or runs[-1]["parent_run"]


def test_sequence_check_catches_invented_numbers(agent):
    agent.run("hiring_signals", chain=False)
    agent.run("lead_scoring", chain=False)
    ctx = Context(agent.store, agent.settings, agent.llm)
    sid = agent.store.insert("sequences", {"domain": "ramp.com", "persona": "Head of Compliance", "angle": "x",
                                           "steps": [{"day": 1, "subject": "Hi", "body": "We cut review time by 73% guaranteed."}],
                                           "status": "draft"})
    out = SKILLS["check_sequence"].fn(ctx, sequence_id=sid)
    assert out["status"] == "needs_edit"
    assert any("73%" in i for i in out["issues"]) and any("spam" in i for i in out["issues"])
    assert any("no question" in i for i in out["issues"])


def test_routing_is_fair_and_rule_ordered(agent):
    for w in ("signal_watchlist", "hiring_signals", "lead_scoring", "lead_routing"):
        agent.run(w, chain=False)
    rows = agent.store.query("SELECT tier, industry, owner, routing_rule FROM companies WHERE owner IS NOT NULL")
    for r in rows:
        if r["tier"] == "A" and r["industry"] in ("banking and BaaS", "lending", "crypto and stablecoins"):
            assert r["routing_rule"] == "Tier A, regulated segment" and r["owner"] == "Jordan Blake"
    b = [r["owner"] for r in rows if r["tier"] == "B"]
    if len(b) >= 2:
        assert abs(b.count("Ana Torres") - b.count("Sam Okafor")) <= 1


def test_approvals_apply_and_export(agent, tmp_path):
    from pipeline_maker.approvals import decide
    agent.run_pipeline()
    seq = agent.store.one("SELECT id, ref FROM approvals WHERE kind = 'sequence' AND status = 'pending'")
    assert decide(agent.store, seq["id"], True)["status"] == "approved"
    assert agent.store.one("SELECT status FROM sequences WHERE id = ?", (int(seq["ref"]),))["status"] == "approved"
    assert list(csv.DictReader((tmp_path / "output" / "approved_sequences.csv").open()))
    fix = agent.store.one("SELECT id FROM approvals WHERE kind = 'crm_fixes'")
    assert "applied" in decide(agent.store, fix["id"], True)["applied"]
    assert decide(agent.store, fix["id"], True)["error"].startswith("already")


def test_prompt_routing_without_claude(agent):
    agent.run("signal_watchlist", chain=False)
    assert agent.route("which fintechs are hiring compliance people?")[0] == "hiring_signals"
    wf, inputs = agent.route("research ramp.com for me")
    assert wf == "account_research" and inputs["domains"] == ["ramp.com"]
    assert agent.route("write this week's funnel report")[0] == "funnel_report"


# ---------------------------------------------------------------- Claude mode, with a scripted fake client
class FakeClient:
    """Plays back Claude responses: first a tool call, then a final answer."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.messages = self

    def create(self, **kw):
        self.calls.append({**kw, "messages": list(kw["messages"])})  # snapshot: the agent keeps appending
        kind, payload = self.script.pop(0)
        usage = SimpleNamespace(input_tokens=1000, output_tokens=200)
        if kind == "tool":
            blocks = [SimpleNamespace(type="text", text="Checking."),
                      SimpleNamespace(type="tool_use", id="t1", name=payload[0], input=payload[1])]
            return SimpleNamespace(content=blocks, stop_reason="tool_use", usage=usage)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=payload)], stop_reason="end_turn", usage=usage)


def test_agent_loop_with_claude(agent):
    fake = FakeClient([("tool", ("fetch_open_roles", {"domains": ["ramp.com"]})),
                       ("text", "Ramp has 3 US compliance and risk roles.")])
    agent.llm = LLM(agent.settings, client=fake)
    res = agent.run("hiring_signals", chain=False)
    assert res["mode"] == "claude" and res["summary"].startswith("Ramp has 3")
    step = agent.store.one("SELECT * FROM steps WHERE run_id = ?", (res["run_id"],))
    assert step["skill"] == "fetch_open_roles" and json.loads(step["args"]) == {"domains": ["ramp.com"]}
    tools = {t["name"] for t in fake.calls[0]["tools"]}
    assert tools == {"fetch_open_roles", "classify_roles", "hiring_summary"}
    run = agent.store.one("SELECT * FROM runs WHERE id = ?", (res["run_id"],))
    assert run["tokens_in"] == 2000 and run["cost"] > 0
    # the second request carried the tool result back to Claude
    assert fake.calls[1]["messages"][-1]["content"][0]["type"] == "tool_result"


def test_agent_rejects_skills_from_other_workflows(agent):
    fake = FakeClient([("tool", ("write_sequence", {"domain": "ramp.com"})), ("text", "ok")])
    agent.llm = LLM(agent.settings, client=fake)
    agent.run("hiring_signals", chain=False)
    result = fake.calls[1]["messages"][-1]["content"][0]
    assert result["is_error"] and "not one of this workflow's skills" in result["content"]


# ---------------------------------------------------------------- interfaces
def test_web_api_and_webhook(agent):
    from fastapi.testclient import TestClient
    from pipeline_maker.web.app import create_app
    import time
    c = TestClient(create_app(agent))
    s = c.get("/api/state").json()
    assert len(s["workflows"]) == 12 and s["status"]["claude"].startswith("rules")
    assert c.post("/hooks/data_cleanup", json={"rows": [{"email": "a@b.example"}]},
                  headers={"x-webhook-secret": "wrong"}).status_code == 401
    r = c.post("/hooks/data_cleanup", json={"rows": [{"Email": "new.person@acme.example", "Name": "New Person",
                                                       "Title": "VP Risk", "Company": "Acme"}]},
               headers={"x-webhook-secret": agent.settings.webhook_secret})
    run_id = r.json()["run_id"]
    for _ in range(50):
        run = c.get(f"/api/runs/{run_id}").json()
        if run["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    assert run["status"] == "done" and run["trigger"] == "webhook"
    assert agent.store.one("SELECT * FROM leads WHERE email = 'new.person@acme.example'")["first_name"] == "New"


def test_mcp_server_lists_workflow_tools(agent):
    import asyncio
    from pipeline_maker.mcp_server import build
    server = build(agent)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {f"run_{w}" for w in WORKFLOWS} <= names
    assert {"top_accounts", "account", "pending_approvals", "decide_approval", "recent_runs"} <= names
    out = asyncio.run(server.call_tool("run_hiring_signals", {}))
    assert "Read" in out.content[0].text
