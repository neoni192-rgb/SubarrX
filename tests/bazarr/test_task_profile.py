import json
import logging
from types import SimpleNamespace

import pytest
from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED, EVENT_JOB_MISSED

from app import activity, task_profile


def records(caplog):
    return [json.loads(r.getMessage().split(task_profile.MARKER, 1)[1])
            for r in caplog.records if r.getMessage().startswith(task_profile.MARKER)]


def test_scheduler_batch_reports_event_counts_not_generic_success(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(task_profile.time, "monotonic", lambda: 12.5)
    events = [SimpleNamespace(code=c) for c in
              (EVENT_JOB_EXECUTED, EVENT_JOB_ERROR, EVENT_JOB_MISSED)]
    task_profile.scheduler_finished("update_series_23", "opaque-secret", 10, events, False)
    [row] = records(caplog)
    assert row["task"] == "update_series" and row["wall_ms"] == 2500
    assert row["events"] == dict(executed=1, error=1, missed=1, unknown=0)
    assert row["raised"] is False and "opaque-secret" not in caplog.text


@pytest.mark.parametrize("status,warning,expected", [
    ("completed", None, "completed"), ("completed", {"message": "secret"}, "completed_with_warning"),
    ("failed", None, "failed"), ("cancelled", None, "cancelled"), ("running", None, "unknown"),
])
def test_queue_profile_wait_and_execution_separate(monkeypatch, caplog, status, warning, expected):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(task_profile.time, "monotonic", lambda: 13)
    job = SimpleNamespace(scheduler_run_id="private-run", job_id=7, status=status,
                          warning=warning, observed_monotonic=8, kwargs={"token": "secret"})
    task_profile.queue_finished(job, 10)
    [row] = records(caplog)
    assert row["status"] == expected and row["queue_wait_ms"] == 2000 and row["wall_ms"] == 3000
    assert row["run"] == task_profile._correlation("private-run")
    assert "secret" not in caplog.text and "private-run" not in caplog.text


def test_unscheduled_queue_job_is_not_profiled(caplog):
    caplog.set_level(logging.INFO)
    task_profile.queue_finished(SimpleNamespace(scheduler_run_id=None), 0)
    assert not records(caplog)


def test_unknown_task_and_logging_failure_do_not_escape(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    task_profile.scheduler_finished("private-name", "private-run", 0, None, True)
    assert records(caplog)[0]["task"] == "other"
    assert "private-name" not in caplog.text
    def broken(*args, **kwargs):
        raise RuntimeError("log handler broke")
    monkeypatch.setattr(task_profile._LOG, "info", broken)
    task_profile.scheduler_finished("backup", "r", 0, [], False)
    task_profile.queue_finished(SimpleNamespace(scheduler_run_id="r", status="failed", job_id=1,
                                               observed_monotonic=0), 0)


def test_real_pool_correlates_queue_child_and_preserves_result(caplog):
    from concurrent.futures import ThreadPoolExecutor
    caplog.set_level(logging.INFO)
    def work(job, *args):
        run = activity.current_scheduler_run()
        task_profile.queue_finished(SimpleNamespace(scheduler_run_id=run, status="completed",
                                                   warning=None, job_id=2, observed_monotonic=0), 0)
        return result
    result = [SimpleNamespace(code=EVENT_JOB_EXECUTED)]
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert activity.tagged_scheduler_pool(pool).submit(work, SimpleNamespace(id="backup")).result() is result
    child, parent = records(caplog)
    assert child["run"] == parent["run"] and parent["events"]["executed"] == 1


def test_pool_exception_is_not_swallowed(caplog):
    from concurrent.futures import ThreadPoolExecutor
    caplog.set_level(logging.INFO)
    error = RuntimeError("private exception")
    def work(*args):
        raise error
    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(RuntimeError) as exc:
            activity.tagged_scheduler_pool(pool).submit(work, SimpleNamespace(id="backup")).result()
    assert exc.value is error
    assert records(caplog)[0]["raised"] is True
    assert "private exception" not in caplog.text


def test_actual_queue_records_once_and_retains_warning(monkeypatch, caplog):
    from app.jobs_queue import JobsQueue
    caplog.set_level(logging.INFO)
    queue = JobsQueue()
    monkeypatch.setattr("app.jobs_queue.event_stream", lambda **kwargs: None)

    def work(job_id, **kwargs):
        queue.set_job_warning(job_id, {"message": "private warning"})
        return "unchanged result"

    monkeypatch.setattr("app.jobs_queue.importlib.import_module", lambda name: SimpleNamespace(work=work))
    with activity.scheduler_run("backup") as run:
        queue.feed_jobs_pending_queue("private media name", "tests.fake", "work", kwargs={})
    job = queue._reserve_next_job()
    assert queue._run_job(job) is True
    assert job.job_returned_value == "unchanged result"
    [row] = records(caplog)
    assert row["run"] == task_profile._correlation(run)
    assert row["status"] == "completed_with_warning"
    assert "private media name" not in caplog.text and "private warning" not in caplog.text


def test_offline_report_deduplicates_and_separates_parent_child():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / "scripts/benchmarks/task_profile_report.py"
    spec = importlib.util.spec_from_file_location("task_profile_report", path)
    report = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(report)

    parent = {"v": 1, "kind": "scheduler_batch", "task": "backup", "run": "a" * 32,
              "wall_ms": 100, "raised": False,
              "events": {"executed": 1, "error": 0, "missed": 0, "unknown": 0}}
    child = {"v": 1, "kind": "queue_job", "run": "a" * 32, "job_id": 1,
             "wall_ms": 80, "queue_wait_ms": 10, "status": "completed"}
    orphan = dict(child, run="b" * 32)
    def line(row):
        return "2026-01-01 00:00:00|INFO    |app.task_profile |" + task_profile.MARKER + json.dumps(row) + "|\n"
    result = report.summarize([line(parent), line(parent), line(child), line(orphan),
                               line(dict(child, wall_ms=-1))])
    assert result["duplicate_records"] == 1 and result["invalid_records"] == 1
    assert result["scheduler_batches"]["backup"]["wall"]["sum_ms"] == 100
    assert result["queue_jobs"]["backup"]["execution_wall"]["sum_ms"] == 80
    assert result["queue_jobs"]["unmatched_parent"]["queue_wait"]["sum_ms"] == 10
    conflicting = report.summarize([line(parent), line(dict(parent, wall_ms=200)), line(child)])
    assert conflicting["conflicting_records"] == 1 and not conflicting["scheduler_batches"]
    assert "unmatched_parent" in conflicting["queue_jobs"]
