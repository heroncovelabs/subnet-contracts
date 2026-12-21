"""Deterministic tests for the neighbor-subnet connector health matrix."""

import copy

import pytest

from subnet_contracts.subnet_connector_health_matrix import (
    DEFAULT_WEIGHTS,
    HealthMatrix,
    build_health_matrix,
    render_health_markdown,
)


def make_connector(**overrides):
    record = {
        "subnet": "sn-12",
        "repo": "public repo",
        "license": "MIT",
        "fixtures_expected": 10,
        "fixtures_present": 10,
        "verifications_run": 20,
        "verifications_passed": 20,
        "demo_checks": {"docs": True, "script": True, "recording": True},
    }
    record.update(overrides)
    return record


def test_fully_healthy_connector_is_ready():
    matrix = build_health_matrix([make_connector()])
    (row,) = matrix.rows
    assert row.fixture_coverage == 1.0
    assert row.verification_pass_rate == 1.0
    assert row.demo_readiness == 1.0
    assert row.score == 1.0
    assert row.status == "ready"
    assert row.blockers == ()


def test_partial_connector_scores_weighted_mean_and_is_degraded():
    record = make_connector(
        fixtures_present=8,
        verifications_passed=19,
        demo_checks={"docs": True, "script": True, "recording": False},
    )
    (row,) = build_health_matrix([record]).rows
    assert row.fixture_coverage == 0.8
    assert row.verification_pass_rate == 0.95
    assert row.demo_readiness == 0.6667
    assert row.score == 0.8333
    assert row.status == "degraded"


def test_low_score_without_blockers_is_blocked():
    record = make_connector(fixtures_present=2, verifications_passed=5)
    (row,) = build_health_matrix([record]).rows
    assert row.score == pytest.approx(0.38)
    assert row.status == "blocked"
    assert row.blockers == ()


def test_zero_denominators_score_zero_and_add_sorted_blockers():
    record = make_connector(
        license="Apache-2.0",
        fixtures_expected=0,
        fixtures_present=0,
        verifications_run=0,
        verifications_passed=0,
        demo_checks={},
    )
    (row,) = build_health_matrix([record]).rows
    assert row.score == 0.0
    assert row.status == "blocked"
    assert row.blockers == (
        "license is 'Apache-2.0', expected 'MIT'",
        "no demo checks declared",
        "no fixtures declared",
        "no verification runs recorded",
    )


def test_non_mit_license_blocks_otherwise_perfect_connector():
    (row,) = build_health_matrix([make_connector(license="GPL-3.0")]).rows
    assert row.score == 1.0
    assert row.status == "blocked"


def test_rows_sorted_and_aggregates_counted():
    connectors = [
        make_connector(subnet="sn-40", repo="private repo", fixtures_present=7),
        make_connector(subnet="sn-03"),
        make_connector(subnet="sn-21", verifications_run=0, verifications_passed=0),
    ]
    matrix = build_health_matrix(connectors)
    assert [row.subnet for row in matrix.rows] == ["sn-03", "sn-21", "sn-40"]
    assert matrix.status_counts == {"ready": 1, "degraded": 1, "blocked": 1}
    assert matrix.repo_counts == {"public repo": 2, "private repo": 1}
    assert matrix.mean_score == round((1.0 + 0.6 + 0.88) / 3, 4)


def test_output_is_deterministic_and_input_not_mutated():
    connectors = [make_connector(subnet="sn-b"), make_connector(subnet="sn-a")]
    snapshot = copy.deepcopy(connectors)
    first = build_health_matrix(connectors).to_dict()
    second = build_health_matrix(list(reversed(connectors))).to_dict()
    assert first == second
    assert connectors == snapshot


def test_to_dict_shape():
    data = build_health_matrix([make_connector()]).to_dict()
    assert data == {
        "rows": [
            {
                "subnet": "sn-12",
                "repo": "public repo",
                "fixture_coverage": 1.0,
                "verification_pass_rate": 1.0,
                "demo_readiness": 1.0,
                "score": 1.0,
                "status": "ready",
                "blockers": [],
            }
        ],
        "mean_score": 1.0,
        "status_counts": {"ready": 1, "degraded": 0, "blocked": 0},
        "repo_counts": {"public repo": 1, "private repo": 0},
    }


def test_empty_input_yields_empty_matrix():
    matrix = build_health_matrix([])
    assert matrix.rows == ()
    assert matrix.mean_score == 0.0
    assert matrix.status_counts == {"ready": 0, "degraded": 0, "blocked": 0}


def test_custom_weights_change_score():
    record = make_connector(demo_checks={"docs": False})
    weights = {"fixture_coverage": 1, "verification_pass_rate": 1, "demo_readiness": 0}
    (row,) = build_health_matrix([record], weights=weights).rows
    assert row.score == 1.0
    (default_row,) = build_health_matrix([record]).rows
    assert default_row.score == 0.8
    assert dict(DEFAULT_WEIGHTS) == {
        "fixture_coverage": 0.4,
        "verification_pass_rate": 0.4,
        "demo_readiness": 0.2,
    }


@pytest.mark.parametrize(
    "weights, error",
    [
        ("heavy", TypeError),
        ({"fixture_coverage": 1.0}, ValueError),
        ({"fixture_coverage": 1, "verification_pass_rate": 1, "demo_readiness": "x"}, TypeError),
        ({"fixture_coverage": 1, "verification_pass_rate": 1, "demo_readiness": True}, TypeError),
        ({"fixture_coverage": -1, "verification_pass_rate": 1, "demo_readiness": 1}, ValueError),
        ({"fixture_coverage": float("nan"), "verification_pass_rate": 1, "demo_readiness": 1}, ValueError),
        ({"fixture_coverage": float("inf"), "verification_pass_rate": 1, "demo_readiness": 1}, ValueError),
        ({"fixture_coverage": 0, "verification_pass_rate": 0, "demo_readiness": 0}, ValueError),
    ],
)
def test_invalid_weights_rejected(weights, error):
    with pytest.raises(error):
        build_health_matrix([make_connector()], weights=weights)


@pytest.mark.parametrize(
    "overrides, error, fragment",
    [
        ({"subnet": ""}, ValueError, "connectors[0].subnet"),
        ({"subnet": 12}, ValueError, "connectors[0].subnet"),
        ({"repo": "shared repo"}, ValueError, "connectors[0].repo"),
        ({"license": "  "}, ValueError, "connectors[0].license"),
        ({"fixtures_expected": "10"}, TypeError, "fixtures_expected"),
        ({"fixtures_present": True}, TypeError, "fixtures_present"),
        ({"verifications_run": -1}, ValueError, "verifications_run"),
        ({"fixtures_present": 11}, ValueError, "exceeds fixtures_expected"),
        ({"verifications_passed": 21}, ValueError, "exceeds verifications_run"),
        ({"demo_checks": ["docs"]}, TypeError, "demo_checks"),
        ({"demo_checks": {"docs": 1}}, TypeError, "demo_checks['docs']"),
        ({"demo_checks": {"": True}}, ValueError, "demo_checks"),
    ],
)
def test_invalid_connector_fields_rejected(overrides, error, fragment):
    with pytest.raises(error) as excinfo:
        build_health_matrix([make_connector(**overrides)])
    assert fragment in str(excinfo.value)


@pytest.mark.parametrize(
    "missing",
    [
        "subnet",
        "repo",
        "license",
        "fixtures_expected",
        "fixtures_present",
        "verifications_run",
        "verifications_passed",
        "demo_checks",
    ],
)
def test_missing_field_rejected(missing):
    record = make_connector()
    del record[missing]
    with pytest.raises(ValueError, match=f"{missing}: is required"):
        build_health_matrix([record])


def test_container_and_duplicate_errors():
    with pytest.raises(TypeError):
        build_health_matrix({"sn-12": make_connector()})
    with pytest.raises(TypeError, match=r"connectors\[1\]"):
        build_health_matrix([make_connector(), "not a record"])
    with pytest.raises(ValueError, match="duplicate subnet 'sn-12'"):
        build_health_matrix([make_connector(), make_connector()])


def test_render_markdown_is_signed_and_escaped():
    connectors = [
        make_connector(subnet="sn|7", repo="private repo", license="BSD"),
        make_connector(subnet="sn-01"),
    ]
    report = render_health_markdown(build_health_matrix(connectors))
    lines = report.split("\n")
    assert lines[0] == "# Subnet connector health matrix"
    assert lines[4] == (
        "| sn-01 | public repo | 1.0000 | 1.0000 | 1.0000 | 1.0000 | ready | none |"
    )
    assert lines[5] == (
        "| sn\\|7 | private repo | 1.0000 | 1.0000 | 1.0000 | 1.0000 | blocked "
        "| license is 'BSD', expected 'MIT' |"
    )
    assert "Status counts: ready=1, degraded=0, blocked=1" in lines
    assert "Repo counts: public repo=1, private repo=1" in lines
    assert lines[-1] == "-- The Ormas team"
    assert not report.endswith("\n")
    assert report == render_health_markdown(build_health_matrix(connectors))


def test_render_markdown_rejects_non_matrix():
    with pytest.raises(TypeError):
        render_health_markdown({"rows": []})
    assert isinstance(build_health_matrix([]), HealthMatrix)
