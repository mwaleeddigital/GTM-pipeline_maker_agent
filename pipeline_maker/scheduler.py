"""The Schedule trigger: cron jobs from config/schedules.yaml, run in the foreground with APScheduler.

For a server that is not always on, .github/workflows/daily.yml runs the same workflows from GitHub Actions.
"""

from __future__ import annotations

from .config import Settings


def jobs(settings: Settings | None = None) -> list[dict]:
    return (settings or Settings()).yaml("schedules").get("jobs", [])


def run_forever() -> None:
    from apscheduler.schedulers.blocking import BlockingScheduler
    from apscheduler.triggers.cron import CronTrigger
    from .orchestrator import Agent

    agent = Agent()
    sched = BlockingScheduler(timezone="UTC")
    for j in jobs(agent.settings):
        sched.add_job(lambda w=j["workflow"]: agent.run(w, {}, trigger="schedule"),
                      CronTrigger.from_crontab(j["cron"], timezone="UTC"), name=j["name"])
        print(f"scheduled: {j['name']} ({j['cron']} UTC) -> {j['workflow']}")
    sched.start()
