"""Shared test setup: a temporary database and fake public sources, so tests never touch the network."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from pipeline_maker.config import Settings
from pipeline_maker.llm import LLM
from pipeline_maker.orchestrator import Agent
from pipeline_maker.store import Store

TODAY = date.today()


def d(n: int) -> str:
    return (TODAY - timedelta(days=n)).isoformat()


def fake_jobs(f, kind, token):
    roles = {
        "ramp": [("AML Investigations Analyst", "Compliance", "New York, NY", 5), ("BSA Officer", "Legal", "Remote (US)", 12),
                 ("Fraud Strategy Lead", "Risk", "San Francisco, CA", 20), ("Software Engineer", "Engineering", "New York, NY", 3)],
        "chime": [("Compliance Manager, KYC", "Compliance", "Chicago, IL", 8), ("Recruiter", "People", "Remote (US)", 2)],
        "stripe": [("Risk Operations Analyst", "Risk", "Dublin, Ireland", 4), ("Account Executive", "Sales", "New York, NY", 1)],
    }.get(token, [("Product Designer", "Design", "Remote (US)", 30)])
    return [{"title": t, "department": dep, "location": loc, "url": f"https://jobs.example/{token}/{i}",
             "posted_at": d(age), "company": None} for i, (t, dep, loc, age) in enumerate(roles)]


def fake_news(f, query, days=60):
    if "Ramp" in query:
        return [{"title": "Ramp raises $500M at a new valuation", "source": "Wire", "url": "https://news.example/1", "date": d(6)},
                {"title": "Ramp stock price target raised by analyst", "source": "Wire", "url": "https://news.example/2", "date": d(2)}]
    if "Chime" in query:
        return [{"title": "Chime settles with CFPB over account closures", "source": "Wire", "url": "https://news.example/3", "date": d(15)}]
    if "fintech" in query.lower() and "raises" in query.lower():
        return [{"title": "Brightledger raises $20M Series A to automate loan servicing", "source": "Wire",
                 "url": "https://news.example/4", "date": d(3)},
                {"title": "Fintech Payflo raises £5 mn in London", "source": "Wire", "url": "https://news.example/5", "date": d(3)}]
    return []


def fake_site(f, url):
    return {"url": url, "ok": True, "title": "Home", "description": "Business banking and payments for startups.",
            "headings": ["Banking for builders"], "text": "banking payments cards"}


@pytest.fixture
def agent(tmp_path, monkeypatch):
    import pipeline_maker.approvals as ap
    from pipeline_maker.skills import data, outreach, signals
    monkeypatch.setattr(signals, "board_jobs", fake_jobs)
    monkeypatch.setattr(signals, "news_search", fake_news)
    monkeypatch.setattr(data, "news_search", fake_news)
    monkeypatch.setattr(data, "website", fake_site)
    monkeypatch.setattr(outreach, "website", fake_site)
    monkeypatch.setattr(outreach, "news_search", fake_news)
    monkeypatch.setattr(ap, "ROOT", tmp_path)
    s = Settings(api_key="", db_path=tmp_path / "t.db", cache_dir=tmp_path / "cache", offline=True)
    return Agent(s, Store(s.db_path), LLM(s))
