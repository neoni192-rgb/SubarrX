# SubarrX

[![CI](https://github.com/neoni192-rgb/SubarrX/actions/workflows/ci.yml/badge.svg)](https://github.com/neoni192-rgb/SubarrX/actions/workflows/ci.yml)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue)](LICENSE)
[![Status: development](https://img.shields.io/badge/status-release%20candidate-orange)](https://github.com/neoni192-rgb/SubarrX/pulls)

**Self-hosted subtitle management, with a focus on performance, reliability and large media libraries.**

SubarrX is an independent fork of [Bazarr+](https://github.com/LavX/bazarr), which builds on [Bazarr](https://github.com/morpheus65535/bazarr). It retains the existing subtitle-management features while improving library indexing, search reliability, resource usage and support for large media collections.

[Source code](https://github.com/neoni192-rgb/SubarrX) | [Issues](https://github.com/neoni192-rgb/SubarrX/issues) | [Pull requests](https://github.com/neoni192-rgb/SubarrX/pulls) | [Development branch](https://github.com/neoni192-rgb/SubarrX/tree/develop)

## Project status

SubarrX is in active development. The stable source branch is `main`; the next release is integrated in `develop`. The current development line is **1.0.0 release candidates**, based on Bazarr+ 2.7.2.

- RC3: consolidated foundation, verified Quick Scan and scan stability.
- RC4: scheduler and queue profiling, provider error handling, Radarr path conflict handling, and fewer redundant missing-subtitle database writes. See [PR #9](https://github.com/neoni192-rgb/SubarrX/pull/9).
- RC5: unified application naming and package identity, retaining the RC4 performance and reliability improvements.

Release candidates are built locally. **There is not yet a published SubarrX container image or a supported public installer.** Upstream Bazarr+ images, releases and installers are separate products. Do not use them expecting SubarrX-specific changes.

## Features

| Area | Capability |
| --- | --- |
| Library automation | Sonarr and Radarr integration, multi-instance libraries, scheduled subtitle searches and language profiles |
| Standalone search | Discover search, preview and subtitle downloads without a connected library |
| Subtitle processing | SRT and ASS workflows, synchronization, embedded track detection, translation, bilingual and trilingual composition |
| Media servers | Refresh support for Emby, Jellyfin, Plex and Silo |
| Providers | Provider Hub plugins, provider scoring and configurable search behavior |
| Storage | SQLite and PostgreSQL support |

These capabilities build on the Bazarr+ foundation. See the project documentation below for SubarrX release and setup instructions.

## What SubarrX adds

- Instance-scoped episode path indexing to reduce unnecessary database work.
- Opt-in Quick Scan for verified local media metadata cache reuse. Deep Scan remains available for full re-analysis.
- Scan stability improvements that preserve existing subtitle information when a scan cannot finish safely.
- RC4 scheduler and queue timing, provider cooldown log deduplication, and candidate rejection without unnecessary provider-wide throttling.
- RC4 handling of ambiguous Radarr file paths and conditional updates of unchanged missing-subtitle state.

Performance improvements are validated with regression tests and benchmarks. No production speedup is claimed without comparable measurements.

## Getting started

### Build a local release candidate

Follow the [local release build instructions](release/README.md) from the reviewed candidate's source tree (RC5 is integrated in develop). The release tool uses a reviewed source commit, its verified CI frontend artifact and a pinned Bazarr+ runtime. It does not publish an image.

### Docker Compose Setup

After building the corresponding local candidate, create a Compose file based on the example below. The service key `bazarr` is retained for compatibility with existing setups. Change the image tag to match your local build and adjust all host paths, user IDs and timezone before starting.

```yaml
services:
  bazarr:
    image: subarrx:1.0.0-rc.5
    pull_policy: never
    restart: unless-stopped
    ports:
      - "127.0.0.1:6767:6767"
    environment:
      - PUID=1000
      - PGID=1000
      - TZ=UTC
    volumes:
      - ./config:/config
      - /path/to/movies:/movies
      - /path/to/tv:/tv
      - /path/to/anime:/anime
    read_only: true
    tmpfs:
      - /tmp:size=512m
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    cap_add:
      - CHOWN
      - SETUID
      - SETGID
```

```bash
docker compose up -d --pull never
```

Open http://localhost:6767 on the host. Configure library connections, path mappings, profiles and subtitle providers in the web interface. Keep the port binding aligned with the configured application port.

The root Compose template also uses a local SubarrX image. The inherited marketplace packages, installer and website are upstream reference material, not SubarrX release artifacts. Use the local build instructions above instead.

### Existing Bazarr or Bazarr+ installations

SubarrX is currently available as a local release candidate. Migration compatibility depends on the source version and database schema; a direct upgrade from every Bazarr or Bazarr+ release is not guaranteed.

1. Build the matching SubarrX candidate using the [local release instructions](release/README.md).
2. Stop the existing subtitle-management container. Back up its complete configuration, database (including any separately mounted database volume or external PostgreSQL database), and Compose file. Verify the backup and retain the previous image.
3. Change only the image reference to the reviewed local SubarrX tag. Keep the existing configuration and media mounts, and start the service using `docker compose up -d --no-deps --pull never <service>` with your actual Compose service name.
4. Verify startup, the displayed package version, database integrity, library counts, integrations and provider settings before resuming normal operation.
5. If verification fails, stop SubarrX and restore the previous Compose configuration and image. Restore the matching pre-upgrade data backup if the database or configuration has changed incompatibly. Do not assume database downgrades are safe.

No public SubarrX installer or universal migration guarantee is available yet.

## Development

| Branch | Purpose |
| --- | --- |
| `main` | Stable, verified SubarrX source and project documentation |
| `develop` | Integration branch for the next release |
| `feature/*` | Focused changes submitted to develop via pull request |
| `master` | Preserved Bazarr+ baseline, not the SubarrX release branch |

Clone the SubarrX repository:

```bash
git clone https://github.com/neoni192-rgb/SubarrX.git
cd SubarrX
git switch develop
```

Use Python and Node versions supported by the project. Run relevant regression tests and CI before merging. Existing historical feature branches remain available for provenance. Do not publish using inherited upstream release workflows.

## Roadmap

1. Measure and improve indexing, synchronization, database operations and provider searches.
2. Reduce unnecessary CPU, memory and disk activity without compromising subtitle correctness.
3. Improve the responsiveness and usability of the interface.
4. Establish a dedicated SubarrX release and distribution process.

## Documentation

- [Performance plan](docs/neoni-performance-plan.md)
- [Quick Scan design and benchmarks](scripts/benchmarks/QUICK-SCAN.md)
- [Scan stability and remediation](docs/quick-scan-remediation.md)
- [Local release builds](release/README.md)
- [Source notices](NOTICES.md)

For inherited features and historical releases, see [Bazarr+](https://github.com/LavX/bazarr/tree/76528c2fb9173442c827405b351f6baaecb37578) and the [original Bazarr wiki](https://wiki.bazarr.media). Those resources describe upstream software, not the SubarrX release roadmap.

## Credits and license

SubarrX is maintained by [neoni192-rgb](https://github.com/neoni192-rgb). It is based on Bazarr+ by LavX, originally forked from Bazarr by morpheus65535 and its contributors. The upstream copyright notices, source history and license remain intact.

Licensed under the [GNU General Public License v3.0](LICENSE). See [NOTICES.md](NOTICES.md) for additional notices and third-party information.

SubarrX is not an official release of Bazarr or Bazarr+.
