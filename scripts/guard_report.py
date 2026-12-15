"""Which reply guards actually fire: python scripts/guard_report.py

Reads data/logs/guards.jsonl, which the running server writes one line per
chat turn (blue/server/reply_guards.py, since 2026-12-15), and prints:
  * how many turns were checked, and over which days;
  * each guard in GUARDS order, with how often it decided the reply and how
    often it actually changed it;
  * the guards that have never fired in that time - the candidates to retire,
    once the log covers enough weeks to say so.

    python scripts/guard_report.py               # everything recorded
    python scripts/guard_report.py --days 30     # the last 30 days
    python scripts/guard_report.py --robot hexia

Reads the log only. Does not import bluetools (which starts Blue's threads):
the guard names are read from reply_guards.py's source.
"""

from __future__ import annotations

import argparse
import ast
import collections
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "data" / "logs" / "guards.jsonl"
GUARDS_SOURCE = ROOT / "blue" / "server" / "reply_guards.py"


def guard_names(source: Path = GUARDS_SOURCE) -> list:
    """The names in `GUARDS = [...]`, in order, without importing anything."""
    tree = ast.parse(source.read_text(encoding="utf-8"))
    for node in tree.body:
        if (isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "GUARDS" for t in node.targets)
                and isinstance(node.value, (ast.List, ast.Tuple))):
            return [e.id for e in node.value.elts if isinstance(e, ast.Name)]
    return []


def read_events(paths, since=None, robot=None):
    for path in paths:
        if not path.exists():
            continue
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if robot and event.get("robot") != robot:
                    continue
                if since and str(event.get("at", "")) < since:
                    continue
                yield event


def report(events, names) -> str:
    events = list(events)
    if not events:
        return ("No guard records yet. The server writes data/logs/guards.jsonl "
                "once it is started with python run.py; check back after some chats.")
    fired = collections.Counter(e.get("guard") for e in events if e.get("guard"))
    changed = collections.Counter(e.get("guard") for e in events
                                  if e.get("guard") and e.get("changed"))
    failed = collections.Counter(name for e in events for name in (e.get("failed") or []))
    days = sorted({str(e.get("at", ""))[:10] for e in events})
    out = [f"{len(events)} turns checked, {days[0]} to {days[-1]} ({len(days)} days with chats)",
           f"{sum(fired.values())} decided by a guard "
           f"({100 * sum(fired.values()) / len(events):.1f}%), "
           f"{sum(changed.values())} of them changed",
           "",
           f"{'guard':34} {'decided':>8} {'changed':>8} {'errors':>7}"]
    for name in names:
        out.append(f"{name:34} {fired.get(name, 0):8} {changed.get(name, 0):8} "
                   f"{failed.get(name, 0):7}")
    unknown = sorted(set(fired) - set(names))
    for name in unknown:
        out.append(f"{name + ' (no longer in GUARDS)':34} {fired[name]:8} {changed[name]:8}")
    never = [n for n in names if not fired.get(n)]
    out.append("")
    if never:
        out.append(f"Never fired in this period ({len(never)}): " + ", ".join(never))
        if len(days) < 28:
            out.append("Under four weeks of chats so far: too early to retire any of them.")
    else:
        out.append("Every guard has fired at least once in this period.")
    return "\n".join(out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, default=0)
    parser.add_argument("--robot", default="")
    args = parser.parse_args(argv)
    since = ((datetime.now() - timedelta(days=args.days)).strftime("%Y-%m-%dT%H:%M:%S")
             if args.days else None)
    paths = [LOG.with_name(LOG.name + ".1"), LOG]
    print(report(read_events(paths, since, args.robot or None), guard_names()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
