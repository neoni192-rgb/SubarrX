# BZP-PERF-002: synthetic series scan baseline

## Reproduce

From the repository root in PowerShell:

```powershell
$p = (Get-Location).Path
foreach ($mode in @('unindexed','indexed','indexed','unindexed')) {
    docker run --rm --network none --no-healthcheck -e PYTHONDONTWRITEBYTECODE=1 --entrypoint /usr/local/bin/python3 --mount "type=bind,source=$p,target=/src,readonly" ghcr.io/lavx/bazarr@sha256:62da4872e5e37e1fc7837e5a1a5da6672a7296fedb187a45cbd25fd76a356c88 /src/scripts/benchmarks/series_scan.py --mode $mode --episodes 12
}
```

Each invocation creates a new temporary configuration, database, synthetic 1-second MKVs with an embedded English track, and Polish SRT sidecars. The actual series indexer, Knowit/FFprobe, missing-subtitle recomputation and history code run; only path mapping, language selection and event delivery are substituted. No Arr services, production paths or credentials are used. The unindexed variant drops the model's composite index; all other code is identical. Cold means fresh fixture/database, not a flushed OS page cache. Repeat manual intentionally forces re-probing.

## Evidence (2026-11-28)

Runtime: upstream 2.7.2 image pinned above; source 7bc6a162a00564b7b3f80d52bd14e950d5f81e13 plus this benchmark script. Later parent 70f2bcb6355481a64c59ecefbf0ef013a30ced2f changes only CI registration. The exact source script was measured before publication; raw output in series-scan-results.json.

| Run | Index | Cold ms | Repeat manual ms | Repeat probe ms | Repeat SQL SELECT ms | Repeat SQL UPDATE ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | No | 7150.973 | 4827.034 | 4346.160 | 23.666 | 70.719 |
| 2 | Yes | 4067.020 | 3735.740 | 3593.359 | 3.375 | 4.582 |
| 3 | Yes | 2418.442 | 1863.294 | 1761.623 | 3.337 | 2.684 |
| 4 | No | 3585.906 | 3607.089 | 3243.370 | 13.992 | 69.346 |

12,000 episode rows, 12 scanned per run, all four runs passed embedded English/external Polish/cache assertions. Every manual phase used 12 Knowit probes. Median repeat wall time 4217.062 ms without index vs 2799.517 ms with index. Median repeat SQL SELECT totals 18.829 vs 3.356 ms; UPDATE totals 70.033 vs 3.633 ms. Per-stage median and p95 are reported in the raw results; stages overlap and must not be summed.

These are exploratory measurements, not a statistically reliable end-to-end speedup claim. Two runs per variant; probe latency and write latency varied significantly. Tiny MKVs, no competing jobs controlled, no queue/HTTP/UI timing, no large real files, no network share timing, no direct production extrapolation. The missing-subtitle profile is not populated, so profile-dependent computation is not representative. The SQL event timer measures driver execution, not fetch or connection creation. The next benchmark revision should include a larger sample, forced/HI and ASS tracks, explicit cache-hit and cache-miss cases, query plan checks, stable fixture identity, output equivalence and separate queue timing. Quick Scan must validate local file identity and preserve Deep Scan semantics.

## Related CI baseline comparison

Full CI for BZP-PERF-001 HEAD 70f2bcb6355481a64c59ecefbf0ef013a30ced2f remains FAILURE:
https://github.com/neoni192-rgb/bazarr/actions/runs/46198242208

The upstream run on exact release commit 76528c2fb9173442c827405b351f6baaecb37578 also failed:
https://github.com/LavX/bazarr/actions/runs/41446603867

Compared unique pytest FAILED/ERROR identifiers from the failed job logs (Python 3.14). All seven backend jobs have identical identifier sets: core 152, suites 520, isolation shards 1-5 respectively 63, 98, 51, 47, 41; zero additions and zero removals in each. This compares observed failures, not complete execution coverage or proof of absence of regressions. Dedicated SQLite/PostgreSQL checks passed on the current HEAD:
https://github.com/neoni192-rgb/bazarr/actions/runs/46198242168

No CI failure is suppressed or waived. No production deployment.
