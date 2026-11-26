# Architecture

```
            Prompt ──┐  Signal ──┐  Webhook ──┐  Schedule ──┐
                     ▼           ▼            ▼             ▼
                 ┌──────────────────────────────────────────────┐
                 │ Orchestrator                                  │
                 │  route(prompt) → workflow                     │
                 │  run(workflow):                               │
                 │    key set → Claude agent with 3 skills       │
                 │    no key  → default plan, same 3 skills      │
                 │  log every skill call → runs, steps           │
                 │  CHAINS: result → next workflow (Signal)      │
                 └───────────────┬──────────────────────────────┘
                                 ▼
     Signals              Data                 Outreach              Pipeline
     watchlist            ICP builder          account research      lead routing
     champions            clean-up             sequences             CRM hygiene
     hiring               scoring              reply triage          funnel report
          │                   │                     │                     │
          ▼                   ▼                     ▼                     ▼
   ┌─────────────────────────── SQLite ───────────────────────────────────────┐
   │ companies, watchlist, jobs, signals, leads, briefs, sequences, replies,  │
   │ champions, deals, approvals, runs, steps                                 │
   └──────────────────────────────────────────────────────────────────────────┘
          ▲                                                    │
   Sources (cached): Greenhouse, Ashby, Google News, websites  │ Approval queue → output/approved_*.csv, CRM
```

## A skill

A skill is a Python function registered with `@skill(workflow, title, description, params)`. The description and
JSON schema become the tool definition Claude sees. The function gets a `Context` (store, settings, Claude) and
returns JSON. Skills that can use Claude call `ctx.ask(...)`, which returns `None` without a key, and then fall back
to rules. The orchestrator records whether each call ran as `claude`, `rules` or `code`.

## A workflow

`workflows.py` defines each workflow's three skills, the brief Claude gets, the default plan for rules mode, and
the inputs it accepts (used by the UI, CLI and MCP tools). `CHAINS` maps a finished workflow's output to the next
run: newly hot accounts from Signal Watchlist start Account Research, whose researched accounts start Personalised
Sequences.

## Scoring

- **Signals** decay: `points = weight × 0.5^(age / half_life)`. A company's signal score is the sum of its three
  strongest signal types, capped at 60.
- **Hiring** only counts US roles posted in the last 90 days, in buckets that show the seller's problem. The same
  helper (`pain_roles`) feeds the score, the brief and the sequence, so the numbers always agree.
- **ICP score** (0-100) = segment weight + signals (scaled to 40) + hiring (3 per role, up to 15) + US (10), each
  with a written reason. Claude may adjust the top accounts by up to ±15 with a reason. Tier A needs 75 and a
  live signal.

## Production replacements

| Demo input | Production |
|---|---|
| `data/fixtures/inbound_leads.csv` | form webhook → `/hooks/data_cleanup` |
| `data/fixtures/replies.csv` | sequencer reply webhook → `/hooks/reply_triage` |
| `data/fixtures/champion_refresh.csv` | enrichment provider refresh of past champions |
| sample CRM history | HubSpot deals (adapter in `crm.py`) |
| keyword rules | Claude, with `ANTHROPIC_API_KEY` |
