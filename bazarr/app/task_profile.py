# coding=utf-8
"""Small, local timing records. Never schedule work or inspect job payloads."""

import hashlib
import json
import logging
import re
import time

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED, EVENT_JOB_MISSED

_LOG = logging.getLogger(__name__)
MARKER = "SUBARRX_TASK_PROFILE "
_TASK_IDS = frozenset({
    "provider_hub_worker_reaper", "cache_cleanup", "compat_usage_prune",
    "check_health", "backup", "series_full_scan_subtitles", "movies_full_scan_subtitles",
    "update_bazarr", "update_release", "update_announcements",
    "wanted_search_missing_subtitles_series", "wanted_search_missing_subtitles_movies",
    "upgrade_subtitles", "mass_sync_subtitles", "provider_hub_update_check", "sportarr_clients",
})
_INSTANCE_TASK = re.compile(
    r"(update_series|update_movies|update_sports|refresh_recording_index|sports_full_scan_subtitles)_[0-9]{1,18}"
)


def _task_kind(task_id):
    if isinstance(task_id, str):
        if task_id in _TASK_IDS:
            return task_id
        match = _INSTANCE_TASK.fullmatch(task_id)
        if match:
            return match.group(1)
    return "other"


def _correlation(run_id):
    # Never expose arbitrary scheduler IDs or user-supplied names.
    return hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:32]


def _emit(record):
    # One bounded record per execution, existing rotating application log.
    # A broken log handler must not alter execution or its return value.
    try:
        _LOG.info("%s%s", MARKER, json.dumps(record, separators=(",", ":"), sort_keys=True))
    except Exception:
        pass


def scheduler_finished(task_id, run_id, start, events, raised):
    """Profile the executor batch, not individual scheduled fire times."""
    try:
        counts = {"executed": 0, "error": 0, "missed": 0, "unknown": 0}
        if isinstance(events, (list, tuple)):
            for event in events:
                kind = {EVENT_JOB_EXECUTED: "executed", EVENT_JOB_ERROR: "error",
                        EVENT_JOB_MISSED: "missed"}.get(getattr(event, "code", None), "unknown")
                counts[kind] += 1
        else:
            counts["unknown"] = 1
        _emit({"v": 1, "kind": "scheduler_batch", "task": _task_kind(task_id),
               "run": _correlation(run_id), "wall_ms": round(max(0, time.monotonic() - start) * 1000, 3),
               "raised": bool(raised), "events": counts})
    except Exception:
        pass


def queue_finished(job, start):
    """Only scheduler-associated queue executions; parent and child overlap."""
    try:
        run_id = job.scheduler_run_id
        if not run_id:
            return
        status = job.status
        if status == "completed" and job.warning:
            status = "completed_with_warning"
        if status not in ("completed", "completed_with_warning", "failed", "cancelled"):
            status = "unknown"
        _emit({"v": 1, "kind": "queue_job", "run": _correlation(run_id),
               "job_id": job.job_id, "status": status,
               "queue_wait_ms": round(max(0, start - job.observed_monotonic) * 1000, 3),
               "wall_ms": round(max(0, time.monotonic() - start) * 1000, 3)})
    except Exception:
        pass
