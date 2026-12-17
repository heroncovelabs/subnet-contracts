import dataclasses
import math

import pytest

from subnet_contracts.accessibility_index import (
    DIMENSIONS,
    METHODOLOGY_VERSION,
    TIMELINESS_THRESHOLD_DAYS,
    AccessibilityProfile,
    DimensionScore,
    compute_accessibility_profile,
)


def _obs(**overrides):
    base = {
        "verified": True,
        "observed_at": "2026-03-01T00:00:00Z",
        "evidence_url": "https://records.example.gov/r/1",
        "machine_readable": True,
        "publication_lag_days": 3,
        "change_history": "source_provided",
        "structured_export": True,
        "complete": True,
    }
    base.update(overrides)
    return base


def _profile(observations):
    return compute_accessibility_profile("us-ca-sf", "municipality", observations)


def test_happy_path_scores_all_five_dimensions():
    observations = [
        _obs(),
        _obs(
            observed_at="2026-03-10T12:00:00+00:00",
            evidence_url="https://records.example.gov/r/2",
            machine_readable=False,
            publication_lag_days=TIMELINESS_THRESHOLD_DAYS + 1,
            change_history="crawler_reconstructed",
            structured_export=False,
            complete=False,
        ),
    ]
    profile = _profile(observations)

    assert isinstance(profile, AccessibilityProfile)
    assert profile.jurisdiction_id == "us-ca-sf"
    assert profile.jurisdiction_kind == "municipality"
    assert [d.name for d in profile.dimensions] == list(DIMENSIONS)
    for score in profile.dimensions:
        assert isinstance(score, DimensionScore)
        assert (score.numerator, score.denominator, score.ratio) == (1, 2, 0.5)
        assert score.status == "measured"
        assert score.window_start == "2026-03-01T00:00:00+00:00"
        assert score.window_end == "2026-03-10T12:00:00+00:00"
        assert score.evidence_urls == (
            "https://records.example.gov/r/1",
            "https://records.example.gov/r/2",
        )
        assert score.methodology_version == METHODOLOGY_VERSION


def test_change_history_distinguishes_source_provided_from_reconstructed():
    observations = [
        _obs(change_history="source_provided"),
        _obs(change_history="crawler_reconstructed"),
        _obs(change_history="crawler_reconstructed"),
        _obs(change_history="none"),
    ]
    profile = _profile(observations)
    score = profile.dimension("change_history")
    assert (score.numerator, score.denominator) == (1, 4)
    assert score.ratio == 0.25
    assert profile.change_history_source_provided == 1
    assert profile.change_history_crawler_reconstructed == 2


def test_empty_observations_are_unknown_not_zero():
    profile = _profile([])
    for score in profile.dimensions:
        assert score.status == "unknown"
        assert score.ratio is None
        assert score.ratio != 0.0
        assert score.denominator == 0
        assert score.window_start is None and score.window_end is None
        assert score.evidence_urls == ()
    assert profile.change_history_source_provided == 0
    assert profile.change_history_crawler_reconstructed == 0


@pytest.mark.parametrize("verified", [False, None, "true", 1])
def test_unverified_observations_are_excluded(verified):
    profile = _profile([_obs(verified=verified)])
    assert all(d.status == "unknown" and d.ratio is None for d in profile.dimensions)
    assert profile.change_history_source_provided == 0


def test_missing_verified_flag_is_unverified():
    obs = _obs()
    del obs["verified"]
    profile = _profile([obs])
    assert all(d.status == "unknown" for d in profile.dimensions)


def test_all_negative_known_values_score_zero_measured():
    profile = _profile([_obs(machine_readable=False)])
    score = profile.dimension("machine_readability")
    assert score.status == "measured"
    assert score.ratio == 0.0
    assert (score.numerator, score.denominator) == (0, 1)


def test_unknown_dimension_does_not_affect_others():
    obs = _obs()
    del obs["complete"]
    profile = _profile([obs])
    assert profile.dimension("completeness").status == "unknown"
    assert profile.dimension("completeness").ratio is None
    assert profile.dimension("machine_readability").ratio == 1.0


@pytest.mark.parametrize(
    "field,value",
    [
        ("machine_readable", "yes"),
        ("machine_readable", 1),
        ("structured_export", None),
        ("complete", 0),
        ("publication_lag_days", -1),
        ("publication_lag_days", math.nan),
        ("publication_lag_days", math.inf),
        ("publication_lag_days", "3"),
        ("publication_lag_days", True),
        ("change_history", "SOURCE_PROVIDED"),
        ("change_history", ["source_provided"]),
    ],
)
def test_malformed_values_are_unknown(field, value):
    dimension = {
        "machine_readable": "machine_readability",
        "structured_export": "structured_exports",
        "complete": "completeness",
        "publication_lag_days": "timeliness",
        "change_history": "change_history",
    }[field]
    score = _profile([_obs(**{field: value})]).dimension(dimension)
    assert score.status == "unknown"
    assert score.ratio is None


def test_timeliness_boundary_is_inclusive():
    profile = _profile([
        _obs(publication_lag_days=0),
        _obs(publication_lag_days=TIMELINESS_THRESHOLD_DAYS),
        _obs(publication_lag_days=TIMELINESS_THRESHOLD_DAYS + 0.5),
    ])
    score = profile.dimension("timeliness")
    assert (score.numerator, score.denominator) == (2, 3)


def test_window_ignores_malformed_timestamps_and_normalizes_to_utc():
    profile = _profile([
        _obs(observed_at="not-a-date"),
        _obs(observed_at=12345),
        _obs(observed_at="2026-01-01T05:00:00+05:00"),
        _obs(observed_at="2026-01-02T00:00:00"),
    ])
    score = profile.dimension("machine_readability")
    assert score.denominator == 4
    assert score.window_start == "2026-01-01T00:00:00+00:00"
    assert score.window_end == "2026-01-02T00:00:00+00:00"


def test_measured_without_timestamps_has_no_window():
    obs = _obs()
    del obs["observed_at"]
    score = _profile([obs]).dimension("completeness")
    assert score.status == "measured"
    assert score.window_start is None and score.window_end is None


def test_evidence_urls_strip_secrets_and_reject_non_http():
    profile = _profile([
        _obs(evidence_url="https://user:hunter2@records.example.gov/r/1?token=abc#frag"),
        _obs(evidence_url="HTTP://records.example.gov:8080/r/2?api_key=xyz"),
        _obs(evidence_url="file:///etc/passwd"),
        _obs(evidence_url="javascript:alert(1)"),
        _obs(evidence_url="https://[::1"),
        _obs(evidence_url=None),
    ])
    urls = profile.dimension("machine_readability").evidence_urls
    assert urls == (
        "http://records.example.gov:8080/r/2",
        "https://records.example.gov/r/1",
    )
    joined = " ".join(urls)
    for secret in ("hunter2", "user", "token", "abc", "api_key", "xyz", "frag"):
        assert secret not in joined


def test_evidence_urls_only_from_contributing_observations():
    profile = _profile([
        _obs(evidence_url="https://a.example.gov/1"),
        _obs(evidence_url="https://b.example.gov/2", complete="maybe"),
        _obs(evidence_url="https://c.example.gov/3", verified=False),
    ])
    assert profile.dimension("completeness").evidence_urls == ("https://a.example.gov/1",)
    assert profile.dimension("machine_readability").evidence_urls == (
        "https://a.example.gov/1",
        "https://b.example.gov/2",
    )


def test_output_is_deterministic_regardless_of_order():
    observations = [
        _obs(evidence_url=f"https://records.example.gov/r/{i}",
             observed_at=f"2026-02-{i + 1:02d}T00:00:00Z",
             machine_readable=i % 2 == 0)
        for i in range(5)
    ]
    first = _profile(observations)
    second = _profile(list(reversed(observations)))
    third = _profile(iter(observations))
    assert first == second == third


def test_accepts_generator_and_trims_jurisdiction_id():
    profile = compute_accessibility_profile("  us-ny  ", "state", (o for o in [_obs()]))
    assert profile.jurisdiction_id == "us-ny"
    assert profile.dimension("timeliness").ratio == 1.0


def test_scores_are_immutable():
    score = _profile([_obs()]).dimension("timeliness")
    with pytest.raises(dataclasses.FrozenInstanceError):
        score.ratio = 0.0


def test_unknown_dimension_name_raises_key_error():
    with pytest.raises(KeyError):
        _profile([]).dimension("leader_approval")


@pytest.mark.parametrize("jurisdiction_id", ["", "   ", None, 42])
def test_invalid_jurisdiction_id_raises(jurisdiction_id):
    with pytest.raises(ValueError):
        compute_accessibility_profile(jurisdiction_id, "county", [])


@pytest.mark.parametrize("kind", ["mayor", "person", "", None, "County"])
def test_invalid_jurisdiction_kind_raises(kind):
    with pytest.raises(ValueError):
        compute_accessibility_profile("us-tx", kind, [])


@pytest.mark.parametrize("observations", [None, "abc", b"abc", {"verified": True}])
def test_non_iterable_observations_raise(observations):
    with pytest.raises(TypeError):
        compute_accessibility_profile("us-tx", "state", observations)


def test_non_mapping_observation_raises_without_echoing_value():
    with pytest.raises(TypeError) as excinfo:
        compute_accessibility_profile("us-tx", "state", [_obs(), "secret-token-123"])
    assert "secret-token-123" not in str(excinfo.value)
    assert "index 1" in str(excinfo.value)
