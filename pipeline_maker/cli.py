"""Command line. `pipeline-maker --help` lists everything."""

from __future__ import annotations

import argparse
import json
import sys

from .config import Settings
from .workflows import GROUPS, PIPELINE, WORKFLOWS


def _agent():
    from .orchestrator import Agent
    return Agent()


def _print(res: dict, depth: int = 0) -> None:
    pad = "  " * depth
    print(f"{pad}[{res['status']}] {WORKFLOWS[res['workflow']].title} (run {res['run_id']}, {res['mode']}, "
          f"{res['steps']} skill calls)")
    print(pad + "  " + res["summary"].replace("\n", "\n  " + pad))
    if res.get("next"):
        print(f"{pad}  ↳ triggered by its result:")
        _print(res["next"], depth + 1)


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="pipeline-maker", description="Pipeline Maker Agent: 12 GTM workflows on Claude.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="show the 12 workflows and their skills")
    r = sub.add_parser("run", help="run one workflow")
    r.add_argument("workflow", choices=list(WORKFLOWS))
    r.add_argument("--domains", nargs="*", help="limit to these company domains")
    r.add_argument("--input", action="append", default=[], metavar="KEY=VALUE", help="extra workflow input")
    r.add_argument("--no-chain", action="store_true", help="don't start follow-on workflows")
    r.add_argument("--trigger", default="manual", choices=["manual", "schedule", "webhook", "prompt"],
                   help="record the run under this trigger (the scheduler and CI use 'schedule')")
    a = sub.add_parser("ask", help="say what you want in plain words; the agent picks the workflow")
    a.add_argument("prompt", nargs="+")
    sub.add_parser("demo", help="run all 12 workflows in order")
    s = sub.add_parser("serve", help="web app with the webhook endpoints")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    sub.add_parser("mcp", help="MCP server over stdio, for Claude Desktop and other MCP clients")
    sub.add_parser("schedule", help="run the scheduled jobs in config/schedules.yaml (foreground)")
    sub.add_parser("status", help="what is live and what falls back to rules")
    sub.add_parser("export", help="write docs/demo.html, a read-only copy of the web app with this run's data")
    args = p.parse_args(argv)

    if args.cmd == "list":
        for g in GROUPS:
            print(f"\n{g}")
            for w in (w for w in WORKFLOWS.values() if w.group == g):
                print(f"  {w.id:<24} {w.summary}")
                print(f"  {'':<24} skills: {', '.join(w.skills)}")
    elif args.cmd == "status":
        print(json.dumps(Settings().status(), indent=2))
    elif args.cmd == "run":
        inputs = dict(kv.split("=", 1) for kv in args.input)
        if args.domains:
            inputs["domains"] = args.domains
        _print(_agent().run(args.workflow, inputs, trigger=args.trigger, chain=not args.no_chain))
    elif args.cmd == "ask":
        _print(_agent().ask(" ".join(args.prompt)))
    elif args.cmd == "demo":
        agent = _agent()
        for w in PIPELINE:
            _print(agent.run(w, {}, trigger="manual", chain=False))
    elif args.cmd == "serve":
        import uvicorn
        from .web.app import create_app
        uvicorn.run(create_app(), host=args.host, port=args.port)
    elif args.cmd == "mcp":
        from .mcp_server import build
        build().run("stdio")
    elif args.cmd == "schedule":
        from .scheduler import run_forever
        run_forever()
    elif args.cmd == "export":
        from .web.export import export
        print(export())


if __name__ == "__main__":
    sys.exit(main())
