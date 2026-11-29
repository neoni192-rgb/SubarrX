# BZP-PERF-003: opt-in Quick Scan

The series detail page offers Quick Scan and Scan Disk (Deep). Existing
scan-disk requests, batch scans and scheduled scans retain their behavior.
Quick Scan requires explicit Sonarr series and owner IDs, and uses the
existing queue; repeated identical requests reuse the active job. Quick and
Deep are different job arguments.

Quick Scan verifies the existing cache against a versioned local stat
fingerprint (resolved path, device, inode, size, mtime and ctime), Arr file ID,
Arr size and selected parser. A legacy cache without this fingerprint misses.
Remote URLs, STRM, unreadable files, non-regular files and missing inode values
cannot qualify. Only a probe whose pre/post fingerprints match is certified.
Every pass still checks sidecars, recomputes missing subtitles and runs the
existing embedded-history path. The first Quick Scan seeds the cache; legacy
or Deep probes overwrite the cache without the new fingerprint and thus may
require another seed. No database schema migration is needed.

This is a stat heuristic, not a content hash. It cannot guarantee detection
of every adversarial or filesystem-specific replacement with identical
observable metadata. Deep Scan remains the explicit escape hatch. Concurrent
changes during indexing remain subject to the existing scanner's race
conditions; parser binary upgrades are not independently versioned in the
fingerprint. Do not enable automatically or deploy before review.

## Isolated measurement

Use the BZP-PERF-002 command with `--mode indexed --episodes 12 --quick-check`.
The additional phases assert probe counts and subtitle presence, remove one
sidecar and replace one MKV at the same path. The sample is a single
synthetic 12-episode run with 12,000 database rows; not a production speedup
claim. Raw result: quick-scan-results.json. The run preceded the job-label-only
adjustment and addition of targeted tests; scan code and benchmark unchanged.

| Phase | Wall ms | Knowit calls |
| --- | ---: | ---: |
| cold | 3734.226 | 12 |
| repeat_manual | 3837.424 | 12 |
| quick_seed | 3689.801 | 12 |
| quick_hit | 177.924 | 0 |
| quick_sidecar_removed | 175.739 | 0 |
| quick_replaced | 392.271 | 1 |
| deep_after_quick | 3839.068 | 12 |

Targeted regressions include legacy cache rejection, same-size replacement
with preserved mtime, owner isolation, forced re-probe, mutation during probe,
unsupported path types and explicit-owner API/dedup behavior. Forced/HI/ASS
real-media fixtures, filesystem-specific behavior, full UI tests and
concurrent scan regression still require review. Full upstream CI has known
failures; no bypass or production deployment is authorized.
