import copy

import pytest

from subnet_contracts.compat import check_manifest_compatibility


def make_producer(**overrides):
    doc = {
        "version": "1.4.0",
        "input_schemas": {"prompt": "1.2.0"},
        "output_schemas": {"completion": "2.0.1"},
        "capabilities": ["generate", "embed"],
        "deprecated_capabilities": [],
    }
    doc.update(overrides)
    return doc


def make_consumer(**overrides):
    doc = {
        "version_range": ">=1.2.0 <2.0.0",
        "input_schemas": {"prompt": "^1.0.0"},
        "output_schemas": {"completion": "~2.0.0"},
        "capabilities": ["generate"],
    }
    doc.update(overrides)
    return doc


def compatible():
    return {"compatible": True, "breaking_changes": [], "warnings": []}


# --- happy paths ---------------------------------------------------------


def test_matching_manifest_is_compatible():
    assert check_manifest_compatibility(make_producer(), make_consumer()) == compatible()


def test_minimal_documents_are_compatible():
    assert check_manifest_compatibility({"version": "1.0.0"}, {}) == compatible()


def test_extra_producer_schemas_and_capabilities_are_fine():
    producer = make_producer(
        input_schemas={"prompt": "1.2.0", "image": "1.0.0"},
        capabilities=["generate", "embed", "rerank"],
    )
    assert check_manifest_compatibility(producer, make_consumer()) == compatible()


# --- semver ranges -------------------------------------------------------


@pytest.mark.parametrize(
    "version_range, version, ok",
    [
        ("*", "7.8.9", True),
        ("", "0.0.1", True),
        ("1.4.0", "1.4.0", True),
        ("1.4.0", "1.4.1", False),
        ("=1.4.0", "1.4.0", True),
        ("==1.4.0", "1.3.9", False),
        (">1.4.0", "1.4.0", False),
        (">1.4.0", "1.4.1", True),
        (">=1.4.0", "1.4.0", True),
        ("<1.4.0", "1.4.0", False),
        ("<=1.4.0", "1.4.0", True),
        ("^1.2.3", "1.9.0", True),
        ("^1.2.3", "2.0.0", False),
        ("^1.2.3", "1.2.2", False),
        ("^0.2.3", "0.2.9", True),
        ("^0.2.3", "0.3.0", False),
        ("^0.0.3", "0.0.3", True),
        ("^0.0.3", "0.0.4", False),
        ("~1.2.3", "1.2.9", True),
        ("~1.2.3", "1.3.0", False),
        (">=1.0.0 <2.0.0", "1.99.99", True),
        (">=1.0.0 <2.0.0", "2.0.0", False),
        ("^1.0.0 || ^3.0.0", "3.1.0", True),
        ("^1.0.0 || ^3.0.0", "2.1.0", False),
        ("  >=1.0.0   <=1.0.5  ", "1.0.5", True),
    ],
)
def test_version_range_operators(version_range, version, ok):
    result = check_manifest_compatibility(
        {"version": version}, {"version_range": version_range}
    )
    assert result["compatible"] is ok
    if not ok:
        assert result["breaking_changes"] == [
            f"version: producer version {version} does not satisfy required range "
            f"'{version_range}'"
        ]


def test_versions_compare_numerically_not_lexically():
    result = check_manifest_compatibility({"version": "1.10.0"}, {"version_range": ">1.9.0"})
    assert result["compatible"] is True


def test_missing_version_range_accepts_any_version():
    consumer = make_consumer()
    del consumer["version_range"]
    result = check_manifest_compatibility(make_producer(version="9.0.0"), consumer)
    assert result["compatible"] is True


def test_pre_1_0_producer_is_warned_about():
    result = check_manifest_compatibility({"version": "0.3.1"}, {"version_range": "^0.3.0"})
    assert result == {
        "compatible": True,
        "breaking_changes": [],
        "warnings": [
            "version: producer version 0.3.1 is pre-1.0 and may break compatibility in any release"
        ],
    }


# --- schema versions -----------------------------------------------------


def test_missing_required_schema_is_breaking():
    producer = make_producer(input_schemas={})
    assert check_manifest_compatibility(producer, make_consumer()) == {
        "compatible": False,
        "breaking_changes": ["input_schemas.prompt: required schema is not provided by producer"],
        "warnings": [],
    }


def test_schema_version_outside_range_is_breaking():
    producer = make_producer(output_schemas={"completion": "2.1.0"})
    assert check_manifest_compatibility(producer, make_consumer()) == {
        "compatible": False,
        "breaking_changes": [
            "output_schemas.completion: producer schema version 2.1.0 does not "
            "satisfy required range '~2.0.0'"
        ],
        "warnings": [],
    }


def test_input_and_output_schemas_are_checked_independently():
    producer = make_producer(input_schemas={"completion": "2.0.1"}, output_schemas={"prompt": "1.2.0"})
    assert check_manifest_compatibility(producer, make_consumer())["breaking_changes"] == [
        "input_schemas.prompt: required schema is not provided by producer",
        "output_schemas.completion: required schema is not provided by producer",
    ]


# --- capabilities --------------------------------------------------------


def test_removed_capability_is_breaking():
    producer = make_producer(capabilities=["embed"])
    assert check_manifest_compatibility(producer, make_consumer()) == {
        "compatible": False,
        "breaking_changes": ["capabilities.generate: required capability was removed by producer"],
        "warnings": [],
    }


def test_deprecated_required_capability_is_a_warning():
    producer = make_producer(deprecated_capabilities=["generate"])
    assert check_manifest_compatibility(producer, make_consumer()) == {
        "compatible": True,
        "breaking_changes": [],
        "warnings": ["capabilities.generate: required capability is deprecated by producer"],
    }


def test_deprecated_unused_capability_is_ignored():
    producer = make_producer(deprecated_capabilities=["embed"])
    assert check_manifest_compatibility(producer, make_consumer()) == compatible()


def test_duplicate_required_capabilities_are_reported_once():
    consumer = make_consumer(capabilities=["rerank", "rerank"])
    assert check_manifest_compatibility(make_producer(), consumer)["breaking_changes"] == [
        "capabilities.rerank: required capability was removed by producer"
    ]


# --- determinism ---------------------------------------------------------


def test_results_are_sorted_and_deterministic():
    producer = make_producer(
        version="0.9.0",
        input_schemas={"prompt": "2.0.0"},
        output_schemas={},
        capabilities=["embed"],
        deprecated_capabilities=["embed"],
    )
    consumer = make_consumer(
        version_range="^1.0.0",
        capabilities=["zeta", "embed", "alpha"],
    )
    first = check_manifest_compatibility(producer, consumer)
    reordered = make_consumer(
        version_range="^1.0.0",
        capabilities=["alpha", "embed", "zeta"],
    )
    assert first == check_manifest_compatibility(copy.deepcopy(producer), reordered)
    assert first == {
        "compatible": False,
        "breaking_changes": [
            "capabilities.alpha: required capability was removed by producer",
            "capabilities.zeta: required capability was removed by producer",
            "input_schemas.prompt: producer schema version 2.0.0 does not satisfy "
            "required range '^1.0.0'",
            "output_schemas.completion: required schema is not provided by producer",
            "version: producer version 0.9.0 does not satisfy required range '^1.0.0'",
        ],
        "warnings": [
            "capabilities.embed: required capability is deprecated by producer",
            "version: producer version 0.9.0 is pre-1.0 and may break compatibility in any release",
        ],
    }


def test_inputs_are_not_mutated():
    producer, consumer = make_producer(), make_consumer()
    snapshots = copy.deepcopy((producer, consumer))
    check_manifest_compatibility(producer, consumer)
    assert (producer, consumer) == snapshots


# --- malformed input -----------------------------------------------------


@pytest.mark.parametrize(
    "producer, consumer, message",
    [
        (None, {}, "producer_manifest: must be an object"),
        ({"version": "1.0.0"}, [], "consumer_requirements: must be an object"),
        ({}, {}, "version: is required"),
        ({"version": "1.0"}, {}, "version: must be a MAJOR.MINOR.PATCH version string"),
        ({"version": 1}, {}, "version: must be a MAJOR.MINOR.PATCH version string"),
        ({"version": "1.0.0", "extra": 1}, {}, "producer_manifest: unknown field 'extra'"),
        ({"version": "1.0.0"}, {"range": "*"}, "consumer_requirements: unknown field 'range'"),
        ({"version": "1.0.0"}, {"version_range": 1}, "version_range: must be a semver range string"),
        ({"version": "1.0.0"}, {"version_range": ">=1.0"}, "version_range: must be a semver range"),
        ({"version": "1.0.0"}, {"version_range": "!1.0.0"}, "version_range: must be a semver range"),
        ({"version": "1.0.0"}, {"version_range": "* >=1.0.0"}, "version_range: must be a semver range"),
        ({"version": "1.0.0", "capabilities": "a"}, {}, "capabilities: must be a list"),
        ({"version": "1.0.0", "capabilities": ["a b"]}, {}, "capabilities: names must be identifiers"),
        ({"version": "1.0.0", "input_schemas": []}, {}, "input_schemas: must be an object"),
        (
            {"version": "1.0.0", "output_schemas": {"out": "2"}},
            {},
            "output_schemas.out: must be a MAJOR.MINOR.PATCH version string",
        ),
        (
            {"version": "1.0.0"},
            {"input_schemas": {"prompt": "^x"}},
            "input_schemas.prompt: must be a semver range",
        ),
        ({"version": "1.0.0"}, {"input_schemas": {1: "*"}}, "input_schemas: names must be identifiers"),
    ],
)
def test_malformed_input_is_rejected(producer, consumer, message):
    with pytest.raises(ValueError) as excinfo:
        check_manifest_compatibility(producer, consumer)
    assert str(excinfo.value).startswith(message)


def test_errors_never_echo_values():
    secret = "hunter2 not a name"
    for producer, consumer in [
        ({"version": secret}, {}),
        ({"version": "1.0.0"}, {"version_range": secret}),
        ({"version": "1.0.0", "capabilities": [secret]}, {}),
        ({"version": "1.0.0", secret: 1}, {}),
    ]:
        with pytest.raises(ValueError) as excinfo:
            check_manifest_compatibility(producer, consumer)
        assert secret not in str(excinfo.value)
