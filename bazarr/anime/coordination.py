"""Read-only evidence coordination. No result authorizes subtitle downloads."""
from dataclasses import dataclass

from .anibridge import AniBridgeEpisodeIndex, BridgeResolution
from .corroboration import OfficialEpisode, MalEpisodeList, compare_mal_episode
from .resolver import AnimeEpisodeIndex, CatalogueResolution


@dataclass(frozen=True, slots=True)
class CoordinatedEvidence:
    status: str
    reason: str
    animap: CatalogueResolution
    bridge: BridgeResolution
    mal_status: str = "NOT_CHECKED"
    mal_reason: str = "not_checked"


def coordinate(index: AnimeEpisodeIndex, bridge: AniBridgeEpisodeIndex,
               official: OfficialEpisode,
               evidence: MalEpisodeList | None = None) -> CoordinatedEvidence:
    """Compare pinned snapshots for one caller-verified Sonarr episode.

    MAL title/date evidence checks only the explicit MAL coordinate.
    Crosswalk agreement is not independent proof of AniList numbering.
    No alternative-only, conflicting or incomplete mapping is promoted.
    """
    base = index.catalogue_candidate(official.series_id, official.season,
                                     official.episode, tvdb_episode_id=official.episode_id)
    other = bridge.resolve(official.series_id, official.season, official.episode)

    def result(status, reason, mal_status="NOT_CHECKED", mal_reason="not_checked"):
        return CoordinatedEvidence(status, reason, base, other, mal_status, mal_reason)

    if base.status not in ("MAPPED", "CANDIDATE") or base.catalogue is None:
        return result("UNRESOLVED", "animap_" + base.status.lower())
    if other.status != "CANDIDATE":
        return result("UNRESOLVED", "anibridge_" + other.status.lower())
    al, mal = other.anilist.episode, other.mal.episode
    if al is None or mal is None:
        return result("UNRESOLVED", "incomplete_bridge_pair")
    if base.catalogue.mal_ids != (mal.catalogue_id,):
        return result("CONFLICT", "mal_catalogue_identity_disagreement")
    if (base.catalogue.anilist_id != al.catalogue_id
            or base.catalogue.anilist_episode != al.episode):
        # Shared MAL identity allows diagnostic evidence at the explicit MAL
        # coordinate, but never resolves the competing AniList claims.
        if evidence is not None:
            status, reason = compare_mal_episode(official, evidence, mal.catalogue_id, mal.episode)
            return result("CONFLICT", "anilist_crosswalk_disagreement", status, reason)
        return result("CONFLICT", "anilist_crosswalk_disagreement")
    if evidence is None:
        return result("UNVERIFIED", "missing_mal_episode_evidence")
    status, reason = compare_mal_episode(official, evidence, mal.catalogue_id, mal.episode)
    if status != "CORROBORATED":
        return result("UNRESOLVED", "mal_evidence_not_corroborated", status, reason)
    if al.episode != mal.episode:
        return result("SEPARATE_NUMBERING", "mal_coordinate_corroborated_anilist_not_verified",
                      status, reason)
    return result("CONSISTENT_EVIDENCE", "shared_coordinate_not_download_authorization",
                  status, reason)
