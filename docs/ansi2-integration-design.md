# SubarrX / ANSI2 integration - design gate

Status: PROPOSED, refreshed against RC6 on 2026-12-01. Documentation only; no runtime enablement or deployment.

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

Keep ANSI2 in its own repository and preserve isolated workers. Prefer a separate SubarrX-owned catalog source over embedding scraper code or replacing LavX's official source. Use existing video fields and cache infrastructure first. A shared strict anime resolver may later live in SubarrX, but legacy refiners must remain compatible and their hints cannot be silently promoted into verified identities.

Pipeline: Sonarr official series/episode identity -> strict animap placement -> candidate ANSI2 anime page -> explicit external catalog identity and entry-part alignment -> ANSI2 detail/episode and parent checks -> candidate with immutable identity binding -> revalidation before selected file download.

A matching AniList ID does not imply the same AniDB episode number: animap entries may contain ranged parts or combined episodes. A generic external hyperlink on a page is not necessarily a link for the current anime (recommendations, navigation, related titles). Verify actual page structure and attribution before accepting any link. Default, conflicting, missing, multi-target, unsupported or stale evidence must block automatic download. Do not conflate absent subtitles with network failure.

## Work sequence and acceptance

- I01 (ANSI2 PR #4): review P2.2 on exact HEAD; run current full tests; verify actual page fixtures (redacted, no signed URLs); test attributed external links, AniList part offsets, conflicting/combined placements and canonical row digest binding. Pin and verify upstream animap release provenance. Measure real coverage on representative regular, split-cour, offset and ambiguous anime.
- I02 (SubarrX): design a shared indexed metadata source with bounded refresh, versioned cache, atomic replacement and stale/failure handling. Cache by dataset identity and exact official episode, not normalized title. No additional network call per episode for a warm index. Start with shadow/read-only output; isolate changes from existing refiners.
- I03 (ANSI2): package the independently tested provider using the compatible catalog SDK and immutable release references; validate manifest, bundle and worker protocol; keep explicit mappings as an opt-in fallback only when their existing identity checks pass.
- I04 (SubarrX): validate the pinned package with the existing local worker test path. Test normal Polish, multiple versions/groups, missing/ambiguous episodes, source outage, revalidation and warm/cold scan cost using existing local tests and read-only production library observations. Do not construct additional test infrastructure or write to the production media library during validation.
- I05: only after evidence and owner acceptance, enable controlled runtime integration with rollback to previous provider/config/image.

No production changes in this PR. No change to official catalog trust, existing provider activation, scheduler, protocol, database or dependencies. No claim of an end-to-end implementation or completed testing.
