"""FastAPI app: the UI, its JSON API, and the Webhook trigger.

Run it with `pipeline-maker serve`. Keys entered in the UI live in this process's memory only.
"""

from __future__ import annotations

import hmac
import json
import threading
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from ..config import ROOT
from ..llm import LLM
from ..orchestrator import Agent
from ..workflows import PIPELINE, WORKFLOWS
from . import state as S

TEMPLATE = Path(__file__).parent / "templates" / "index.html"
DIST = ROOT / "frontend" / "dist"


def page(snapshot: dict | None = None) -> str:
    css = (DIST / "app.css").read_text(encoding="utf-8")
    js = (DIST / "app.js").read_text(encoding="utf-8")
    snap = ("<script>window.__SNAPSHOT__ = " + json.dumps(snapshot, default=str).replace("</", "<\\/") + ";</script>"
            if snapshot else "")
    return (TEMPLATE.read_text(encoding="utf-8").replace("/*__CSS__*/", css).replace("<!--__SNAPSHOT__-->", snap)
            .replace("/*__JS__*/", js.replace("</script", "<\\/script")))


class RunBody(BaseModel):
    workflow: str
    inputs: dict = {}


class AskBody(BaseModel):
    prompt: str


class Decision(BaseModel):
    approve: bool


class KeyBody(BaseModel):
    api_key: str = ""


def create_app(agent: Agent | None = None) -> FastAPI:
    agent = agent or Agent()
    app = FastAPI(title="Pipeline Maker Agent", version="1.0")

    @app.get("/", response_class=HTMLResponse)
    def index():
        return page()

    @app.get("/api/state")
    def get_state():
        return S.state(agent)

    @app.post("/api/run")
    def run(body: RunBody):
        if body.workflow not in WORKFLOWS:
            raise HTTPException(404, "unknown workflow")
        return {"run_id": agent.run_async(body.workflow, body.inputs, trigger="manual")}

    @app.post("/api/ask")
    def ask(body: AskBody):
        wf, inputs = agent.route(body.prompt)
        return {"run_id": agent.run_async(wf, inputs, trigger="prompt"), "workflow": wf, "inputs": inputs}

    @app.post("/api/pipeline")
    def pipeline():
        first = agent.start(PIPELINE[0], {}, "manual")

        def go():
            with agent._lock:
                agent.run(PIPELINE[0], {}, "manual", chain=False, run_id=first)
                for w in PIPELINE[1:]:
                    agent.run(w, {}, "manual", chain=False)
        threading.Thread(target=go, daemon=True).start()
        return {"run_id": first}

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: int):
        r = S.run_detail(agent, run_id)
        if not r:
            raise HTTPException(404, "no such run")
        return r

    @app.get("/api/accounts/{domain}")
    def get_account(domain: str):
        a = S.account_detail(agent, domain)
        if not a:
            raise HTTPException(404, "no such account")
        return a

    @app.get("/api/approvals")
    def get_approvals():
        return S.approvals(agent)

    @app.post("/api/approvals/{approval_id}")
    def decide(approval_id: int, body: Decision):
        from ..approvals import decide as do
        return do(agent.store, approval_id, body.approve)

    @app.post("/api/settings")
    def settings(body: KeyBody):
        agent.settings.api_key = body.api_key.strip()
        agent.llm = LLM(agent.settings)
        return {"live": agent.llm.live,
                "message": "Claude is live for this session (the key is kept in memory only)." if agent.llm.live
                else "Key cleared: workflows run in rules mode."}

    # ---------------- the Webhook trigger
    @app.post("/hooks/{workflow}")
    def hook(workflow: str, payload: dict, x_webhook_secret: str = Header(default="")):
        if not hmac.compare_digest(x_webhook_secret, agent.settings.webhook_secret):
            raise HTTPException(401, "bad webhook secret")
        if workflow not in WORKFLOWS:
            raise HTTPException(404, "unknown workflow")
        return {"run_id": agent.run_async(workflow, payload, trigger="webhook")}

    return app
