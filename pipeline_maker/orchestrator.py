"""Runs workflows. Four ways in (the triggers): prompt, signal (follow-on runs), webhook, schedule.

With a Claude key, each workflow is an agent: Claude gets the workflow brief and its three skills as tools and
decides what to call. Without one, the workflow's default plan calls the same skills in order. Either way every
skill call is logged as a step with its arguments, a preview of the result, timing and mode.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any

from .config import Settings
from .llm import LLM
from .skills import Context, load_all
from .store import Store, now
from .workflows import CHAINS, PIPELINE, WORKFLOWS, top_accounts

SKILLS = load_all()
TRIGGERS = ("prompt", "signal", "webhook", "schedule", "manual")


def preview(obj: Any, n: int = 600) -> str:
    s = json.dumps(obj, default=str, ensure_ascii=False)
    return s if len(s) <= n else s[: n - 1] + "…"


class Agent:
    def __init__(self, settings: Settings | None = None, store: Store | None = None, llm: LLM | None = None):
        self.settings = settings or Settings()
        self.store = store or Store(self.settings.db_path)
        self.llm = llm or LLM(self.settings)
        self._lock = threading.Lock()
        if os.getenv("PMA_SAMPLE_CRM", "1") == "1":
            from .fixtures import seed_sample_crm
            seed_sample_crm(self.store)

    # ------------------------------------------------------------------ one workflow
    def run(self, workflow: str, inputs: dict | None = None, trigger: str = "manual", parent: int | None = None,
            chain: bool = True, run_id: int | None = None) -> dict:
        wf = WORKFLOWS[workflow]
        inputs = {k: v for k, v in (inputs or {}).items() if v not in (None, "", [])}
        mode = "claude" if self.llm.live else "rules"
        if run_id is None:
            run_id = self.start(workflow, inputs, trigger, parent)
        else:
            self.store.execute("UPDATE runs SET status='running', mode=? WHERE id=?", (mode, run_id))
        ctx = Context(self.store, self.settings, self.llm, run_id)
        usage0 = (self.llm.usage.tokens_in, self.llm.usage.tokens_out, self.llm.usage.cost)
        results: dict[str, Any] = {}
        idx = [0]

        def call(name: str, args: dict) -> Any:
            if name not in wf.skills:
                raise ValueError(f"{name} is not one of this workflow's skills: {', '.join(wf.skills)}")
            sk = SKILLS[name]
            ctx.mode_used.clear()
            t0 = time.time()
            out = sk.fn(ctx, **{k: v for k, v in args.items() if v is not None})
            used = "claude" if "claude" in ctx.mode_used else ("rules" if sk.uses_llm else "code")
            idx[0] += 1
            self.store.insert("steps", {"run_id": run_id, "idx": idx[0], "skill": name, "args": preview(args, 300),
                                        "preview": preview(out, 2500), "ms": int((time.time() - t0) * 1000),
                                        "mode": used, "created_at": now()})
            results.setdefault(name, []).append(out)
            return out

        try:
            if self.llm.live:
                summary = self._agentic(wf, inputs, ctx, call) or ""
            else:
                last = {}
                for name, args in wf.plan(ctx, inputs):
                    args = {k: (last.get(v.split(".", 1)[1]) if isinstance(v, str) and v.startswith("$last.") else v)
                            for k, v in args.items()}
                    last = call(name, args) or {}
                summary = self._summarise(wf, results)
            status = "done"
        except Exception as e:  # recorded on the run so the UI and the scheduler can show it
            summary, status = f"Failed: {type(e).__name__}: {e}", "failed"
        u = self.llm.usage
        output = self._output(workflow, results, ctx)
        self.store.execute("UPDATE runs SET status=?, finished=?, summary=?, output=?, tokens_in=?, tokens_out=?, cost=? "
                           "WHERE id=?", (status, now(), summary, preview(output, 20000), u.tokens_in - usage0[0],
                                          u.tokens_out - usage0[1], round(u.cost - usage0[2], 4), run_id))
        res = {"run_id": run_id, "workflow": workflow, "status": status, "mode": mode, "summary": summary,
               "output": output, "steps": idx[0]}
        if chain and status == "done" and workflow in CHAINS:
            nxt = CHAINS[workflow](output)
            if nxt:
                res["next"] = self.run(nxt[0], nxt[1], trigger="signal", parent=run_id, chain=True)
        return res

    def start(self, workflow: str, inputs: dict, trigger: str, parent: int | None = None) -> int:
        assert trigger in TRIGGERS, trigger
        return self.store.insert("runs", {"workflow": workflow, "trigger": trigger, "inputs": inputs, "status": "queued",
                                          "mode": "claude" if self.llm.live else "rules", "started": now(),
                                          "parent_run": parent})

    def run_async(self, workflow: str, inputs: dict | None = None, trigger: str = "manual") -> int:
        run_id = self.start(workflow, inputs or {}, trigger)
        threading.Thread(target=self._locked_run, args=(workflow, inputs, trigger, run_id), daemon=True).start()
        return run_id

    def _locked_run(self, workflow, inputs, trigger, run_id):
        with self._lock:  # one workflow at a time; SQLite and the APIs both prefer it
            self.run(workflow, inputs, trigger, run_id=run_id)

    # ------------------------------------------------------------------ Claude mode
    def _agentic(self, wf, inputs, ctx, call) -> str | None:
        seller = self.settings.yaml("icp")["seller"]
        system = (f"You are the {wf.title} workflow of a GTM agent building pipeline for {seller['name']}, which sells: "
                  f"{seller['offering'].strip()} Buyers are US fintech companies. Use your tools to do the job, then "
                  "reply with a short summary for a sales leader: what you found, the numbers, and the next action. "
                  "Never invent facts; if a tool returns nothing, say so.")
        task = wf.brief
        if wf.id in ("account_research", "personalised_sequences"):
            inputs.setdefault("domains", top_accounts(ctx, inputs, inputs.get("limit", 5)))
        if inputs:
            task += f"\n\nInputs: {json.dumps(inputs)}"
        tools = [SKILLS[s].tool() for s in wf.skills]
        return self.llm.agent(system, task, tools, call, tier="smart",
                              web_search=wf.id in ("account_research", "icp_list_builder"))

    # ------------------------------------------------------------------ rules mode summaries
    def _summarise(self, wf, r: dict) -> str:
        def kv(d: dict) -> str:
            return ", ".join(f"{v} {str(k).replace('_', ' ')}" for k, v in sorted(d.items(), key=lambda x: -x[1])) or "none"

        g = lambda k: (r.get(k) or [{}])[-1]
        if wf.id == "signal_watchlist":
            s, sc = g("scan_news"), g("score_signals")
            top = sc.get("top", [])[:3]
            return (f"Checked {s.get('headlines_checked', 0)} headlines and recorded {s.get('signals_found', 0)} signals. "
                    f"{sc.get('hot', 0)} accounts are hot, {len(sc.get('newly_hot', []))} newly. Strongest: " +
                    "; ".join(f"{t['company']} ({t['score']})" for t in top) + ".")
        if wf.id == "hiring_signals":
            f, h = g("fetch_open_roles"), g("hiring_summary")
            return (f"Read {f.get('open_roles', 0)} open roles at {f.get('companies', 0)} companies. "
                    f"{h.get('companies', 0)} companies are hiring for compliance, risk or operations, "
                    f"making {h.get('signals', 0)} signals.")
        if wf.id == "icp_list_builder":
            return (f"Drafted the ICP for review, found {len(g('find_companies').get('candidates', []))} new candidate "
                    f"companies, and enriched {g('enrich_company').get('enriched', 0)} from their websites.")
        if wf.id == "data_cleanup":
            n, d, v = g("normalize_leads"), g("dedupe_leads"), g("validate_emails")
            return (f"Imported {n.get('imported', 0)} of {n.get('rows', 0)} rows, merged {d.get('duplicates_merged', 0)} "
                    f"duplicates, and validated {v.get('checked', 0)} emails: {kv(v.get('by_status', {}))}.")
        if wf.id == "lead_scoring":
            t = g("assign_tiers")
            return (f"Scored {g('score_accounts').get('accounts', 0)} accounts: {t.get('accounts_A', 0)} tier A, "
                    f"{t.get('accounts_B', 0)} tier B, {t.get('accounts_C', 0)} tier C. "
                    f"{g('review_scores').get('note', '')}")
        if wf.id == "account_research":
            return f"Wrote {len(r.get('write_brief', []))} account briefs: " + \
                   ", ".join(b.get("company", "") for b in r.get("write_brief", [])) + "."
        if wf.id == "personalised_sequences":
            checks = r.get("check_sequence", [])
            ok = sum(1 for c in checks if c.get("status") == "ready")
            return f"Wrote {len(r.get('write_sequence', []))} sequences; {ok} passed the checks and are waiting for approval."
        if wf.id == "reply_triage":
            return (f"Triaged {g('classify_reply').get('new_replies', 0)} replies "
                    f"({kv(g('classify_reply').get('by_category', {}))}) and drafted {g('draft_response').get('drafted', 0)} responses.")
        if wf.id == "lead_routing":
            a = g("assign_owner")
            if not a.get("assigned"):
                return (f"No new tier A or B accounts to route; {g('match_rule').get('already_owned', 0)} already have "
                        "an owner.")
            return (f"Routed {a.get('assigned', 0)} accounts ({kv(a.get('per_owner', {}))}) and pushed them to the "
                    f"{g('push_to_crm').get('crm')} CRM.")
        if wf.id == "champion_tracker":
            return f"{len(g('detect_job_changes').get('moved', []))} champions changed company; drafted {g('draft_reengage').get('drafted', 0)} notes."
        if wf.id == "crm_hygiene":
            return (f"Found {g('find_duplicate_records').get('duplicates', 0)} duplicates and "
                    f"{g('find_stale_deals').get('open_deals_with_problems', 0)} open deals with problems; "
                    f"proposed {g('propose_fixes').get('fixes', 0)} fixes for approval.")
        if wf.id == "funnel_report":
            return g("write_report").get("report", "")
        return "Done."

    def _output(self, workflow: str, r: dict, ctx) -> dict:
        """Compact result the next workflow (or the UI) can use."""
        if workflow == "signal_watchlist":
            sc = (r.get("score_signals") or [{}])[-1]
            return {"newly_hot": sc.get("newly_hot", []), "top": sc.get("top", [])}
        if workflow == "account_research":
            return {"domains": [d for d in (json.loads(s["args"]).get("domain") for s in self.store.query(
                "SELECT args FROM steps WHERE run_id = ? AND skill = 'write_brief'", (ctx.run_id,))) if d]}
        return {k: v[-1] for k, v in r.items()}

    # ------------------------------------------------------------------ the prompt trigger
    def ask(self, prompt: str) -> dict:
        """Pick the workflow for a request in plain words, then run it."""
        wf_id, inputs = self.route(prompt)
        return self.run(wf_id, inputs, trigger="prompt")

    def route(self, prompt: str) -> tuple[str, dict]:
        if self.llm.live:
            menu = "\n".join(f"- {w.id}: {w.summary} Inputs: {w.inputs}" for w in WORKFLOWS.values())
            out = self.llm.json(f"Pick the one workflow that best handles this request, and its inputs.\n\nRequest: "
                                f"{prompt}\n\nWorkflows:\n{menu}\n\nJSON: {{workflow, inputs}}", tier="fast")
            if isinstance(out, dict) and out.get("workflow") in WORKFLOWS:
                return out["workflow"], out.get("inputs") or {}
        p = prompt.lower()
        best = max(WORKFLOWS.values(), key=lambda w: sum(len(k) for k in w.keywords if k in p))
        if not any(k in p for k in best.keywords):
            best = WORKFLOWS["signal_watchlist"]
        inputs = {}
        doms = re.findall(r"\b[a-z0-9-]+\.(?:com|co|ai|io|app|finance)\b", p)
        if doms:
            inputs["domains"] = doms
        names = {r["name"].lower(): r["domain"] for r in self.store.query("SELECT name, domain FROM companies")}
        hits = [d for n, d in names.items() if re.search(rf"\b{re.escape(n)}\b", p)]
        if hits and "domains" not in inputs:
            inputs["domains"] = hits
        return best.id, inputs

    # ------------------------------------------------------------------ everything
    def run_pipeline(self, trigger: str = "manual") -> list[dict]:
        return [self.run(w, {}, trigger=trigger, chain=False) for w in PIPELINE]
