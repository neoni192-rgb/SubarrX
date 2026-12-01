# RC1 remediation: Quick Scan publication boundary

This is an incremental candidate, not an approval of B-01/B-02 or a release.

## Implementation

- A verified series probe stages metadata instead of immediately writing it.
- Snapshot the enabled Sonarr owner and exact owner/path episode rows, including
  file ID, size, existing cache, subtitles, missing subtitles and attempt data.
- Reuse the subtitle destination coordinator for all series indexing callers,
  holding it across probing, external indexing and publication.
- Recheck snapshot and local stat/mapping before publication. Reuse the existing
  real transaction helper (SQLite BEGIN IMMEDIATE; PostgreSQL SERIALIZABLE and
  row locks). Write only the observed local episode IDs of the explicit owner.
- Recompute missing subtitles and prune mismatches using the same transaction,
  and insert embedded history within it. Recheck the video/mapping before commit.
  Notify the UI after successful publication. Preserve legacy defaults for
  callers that do not supply the transactional session.

## Validation

Local pinned LavX 2.7.2 Python 3.14 test runtime, isolated from production:

- Selected cache and queued scan regressions: 24 passed, 60 deselected,
  79 Flask-RESTX deprecation warnings.
- History-owner resolution and combine profile tests: 25 passed.
- Deterministic SQLite AUTOCOMMIT fixture: file replacement after probe,
  changed Arr file ID, disabled owner, changed local mapping, new episode,
  competing subtitle update, rollback after history writes, and successful
  cache reuse for two episodes with a shared file and a colliding other owner.
- Ten phases of the extended real synthetic MKV benchmark passed. The raw
  result is stored in scripts/benchmarks/quick-scan-remediation-results.json.
  The benchmark now includes a synthetic enabled Sonarr owner.
  Deep after Quick: 1825.108 ms / 12 probes; Quick hit: 134.918 ms / 0 probes;
  replaced MKV: 333.119 ms / 1 probe. A single synthetic local run is not a
  production speed guarantee.

## Remaining boundaries

PostgreSQL execution of these new tests is not verified. The additional
remote invocation intended to prepare that lane was blocked before execution.
Test and review the actual PostgreSQL transaction and row-lock semantics,
including concurrent publication from separate connections.

The coordinator is in-process, keyed by destination directory and video stem,
not by content hash or every possible alias. Nonparticipating filesystem
writers and separate processes cannot be locked by Python. Stat checks before
commit narrow but cannot eliminate the external filesystem/SQL commit race.
A transaction covers one file, not the entire series. Existing legacy callers
outside series indexing may still write legacy cache directly; no claim is
made that the entire legacy indexer is now transactional. Further review is
needed for lock ordering, aliases, unsupported/unavailable media and stale
Arr size metadata, and for failure after a directory scan. Quick Scan requires
a verifiable local file and explicit enabled owner; Deep Scan remains available.

No production deployment, merge, or release publication is authorized.
B-03 through B-06 and W-01 through W-09 remain subject to the independent audit.
