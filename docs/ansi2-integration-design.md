# SubarrX / ANSI2 integration — design gate

Status: PROPOSED, documentation only. No runtime enablement or deployment.

## Reviewed baselines

- SubarrX: 76528c2fb9173442c827405b351f6baaecb37578 (master and neoni/development at review).
- ANSI2-Bazarr-Provider PR #4: 098cef7dcaffcb7bb95a074a3af8bf5b1eab8359 (open; prototype only).
- Upstream reference: https://github.com/LavX/bazarr-provider-catalog/blob/main/docs/writing-a-scraper-provider.md

## Existing seams and findings

1. `bazarr/provider_hub/protocol.py::video_to_payload` already exports series_tvdb_id, tvdb_id, season, episode, absolute_episode, anilist_id and the series_anidb_* fields. No new generic worker protocol is required for the first integration experiment. These fields are hints, not proof.
2. `bazarr/subtitles/refiners/anidb.py` uses Anime-Lists XML, offset selection and optional AniDB API. Its provider activation is a fixed set not including ANSI2. Default offsets and ambiguous matches must not authorize ANSI2 downloads.
3. `bazarr/subtitles/refiners/anilist.py` uses Fribb's mapping index with first-entry-wins semantics; it is not an ambiguity-aware identity resolver. Its activation set also excludes ANSI2. Preserve behavior for existing providers.
4. `bazarr/provider_hub/registry.py` sends video context on search and opaque provider_payload on download. Automatic mapping therefore needs a bound, revalidated identity at download time; the search result cannot self-authorize.
5. `bazarr/provider_hub/service.py::add_catalog_source` supports GitHub catalog sources; a custom source is not automatically trusted even when trusted=True is supplied. Do not weaken this security boundary or impersonate the official upstream catalog.

## Decision

Keep ANSI2 in its own repository and preserve isolated workers. Prefer a separate SubarrX-owned catalog source over embedding scraper code or replacing LavX's official source. Use existing video fields and cache infrastructure first. A shared strict anime resolver may later live in SubarrX, but legacy refiners must remain compatible and their hints cannot be silently promoted into verified identities.

Pipeline: Sonarr official series/episode identity -> strict animap placement -> candidate ANSI2 anime page -> explicit external catalog identity and entry-part alignment -> ANSI2 detail/episode and parent checks -> candidate with immutable identity binding -> revalidation before selected file download.

A matching AniList ID does not imply the same AniDB episode number: animap entries may contain ranged parts or combined episodes. A generic external hyperlink on a page is not necessarily a link for the current anime (recommendations, navigation, related titles). Verify actual page structure and attribution before accepting any link. Default, conflicting, missing, multi-target, unsupported or stale evidence must block automatic download. Do not conflate absent subtitles with network failure.

## Work sequence and acceptance

- I01 (ANSI2 PR #4): review P2.2 on exact HEAD; run current full tests; verify actual page fixtures (redacted, no signed URLs); test attributed external links, AniList part offsets, conflicting/combined placements and canonical row digest binding. Pin and verify upstream animap release provenance. Measure real coverage on representative regular, split-cour, offset and ambiguous anime.
- I02 (SubarrX): design a shared indexed metadata source with bounded refresh, versioned cache, atomic replacement and stale/failure handling. Cache by dataset identity and exact official episode, not normalized title. No additional network call per episode for a warm index. Start with shadow/read-only output; isolate changes from existing refiners.
- I03 (ANSI2): package the independently tested provider using the compatible catalog SDK and immutable release references; validate manifest, bundle and worker protocol; keep explicit mappings as an opt-in fallback only when their existing identity checks pass.
- I04 (SubarrX): install the pinned package from the separate catalog in an isolated instance. Test normal Polish, multiple versions/groups, missing/ambiguous episodes, source outage, revalidation and warm/cold scan cost. Confirm no writes to the production media library and no effects on other providers.
- I05: only after evidence and owner acceptance, enable controlled runtime integration with rollback to previous provider/config/image.

No production changes in this PR. No change to official catalog trust, existing provider activation, scheduler, protocol, database or dependencies. No claim of an end-to-end implementation or completed testing.
