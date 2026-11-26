// Pipeline Maker Agent UI: Alpine.js for state, Lucide for icons.
// Talks to the FastAPI app (/api/*). The static export sets window.__SNAPSHOT__ and the page becomes read-only.
import Alpine from "alpinejs";
import { pillBars, delta } from "./charts.js";
import {
  createIcons, Moon, Sun, Play, Sparkles, Radar, Webhook, Clock, Terminal, KeyRound, Check, X, ArrowUpRight,
  CornerDownRight, LoaderCircle, Inbox, Building2, Activity, ChevronRight, Workflow as WorkflowIcon, Copy,
} from "lucide";

const ICONS = { Moon, Sun, Play, Sparkles, Radar, Webhook, Clock, Terminal, KeyRound, Check, X, ArrowUpRight,
  CornerDownRight, LoaderCircle, Inbox, Building2, Activity, ChevronRight, Workflow: WorkflowIcon, Copy };
const SNAP = window.__SNAPSHOT__ || null;

async function api(path, body) {
  if (SNAP) {
    if (body) throw new Error("This is a recorded demo. Clone the repo and run it to use the agent.");
    const v = SNAP[path];
    if (v === undefined) throw new Error("Not in the recorded demo");
    return JSON.parse(JSON.stringify(v));
  }
  const r = await fetch(path, body ? { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify(body) } : {});
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

function storedTheme() { try { return localStorage.getItem("pma-theme"); } catch (_) { return null; } }

window.app = function () {
  return {
    s: null, demo: !!SNAP, error: "",
    theme: storedTheme() || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"),
    prompt: "", asking: false,
    drawer: null,            // {kind: 'run'|'account', ...}
    run: null, polling: null,
    account: null,
    approvals: [], approvalKind: "all",
    accountsTier: "A",
    keyOpen: false, apiKey: "", keyMsg: "",
    copied: null,
    suggestions: ["Which US fintechs are hiring compliance staff?", "Research ramp.com and write the sequence",
      "Clean up the inbound lead file", "Write this week's funnel report"],

    async init() {
      document.documentElement.dataset.theme = this.theme;
      await this.refresh();
      this.icons();
    },
    icons() { this.$nextTick(() => createIcons({ icons: ICONS, attrs: { "stroke-width": 1.4 } })); },
    async refresh() {
      try {
        this.s = await api("/api/state");
        this.approvals = await api("/api/approvals");
      } catch (e) { this.error = e.message; }
      this.icons();
    },
    toggleTheme() {
      this.theme = this.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = this.theme;
      try { localStorage.setItem("pma-theme", this.theme); } catch (_) {}
      this.icons();
    },

    // ---------- workflows
    group(g) { return (this.s?.workflows || []).filter((w) => w.group === g); },
    async start(id, inputs = {}) {
      if (this.demo) return this.openLastRun(id);
      try {
        const r = await api("/api/run", { workflow: id, inputs });
        this.watch(r.run_id);
      } catch (e) { this.error = e.message; }
    },
    async ask(text) {
      const p = (text ?? this.prompt).trim();
      if (!p) return;
      if (this.demo) { this.error = "This is a recorded demo: the prompt box works when you run the app yourself."; return; }
      this.asking = true;
      try {
        const r = await api("/api/ask", { prompt: p });
        this.prompt = "";
        this.watch(r.run_id);
      } catch (e) { this.error = e.message; }
      this.asking = false;
    },
    async runAll() {
      if (this.demo) return;
      const r = await api("/api/pipeline", {});
      this.watch(r.run_id);
    },
    openLastRun(id) {
      const w = this.s.workflows.find((x) => x.id === id);
      if (w?.last_run) this.watch(w.last_run.id);
    },
    async watch(runId) {
      clearTimeout(this.polling);
      this.drawer = "run";
      const tick = async () => {
        try { this.run = await api(`/api/runs/${runId}`); } catch (e) { this.error = e.message; return; }
        this.icons();
        if (["queued", "running"].includes(this.run.status)) this.polling = setTimeout(tick, 700);
        else this.refresh();
      };
      await tick();
    },
    steps() { return this.run?.steps || []; },
    hint(args) {
      try { const a = JSON.parse(args); return a.domain || (a.domains || []).join(", ") || (a.sequence_id ? `sequence ${a.sequence_id}` : ""); }
      catch (_) { return ""; }
    },
    pretty(text) {
      try { return JSON.stringify(JSON.parse(text), null, 2); } catch (_) { return text; }
    },

    // ---------- accounts
    accounts() { return (this.s?.accounts || []).filter((a) => this.accountsTier === "all" || a.tier === this.accountsTier); },
    async openAccount(domain) {
      try { this.account = await api(`/api/accounts/${domain}`); this.drawer = "account"; } catch (e) { this.error = e.message; }
      this.icons();
    },

    // ---------- approvals
    pending() {
      const order = ["sequence", "reply", "champion_note", "crm_fixes", "new_company", "icp_draft"];
      return this.approvals.filter((a) => a.status === "pending" && (this.approvalKind === "all" || a.kind === this.approvalKind))
        .sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind) || b.id - a.id);
    },
    async decide(a, approve) {
      if (this.demo) { this.error = "Approvals are read-only in the recorded demo."; return; }
      await api(`/api/approvals/${a.id}`, { approve });
      await this.refresh();
    },
    kindLabel(k) {
      return { sequence: "Sequence", reply: "Reply", champion_note: "Champion note", new_company: "New company",
        crm_fixes: "CRM fixes", icp_draft: "ICP draft" }[k] || k;
    },

    // ---------- settings
    async saveKey() {
      try {
        const r = await api("/api/settings", { api_key: this.apiKey });
        this.keyMsg = r.message; this.apiKey = ""; await this.refresh();
      } catch (e) { this.keyMsg = e.message; }
    },
    async copy(text, key) {
      try { await navigator.clipboard.writeText(text); this.copied = key; setTimeout(() => (this.copied = null), 1500); } catch (_) {}
    },

    // ---------- formatting
    n(v) { return Number(v || 0).toLocaleString("en-US"); },
    pct(v) { return `${Math.round((v || 0) * 100)}%`; },
    usd(v) { return v >= 1e6 ? `$${(v / 1e6).toFixed(2)}M` : v >= 1e3 ? `$${Math.round(v / 1e3)}K` : `$${Math.round(v || 0)}`; },
    cost(v) { return v ? `$${v.toFixed(v < 0.01 ? 4 : 3)}` : "$0"; },
    ago(iso) {
      if (!iso) return "";
      const m = Math.round((Date.now() - Date.parse(iso)) / 60000);
      return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`;
    },
    w(v, max) { return max ? Math.max(2, (100 * v) / max) : 0; },
    pillBars, delta,
  };
};

window.Alpine = Alpine;
Alpine.start();
