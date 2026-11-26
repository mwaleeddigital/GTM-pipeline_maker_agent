# Pipeline Maker Agent

An open-source GTM agent with **12 workflows and 36 skills** that takes a B2B seller from buying signals to
approved outreach. Bring your own Claude API key, or connect it to Claude Desktop over MCP, and it works the
whole pipeline: signals, data, outreach and CRM.

It runs on **real public data**. The demo targets 38 US fintech companies, reads their live job boards
(Greenhouse and Ashby), recent news (Google News) and their websites, and builds pipeline for a fictional
seller of compliance software.

![Pipeline Maker Agent](docs/app.png)

**Recorded demo:** open [`docs/demo.html`](docs/demo.html) (or publish `docs/` with GitHub Pages). It is the
real app with one run's data baked in, read-only.

## What one run produced (25 November 2026, rules mode)

| | |
|---|---|
| Open roles read from public job boards | **3,069** at 38 companies |
| Roles that show the seller's problem (compliance, risk, operations) | **329** |
| Hiring signals (US roles posted in the last 90 days) | **59**, at 29 companies |
| News signals (funding, regulatory, leadership, launches) | **156** from 845 headlines |
| Accounts scored, with a written reason for every point | 38: **16 tier A**, 12 tier B, 10 tier C |
| Routed to an owner | 28 |
| Briefs and three-step sequences written and fact-checked | 5 accounts per run, queued for approval |

Examples of what it caught, all public:
Dave filed for a national bank charter, Payoneer received conditional OCC approval for a stablecoin bank,
Coinbase has 19 US compliance, risk and operations roles open from the last three months, Stripe 16.

People, replies and CRM history in the demo are **fictional** (`.example` domains), because the agent does not
scrape people. The seller, Ledgerguard, is fictional too.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env            # add ANTHROPIC_API_KEY for Claude mode (optional)

pipeline-maker demo             # all 12 workflows on live public data, about a minute
pipeline-maker serve            # http://127.0.0.1:8000
make test                       # 17 tests, no network
```

Without a key every workflow still runs: the same skills are called in a fixed order and the steps that would use
Claude fall back to rules. The UI and every run log say which mode each step ran in.

## The 12 workflows

| Group | Workflow | Skills |
|---|---|---|
| **Signals** | Signal Watchlist | add to watchlist, scan the news, score the signals (with decay) |
| | Champion Tracker | import champions, detect job changes, draft a re-engage note |
| | Hiring Signals | fetch open roles, classify roles, summarise hiring |
| **Data** | ICP List Builder | draft an ICP, find new companies, enrich from the website |
| | Data Clean-up | normalise records, merge duplicates, validate emails |
| | Lead Scoring | score accounts and leads, review scores with Claude, assign tiers |
| **Outreach** | Account Research | read the website, news digest, write the account brief |
| | Personalised Sequences | pick the angle, write the sequence, quality-check and queue |
| | Reply Triage | classify replies, extract the next step, draft the response |
| **Pipeline** | Lead Routing | match routing rules, assign owners (round-robin), push to the CRM |
| | CRM Hygiene | find duplicates, find stale deals, propose fixes |
| | Funnel Report | count the funnel, test conversion (p-values), write the report |

`pipeline-maker list` prints the same thing.

## Four triggers

| Trigger | How |
|---|---|
| **Prompt** | `pipeline-maker ask "who is hiring AML staff?"`, the box in the web app, or Claude over MCP. The agent picks the workflow. |
| **Signal** | When accounts turn hot, Account Research runs on them, then Personalised Sequences (one run starts the next). |
| **Webhook** | `POST /hooks/{workflow}` with `x-webhook-secret`. A form posts leads to `/hooks/data_cleanup`; a sequencer posts replies to `/hooks/reply_triage`. |
| **Schedule** | `config/schedules.yaml` via `pipeline-maker schedule`, or `.github/workflows/daily.yml` on GitHub Actions. |

## How Claude is used

Each workflow is an agent. With a key, Claude gets the workflow's brief and its three skills as tools, decides what
to call and with what, reads the results, and writes the summary. Account Research and the ICP builder also get
Claude's web search tool. Bulk work (classifying headlines, job titles, replies) uses the fast model; research,
scoring review and copy use the smart one. Every call's tokens and cost are logged per run.

Guardrails:
- A workflow can only call its own three skills; anything else comes back to Claude as an error.
- Sequences are checked before they can be approved: every number in the copy must exist in the facts, one
  question per step, no spam phrases, no unresolved tokens.
- **Nothing is sent and no CRM record changes until a person approves it.** Approved items are exported to
  `output/approved_*.csv` for the sequencer.

## Three ways to use it

**Web app.** `pipeline-maker serve`: run any workflow, watch the trace of each skill call, open an account's brief,
work the approval queue, and paste a Claude key (kept in memory only).

**Claude Desktop (MCP).** Add to `claude_desktop_config.json`:

```json
{"mcpServers": {"pipeline-maker": {"command": "pipeline-maker", "args": ["mcp"],
  "env": {"ANTHROPIC_API_KEY": "optional"}}}}
```

Claude then has `run_signal_watchlist` … `run_funnel_report`, `top_accounts`, `account`, `pending_approvals`,
`decide_approval` and `recent_runs`. With Claude as the client, no key is needed on the server.

**CLI.**

```bash
pipeline-maker run hiring_signals
pipeline-maker run personalised_sequences --domains ramp.com --input persona="VP Risk"
pipeline-maker run signal_watchlist --trigger schedule
pipeline-maker export          # docs/demo.html
```

## Make it yours

Everything market-specific is in `config/`:

- `icp.yaml`: the seller, segments and their weights, personas, signal weights and half-lives, the role taxonomy.
- `watchlist.yaml`: companies with their job board (`greenhouse` or `ashby` plus the board name).
- `routing.yaml`: reps and rules, first match wins, round-robin inside a rule.
- `schedules.yaml`: cron jobs.

To target another market, change the seller and the watchlist. No code changes.

## Honest notes

- The recorded run is **rules mode**: this build environment had no Claude key. Claude mode is covered by tests
  with a scripted client (the tool-use loop, tool results going back, cost tracking, and refusing other
  workflows' skills), but has not been run against the live API here.
- The HubSpot adapter (CRM v3 upsert by domain, custom properties) is written but has not been run against a portal.
- MX lookups need a network that answers MX queries; where it doesn't (as in this build environment) emails are
  marked `valid_syntax_mx_unchecked` instead of guessed.
- Rules mode reads headlines with keyword rules and only trusts a headline when the company is its subject. It
  still lets some noise through (for example several headlines about the same event). Claude mode reads every
  headline.
- Funnel outcomes (meetings, opportunities, wins) come from the fictional sample CRM and none of the differences
  are conclusive at that sample size. The report says so.

## Project layout

```
pipeline_maker/
  skills/          the 36 skills: signals.py, data.py, outreach.py, pipeline.py
  workflows.py     the 12 workflows: skills, brief, default plan, follow-on runs
  orchestrator.py  runs workflows with Claude or rules, logs every step, routes prompts
  llm.py           Claude: text, JSON, the tool-use loop, token and cost tracking
  sources/         Greenhouse, Ashby, Google News, websites, MX (cached on disk)
  approvals.py     the approval queue and what approving does
  crm.py           local CRM or HubSpot
  web/             FastAPI app, JSON API, webhooks, static export
  mcp_server.py    MCP server (stdio)
  scheduler.py     cron jobs
config/            icp, watchlist, routing, schedules
data/fixtures/     fictional people, replies and CRM history
frontend/          Tailwind CSS v4 + Alpine.js + Lucide, built with esbuild (dist/ is committed)
tests/             17 tests, offline
docs/              demo.html, screenshots, architecture.md
```

MIT licence. Not affiliated with Anthropic or with any company on the watchlist.
