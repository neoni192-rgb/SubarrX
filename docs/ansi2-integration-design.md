# SubarrX / ANSI2 integration - design gate

Status: CATALOGUE AND CORROBORATION IMPLEMENTATION, refreshed against RC6 on 2026-12-01. Offline resolver only; no runtime enablement or deployment.

## Reviewed baselines

- SubarrX develop: 07e98ead3fc3f7fb0af6ea0d8ba2a919aa69b9fb, tree 0d597e673414cabefe8c590462fed59de0e6ece3 (RC6 source).
- SubarrX main: b2b99749de37d3358accb913cb0516e3fd5f839f, same tree; postmerge CI successful.
- ANSI2-Bazarr-Provider PR #4: 33b829088b3a74670b74eaf233955a9f8933b0f2 (draft; prototype).
- Production Provider Hub reports ANSI2 0.1.9 active. PR #4's manifest declares 0.1.10, not deployed.
- Upstream reference: https://github.com/LavX/bazarr-provider-catalog/blob/main/docs/writing-a-scraper-provider.md

## Existing seams and findings

1. `bazarr/provider_hub/protocol.py::video_to_payload` already exports series_tvdb_id, tvdb_id, season, episode, absolute_episode, anilist_id and the series_anidb_* fields. No new generic worker protocol is required for the first integration experiment. These fields are hints, not proof.
2. `bazarr/subtitles/refiners/anidb.py` uses Anime-Lists XML, offset selection and optional AniDB API. Its provider activation is a fixed set not including ANSI2. Default offsets and ambiguous matches must not authorize ANSI2 downloads.
3. `bazarr/subtitles/refiners/anilist.py` uses Fribb's mapping index with first-entry-wins semantics; it is not an ambiguity-aware identity resolver. Its activation set also excludes ANSI2. Preserve behavior for existing providers.
4. `bazarr/provider_hub/registry.py` sends video context on search and opaque provider_payload on download. Automatic mapping therefore needs a bound, revalidated identity at download time; the search result cannot self-authorize.
5. `bazarr/provider_hub/service.py::add_catalog_source` supports GitHub catalog sources; a custom source is not automatically trusted even when trusted=True is supplied. Do not weaken this security boundary or impersonate the official upstream catalog.

## RC6 review findings

Local provider regression on the exact PR #4 checkout: 381 tests run, 377 passed, 4 skipped, no failures. This verifies the existing offline tests, not live automatic discovery or production downloads.

- Reuse the installed provider's existing native Provider Hub integration; do not embed a second scraper in the host. A pinned SubarrX-compatible ANSI2 package is a later release step, not a prerequisite to reviewing the resolver.
- The current 0.1.10 search still calls configured_mapping and mapping_binding and uses the Sonarr episode number directly. The P2 tools do not participate in runtime search or download. A verified TVDB-to-AniDB offset alone does not establish ANSI episode numbering.
- inspect_ansi_external_ids.py collects catalogue links from every anchor. A unique link can still belong to a related title; actual page attribution must be verified before an automatic identity claim. Its join also does not establish per-episode part alignment.
- The 0.1.10 manifest points at LavX's catalog with a placeholder zero commit and trusted=false. A production package needs its own real immutable source identity; do not publish or install the draft as-is.
- refine_from_db already supplies official season, episode, TVDB series ID and Sonarr instance/episode identifiers. Preserve owner scope; any new resolver must not accept a guessed filename identity as an official database match. Inspect the existing media_ids payload before extending the protocol.

## Decision

Keep ANSI2 in its own repository and preserve isolated workers. Prefer a separate SubarrX-owned catalog source over embedding scraper code or replacing LavX's official source. Use existing video fields and cache infrastructure first. The shared strict anime resolver lives in SubarrX, independent of subtitle providers. Legacy refiners remain compatible and their hints cannot be silently promoted into verified identities.

Pipeline: Sonarr official series/episode identity -> strict animap placement -> candidate ANSI2 anime page -> explicit external catalog identity and entry-part alignment -> ANSI2 detail/episode and parent checks -> candidate with immutable identity binding -> revalidation before selected file download.

A matching AniList ID does not imply the same AniDB episode number: animap entries may contain ranged parts or combined episodes. A generic external hyperlink on a page is not necessarily a link for the current anime (recommendations, navigation, related titles). Verify actual page structure and attribution before accepting any link. Default, conflicting, missing, multi-target, unsupported or stale evidence must block automatic download. Do not conflate absent subtitles with network failure.

## Work sequence and acceptance

- I01 (ANSI2 PR #4): review P2.2 on exact HEAD; run current full tests; verify actual page fixtures (redacted, no signed URLs); test attributed external links, AniList part offsets, conflicting/combined placements and canonical row digest binding. Pin and verify upstream animap release provenance. Measure real coverage on representative regular, split-cour, offset and ambiguous anime.
- I02 (SubarrX): design a shared indexed metadata source with bounded refresh, versioned cache, atomic replacement and stale/failure handling. Cache by dataset identity and exact official episode, not normalized title. No additional network call per episode for a warm index. Start with shadow/read-only output; isolate changes from existing refiners.
- I03 (ANSI2): package the independently tested provider using the compatible catalog SDK and immutable release references; validate manifest, bundle and worker protocol; keep explicit mappings as an opt-in fallback only when their existing identity checks pass.
- I04 (SubarrX): validate the pinned package with the existing local worker test path. Test normal Polish, multiple versions/groups, missing/ambiguous episodes, source outage, revalidation and warm/cold scan cost using existing local tests and read-only production library observations. Do not construct additional test infrastructure or write to the production media library during validation.
- I05: only after evidence and owner acceptance, enable controlled runtime integration with rollback to previous provider/config/image.

No production changes in this PR. The initial resolver is a pure, provider-independent module; no change to official catalog trust, existing provider activation, scheduler, protocol, database or dependencies. No claim of an end-to-end implementation or completed testing.

## First implementation: indexed official episode placements

- `bazarr/anime/resolver.py` reads an explicitly SHA256-pinned animap v2 byte snapshot, checks the supported shape and placement fields, and indexes compact runs by TVDB series and season. It does not expand ranges into a row per episode. It can be reused for all lookups against that snapshot.
- Reference schema: https://github.com/cplieger/animap/blob/v2026.11.16/docs/schema.md . The reviewed release asset is v2026.11.16, SHA256 ae5e38e83c5b8261c239093c3223ed2d366967c56e5d3c48947d6a1285591447. The downloaded bytes match GitHub's published digest; Sigstore signature validation is not yet performed. No dataset is bundled or redistributed.
- Only one stated regular AniDB placement can produce MAPPED. A default is a season hint, not an episode assertion, and conservatively blocks automatic placement throughout that TVDB season. Multiple competing placements, multiple run targets, specials and conflicting optional TVDB episode IDs are not resolved. NOT_FOUND only means no stated placement in this snapshot.
- MAPPED means a unique placement in the supplied dataset, not verified ANSI catalogue identity or download authorization. The module now also resolves AniList catalogue parts and associated MAL IDs. It does not fetch or refresh metadata, persist a cache, modify Sonarr refiners or pass new fields to provider workers. Those are subsequent integration steps.

### Read-only library coverage, 2026-12-01

Against the SHA-pinned v2026.11.16 release: 33/33 focused resolver tests passed. The index loaded all 16,326 anime rows, yielding 14,094 stated target runs across 5,913 series/season keys and 4,395 default-season keys. A read-only join of Sonarr anime rows by local series and owner identity produced 8,128 episodes across 365 distinct TVDB series: 4,429 MAPPED, 3,575 ambiguous default placements, 4 ambiguous multiple placements, 40 NOT_FOUND and 80 unsupported special-season episodes. 213 series have at least one mapped episode; 148 have all their current episodes mapped. The local warm-index lookup loop took 0.0398 seconds; this is not end-to-end search performance. No provider search or download, production write, or runtime activation was performed.

The principal unresolved coverage gap is default-only season evidence. Do not treat default placement as a stated episode mapping. Additional independently corroborated episode-level identity is required before extending coverage.

### Catalogue episode resolution, 2026-12-01

- The shared index includes AniList entry parts in their declared order and associated MAL IDs. Whole-anime parts use the stated last episode; ranged parts calculate the entry-relative episode; multiple consecutive parts accumulate their lengths. Combined parts, unknown lengths, overlapping candidates and entries with unknown parts do not produce an automatic single-episode catalogue mapping. MAL IDs are associated catalogue identities, not independently verified MAL episode numbers.
- Live ANSI2 page observations for entries 6524 and 6526 showed dedicated header links to MAL and AniList. The matching animap entries are AL207191/MAL63409/AID19876/TVDB473460 and AL178083/MAL59088/AID18693/TVDB393478. The catalogue links do not establish the TVDB episode placement. Both examples remain default-season ambiguous in the current snapshot. HTML parsing and download revalidation belong to the separate ANSI2 provider repository.
- 55/55 focused tests passed, including the previous 33 tests and 22 new cases. On the same pinned v2026.11.16 snapshot, a fresh read-only library query contained 8,129 episodes across 365 TVDB series: 4,393 single catalogue mappings (each has one MAL ID), 3,576 default-season ambiguous, 36 unknown catalogue parts, 4 multiple placements, 40 NOT_FOUND, 80 unsupported special-season episodes. 212 series have some mapped episodes and 147 have all current episodes mapped. The local warm lookup loop took 0.095 seconds; snapshot construction took 2.579 seconds. These are local observations, not end-to-end search performance. No production writes, provider changes, network refresh or activation.

Next: investigate the default-season coverage gap with episode-level evidence and source provenance; do not convert catalogue links into TVDB episode assertions.

### Default-placement corroboration, 2026-12-01

- The original strict resolve and resolve_catalogue methods still refuse a season with default placements. The separate catalogue_candidate path preserves compact default runs and proposes a single catalogue episode only when the official TVDB episode ID agrees at the proposed position, no other placement competes, and the catalogue part resolves uniquely. A default target without episode IDs blocks this path for the season. ID equality alone is not independent episode evidence, because the default mapping may have supplied the ID.
- The pure anime/corroboration.py comparator requires owner-verified Sonarr episode metadata and the complete paginated MAL episode list for the single associated MAL ID. The proposed episode must be the unique exact normalized title and calendar-date match. Generic titles, missing data, duplicate numbers, competing matches and conflicts are not admitted. CORROBORATED is evidence for a candidate, not runtime download authorization. The caller must enforce source provenance and freshness; this module has no HTTP, persistent cache, scheduler or production activation.
- Read-only local library pass on the same pinned snapshot: 8,129 episodes, 4,393 existing strict catalogue mappings and 3,507 additional candidates across 252 distinct MAL IDs (not verified coverage). The remainder is 12 default-ID missing, 4 multiple placements, 55 unknown catalogue parts, 35 no candidate placement, 40 no stated placement, 3 unsupported nonregular/missing candidate IDs and 80 specials.
- Live bounded sample: seven TVDB seasons, 170/170 local episode identities matched the owning Sonarr API response. Eight Jikan-rest episode-list GETs (one per MAL ID, all single-page). The actual comparator returned 143 CORROBORATED, 17 title/date conflicts and 10 MAL episodes not listed. By series/season: TVDB473460 S1 7/9, TVDB393478 S4 0/9, TVDB278329 S1 26/26, TVDB305089 S1 25/25, TVDB429934 S1 25/25, TVDB383837 S1 39/52, TVDB371310 S2 21/24. This deliberately selected sample does not estimate full-library coverage. MAL59088 returned an empty list; MAL63409 listed eight of nine local episodes. The earlier preliminary default-only comparison had 82 exact matches among 93 default hypotheses; the final sample also includes stated placements previously blocked by season-wide default ambiguity. No subtitle provider requests or production database writes were made.
- Focused tests: 74/74 passed after correcting the non-ASCII regex transport issue. Runtime integration, bounded library-wide refresh and additional evidence for conflicting or missing metadata remain open. The paginated Jikan client and persistent episode-list cache are implemented below. No automatic fuzzy title match or one-day date tolerance has been enabled.

### Jikan episode-list client and persistent cache, 2026-12-01

- anime/jikan.py implements an explicitly configured Jikan v4 endpoint, complete pagination, bounded response size and request budget (20 pages, 2,000 episodes, 2 MiB per page, 45-second cooperative fetch deadline and connect/read timeouts), no redirects or automatic retries, and at least 0.5 seconds between request starts within one reused client. The default HTTP session disables environment proxies. A failed or partial fetch is not an empty result.
- Cache version 1 stores only validated complete episode lists, scoped by a SHA256 of the configured endpoint and MAL ID. Successful nonempty lists expire after 24 hours; empty complete lists after 30 minutes. Writes use same-directory temporary files and atomic replacement. Invalid, future-dated or expired entries are not reused; failed refresh does not return stale evidence. The cache stores metadata rather than authorization or a resolved mapping, so the current animap snapshot and official episode identity must still be checked each time.
- Live pilot against the existing local Jikan-rest instance: eight MAL IDs (63409, 59088, 20785, 31240, 57181, 42205, 51179, 55888), eight HTTP GETs, 160 listed episodes in total including one empty list. First pass 5.168 seconds. A new client with a network-forbidden test session read all eight lists from disk in 0.0772 seconds, zero GETs, same results. Eight files totaled 19,329 bytes. The pilot cache is outside the production config and repository. No subtitle provider requests or production writes.
- Retrieval time measures freshness of the local cache only; Jikan may itself serve older upstream metadata. No global or cross-process rate limiter, background refresh, cache-size eviction or runtime provider integration is enabled yet. Reuse one client in the future refresh worker and add a bounded batch budget before scanning the whole library.
- Focused pure-module tests: 105/105 passed (74 resolver/corroboration plus 31 Jikan tests) in the existing Linux test image, using an exact source copy without application conftest or plugins. The initial bind-mounted full-conftest run was stopped after a prolonged lack of output; full CI remains required.
