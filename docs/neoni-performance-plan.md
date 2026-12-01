# Neoni performance fork

## Baseline

- Upstream: LavX/bazarr, GPL-3.0; preserve upstream notices and history.
- Release: v2.7.2, commit 76528c2fb9173442c827405b351f6baaecb37578.
- Keep master as an upstream mirror; do not publish releases from upstream workflows.
- Work from neoni/baseline-2.7.2 via narrowly scoped branches and reviewed PRs.
- Prefer upstream contributions for generally useful fixes.

## Work queue

| ID | Scope | Acceptance |
| --- | --- | --- |
| BZP-PERF-001 | Non-unique episode instance/path index | Migration works with existing databases, existing manual index, empty DB, SQLite and PostgreSQL; query plan uses both columns; preserve duplicate paths and instance scoping. |
| BZP-PERF-002 | Reproducible scan benchmark | Synthetic fixtures, controlled cache state, matched before/after, per-stage timing, median and p95; no production data. |
| BZP-PERF-003 | Quick Scan versus Deep Scan | Preserve forced/HI/language and external sidecar detection; invalidation on replacement or metadata change; Deep Scan bypasses cache. |
| BZP-PERF-004 | Avoid redundant writes | Preserve missing-subtitle state, history, mismatch cleanup and events; prove unchanged results. |
| BZP-PERF-005 | Directory enumeration reuse | Preserve ownership and multi-instance path isolation; handle file changes during scan. |
| BZP-PERF-006 | Bounded concurrency and progress | Only after correctness and contention benchmarks; no unbounded I/O or write concurrency. |

## Safety and release gates

- Never commit production configuration, media names, paths, API keys, logs, backups or database contents.
- Use GitHub-hosted CI for public PRs; do not attach a production-access self-hosted runner.
- Prefer existing local and hosted tests, ordinary temporary test data, and focused measurements of the application. No dedicated VHDX, disk-fill campaign, hard storage quota or aggregate enforcement adapter is required for PERF-007.
- Before running inherited workflows, review permissions, schedule, release publishing, package destinations and submodule pins. Keep release publishing disabled until explicitly approved.
- No production change without reproducible tests, reviewed diff, immutable image identity, verified backup, rollback plan and explicit deployment approval.
- Benchmarks must separate SQL reads, durable writes, probing, directory scanning, queue delay and end-to-end runtime.
- Existing production index and Docker volume are operational mitigations, not yet upstream code changes.

## Definition of done

Tests pass on the supported database engines, no regression in subtitle detection, measured before/after results for performance changes, proportionate runtime verification, PR review and owner acceptance. Prefer application fixes over building a separate test platform. Preserve ordinary backups and rollback for deployments. No claimed speedup without measurement.
