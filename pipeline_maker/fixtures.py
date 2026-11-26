"""Loads the sample CRM history (fictional .example companies) so CRM Hygiene and the funnel have deals to read."""

from __future__ import annotations

import csv
from datetime import timedelta

from .config import ROOT
from .skills.common import today


def seed_sample_crm(store) -> int:
    if store.one("SELECT 1 FROM deals WHERE source IN ('signal','list')"):
        return 0
    n = 0
    for r in csv.DictReader((ROOT / "data" / "fixtures" / "crm_deals.csv").open()):
        created = today() - timedelta(days=int(r["created_days_ago"]))
        last = today() - timedelta(days=int(r["idle_days"]))
        store.insert("deals", {"domain": r["domain"], "name": f"{r['company']}: new business", "stage": r["stage"],
                               "amount": float(r["amount"] or 0) or None, "owner": r["owner"] or None,
                               "source": r["source"], "created_at": created.isoformat(),
                               "last_activity": last.isoformat(),
                               "closed_at": last.isoformat() if r["stage"].startswith("closed") else None,
                               "won": int(r["won"]) if r["won"] != "" else None})
        n += 1
    return n
