"""CRM adapter. Local by default (the companies and deals tables are the CRM); HubSpot when HUBSPOT_TOKEN is set.

The HubSpot path upserts companies by domain through the CRM v3 API and writes the agent's tier, score, owner and
why-now line into custom properties it creates on first use. It has not been run against a live portal.
"""

from __future__ import annotations

import httpx

HS = "https://api.hubapi.com"
PROPS = [("pma_tier", "Pipeline Maker tier", "string"), ("pma_score", "Pipeline Maker score", "number"),
         ("pma_owner", "Pipeline Maker owner", "string"), ("pma_why_now", "Pipeline Maker why now", "string")]


class CRM:
    def __init__(self, settings, store):
        self.store = store
        self.token = settings.hubspot_token
        self.kind = "hubspot" if self.token else "local"
        self._ready = False

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=HS, timeout=20, headers={"Authorization": f"Bearer {self.token}"})

    def _ensure_props(self, c: httpx.Client) -> None:
        if self._ready:
            return
        have = {p["name"] for p in c.get("/crm/v3/properties/companies").json().get("results", [])}
        for name, label, typ in PROPS:
            if name not in have:
                c.post("/crm/v3/properties/companies", json={
                    "name": name, "label": label, "type": typ, "groupName": "companyinformation",
                    "fieldType": "number" if typ == "number" else "text"})
        self._ready = True

    def upsert_company(self, row: dict, why_now: str = "") -> str:
        if self.kind == "local":
            return f"local:{row['domain']}"
        props = {"name": row["name"], "domain": row["domain"], "pma_tier": row["tier"], "pma_score": row["icp_score"],
                 "pma_owner": row["owner"], "pma_why_now": (why_now or "")[:250]}
        with self._client() as c:
            self._ensure_props(c)
            found = c.post("/crm/v3/objects/companies/search", json={"filterGroups": [{"filters": [
                {"propertyName": "domain", "operator": "EQ", "value": row["domain"]}]}], "limit": 1}).json()
            if found.get("results"):
                cid = found["results"][0]["id"]
                c.patch(f"/crm/v3/objects/companies/{cid}", json={"properties": props})
            else:
                cid = c.post("/crm/v3/objects/companies", json={"properties": props}).json()["id"]
        return f"hubspot:{cid}"
