# PERF-007 ? scheduler execution timing

RC4 first step, based on RC3. No scheduler cadence, concurrency, database schema,
provider configuration or Quick Scan semantics changed.

The existing tagged scheduler pool emits one local INFO record per executor
batch. A scheduler-associated queue child emits one record at its execution
boundary (before completion notification). The existing rotating application
log retains the records; there is no new database, network destination, API or
background sampler. No job arguments, provider payloads, paths, media titles
or credentials are included. Known internal scheduler IDs are classified into
task families; unknown IDs are grouped as other. Correlation is an opaque hash.

- scheduler_batch: monotonic wall duration, executor event counts (executed,
  error, missed, unknown), raised flag. An executed event is not evidence of
  successful subtitle publication. A batch may cover several fire times.
- queue_job: queue wait (from job construction), execution wall duration,
  queue terminal status including completed_with_warning, correlated run hash.
  Only scheduler-associated jobs that enter the execution path are measured.
  Pending cancellations and queued work reused by another run are not measured
  as new executions.
- Parent duration can include waiting for children. Do NOT sum parent and child
  durations as a total or interpret elapsed time as CPU time. Concurrent batches
  can overlap. No per-process CPU, database query, provider or disk attribution
  yet. Restart and log rotation can remove evidence; a missing record is not zero.

Use the existing application log, filtering for SUBARRX_TASK_PROFILE. Collect
at least one complete daily cycle after a separately approved RC4 deployment;
prefer multiple cycles before prioritizing PERF-004/005/006/008. RC3 production
is unchanged. No claim of measured production speedup.

Offline report (no API calls, no changes to inputs):

    python scripts/benchmarks/task_profile_report.py bazarr.log bazarr.log.1

Pass the actual retained uncompressed application logs. The report counts
malformed records, suppresses duplicate records and excludes conflicting
identities. Unmatched children are reported separately. Ranking by aggregate
wall duration is exploratory: it includes waits and overlapping work.
