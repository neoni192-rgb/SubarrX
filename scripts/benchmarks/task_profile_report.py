"""Read PERF-007 application log files without contacting SubarrX."""
import argparse
import json
import math
import re
import statistics
from collections import Counter, defaultdict

PREFIX = "SUBARRX_TASK_PROFILE "
RUN_ID = re.compile(r"[0-9a-f]{32}")
TASK = re.compile(r"[a-z_]{1,64}")
STATUS = {"completed", "completed_with_warning", "failed", "cancelled", "unknown"}
EVENTS = {"executed", "error", "missed", "unknown"}


def valid_ms(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def valid(row):
    if not isinstance(row, dict) or type(row.get("v")) is not int or row["v"] != 1:
        return False
    if not isinstance(row.get("run"), str) or not RUN_ID.fullmatch(row["run"]):
        return False
    if not valid_ms(row.get("wall_ms")):
        return False
    if row.get("kind") == "scheduler_batch":
        events = row.get("events")
        return (isinstance(row.get("task"), str) and TASK.fullmatch(row["task"]) is not None
                and type(row.get("raised")) is bool and isinstance(events, dict)
                and set(events) == EVENTS and all(type(v) is int and v >= 0 for v in events.values()))
    if row.get("kind") == "queue_job":
        return (type(row.get("job_id")) is int and row["job_id"] >= 0
                and isinstance(row.get("status"), str) and row["status"] in STATUS
                and valid_ms(row.get("queue_wait_ms")))
    return False


def timing(values):
    if not values:
        return None
    values = sorted(values)
    return {"count": len(values), "sum_ms": round(sum(values), 3),
            "median_ms": round(statistics.median(values), 3),
            "p95_nearest_rank_ms": values[math.ceil(len(values) * .95) - 1],
            "max_ms": values[-1]}


def summarize(lines):
    parents, children = {}, {}
    invalid = duplicates = conflicts = 0
    rejected = set()
    for line in lines:
        # The standard rotating application log has time|level|logger|message|.
        parts = line.rstrip("\r\n").split("|", 3)
        if len(parts) != 4 or parts[2].strip() != "app.task_profile":
            continue
        body = parts[3]
        if not body.startswith(PREFIX):
            continue
        try:
            row = json.loads(body[len(PREFIX):].removesuffix("|"))
            if not valid(row):
                raise ValueError("invalid schema")
        except (ValueError, TypeError, OverflowError):
            invalid += 1
            continue
        parent = row["kind"] == "scheduler_batch"
        key = row["run"] if parent else (row["run"], row["job_id"])
        records = parents if parent else children
        if key in rejected:
            conflicts += 1
        elif key in records:
            if records[key] == row:
                duplicates += 1
            else:
                conflicts += 1
                rejected.add(key)
                del records[key]
        else:
            records[key] = row
    groups = defaultdict(list)
    for row in parents.values():
        groups[row["task"]].append(row)
    child_groups = defaultdict(list)
    for row in children.values():
        parent = parents.get(row["run"])
        child_groups[parent["task"] if parent else "unmatched_parent"].append(row)
    return {
        "schema": 1, "invalid_records": invalid, "duplicate_records": duplicates,
        "conflicting_records": conflicts,
        "scheduler_batches": {
            task: {"wall": timing([r["wall_ms"] for r in rows]),
                   "raised_batches": sum(r["raised"] for r in rows),
                   "events": {e: sum(r["events"][e] for r in rows) for e in sorted(EVENTS)}}
            for task, rows in sorted(groups.items())},
        "queue_jobs": {
            task: {"execution_wall": timing([r["wall_ms"] for r in rows]),
                   "queue_wait": timing([r["queue_wait_ms"] for r in rows]),
                   "statuses": dict(Counter(r["status"] for r in rows))}
            for task, rows in sorted(child_groups.items())},
        "limitations": ["Observed records only; missing records are not zero.",
                        "Parent and child durations overlap; do not add them.",
                        "Wall times are not CPU or exclusive resource costs.",
                        "p95 is nearest-rank and unstable with small samples."],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", nargs="+", help="Application log files, including retained rotations")
    args = parser.parse_args()

    def lines():
        for name in args.logs:
            with open(name, encoding="utf-8-sig", errors="replace") as stream:
                yield from stream

    print(json.dumps(summarize(lines()), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
