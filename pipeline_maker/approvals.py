"""The approval queue. Agents propose; a person decides. Approving applies the change, rejecting only records it.

Sending email is out of scope on purpose: an approved sequence or reply is marked ready and exported to
output/approved_*.csv for the sequencer, so the human stays the one who presses send.
"""

from __future__ import annotations

import csv

from .config import ROOT
from .store import loads, now


def decide(store, approval_id: int, approve: bool) -> dict:
    a = store.one("SELECT * FROM approvals WHERE id = ?", (approval_id,))
    if not a:
        return {"error": "no such approval"}
    if a["status"] != "pending":
        return {"error": f"already {a['status']}"}
    status = "approved" if approve else "rejected"
    store.execute("UPDATE approvals SET status = ?, decided_at = ? WHERE id = ?", (status, now(), approval_id))
    applied = None
    if approve:
        p = loads(a["payload"], {})
        if a["kind"] == "sequence":
            store.execute("UPDATE sequences SET status = 'approved' WHERE id = ?", (int(a["ref"]),))
            applied = _export("approved_sequences.csv", ["sequence_id", "title", "day", "subject", "body"],
                              [{"sequence_id": a["ref"], "title": a["title"], **{k: s.get(k) for k in ("day", "subject", "body")}}
                               for s in p.get("steps", [])])
        elif a["kind"] in ("reply", "champion_note"):
            applied = _export(f"approved_{a['kind']}s.csv", ["ref", "title", "body"],
                              [{"ref": a["ref"], "title": a["title"], "body": p.get("draft") or p.get("body")}])
        elif a["kind"] == "new_company":
            applied = "added to the review list; give it a domain and job board in config/watchlist.yaml to watch it"
        elif a["kind"] == "crm_fixes":
            applied = _apply_crm(store, p.get("plan", []))
        elif a["kind"] == "icp_draft":
            applied = "noted; copy the parts you want into config/icp.yaml"
    return {"id": approval_id, "status": status, "applied": applied}


def _export(name: str, fields: list[str], rows: list[dict]) -> str:
    out = ROOT / "output"
    out.mkdir(exist_ok=True)
    path = out / name
    new = not path.exists()
    with path.open("a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        if new:
            w.writeheader()
        w.writerows(rows)
    return f"appended to output/{name}"


def _apply_crm(store, plan: list[dict]) -> str:
    done = 0
    for f in plan:
        if f["action"] == "merge_deals":
            for i in f["merge"]:
                store.execute("UPDATE deals SET stage = 'merged' WHERE id = ?", (i,))
            done += 1
        elif f["action"] == "close_lost":
            store.execute("UPDATE deals SET stage = 'closed_lost', won = 0, closed_at = ? WHERE id = ?", (now()[:10], f["deal"]))
            done += 1
        elif f["action"] == "task_owner":
            done += 1  # a task for the owner; the local CRM has no task table, HubSpot would get an engagement
    return f"applied {done} of {len(plan)} fixes"
