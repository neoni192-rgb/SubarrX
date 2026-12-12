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

### AniBridge v3 alternative catalogue crosswalk, 2026-12-01

- anime/anibridge.py loads the explicitly selected v3 asset with an externally pinned SHA256 and immutable indexed TVDB season ranges. Direct finite one-to-one mappings produce separate AniList and MAL catalogue IDs and episode numbers. Open, non-contiguous, ratio (including zero), explicit unmapping and unequal-length ranges remain unsupported where applicable; overlapping mappings are ambiguous. Entry-only links, reverse edges, absolute numbering and specials are not inferred. No network or provider authorization is performed.
- Local evaluation asset: upstream v3 mappings.min.json, schema 3.0.3, generated 2026-11-22, 9,356,152 bytes, SHA256 84ea1f561a1f3d9b01f4e06d443893a9fc512d93a3962ab87483a0a7efd1f7a8. Provenance archive SHA256 f38a25b0cacc1f7804528eae33f52c36265a98648e32e8c09dfcdb1d832f5293. Both verified against release asset digests; no dataset bundled. The repository code license is MIT; upstream mapping source terms and redistribution requirements still need review before distribution. The observed provenance format is a single provenance.json, not the current README layout. Tokyo Revengers S4 and Fire Force S1 have direct AnimeListsSource AniDB links, ShinkroTvdbMappingSource MAL links and inferred AniList links. Shared origins preclude treating agreement as independent proof.
- Real library: 8,131 episodes, 15,196 index buckets. 7,850 AniBridge candidate pairs: 4,306 existing strict animap mappings, 3,407 existing animap candidates and 137 previously unresolved animap episodes. Among the 7,850 pairs, 54 have different AniList and MAL episode numbers (41 animap candidates and 13 strict mappings). Example TVDB371310 S2E1 maps to AL146065 episode 2 and MAL51179 episode 1. This is source-proposed numbering, not verified ANSI2 numbering. Existing animap and Jikan lookup behavior is unchanged; their assumed common catalogue numbering cannot be promoted in cases of disagreement without further evidence. Both indexes queried across the local library in 0.1794 seconds; AniBridge index build 1.374 seconds. No production writes, subtitle searches or downloads.
- Bounded AniZip pilot: eight catalogue entries, 166 prior audit episodes, 148 agreement of AniDB/TVDB episode IDs and coordinates, including 108 previously uncorroborated cases. Nine Tokyo Revengers episodes had matching TVDB IDs but missing AniDB episode IDs in animap; nine Hello I Am a Witch cases had insufficient series mapping in AniZip. Reports remain local. AniZip uses overlapping sources, so these observations do not increase accepted coverage. Terms, provenance and the source-specific episode number contract require review before a runtime adapter.
- Focused tests: 140/140 passed (105 previous plus 35 AniBridge tests) on an exact source copy in the existing Linux test image with no application conftest/plugins. The first snapshot load exposed a regex escaping issue and five ratio-zero rules; both addressed conservatively. Full CI is required. Next: evidence coordination for independent catalogue numbering and bounded AniZip adapter, with no automatic promotion of conflicting source claims.


### Separate catalogue evidence coordination, 2026-12-01

- anime/coordination.py combines the pinned animap hypothesis and AniBridge pair for the same caller-verified Sonarr episode. It checks AniList identity and coordinate plus the single MAL identity, then compares title/date evidence at the explicit AniBridge MAL episode number. Both original crosswalk results and digests are retained. The existing strict resolver and legacy default-hypothesis comparison remain unchanged in behavior.
- SEPARATE_NUMBERING means only the MAL coordinate was corroborated; the different AniList coordinate is not independently verified. CONSISTENT_EVIDENCE is not proof of source independence or provider authorization. Missing, ambiguous, conflicting, alternative-only or uncorroborated evidence cannot promote a mapping. The old comparator assumes a common coordinate and must not be used to approve conflicting catalogue numbering.
- Local comparison report: the 41 disagreement rows among default candidates belong to TVDB418123 S1 (17), TVDB371310 S2 (12) and TVDB465214 S1 (12). Together with 13 strict mapping disagreements, these require explicit catalogue-specific validation. No new live catalogue fetch or coverage promotion in this step.
- Focused pure-module tests: 146/146 passed in the existing Linux test image, network disabled, source mounted read-only and copied into the temporary test directory. Six new regression cases cover split numbering, same numbering, wrong MAL coordinate, conflicting MAL identity, conflicting AniList coordinate, missing/incomplete evidence and official episode ID conflict. Full CI and live validation of disagreement groups are still required. No runtime integration, production writes, subtitle provider calls or deployment.


### Live disagreement audit and diagnostic evidence retention, 2026-12-01

- CI for coordination commit 26064415da45824c05e1d37b4a9c83ea893e7c5e: run 46753793692 SUCCESS. The live audit loaded both pinned snapshots, joined the 41 previously reported default-candidate disagreement records against the unique anime series and exact TVDB episode ID, season and episode from the existing local Sonarr API, and checked explicit AniBridge MAL coordinates against complete Jikan lists. All 41 matched the requested Sonarr episode coordinates (owner 1 in the prior report). One cached MAL list and two uncached lists were used.
- In every audited row AniBridge AniList episode = animap AniList episode + 1, while AniBridge MAL episode = animap AniList episode. Mushoku Tensei S2 (TVDB371310): 11 MAL corroborations, 1 conflict; DEAD DEAD DEMONS DEDEDEDE DESTRUCTION S1 (TVDB418123): 17 unsupported; Dusk Beyond the End of the World S1 (TVDB465214): 12 corroborations. Total 23 corroborated MAL coordinates, 17 unsupported, 1 conflict. All 41 overall crosswalk results remain CONFLICT. Neither AniList numbering nor ANSI2 numbering is independently established. The 13 strict-mapping disagreements are not covered by this audit.
- Preserve explicit MAL diagnostic evidence on AniList disagreement only when the two sources agree on the single MAL catalogue ID; never promote the conflicting overall status. A conflicting MAL ID does not trigger a comparison. Added regression test; 147/147 focused tests passed in the existing isolated Linux image. The report coordination-01.json is local and based on the previous commit (explicit MAL comparison recorded separately); it is not redistributed.
- Three bounded AniZip requests for AniList IDs 146065, 177697, 195153 returned HTTP 403. No workaround or repeated attempts; no AniZip client implemented in this step. Source availability and terms remain open. No production config, runtime, media or provider changes.


### Season-first priority, 2026-12-01

Owner decision: prioritize the simplest useful mapping before escalating precision. The previous episode-level machinery is retained as a fallback, not a mandatory prerequisite for every ordinary season search.

- Proposed runtime order: cached mapping; normalized title/season premiere year and MAL entry episode count; explicit related TV parts and cumulative offsets; animap/AniBridge; detailed episode metadata; manual exceptions. Search hypotheses are not automatic download authorization. Conflicts and unsupported placements must not silently become accepted downloads.
- New pure anime/season.py resolver takes catalogue candidates and official local season metadata. Exact normalized aliases and premiere year identify a starting TV entry. A known episode count matching the contiguous regular local season yields a candidate; otherwise a unique explicit sequel chain may fill the count, preserving separate MAL IDs and local offsets. Missing counts, ambiguous branches, cycles, specials, noncontiguous coordinates and competing plausible matches are not guessed. The eight-part walk and two-year continuation window are conservative initial bounds; later seasons without usable aliases may need an additional franchise lookup. Search completeness is not asserted by this module.
- Real read-only pilot using existing known MAL IDs and local Jikan /full plus Sonarr official season episode lists: Dusk Beyond the End of the World S1 (12, MAL61917), Hello I Am a Witch S1 (12, MAL63409), Mushoku Tensei S2 (24, MAL51179 episodes 1-12 then MAL55888 episodes 1-12), Re:ZERO S1 (25, MAL31240): four candidates across 73 official episode positions. Blue Box MAL57181 /full returned HTTP 500. The separate title discovery attempt using four Sonarr titles and local Jikan /v4/anime search returned HTTP 500 for all four. This is not a blind-search success or a representative coverage estimate. Fix discovery or reuse an existing title index; do not make a new metadata service mandatory.
- 167/167 isolated Linux focused tests passed (20 new season tests); CI includes the new test file. Previous commit 1b3afa727 CI 46756956614 SUCCESS. No change to production, existing provider protocol, or download policy. Next implement bounded title discovery and season metadata retrieval/cache using existing components, then route the simplest candidate to provider search with fallback on ambiguity or no result.


### TVDB-first identity discovery, 2026-12-01

Owner clarification: start from Sonarr TVDB ID and season, then MAL or AniList IDs, rather than Jikan title search. Title/year/count validate the season hypothesis; use Jikan metadata by ID. Text discovery is a later fallback only.

- The existing pinned AniBridge index now retains direct TVDB-season catalogue identity links separately from episode ranges, including identity-only links. The animap index exposes regular stated/default season identity hints without invoking episode resolution. anime/season.py discover_season_ids chooses direct AniBridge hints first, then animap if no direct hints. Both catalogue ID sets remain separate; sorted ID order is not release order. Missing IDs and source conflicts are not resolved by guessing; an AniList-to-MAL lookup and metadata integration remain future steps.
- Read-only Sonarr inventory: 365 anime series, 606 non-special season records, including unmonitored/future season records. 566 direct AniBridge hints, 5 animap fallbacks, 35 without hints. 571/606 seasons have MAL IDs (94.2%); 569 have AniList IDs. Warm identity lookup 0.0019 seconds for 606 season records, excluding snapshot construction and API requests. No title queries, episode-level verification or provider calls in this measurement. This is identity coverage only, not verified episode mapping or download coverage.
- Automatic identity discovery reproduced the known MAL IDs for Dusk Beyond the End of the World, Hello I Am a Witch, Mushoku Tensei S2 (51179 and 55888), Re:ZERO S1, Blue Box and TVDB393478 S4. 170/170 focused local Linux tests passed (3 new regression cases). No runtime integration or deployment.


### TVDB-first compact season metadata pipeline, 2026-12-01

- Existing Jikan client now offers get_season(mal_id), using the same bounded HTTP transport, request spacing and no-redirect policy as the episode-list client. Validates the returned MAL ID, titles, year, episode count, type and sequel relations. Compact entry metadata has a 24h in-memory TTL and 512-entry cap; failures are not cached as successful responses. No new service, title query, episode-list request or persistent season cache.
- resolve_tvdb_season discovers TVDB season IDs, fetches at most eight known MAL entries, then calls the season resolver. An unavailable competing entry returns UNAVAILABLE rather than silently dropping it. No MAL ID, special/noncontiguous season, excessive candidate count or unresolved match is an escalation signal. This is a candidate-only API; no provider routing, AniList-to-MAL network fallback or automatic download approval.
- Read-only live pilot using Sonarr season metadata and pinned local crosswalks, with no manually supplied MAL IDs: six of seven selected seasons yield candidates covering 111 official positions (Dusk Beyond the End of the World S1 12, Hello I Am a Witch S1 12, Mushoku Tensei S2 24 split across MAL51179/MAL55888, Re:ZERO S1 25, Blue Box S1 25, Tokyo Revengers S4 13). DEAD DEAD DEMONS DEDEDEDE DESTRUCTION S1 returned UNAVAILABLE. Cold pass 8 compact metadata requests in 8.026s; repeat of six candidate seasons 0 requests in 0.00057s in the same process, excluding Sonarr and snapshot loading. This is a selected pilot, not library-wide coverage or actual provider search.
- Focused offline Linux tests 180/180 PASS (10 new cases). CI for preceding b53d32eb8 observed in progress (run 46760672170). No production configuration, media, provider protocol or runtime changes. Next: connect candidate search to existing provider contract and trigger more precise fallback only for missing results or unresolved identity.


### Provider Hub search-only MAL coordinate contract, 2026-12-01

- anime/search_hint.py turns the TVDB-first season candidate into an optional typed AnimeSearchHint (TVDB series/season/episode, MAL entry ID and MAL episode). No AniList numbering assumption, URL or mapping approval. Missing candidate, special season or out-of-range episode produces no hint. The host caller must supply owner-verified current season metadata. The hint is bound to the exact original video coordinates.
- provider_hub/protocol.py video_to_payload accepts this hint explicitly and conditionally serializes anime_search_hint (schema 1, purpose search_only, method tvdb_season). Original TVDB coordinates are never overwritten; mismatched hints are omitted, raw dict input rejected. Default worker payload remains unchanged. Registry does not yet request or pass the optional hint. A provider must not treat it as download authorization or rewrite maps_json from it.
- Exact ANSI2 PR #4 HEAD 96cd50699798d476557a0726ebdc4246133e1825 requires configured_mapping and mapping_binding before search and revalidates mapping at download. It does not consume this hint. Keep existing provider unchanged; coordinate a search-only consumer and explicit promotion/revalidation contract separately.
- Live read-only pilot: automatically resolved hints from Sonarr and pinned TVDB crosswalks, fetched two previously known ANSI anime URLs with the exact above ANSI2 source (extracted into temporary files; no checkout mutation), extracted explicit MAL header links and counted episode-detail links at the resolved MAL episode. Hello I Am a Witch S1E1: MAL63409 E1, ANSI6524, exact MAL link and one detail link; Tokyo Revengers S4E1: MAL59088 E1, ANSI6526, exact MAL link and one detail link. No detail or download requests, no maps_json mutation, no provider search invocation, no automatic ANSI page discovery, no provider result admitted. These are catalogue observations, not end-to-end worker acceptance.
- 183/183 isolated resolver tests PASS (3 new hint cases); 3/3 selected existing Provider Hub protocol tests PASS (1 new, 2 regression). Initial isolated Hub invocation failed during app argument parsing, not the test body; rerun via pytest.main with clean application argv and isolated config succeeded. No production config, runtime, media or ANSI2 repository modifications. Next: consumer-side candidate search by MAL ID, automatic ANSI catalogue page discovery and a bounded fallback when search returns no matching results.


### Owner-scoped Sonarr adapter and blind ANSI catalogue discovery, 2026-12-02

- Previous exact SubarrX HEAD 44a09296d19bb5919385fc1de7e380101c44e762 CI run 46762526422 SUCCESS. ANSI2 PR #4 exact HEAD remains 96cd50699798d476557a0726ebdc4246133e1825.
- SeasonPart and AnimeSearchHint preserve the selected MAL entry title as an optional bounded search string (max 150 printable characters); no extra Jikan lookup. The title is not an identity witness. The provider can discover its own catalogue page with this title, then check explicit MAL ID. The original host coordinates remain unchanged.
- anime/sonarr.py resolve_owned_sonarr_hint loads the exact owner Sonarr client via the existing instance factory, reads series and episode list, checks anime type, upstream series/TVDB identity, contiguous regular season coordinates, unique upstream episode IDs and requested upstream episode identity. Missing owner is not silently replaced by default. It constructs LocalSeason from the official list and first episode air date, including season-specific aliases. This is an opt-in adapter, not yet registered in runtime; no persistent local season cache. The normal worker payload remains unchanged unless a host explicitly supplies the hint.
- Blind read-only pilot with exact ANSI2 discovery/parser sources extracted to temporary files: no known ANSI URLs or manually supplied MAL IDs. Four official Sonarr requests were mapped to MAL metadata by ID and the selected MAL title was queried using the existing public ANSI title search; one search link per case. Verified exact explicit MAL header ID, counted episode detail links only. Hello I Am a Witch S1E1: 63409/1 -> ANSI6524 (1); Tokyo Revengers S4E1: 59088/1 -> ANSI6526 (1); Mushoku Tensei S2E15: 55888/3 -> ANSI6031 (2); Dusk Beyond the End of the World S1E1: 61917/1 -> ANSI6616 (1). Four of four selected cases, five detail links. No subtitle details or download requests, worker search invocation, download approval or provider repository changes. This is not a representative coverage estimate.
- New Sonarr adapter live pilot with injected client bound to existing local Sonarr owner 1: four valid inputs generated matching hints and four deliberately incorrect upstream episode IDs returned no hint. This did not exercise the production database factory. Local isolated resolver tests 191/191 PASS (8 new). Provider runtime integration, automated fallback and provider-side consumption remain open. No production changes.


### Isolated real worker catalogue probe, 2026-12-02

- Optional Provider Hub op probe_anime accepts the existing host-bound anime_search_hint, dispatches to an optional provider probe_anime method, and returns only status, anime_id, detail_count. Legacy providers return UNSUPPORTED. Host validates the bounded diagnostic shape; no subtitle candidate or provider_payload is returned. HubProxyProvider.probe_anime is an explicit isolated-worker diagnostic API, not called by ordinary search/download or the pool. Reject use when admission callback is present.
- Real Windows worker subprocess using the current SubarrX runner and exact ANSI2 PR #4 source 96cd50699798d476557a0726ebdc4246133e1825 copied into a temporary bundle with a test-only consumer. Four automatic Sonarr -> MAL hints, actual ANSI title search and explicit MAL header links, episode detail checks using the existing provider episode_header_matches and detail_parent_consistent(strict=True), and presence of file links: 473460 S1E1 -> ANSI6524 (1 detail); 393478 S4E1 -> ANSI6526 (1); 371310 S2E15 -> MAL55888 E3 -> ANSI6031 (2); 465214 S1E1 -> ANSI6616 (1). Four FOUND responses, five detail pages with file links. No known ANSI URLs, maps_json, file-download requests, installed-provider mutation or media writes. The temporary consumer is not a released provider implementation.
- No-hint and mismatched original episode probes returned UNSUPPORTED; normal search with empty maps_json still returned no candidates; worker health and shutdown succeeded. 10/10 selected host/worker protocol tests passed (7 new, 3 regression) in isolated Linux. Prior 191 resolver tests belong to previous HEAD. No production deployment. Previous commit 98cd87c9d CI run 46808604561 observed in progress. This does not constitute end-to-end ordinary search/download acceptance.
- Provider handoff: consume optional schema-1 search_only hint with mal_title, mal_id and mal_episode, validate binding to original TVDB coordinates, use ANSI title search as discovery only, check explicit MAL link and detail parent/episode. Implement provider-side probe in its own repo; native candidate promotion and download revalidation require separate coordinated work. Do not copy the temporary scraper into SubarrX or treat the probe as download authorization.


### ANSI2 declared group scoring correction, 2026-12-02

Reported host scoring regression reproduced in 8 of 10 added cases before fix:
generic update_matches interprets ANSI2 group-only release_info as a complete
release, awarding absent year (90) and streaming service (1), and permitting
partial group matches. Scope fix to registered host provider name ansi2;
accept only a single bounded ASCII group token equal to the video group
(case-insensitive); preserve original identifier matches and ignore display
metadata. All other providers retain generic release parsing. No score-weight,
threshold, provider package or production changes.
Isolated release-scoring suite: before 8 FAIL / 10 PASS; after 18/18 PASS.
Default raw scores for base series/season/episode: 220 without group,
240 with exact group; 360 maximum, no modifier or HI preference. Native
provider search/download integration remains separate.


### Native standard worker listing, 2026-12-02

ANSI2 PR #6 0.1.14 candidate: f99318510da360433729ae9533e337f7378882b0. Reuses MAL hint detail
discovery in ordinary search, returns per-file schema-3 search_only results.
Valid manual mapping keeps existing schema-2 semantics; conflicting explicit
maps for the same season cannot fall through. Host HubProxyProvider.list_subtitles
accepts an explicit hint only on an isolated ANSI2 proxy without admission
callback. Schema-3 responses require exact echo of sent hint and purpose; ordinary
pool receives none, and download_subtitle rejects schema-3 before worker request.
No new provider config or production activation.

Real Windows native worker search (empty maps_json, four automatic Sonarr inputs)
yielded five candidates: TVDB473460 S1E1 1, 393478 S4E1 1, 371310 S2E15 2,
465214 S1E1 1. Host candidate_from_worker and ComputeScore in isolated Linux
scored actual Sonarr groups Onalrie, Onalrie, ASW, Trix respectively: 220/360
for all five. Tokyo Revengers declared Judas; synthetic matching group
240, mismatching group 220. No media or subtitle file download. Live test
before final provider explicit-map conflict refinement (only nonempty maps
affected). 27 selected host tests PASS; provider 399 run / 395 PASS / 4 SKIP.
Prior scoring commit 2c8994aa CI run 46814554299 still in progress when checked.
Next: a controlled selected-file download with fresh host-owned evidence;
do not silently promote schema-3 search-only payloads.


### Controlled native selected-file download pilot, 2026-12-02

ANSI2 PR #6 0.1.15 5b764f9b046bb3cf1d79c7fae3d87eccf4c74637. Optional worker download_anime_pilot
requires BAZARR_PROVIDER_HUB_ANIME_PILOT=1 in the isolated process. Normal
download and pool guards unchanged. Explicit local caller revalidated owner,
TVDB series/episode, direct bridge MAL coordinate and fresh Jikan complete
episode-list title/date. Native provider repeats discovery and exact selected
detail/file check; only standalone subtitle formats accepted. Host verification
is still a pilot caller, not a production authorization service.
Preflight 465214 S1E1 and 371310 S2E15 corroborated; 393478 S4E1 MAL episode
not listed, 473460 S1E1 title/date conflict (not downloaded). Chose 465214 S1E1.
Fresh isolated Jikan cache, CORROBORATED; native worker search selected
ansi2-75235-135343-pol, normal download rejected, isolated download succeeded.
SHA256 0b05b8ed271f88857909bb7fe11ca38820e0c7ce6433e2f577c2389b98f4bee6;
40295 bytes SRT, isolated pysubs2 parse 358 non-comment events,
last end 1429300ms. Test file and report in local controlled-download-20261202
folder outside media library. No synchronization or translation-quality claim.
28 selected host tests PASS; 401 provider tests run / 397 PASS / 4 SKIP;
manifest PASS. Previous scoring CI 46814554299 cancelled, listing CI
46815224418 in progress on check. No production config, runtime or media changes.
Next: integrate a normal runtime-owned selection and revalidation path with
bounded fallback, rather than enable the pilot environment on production.


### Opt-in normal Provider Hub anime runtime, 2026-12-02

ANSI2 PR #6 0.1.16 a319412fc523eac41cde6b0875433e54ea2170fb. Host runtime lazily loads local
SHA-pinned snapshots, shares Jikan client/cache, uses exact Sonarr owner.
Runtime explicitly disabled by default; enable only with all operator
environment values (restart required for worker environment and snapshot
changes): SUBARRX_ANIME_RESOLVER_ENABLED=1, SUBARRX_ANIME_RESOLVER_DIR
(contains anibridge.json and animap.json), SUBARRX_ANIBRIDGE_SHA256,
SUBARRX_ANIMAP_SHA256, SUBARRX_ANIME_JIKAN_URL. No snapshot download at
startup, no changes to current deployment. Exact ANSI2 version 0.1.16
required for the runtime path. Existing manual maps take precedence.
Cheap season path first; only when no hint, try a bounded direct AniBridge
MAL episode candidate corroborated by title/date. For now require direct
bridge agreement and complete MAL episode evidence before admitting any
automatic candidate to ordinary listing. Conflicts/missing evidence do not
promote. No automatic alternative lookup after a worker returns no results yet.
Host saves private owner/episode/hint/file binding on result, re-reads owner
and verifies the binding before native verified download; manual download
refuses cached result from different owner episode. MAL list can use existing
fresh TTL cache, not necessarily refetched network at every download. Native
provider rechecks catalogue/detail/file with refreshed links. Current runtime
accepts standalone subtitles only, not automatic ZIP selection.
193 isolated resolver tests PASS, 30 selected host tests PASS; ANSI2
402 run / 398 PASS / 4 SKIP, manifest PASS. Real local owner runtime verified
TVDB465214 S1E1 -> MAL61917 E1 using Sonarr/Jikan. Standard proxy and gated
real Linux worker test replayed sanitized owner and MAL metadata obtained
from those live reads, used actual ANSI network search/download, and parsed
40295 bytes / 358 SRT events. SHA256 identical to prior controlled pilot:
0b05b8ed271f88857909bb7fe11ca38820e0c7ce6433e2f577c2389b98f4bee6.
Live DB factory, actual automatic scheduler, UI/manual endpoint end-to-end,
larger representative sample, sync quality and production deployment not
verified. Previous host CI 46815922084 in progress when checked.


### Twelve-series deterministic live sample, 2026-12-02

Sonarr anime inventory 365; random seed 20261202, twelve series chosen
from TVDB-sorted inventory, one randomly selected regular episode with
a file per series. Initial exact host 23e53bec6 / ANSI2 a319412: 3 FOUND,
1 EMPTY, 8 NO_HINT, summed per-case time 45.62s.
Diagnostics of eight NO_HINT: direct AniBridge MAL candidates in all
eight; five independently corroborated by MAL episode title/date;
three episode checks NOT_FOUND or CONFLICT. Four season metadata
lookups recovered on diagnostics, four still unavailable; subsequent
single-ID requests for those four returned 200 and valid season data.
Original transport/parse failure cause was not conclusively captured.
Correction: after direct bridge episode and complete title/date evidence
agree, failure of richer MAL season metadata must not discard that
candidate: use a bounded Sonarr alias as discovery query. ANSI2 still
requires exact explicit MAL ID. No relaxation of episode verification.
Regression test explicitly injects JikanError for both season calls.
194 focused resolver tests PASS.
Same twelve exact episodes retested with updated host and unchanged
provider: 7 FOUND (10 file candidates), 2 EMPTY, 3 UNVERIFIED, 0 NO_HINT;
17.95s summed per-case time. All twelve had a search hint, nine admitted
by host verification. Improvement is a combination of warmed Jikan
cache/upstream recovery and code change; not a controlled cold-cache
performance comparison or library-wide success estimate. Three refused:
April Showers Bring May Flowers S1E2 (episode not listed in MAL evidence),
My Daughter Left the Nest S1E2 and Rock Is a Lady's Modesty S1E11
(title/date conflict at proposed coordinate). No files downloaded or
production settings changed. Local reports: runtime-sample-20261202.json,
runtime-sample-diagnostics-20261202.json, runtime-sample-retest-20261202.json.
Next investigate EMPTY as search diagnostics, then alternative aliases
without relaxing ID/episode checks; review conflicts separately.


### Five remaining sample cases: read-only diagnosis, 2026-12-02

Exact host 710c1f50f / ANSI2 a319412. For both previously EMPTY cases
primary MAL title and English Sonarr title return the same unique ANSI
page with explicit matching MAL link. Play It Cool, Guys S1E18:
ANSI6262 / MAL51680, only episode links 1-7 observed. All-Works Maid
S1E1: ANSI6508 / MAL61686, no episode links observed. No evidence that
more alias searches would help these two cases.

Three previous UNVERIFIED cases were probed without granting download
authorization. April Showers S1E2: MAL53512 episode list empty; ANSI6301
one matching detail with file link. My Daughter Left the Nest S1E2:
MAL53494, exact English titles for 11 compared episodes, dates differ
by -8 days in ten and -374 in one; ANSI probe NOT_FOUND (not proof of
absence). Rock Is a Lady's Modesty S1E11: MAL59360, different English
title prefixes and +1 day difference for 12 of 13 compared episodes,
one exact date; ANSI6233 one matching detail with file link.
Strict animap resolve_catalogue returned MAPPED for all three with
the actual Sonarr TVDB episode ID. AniBridge has direct MAL candidates.
This is supportive crosswalk evidence, not independent proof of MAL
numbering or authority to bypass the existing host verification.
Across the sample: 9/12 diagnostic or verified catalogue finds,
7/12 admitted by current host verification, 2/12 diagnostic-only,
3/12 no result. No new file download; no production changes.
Report runtime-sample-unverified-probes-20261202.json saved locally.
Do not globally relax title/date comparison or synthesize manual maps.
Investigate an alternate explicit episode metadata witness for the two
diagnostic-only matches before changing download admission.

CI 46817915766: backend core failed solely Ruff F401 unused
types.SimpleNamespace import in test_owned_sonarr_fallback_only_when_fast_path_fails;
other substantive jobs succeeded. Removed that import; no runtime behavior change.


### Jikan optional, local crosswalk first, 2026-12-02

User direction: do not require Jikan. SUBARRX_ANIME_JIKAN_URL is optional.
Runtime still requires explicitly enabled host configuration and SHA-pinned
local AniBridge and animap datasets. Direct finite MAL coordinate and Sonarr
title are used first. For automatic candidate admission without Jikan require
strict stated animap placement with the actual official TVDB episode ID,
single MAL identity, agreement with direct AniBridge on AniList identity
and coordinate, plus equal explicit MAL/AniList episode numbering. This is
a deliberately limited local mapping policy, not independent source
corroboration; snapshot sources may overlap. Native ANSI2 still checks explicit
MAL header, detail parent, episode and selected file. Revalidate before download.
If local admission does not succeed, Jikan may be configured as optional
fallback; never required for resolver startup. With no Jikan, uncertain or
default placements remain unverified. No new required metadata service.

195 focused resolver tests passed, including missing Jikan configuration,
strict versus default or mismatched placement, revalidation, and no calls
to optional Jikan for agreed local coordinates. Live same twelve Sonarr
episode sample with metadata=None (zero Jikan requests), actual native
ANSI2 catalogue search: twelve hints, seven admitted, five FOUND, two EMPTY,
five UNVERIFIED. Summed per-case duration 9.81s. Five FOUND include April
Showers S1E2 and Rock Is a Lady's Modesty S1E11 (previously diagnostic-only);
four formerly FOUND via Jikan are now unverified without it. This is not
coverage equivalence, a cold-cache benchmark, or an end-to-end download test.
Report runtime-sample-no-jikan-20261202.json outside media library.
No production changes, no provider changes, no downloaded files.
Next improve no-Jikan coverage with alternative bounded metadata evidence
and test actual runtime download under the local policy before activation.


### No-Jikan whole-season agreement fallback, 2026-12-02

Previous exact HEAD 1afefa578d6fe1739c7cc9cb64326848879ad441 CI
46821530494 SUCCESS. Five previously unverified sample coordinates were
diagnosed against live Sonarr and pinned snapshots. Four default-placement
seasons agree at every official coordinate: All-Works Maid 12, Demon Sword
Master 12, Hell Mode S2 13, Kingdom S3 26 (63 total). Girls und Panzer S1
remains ambiguous: unknown_catalogue_part for all twelve coordinates.

Keep strict stated mapping first. For default placements permit a bounded
whole-season consistency check (1-100 regular contiguous episodes), requiring
unique official TVDB episode IDs, animap candidate or stated mapping for each
official ID, direct AniBridge MAL and AniList agreement, equal MAL/AniList
episode positions and no duplicated MAL target. Unknown or conflicting parts
remain blocked. The immutable owner context records this local policy result;
download revalidation repeats owner lookup and mapping checks. This is
crosswalk consistency, not independent source corroboration. No new service,
no changes to optional Jikan fallback, no production or download changes.

203 resolver tests PASS, including missing/duplicate IDs, conflicting
part/number, unknown part, repeated target and changed owner evidence.
Same twelve live Sonarr episodes, metadata=None, actual ANSI2 search:
8 FOUND (9 files), 3 EMPTY, 1 UNVERIFIED, 11/12 admitted. 19.81 seconds
summed case times. No Jikan requests. No file downloads. Report
runtime-sample-no-jikan-season-20261202.json outside media library.
Compared with previous no-Jikan sample: admission 7 -> 11, FOUND 5 -> 8.
Not a library-wide coverage estimate or controlled speed benchmark.
Next: investigate unknown catalogue part without weakening ambiguous
mapping handling, then exercise actual download with no Jikan.


### Standard download without Jikan, 2026-12-02

Exact host 233e728291d5642e92eb17033c33486a9d63de8a / provider
a319412fc523eac41cde6b0875433e54ea2170fb (0.1.16).
Hell Mode TVDB457532 S2E6 -> MAL63817 E6 via whole-season local
agreement, verified against live owner-scoped Sonarr with metadata=None.
Isolated Linux standard HubProxyProvider list_subtitles/download_subtitle
using sanitized replay of the same Sonarr rows and real native ANSI2
worker/network. No Jikan endpoint or client, no maps_json entries.
Candidate ansi2:ansi2-75434-135542-pol. Duplicate TVDB ID in a
different episode of the same season caused SubtitleCandidateRejected;
restored correct rows and downloaded successfully. 43054 bytes,
373 parsed non-comment events, last end 1419370ms, SHA256
532b2c36c974637e459ee25f8f380e5d641f6ef6461046fd6177f7d8c259e1b7.
Report runtime-no-jikan-download-hell-mode-20261202.json outside media
library; downloaded bytes were only held in test container memory.
No production deployment, media writes, sync verification or live
database factory test. CI 46824206679 was in progress at verification.

Girls und Panzer TVDB262098 S1E11: animap stated regular AniDB9227 E11
and TVDB episode ID4414141 agree, known regular AL14131/MAL14131 part
covers 1-12, but same AniDB anime has AL154147/MAL29853 SPECIAL entry
without parts. Existing unknown-part guard deliberately blocks possible
competing positions, regardless of type. Do not ignore it on format
label alone or alter pinned source data. Keep unverified in no-Jikan
automatic admission pending explicit additional mapping evidence.
No need to block deployment preparation on one unresolved case;
candidate rollout still requires CI and isolated production-like checks.


### Isolated installation and automatic selection preflight, 2026-12-02

Exact host 33606b6008a9de97737979942425d64b28b072aa and ANSI2 0.1.16
a319412fc523eac41cde6b0875433e54ea2170fb. Production RC6 healthy,
both PRs draft. Tested in disposable RC6-based container, candidate
source mounted read-only, fresh SQLite database and configuration,
pinned snapshots, no production volumes or media mounts, no Jikan.
Live Sonarr factory test not completed: initial direct Python launch
lacked SZ_USER_AGENT and subsequent credential-transfer attempt was
blocked. Did not bypass that restriction. Instead used a loopback
Sonarr HTTP fixture (episode coordinates derived from pinned snapshot,
not independent evidence), real ArrInstanceRepository, real database
session, client_for_instance, database refiner, configured_runtime.
No mocked provider class or worker. Local package staged with official
stage_install_local, dependency validation, activated and registered.
Installed native provider searched and downloaded Hell Mode S2E6:
43054 raw bytes, 373 events, SHA256 identical to preceding test.
Local test script isolated-fixture-install-20261202.py contains no
production credentials. Full release image, live production database
and scheduler not tested.

Automatic selection preflight: same fixture and actual installed
provider using SZProviderPool and core_persistent.download_best_subtitles.
Default fresh-config series minimum 80% = 288/360; candidate had raw
221/360 including HI preference point, no release group; rejected
by minimum score. Explicit test-only minimum 60% = 216/360: same
candidate selected and downloaded (pool-processed SHA256
ccf4e0ad9ae251cdc9da3a61ca4176627c5b7c47b53003bd37f2c40e1c1474aa).
No threshold settings persisted, no production changes. This proves
selection behavior, not a scheduler/Wanted end-to-end pass. Production
minimum score and provider-specific modifier not read. Existing provider
score modifier is a possible explicit operator policy; do not inflate
evidence matches or lower the global minimum without agreement.
CI 46824837203 in progress at last check.


### Provider score modifier and single-item Wanted proof, 2026-12-02

Exact host ebfb0c0e16e2e574d5271e014cb1c2f87b3136cf and installed
ANSI2 0.1.16 a319412fc523eac41cde6b0875433e54ea2170fb. Reused
disposable RC6-based container, fresh SQLite, loopback Sonarr fixture,
pinned crosswalks, no Jikan, no production volumes.
Existing provider_score_modifiers setting, ANSI2 +20 percentage points,
tested in memory only. Global minimum unchanged at 80% (288/360).
Priority waterfall with no modifier: 221/360, no download. With +20:
293/360, actual download; original and scored match sets unchanged,
other provider modifier remained zero. No score weights or fabricated
release matches. This is explicit provider preference, not evidence
of synchronization. It also applies to manual-map ANSI2 candidates.
Not a default change or persisted production setting.

Single-item Wanted test called actual wanted_download_subtitles for
fixture owner and episode 106 (Hell Mode S2E6) using a generated black
test video, real installed provider, normal pool, file writing, and
SQLite history. Initial harness omitted Socket.IO initialization, then
used a memory cache lacking sync(); corrected to initialized local
Socket.IO and application file cache. A subsequent assertion checked
only SRT/ASS, while the actual saved original format was VTT. Final
test exit 0: history action=1, provider=ansi2, score=293, actual file
/tmp/Hell.Mode.S02E06.pl.vtt, 43054 bytes, 373 parsed dialogue events.
Report is limited to single-item Wanted execution, not scheduler
timing, production DB, actual video synchronization or global scan.
All ephemeral media and database removed with the container.
No production config changes. Reproducible local test script
isolated-wanted-20261202.py contains fixture data only.


### RC7 manual-search regression remediation, 2026-12-02

Production diagnostic before changes, actual owner-scoped Sonarr:
Black Clover TVDB331753 S1: type standard, 170/170 agreeing mappings,
MAL34572; S1E92 blocked by type and whole-season limit 100.
TOUGEN ANKI TVDB449843 S2: 12/24 agreeing, E13-24 absent in both
snapshots, MAL63181; E8/E9 blocked by incomplete tail.
Nia Liston TVDB473266 S1: 12/25 agreeing, animap E13-25 absent,
AniBridge still direct same catalogue MAL63382; E8/E9 blocked.
Strict existing mappings remain first. Runtime standard mode admitted
only with verified local crosswalk; legacy Jikan path remains anime-only.
Bounded default season limit raised to 1000. Full agreement still
supported including existing multi-part mappings. Partial agreement
allowed only for a contiguous simple prefix with same AL/MAL catalogue
identity and 1:1 episode numbering, selected episode inside prefix,
unique positive official IDs throughout, absent animap suffix only;
suffix bridge must be same simple identity/number or entirely absent.
No gaps, conflicting IDs, ambiguous placements, or competing tails.
Revalidation repeats policy. 215 resolver tests PASS (12 new cases).
No changed provider, production image or configuration.

Independent read-only live ANSI2 probe using previously identified MAL
coordinates: TOUGEN ANKI S2E8/E9 FOUND (anime 6664, one detail each);
Nia Liston S1E8 FOUND (anime 6640, one detail), E9 no episode link
(page lists E1-E8). Black Clover anime 4320 explicit MAL34572,
no individual E92 link; pack E1-170 detail 64876 exists. Pack
contents and exact member not verified. Native auto-hint path currently
does not support pack fallback; separate ANSI2 work required.
Post-change live owner test not completed: attempted connection
configuration access blocked, no bypass attempted. Probe is not
end-to-end admission or manual UI verification. No files downloaded.


### ANSI2 explicit pack member integration, 2026-12-02

Provider PR #6 candidate 0.1.17 exact HEAD
abde6b91d1d253e550975dbc5cf892441031789f; RC7 host runtime version
allowlist extended to 0.1.16/0.1.17 only. Both supported versions
exercise normal search/download and stale refusal in focused tests.
31 focused hub/scoring tests PASS; previous 215 resolver tests PASS.
Provider suite 402 PASS / 4 SKIP, manifest digest PASS. Pack details
are fallback after valid single-episode details, with explicit interval
and complete unique filename-to-file-link binding. No aggregate ZIP.

Live Black Clover E92 direct provider search selected ANSI64876
file114159 (092_raw.ass); only one file GET, 33109 bytes, 354 Dialogue
lines, SHA256 74f78d30fd51eb036a9346b60839ce3d45976f289be1d215d5f14d4adcf41072.
Isolated test used synthetic Sonarr HTTP metadata derived from pinned
170-coordinate snapshot, real SQLite and installed native provider.
Wanted attempt timed out at 100s, not PASS. Shorter proxy test passed
owner factory, DB refiner/configured runtime, staging/activation,
normal list (one correct file ID), owner binding and download return.
Final cross-request raw byte SHA assertion failed; root cause not
established. Host protocol already checks content_sha256 against
the returned bytes within each worker response before assignment.
Do not claim byte stability across requests, synchronization, or
full Wanted verification. Retest parsed content and exact per-response
integrity, then build candidate RC8 after CI. No production changes,
no media library writes, no Jikan.

### 2026-12-03: asymmetric catalogue coverage and optional AniList supplement

Black Clover TVDB 331753 S2: Sonarr lists 13 official rows; animap has
TVDB episode-ID-backed candidates for 1--12 (AniList 195604, MAL 61967),
but AniBridge v3 generated 2026-11-22 only maps 1--7. The latest inspected
v3 asset has the same digest. The previous all-season policy rejected even
the mutually agreed prefix when AniBridge, rather than animap, ran out.

The local coverage check now accepts an absent suffix in either source.
It still requires unique owner/official TVDB episode IDs, exact agreement
before the first absence, and no conflicts, unsupported ranges, partial
catalogue pairs, holes, duplicated targets, or later reappearance of a
missing source. A missing suffix is allowed only with a single identity
and ordinary one-to-one numbering. The agreed prefix needs no HTTP.

For an episode beyond the jointly covered prefix, a narrowly bounded
supplement can be explicitly enabled with SUBARRX_ANIME_ANILIST_ENABLED=1.
It requires a nonempty jointly agreed prefix, an animap candidate backed
by the exact TVDB episode ID, an entirely absent AniBridge episode pair
(not an ambiguous or unsupported mapping), unique identical AniBridge
season identities, and matching direct public AniList Media id/idMal.
For the requested episode and every preceding episode, the UTC airing
date must match the owning Sonarr row exactly and the airing timestamp
must have passed. Only TV, complete single-page schedules (up to 50
episodes), contiguous unique numbers/dates are accepted. The query goes
only to https://graphql.anilist.co, without authentication, redirect,
bulk prefetch, disk cache, or user information. Bounded in-memory cache
(64 entries, 10 minutes), minimum request interval 3 seconds, HTTP 429
cooldown, bounded response size and request timeouts; no stale-on-error
admission. An unavailable or discrepant schedule fails closed. No Jikan
is required and no network call is made for already verified local paths.

This is supplementary episode-date evidence plus matching catalogue
identity and a locally agreed one-to-one prefix, not independent proof of
MAL episode numbering. The existing provider still checks the exact MAL
identity, selected episode and file; download revalidation repeats the
owner and crosswalk checks. It does not extrapolate beyond animap's
covered range or accept shifted/split numbering through this supplement.
The opt-in is off by default; no production setting was changed here.
API terms: https://docs.anilist.co/guide/terms-of-use

Local validation on the RC8 runtime with only the candidate anime module
overlaid, a disposable SQLite database, exact observed official S2 TVDB
episode IDs/dates and a fixture Sonarr server: episodes 1--7 verified
locally, 8--9 verified against the live AniList schedule (one API request),
10--13 rejected (not yet aired or absent mapping). Native ANSI2 0.1.17
worker search returned 3/2/2/2 candidates for E01/E07/E08/E09, respectively.
The native E09 download passed host-side revalidation but the source
returned HTTP 429; that download and the final built-image/production
tests are not verified. No retry against ANSI2 while rate limited, no
production configuration, database or media writes.


## RATE-001 ? shared ANSI2 request admission scope (candidate)
Host companion to ANSI2 issue #10; SubarrX issue #21. Only exact ANSI2
0.1.19 is newly recognized by the existing host-verified runtime.
Every native worker of that exact provider/version receives the same
host-provisioned private persistent provider_hub/ansi2-runtime directory
through SUBARRX_ANSI2_STATE_DIR, independent of bundle or pool instance.
An unavailable or insecure directory prevents worker construction; no
per-worker fallback. No environment extension for other providers or
legacy versions. Existing worker admission, APIThrottled Retry-After
transport, verified anime owner and selected-file revalidation unchanged.
The provider owns pacing and catalogue cache; host does not duplicate its
rate policy. The directory is local application state, not an immutable
package or media directory. No production state is migrated or changed
by this PR. No new release or installation until separately authorized.

Local focused host tests: 9 passed (new exact-version scope and existing\nowner revalidation); existing worker error/Retry-After suite: 86 passed.\nBoth runs used an isolated Linux test container without network or production\nmounts. Combined native synthetic IPC fixture PASS with final 0.1.19: two distinct workers share one state, 3+1 search requests, fresh file succeeds, Retry-After 900 s reaches host APIThrottled and third worker is denied without HTTP. 12 synthetic HTTP attempts, 2 file attempts, 1 source 429; minimum measured gap 3.006 s, file gap 15.120 s. Official owner evidence mocked; no production mounts or live HTTP. Host focused tests rerun for exact 0.1.19 scope: 9 PASS.\n
Initial 0.1.18 candidate is superseded, not enabled by this host. Its package identity remains immutable. 0.1.19 corrects the actual request start spacing observed during native synthetic IPC; all host boundaries remain unchanged.


### RATE-001 ? B-01 targeted remediation, ANSI2 0.1.20
Only 0.1.20 is newly supported (0.1.18/0.1.19 superseded, never
installed). The proxy maps exact ANSI2 0.1.20 provider-coded PacingBusy
for search, download and download_anime_verified to existing
ProviderBusyError in both gated and ungated paths. State infrastructure
and source transport failures retain generic WorkerError semantics;
429/cooldown retains APIThrottled. No global worker ABI expansion.
No change to the resolver, provider ownership, cache or interval policy.
Native B-01 synthetic HTTP fixture: actual shared mutex held across
four verified/manual search/download operations; all defer, no extra
HTTP and no 429 increment; invalid fixture DB remains infrastructure error.
Full combined native fixture repeated: 3.005s/15.029s minimum gaps, 900s
Retry-After, third worker sends zero HTTP. Host focused tests 132 PASS
(36 new IPC scoped-error cases plus exact version/runtime coverage).
Targeted B-03 base alignment: candidate reviewed against current main
9ef85784b03b770a0a2fc7336112319ad6cca18b; main-only delta is RC2 docs.
No writes to main/develop; no production deployment or real ANSI2 traffic.


### MATCH-001 stage 2: release evidence (candidate only)

ANSI2 0.1.21 is an explicit addition to the existing resolver, shared pacing
and PacingBusy compatibility lists. 0.1.20 remains supported; superseded
0.1.18/0.1.19 and unknown versions remain excluded. Both supported pacing
versions use the same host-owned private state directory.

Only the exact ANSI2 0.1.21 episode candidate receives host-owned
local/source release evidence. Reuse Guessit for filename fields, with a
bounded correction for explicit AV1 technical brackets and the observed
misidentified leading group. Conflicting filename observations are omitted.
This does not overwrite existing refined video properties, change matches
or point weights, or establish timing alignment. Source declarations and
subtitle page revision stay separate from the local video release version.
The new fields are optional, not part of download authorization, and not
yet wired into the UI. No new HTTP calls, identity permissions or media writes.
Provider PR #13 and this host candidate require exact review and integrated
validation before installation.


## MATCH-002 - native declared release-group matching (2026-12-09)

After MATCH-001 B-01 passed and both source repositories merged, reuse the existing host-owned `_ansi2_release_evidence` populated only for ANSI2 0.1.21 episode results. When legacy `release_info` is absent/empty, admit an additional native `release_group` match only if the bounded explicit sync token, the nonconflicting filename-observed group and the native video release group agree case-insensitively. No punctuation aliases or substring matching. Reject bare numbers, CRC32-shaped tokens and recognized technical markers (codec, resolution, source, version, depth, language, etc.). If no corroborating filename group survives or the refined video group is absent/conflicting, leave the candidate neutral. Preserve legacy nonempty release_info and all other providers unchanged.

This is a declared group match, not timing verification. Existing native ComputeScore weights are unchanged (+20 for episode release_group; representative fixture scores 240 vs 220). No new ranking, provider package version, HTTP, identity/download authority, cache or production configuration changes. Synthetic tests exercise ASW, EMBER, AnimeTime, previously unknown token, conflict, exact version scope and technical-token refusal. Real coverage of newly admitted groups and timing compatibility is not established by these fixtures; evaluate separately before a release. No publication or installation in scope.


## MATCH-003 - native Sonarr release-group evidence

Renamed local video files can lack the original release name. Use the existing
Sonarr episode-file payload's releaseGroup field, persisted as a nullable
release_group on the native episode row during the existing sync. Do not
fabricate sceneName or access the original download path. A bounded live
GET-only probe of the current Sonarr 5 API showed originalFilePath absent,
while releaseGroup was available for some records with missing sceneName.

For the existing exact ANSI2 0.1.21 episode scope, the host may use this
stored local declaration when the native filename group is absent and all
available eligible observations agree. Ambiguous path ownership, conflicting
file identities or groups, and technical labels remain neutral. Existing
native scene parsing is retained; narrowly bounded corrections use Guessit
expected_group derived from an explicit local bracketed token, never the
subtitle source declaration. No global video group mutation, new scorer,
weight, provider HTTP call, or download authority. Matching group names do
not independently establish release identity or subtitle timing. Migration
and resync require separate production deployment authority.

The B-01/B-02 review closure requires a caller-supplied Sonarr owner for
stored group evidence, the existing owner-specific path mapping, and an
owner-scoped episode/parent lookup. A legacy lookup without owner may still
supply its existing metadata but cannot supply the new group evidence.
The default episode sync resolves the enabled default before all row reads
and writes; a pre-backfill unowned bulk path does not persist the group.

The default-source episode sync cannot infer a secondary instance from an
upstream series ID. A nondefault prefetched payload must carry its explicit
source owner, as the instance-aware orchestrators already do. A nonempty
payload without a scoped parent, where only a different instance owns that
series ID, is skipped rather than creating an incorrectly attributed row.

An explicitly scoped source can still synchronize an episode before its own
parent series is present. That row retains the explicit owner, never the
other instance's parent, and new stored release-group evidence stays null
until a scoped parent is confirmed on a later sync. The skip rule above
applies to implicit default-source syncs, not explicitly scoped calls.
