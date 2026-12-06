#!/usr/bin/env python3
"""
Decide whether a Careers feed refresh run should proceed, run AI discovery, or
finish green immediately.

Used as the first logic step of .github/workflows/careers-feed.yml.

Skip rules (scheduled runs only; workflow_dispatch always proceeds):
- Morning slot (04:17 UTC and +1h / +2h backups): run AI only if no successful
  AI run has been recorded yet for this UTC day; also re-verify if the live
  feed is older than FRESH_HOURS. Skip when neither is needed.
- Re-verify slots (12:17 and 20:17 UTC and their +1h / +2h backups): skip when
  the feed's generatedAt is within the last FRESH_HOURS.
- Weekly keepalive (Sunday 03:17 UTC): no-op unless the last commit on main is
  older than KEEPALIVE_DAYS (prevents GitHub auto-disabling scheduled workflows
  after 60 days of repository inactivity).

A skipped run must exit 0, do no publish/commit work, and leave the feed alone.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
FEED = HERE / "careers.json"
LOG = HERE / "runs.log"

FRESH_HOURS = 4
KEEPALIVE_DAYS = 30

MORNING = {"17 4 * * *", "17 5 * * *", "17 6 * * *"}
REVERIFY = {
    "17 12 * * *",
    "17 13 * * *",
    "17 14 * * *",
    "17 20 * * *",
    "17 21 * * *",
    "17 22 * * *",
}
KEEPALIVE = {"17 3 * * 0"}


def now_utc() -> datetime:
    override = os.environ.get("GUARD_NOW_UTC")
    if override:
        return _parse_iso(override)
    return datetime.now(timezone.utc)


def _parse_iso(value: str) -> datetime:
    value = (value or "").strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def write_outputs(*, skip: bool, ai: bool, keepalive: bool, reason: str) -> None:
    reason = " ".join(reason.split())  # single line, no newlines
    rows = {
        "skip": "true" if skip else "false",
        "ai": "true" if ai else "false",
        "keepalive": "true" if keepalive else "false",
        "reason": reason,
    }
    text = "".join(f"{k}={v}\n" for k, v in rows.items())
    sys.stdout.write(text)
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(text)


def feed_generated_at() -> datetime | None:
    if not FEED.exists():
        return None
    try:
        data = json.loads(FEED.read_text(encoding="utf-8"))
        return _parse_iso(str(data.get("generatedAt") or ""))
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def feed_is_fresh(hours: float = FRESH_HOURS) -> bool:
    generated = feed_generated_at()
    if generated is None:
        return False
    age = now_utc() - generated
    return age.total_seconds() < hours * 3600 and age.total_seconds() >= 0


def ai_succeeded_today() -> bool:
    today = now_utc().date().isoformat()
    if not LOG.exists():
        return False
    try:
        lines = LOG.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("ai") == "success" and str(rec.get("at") or "").startswith(today):
            return True
    return False


def last_commit_age_days() -> float | None:
    override = os.environ.get("GUARD_LAST_COMMIT_ISO")
    if override:
        try:
            return (now_utc() - _parse_iso(override)).total_seconds() / 86400
        except ValueError:
            return None
    try:
        raw = subprocess.check_output(
            ["git", "log", "-1", "--format=%cI"],
            cwd=HERE.parent,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    if not raw:
        return None
    try:
        return (now_utc() - _parse_iso(raw)).total_seconds() / 86400
    except ValueError:
        return None


def truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def decide(event_name: str, schedule: str, input_ai: str) -> dict:
    event_name = (event_name or "").strip()
    schedule = (schedule or "").strip()

    if event_name == "workflow_dispatch":
        return {
            "skip": False,
            "ai": truthy(input_ai),
            "keepalive": False,
            "reason": "manual run; AI=" + ("on" if truthy(input_ai) else "off"),
        }

    if event_name != "schedule":
        # Unexpected trigger: do a re-verify only, never skip a non-schedule event.
        return {
            "skip": False,
            "ai": False,
            "keepalive": False,
            "reason": f"unhandled event {event_name or 'unknown'}; re-verify only",
        }

    if schedule in KEEPALIVE:
        age = last_commit_age_days()
        if age is not None and age < KEEPALIVE_DAYS:
            return {
                "skip": True,
                "ai": False,
                "keepalive": False,
                "reason": f"keepalive not needed; last commit was {age:.1f} days ago",
            }
        return {
            "skip": False,
            "ai": False,
            "keepalive": True,
            "reason": "repository would otherwise go stale; write keepalive commit",
        }

    need_ai = schedule in MORNING and not ai_succeeded_today()
    # Unknown cron strings are treated as re-verify slots so a typo cannot
    # disable refresh, but they never trigger the expensive AI step.
    if schedule not in (MORNING | REVERIFY):
        need_ai = False
    need_reverify = not feed_is_fresh()

    if not need_ai and not need_reverify:
        generated = feed_generated_at()
        when = generated.isoformat().replace("+00:00", "Z") if generated else "unknown"
        return {
            "skip": True,
            "ai": False,
            "keepalive": False,
            "reason": f"feed is fresh (generatedAt {when}); nothing to do",
        }
    reasons = []
    if need_ai:
        reasons.append("no successful AI run yet today")
    if need_reverify:
        reasons.append("feed is older than 4h")
    elif need_ai:
        reasons.append("re-verify skipped; feed is fresh")
    return {
        "skip": False,
        "ai": need_ai,
        "keepalive": False,
        "reason": "; ".join(reasons),
    }


def main() -> int:
    decision = decide(
        os.environ.get("EVENT_NAME", ""),
        os.environ.get("EVENT_SCHEDULE", ""),
        os.environ.get("INPUT_AI", ""),
    )
    write_outputs(**decision)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
