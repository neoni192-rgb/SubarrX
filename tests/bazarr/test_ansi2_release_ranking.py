"""RANK-001: advisory ordering must never change existing score gates."""
import pytest

from subzero.language import Language

import app.database  # noqa: F401
from provider_hub.protocol import candidate_from_worker
from subliminal_patch.core import Episode, _rank_ansi2_release_ties


def candidate(name, declared=None, *, provider="ansi2", language="pol",
              local="ASW", evidence=True, score=220, secondary=220, identity=True):
    subtitle = candidate_from_worker(provider, {
        "id": name, "provider_payload": {"provider": provider},
        "language": {"alpha3": language},
        "matches": ["series", "season", "episode"],
    })
    if evidence:
        subtitle._ansi2_release_evidence = {
            "local": {"release_group": local},
            "source": {"declared_sync_group": declared},
        }
    matches = {"series", "season", "episode"} if identity else {"episode"}
    return subtitle, score, secondary, set(matches), set(matches)


def video(group=None):
    item = Episode("Example - 05.mkv", "Example", 1, 5)
    item.release_group = group
    return item


def test_rank_group_agreement_missing_mismatch_stable():
    wrong = candidate("wrong", "Judas")
    unknown = candidate("unknown")
    first = candidate("first", "asw")
    second = candidate("second", "ASW")
    rows = [wrong, unknown, first, second]
    assert _rank_ansi2_release_ties(rows, video()) == [first, second, unknown, wrong]
    assert rows == [wrong, unknown, first, second]


@pytest.mark.parametrize("barrier", [
    {"provider": "other"}, {"language": "eng"}, {"score": 221},
    {"secondary": 221}, {"identity": False}, {"evidence": False},
])
def test_rank_never_crosses_boundary(barrier):
    rows = [candidate("wrong", "Judas"), candidate("barrier", **barrier),
            candidate("right", "ASW")]
    assert _rank_ansi2_release_ties(rows, video()) == rows


def test_conflicting_refined_group_and_missing_evidence_are_neutral():
    rows = [candidate("wrong", "Judas"), candidate("right", "ASW")]
    assert _rank_ansi2_release_ties(rows, video("Different")) == rows
    rows = [candidate("unknown", "Judas", local=None),
            candidate("invalid", "ASW [other]")]
    assert _rank_ansi2_release_ties(rows, video()) == rows


def test_movie_unchanged():
    from subliminal.video import Movie
    rows = [candidate("wrong", "Judas"), candidate("right", "ASW")]
    assert _rank_ansi2_release_ties(rows, Movie("Example.mkv", "Example")) == rows


def test_existing_scoring_path_preserves_scores_and_prefers_declared_group():
    from subliminal_patch.core import SZProviderPool

    wrong = candidate("wrong", "Judas")[0]
    right = candidate("right", "ASW")[0]
    result = SZProviderPool._score_subtitles(
        [wrong, right], video(), [Language("pol")], "don't prefer")
    assert [row[0] for row in result] == [right, wrong]
    assert result[0][1:3] == result[1][1:3]
