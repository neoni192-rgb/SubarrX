# SubarrX

SubarrX is a performance-focused fork of Bazarr and Bazarr+ (LavX/bazarr).
The working name and identity are intentionally separate from the upstream
project. Upstream authorship, copyright notices, GPL-3.0 license, source
history and attribution remain intact.

## Branches and release policy

- `master` remains the upstream mirror.
- `neoni/baseline-2.7.2` remains the pristine upstream release commit.
- `neoni/development` is the integration branch, starting at that release.
- Existing BZP-PERF work IDs and stacked PR history remain unchanged.
- First SubarrX release target: 1.0.0, subject to review. The underlying
  upstream compatibility version is 2.7.2.
- Planned image: `ghcr.io/neoni192-rgb/subarrx`. Do not enable publishing
  through inherited upstream workflows or create upstream version tags.
- Before release, review the update source and disable in-app self-update
  for container deployments. A fork must not accidentally install an
  upstream release over itself.

## Branding boundary

The first branding revision changes the default instance name, tab title,
PWA name and selected startup/accessibility labels. Explicitly configured
instance names are preserved (including older Bazarr+ names). Existing
API routes, DB schema, provider contracts, configuration keys and upstream
artwork stay unchanged. The initial logo replacement and remaining product
strings are separate work.

## Production migration gates

Use a single production service on its existing port, preserving its
configuration, provider installation, database volume and media mappings.
The old image is retained for rollback but must not run against the same
database simultaneously. DEV is on-demand only.

Before cutover: review all stacked PRs, compare baseline CI failures,
verify frontend and cache regressions, build a traceable image, validate
a consistent database snapshot in isolation, preserve the secret store
and config in a private backup, and record a tested rollback path. Stop
the production service for the final consistent backup and deployment
only after these gates and owner approval. Never upload backups or
production credentials to GitHub.

A successful isolated migration is not permission to deploy. No production
cutover has been performed by this branding revision.


## Optional MAL metadata routing

Anime Resolver remains opt-in and does not fetch MAL data at startup.
The optional host-side `SUBARRX_ANIME_MAL_MODE` selects the backend:

| Mode | Endpoint order |
| --- | --- |
| `AUTO` | Tenrai, then configured Jikan |
| `TENRAI_ONLY` | Tenrai only |
| `LOCAL_FIRST` | Configured Jikan, then Tenrai |
| `LOCAL_JIKAN_ONLY` | Configured Jikan only |

`AUTO`, `LOCAL_FIRST` and `LOCAL_JIKAN_ONLY` require
`SUBARRX_ANIME_JIKAN_URL`, for example
`http://host.docker.internal:8080/v4` (when reachable from the host container).
Do not use the former public Jikan address as the local endpoint.
The Tenrai public API root is `https://api.tenrai.org/v1`.

Without a mode, an existing local URL retains its single-endpoint behavior;
the old public Jikan HTTPS URL is migrated to Tenrai. With neither setting,
MAL reads remain disabled. Set `AUTO` explicitly when adopting the combined
configuration. No API key is required for public Tenrai requests.

Fallback restarts the entire episode list or season metadata read after a
transport failure, 404, 408, 429 or 5xx. No cross-endpoint page mixing,
redirects, stale-cache promotion or fallback on malformed evidence and
identity mismatch. A complete empty episode list is valid evidence, not an
availability error. Cache namespaces are endpoint-specific. 429 responses
suppress further requests to that endpoint until Retry-After (or a default
60-second cooldown for invalid or missing headers). Each Tenrai client spaces
requests by at least 1.5 seconds; public quota is shared by IP across all
applications and processes, not guaranteed by this per-client spacing.
The fallback uses the original 45-second episode / 15-second season budget
rather than adding an independent retry budget. Network/library timeout and
lock scheduling can still affect wall-clock completion. No deployment or
production environment mutation is part of this source change.
