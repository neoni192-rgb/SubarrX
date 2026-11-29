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


## Extended validation (2026-11-29)

The targeted scan wrapper now serializes Quick and Deep scans of the same
upstream series id within the process, including legacy unscoped targeted
calls. The bounded striped locks may serialize unrelated series that collide
on a stripe. This does not cover scheduled full-library scans, direct
store_subtitles callers, other series sharing the same physical file, or
other processes. The cache hit also repeats the local stat check before
returning. These measures reduce, but do not eliminate, concurrent mutation
races.

Reproduce the extended fixture by adding `--extended` to the Quick Scan
benchmark command. Two episode rows share one file ID and physical MKV;
the MKV contains English regular SRT, forced ASS and HI SRT tracks. The
benchmark verifies exact embedded variant sets, sidecar removal/restoration,
replacement, ASS policy changes and probe counts. The raw result is
quick-scan-extended-results.json.

| Phase | Wall ms | Knowit calls |
| --- | ---: | ---: |
| cold | 2375.177 | 12 |
| repeat_manual | 2713.007 | 12 |
| quick_seed | 2906.913 | 11 |
| quick_hit | 125.795 | 0 |
| quick_sidecar_removed | 128.870 | 0 |
| quick_replaced | 300.351 | 1 |
| deep_after_quick | 2124.648 | 12 |
| quick_reseed | 2072.993 | 11 |
| quick_ignore_ass | 191.133 | 0 |
| quick_restore_ass | 155.148 | 0 |

All ten phases passed. Local targeted pytest: 14 passed, 60 deselected.
These are single-run synthetic measurements, not production throughput.

Prior HEAD 449bfbd8aaee302f0571f9abc130aa5e01bf0b5a: dedicated CI success
(46228637367). All seven backend failed/error identifier sets matched the
previous BZP-PERF-001 run 46198242208. Full CI 46228637377 also had a new
Prettier failure in Episodes/index.tsx (formatting adjusted in this revision)
and seven E2E harness timeout failures, not yet established as regressions
or unrelated flakes. Frontend build passed. Current revision requires new
CI, further frontend behavior checks and review before acceptance.


## Windows bind-mounted media validation (2026-11-29)

The same extended regression was exercised with larger generated 30-second
1280x720 MKVs, each 41,967,685 bytes, in an isolated Windows bind-mounted
scratch directory. The temporary SQLite database remained in the container
filesystem. No production media, configuration or database was mounted.
The scratch media directory was removed after the run.

Reproduce with the existing pinned runtime command, a fresh scratch-directory
bind mount at /scratch, and these extra arguments:
`--extended --larger-fixture --media-root /scratch`.
The raw output is quick-scan-windows-media-results.json.

| Phase | Wall ms | Knowit calls |
| --- | ---: | ---: |
| cold | 3223.467 | 12 |
| repeat_manual | 2317.718 | 12 |
| quick_seed | 2366.888 | 11 |
| quick_hit | 524.718 | 0 |
| quick_sidecar_removed | 535.624 | 0 |
| quick_replaced | 848.309 | 1 |
| deep_after_quick | 3472.296 | 12 |
| quick_reseed | 2365.234 | 11 |
| quick_ignore_ass | 554.674 | 0 |
| quick_restore_ass | 514.842 | 0 |

All ten phases passed; repeat Quick Scan was 6.62x faster than the
post-Quick Deep Scan in this single run. This is evidence for a local
Windows bind mount, not proof of production throughput or support for all
network filesystems. Generated clips remain much smaller than full-length
episodes. No backend or application behavior was changed in this follow-up.

On HEAD 65cb01a11895b944eedf795a0a29658b32104082 dedicated hosted CI
46235381187 passed (14 selected pytest cases, extended benchmark).
Frontend checks, build and all three frontend test shards passed on
46235381198, including the previously timed-out shard. This follow-up
also parameterizes the existing frontend job-completion history test for
Quick and Deep actions, checking their exact submitted form fields.
That new frontend assertion requires its own CI evidence. It is not an
end-to-end click test of the menu.
