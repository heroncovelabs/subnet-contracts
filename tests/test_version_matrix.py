"""Deterministic tests for the version compatibility matrix and Markdown renderer."""

import copy
import json

import pytest

import subnet_contracts.version_matrix as version_matrix
from subnet_contracts.compat import check_manifest_compatibility
from subnet_contracts.version_matrix import (
    build_compatibility_matrix,
    render_matrix_markdown,
)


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


def render_payload(names, cells=None):
    """Build a renderer payload with only the required ``compatible`` cell key."""
    names = list(names)
    cells = cells or {}
    return {
        "producers": list(names),
        "consumers": list(names),
        "matrix": {
            producer: {
                consumer: {
                    "compatible": cells.get(
                        (producer, consumer), producer == consumer
                    )
                }
                for consumer in names
            }
            for producer in names
        },
    }


def _reverse_order(value):
    """Reverse mapping keys and list order without changing scalar values."""
    if isinstance(value, dict):
        return {
            key: _reverse_order(value[key]) for key in reversed(list(value))
        }
    if isinstance(value, list):
        return [_reverse_order(item) for item in reversed(value)]
    return value


# --- module surface -----------------------------------------------------


def test_module_exports_exactly_the_documented_helpers():
    assert sorted(version_matrix.__all__) == [
        "build_compatibility_matrix",
        "render_matrix_markdown",
    ]
    assert callable(version_matrix.build_compatibility_matrix)
    assert callable(version_matrix.render_matrix_markdown)


# --- build: happy paths --------------------------------------------------


@pytest.mark.parametrize("manifests", [{}, [], ()])
def test_empty_inputs_have_the_exact_empty_result(manifests):
    assert build_compatibility_matrix(manifests) == {
        "producers": [],
        "consumers": [],
        "matrix": {},
    }


def test_mapping_form_builds_sorted_axes_and_all_directed_pairs():
    docs = {
        "beta": (
            make_producer(version="2.0.0"),
            make_consumer(version_range="^2.0.0"),
        ),
        "alpha": (make_producer(), make_consumer()),
        "gamma": (
            make_producer(version="0.9.0"),
            make_consumer(version_range="*"),
        ),
    }
    manifests = {
        name: {"producer": producer, "consumer": consumer}
        for name, (producer, consumer) in docs.items()
    }

    result = build_compatibility_matrix(manifests)

    assert result["producers"] == ["alpha", "beta", "gamma"]
    assert result["consumers"] == ["alpha", "beta", "gamma"]
    assert list(result["matrix"]) == ["alpha", "beta", "gamma"]
    assert all(
        list(result["matrix"][name]) == ["alpha", "beta", "gamma"]
        for name in result["matrix"]
    )
    assert sum(len(row) for row in result["matrix"].values()) == 9

    for producer_name, (producer, _) in docs.items():
        for consumer_name, (_, consumer) in docs.items():
            assert result["matrix"][producer_name][consumer_name] == (
                check_manifest_compatibility(producer, consumer)
            )


@pytest.mark.parametrize("container", [list, tuple])
def test_sequence_form_matches_mapping_form(container):
    entries = [
        {
            "name": "beta",
            "producer": make_producer(version="2.0.0"),
            "consumer": make_consumer(version_range="^2.0.0"),
        },
        {
            "name": "alpha",
            "producer": make_producer(),
            "consumer": make_consumer(),
        },
    ]
    mapping = {
        "alpha": {"producer": make_producer(), "consumer": make_consumer()},
        "beta": {
            "producer": make_producer(version="2.0.0"),
            "consumer": make_consumer(version_range="^2.0.0"),
        },
    }

    assert build_compatibility_matrix(
        container(copy.deepcopy(entries))
    ) == build_compatibility_matrix(mapping)


def test_role_aliases_are_accepted_in_mapping_and_sequence_forms():
    producer = make_producer()
    consumer = make_consumer()
    canonical = build_compatibility_matrix(
        {"alpha": {"producer": producer, "consumer": consumer}}
    )

    candidates = [
        {"alpha": {"producer_manifest": producer, "consumer_requirements": consumer}},
        [
            {
                "name": "alpha",
                "producer_manifest": producer,
                "consumer_requirements": consumer,
            }
        ],
        [
            {
                "name": "alpha",
                "producer_manifest": producer,
                "consumer": consumer,
            }
        ],
        [
            {
                "name": "alpha",
                "producer": producer,
                "consumer_requirements": consumer,
            }
        ],
    ]
    for candidate in candidates:
        assert build_compatibility_matrix(candidate) == canonical


def test_directed_pairs_include_self_pairs_and_use_the_correct_roles():
    manifests = {
        "alpha": {
            "producer": make_producer(version="1.4.0"),
            "consumer": make_consumer(version_range="^1.0.0"),
        },
        "beta": {
            "producer": make_producer(version="2.0.0"),
            "consumer": make_consumer(version_range="*"),
        },
    }

    result = build_compatibility_matrix(manifests)

    assert result["matrix"]["alpha"]["alpha"] == compatible()
    assert result["matrix"]["beta"]["beta"] == compatible()
    assert result["matrix"]["alpha"]["beta"] == compatible()
    assert result["matrix"]["beta"]["alpha"] == {
        "compatible": False,
        "breaking_changes": [
            "version: producer version 2.0.0 does not satisfy required range '^1.0.0'"
        ],
        "warnings": [],
    }


@pytest.mark.parametrize(
    "producer, consumer, expected",
    [
        pytest.param(
            make_producer(),
            make_consumer(),
            compatible(),
            id="compatible-schemas-version-capabilities",
        ),
        pytest.param(
            make_producer(version="2.0.0"),
            make_consumer(version_range="^1.4.0"),
            {
                "compatible": False,
                "breaking_changes": [
                    "version: producer version 2.0.0 does not satisfy required "
                    "range '^1.4.0'"
                ],
                "warnings": [],
            },
            id="version-incompatible",
        ),
        pytest.param(
            make_producer(input_schemas={}),
            make_consumer(),
            {
                "compatible": False,
                "breaking_changes": [
                    "input_schemas.prompt: required schema is not provided by producer"
                ],
                "warnings": [],
            },
            id="missing-input-schema",
        ),
        pytest.param(
            make_producer(output_schemas={"completion": "2.1.0"}),
            make_consumer(),
            {
                "compatible": False,
                "breaking_changes": [
                    "output_schemas.completion: producer schema version 2.1.0 does "
                    "not satisfy required range '~2.0.0'"
                ],
                "warnings": [],
            },
            id="incompatible-output-schema",
        ),
        pytest.param(
            make_producer(capabilities=["embed"]),
            make_consumer(),
            {
                "compatible": False,
                "breaking_changes": [
                    "capabilities.generate: required capability was removed by producer"
                ],
                "warnings": [],
            },
            id="removed-capability",
        ),
        pytest.param(
            make_producer(deprecated_capabilities=["generate"]),
            make_consumer(),
            {
                "compatible": True,
                "breaking_changes": [],
                "warnings": [
                    "capabilities.generate: required capability is deprecated by producer"
                ],
            },
            id="deprecated-required-capability-warning",
        ),
        pytest.param(
            make_producer(version="0.9.0"),
            make_consumer(version_range=">=0.9.0 <1.0.0"),
            {
                "compatible": True,
                "breaking_changes": [],
                "warnings": [
                    "version: producer version 0.9.0 is pre-1.0 and may break "
                    "compatibility in any release"
                ],
            },
            id="pre-1.0-warning",
        ),
    ],
)
def test_matrix_cells_have_exact_compat_results(producer, consumer, expected):
    result = build_compatibility_matrix(
        {"alpha": {"producer": producer, "consumer": consumer}}
    )

    assert result["matrix"]["alpha"]["alpha"] == expected


def test_cells_have_exactly_the_compat_result_shape_and_sorted_lists():
    result = build_compatibility_matrix(
        {
            "alpha": {"producer": make_producer(), "consumer": make_consumer()},
            "beta": {
                "producer": make_producer(version="2.0.0"),
                "consumer": make_consumer(),
            },
        }
    )

    for row in result["matrix"].values():
        for cell_result in row.values():
            assert set(cell_result) == {
                "compatible",
                "breaking_changes",
                "warnings",
            }
            assert type(cell_result["compatible"]) is bool
            assert isinstance(cell_result["breaking_changes"], list)
            assert isinstance(cell_result["warnings"], list)
            assert cell_result["breaking_changes"] == sorted(
                cell_result["breaking_changes"]
            )
            assert cell_result["warnings"] == sorted(cell_result["warnings"])


# --- build: names --------------------------------------------------------


def test_names_are_preserved_exactly_and_sorted():
    names = [
        "beta",
        "alpha",
        "Alpha",
        " alpha ",
        "a|b",
        "back\\slash",
        "line\nbreak",
    ]
    manifests = {
        name: {"producer": {"version": "1.0.0"}, "consumer": {}}
        for name in reversed(names)
    }

    result = build_compatibility_matrix(manifests)

    assert result["producers"] == sorted(names)
    assert result["consumers"] == sorted(names)
    assert list(result["matrix"]) == sorted(names)
    for name in names:
        assert result["matrix"][name][name] == compatible()


@pytest.mark.parametrize(
    "name", ["", " ", "\t\r\n", None, 7, b"alpha", ("alpha",)]
)
def test_invalid_mapping_names_are_rejected(name):
    with pytest.raises((TypeError, ValueError)):
        build_compatibility_matrix(
            {name: {"producer": {"version": "1.0.0"}, "consumer": {}}}
        )


@pytest.mark.parametrize(
    "name", ["", "   ", "\n", None, 7, b"alpha", ["alpha"], {"name": "alpha"}]
)
def test_invalid_sequence_entry_names_are_rejected(name):
    entry = {"name": name, "producer": {"version": "1.0.0"}, "consumer": {}}
    with pytest.raises((TypeError, ValueError)):
        build_compatibility_matrix([entry])


@pytest.mark.parametrize("container", [list, tuple])
def test_duplicate_entry_names_are_rejected(container):
    entries = [
        {"name": "alpha", "producer": {"version": "1.0.0"}, "consumer": {}},
        {"name": "alpha", "producer": {"version": "2.0.0"}, "consumer": {}},
    ]
    with pytest.raises((TypeError, ValueError)):
        build_compatibility_matrix(container(entries))


# --- build: malformed input ---------------------------------------------


@pytest.mark.parametrize(
    "manifests",
    [
        None,
        "alpha",
        b"alpha",
        7,
        3.5,
        set(),
        object(),
        {"alpha": None},
        {"alpha": []},
        {"alpha": "entry"},
        {"alpha": 7},
        [None],
        ["alpha"],
        [7],
        [[]],
        [{"producer": {"version": "1.0.0"}, "consumer": {}}],
        [{"name": "alpha"}],
        [{"name": "alpha", "producer": {"version": "1.0.0"}}],
        [{"name": "alpha", "consumer": {}}],
        {"alpha": {"producer": {"version": "1.0.0"}}},
        {"alpha": {"consumer": {}}},
        {"alpha": {}},
    ],
)
def test_malformed_top_level_inputs_and_entries_are_rejected(manifests):
    with pytest.raises((TypeError, ValueError)):
        build_compatibility_matrix(manifests)


@pytest.mark.parametrize(
    "entry",
    [
        {
            "producer": {"version": "1.0.0"},
            "producer_manifest": {"version": "1.0.0"},
            "consumer": {},
        },
        {
            "producer": {"version": "1.0.0"},
            "consumer": {},
            "consumer_requirements": {},
        },
        {
            "producer": {"version": "1.0.0"},
            "producer_manifest": {"version": "1.0.0"},
            "consumer": {},
            "consumer_requirements": {},
        },
    ],
)
def test_ambiguous_role_aliases_are_rejected(entry):
    with pytest.raises((TypeError, ValueError)):
        build_compatibility_matrix({"alpha": entry})
    with pytest.raises((TypeError, ValueError)):
        build_compatibility_matrix([{"name": "alpha", **entry}])


@pytest.mark.parametrize(
    "producer, consumer, message",
    [
        (None, {}, "producer_manifest: must be an object"),
        ({"version": "1.0.0"}, [], "consumer_requirements: must be an object"),
        ({}, {}, "version: is required"),
        (
            {"version": "1.0"},
            {},
            "version: must be a MAJOR.MINOR.PATCH version string",
        ),
        (
            {"version": "1.0.0", "extra": 1},
            {},
            "producer_manifest: unknown field 'extra'",
        ),
        (
            {"version": "1.0.0"},
            {"version_range": 1},
            "version_range: must be a semver range string",
        ),
        (
            {"version": "1.0.0"},
            {"version_range": ">=1.0"},
            "version_range: must be a semver range",
        ),
        (
            {"version": "1.0.0", "capabilities": "generate"},
            {},
            "capabilities: must be a list",
        ),
        (
            {"version": "1.0.0", "input_schemas": []},
            {},
            "input_schemas: must be an object",
        ),
        (
            {"version": "1.0.0"},
            {"input_schemas": {"prompt": "^x"}},
            "input_schemas.prompt: must be a semver range",
        ),
    ],
)
def test_nested_compat_validation_errors_propagate(producer, consumer, message):
    with pytest.raises(ValueError) as excinfo:
        build_compatibility_matrix(
            {"alpha": {"producer": producer, "consumer": consumer}}
        )
    assert str(excinfo.value).startswith(message)


# --- build: determinism, freshness and immutability ----------------------


def test_input_ordering_does_not_affect_output():
    manifests = {
        "alpha": {
            "producer": make_producer(
                input_schemas={"prompt": "1.2.0", "image": "1.0.0"},
                capabilities=["generate", "embed"],
            ),
            "consumer": make_consumer(capabilities=["generate", "embed"]),
        },
        "beta": {
            "producer": make_producer(version="2.0.0", capabilities=["embed"]),
            "consumer": make_consumer(
                version_range="^2.0.0", capabilities=["embed"]
            ),
        },
    }
    baseline = build_compatibility_matrix(manifests)

    reversed_mapping = _reverse_order(manifests)
    entries = [
        {"name": name, **docs} for name, docs in manifests.items()
    ]
    reversed_entries = [
        _reverse_order(entry) for entry in reversed(entries)
    ]

    for candidate in (reversed_mapping, reversed_entries):
        result = build_compatibility_matrix(candidate)
        assert result == baseline
        assert json.dumps(result) == json.dumps(baseline)
        assert list(result["matrix"]) == ["alpha", "beta"]
        assert all(
            list(row) == ["alpha", "beta"]
            for row in result["matrix"].values()
        )


def test_results_are_fresh_json_compatible_values():
    manifests = {
        "alpha": {"producer": make_producer(), "consumer": make_consumer()},
        "beta": {
            "producer": make_producer(version="2.0.0"),
            "consumer": make_consumer(version_range="^2.0.0"),
        },
    }

    first = build_compatibility_matrix(manifests)
    second = build_compatibility_matrix(manifests)

    assert first == second
    assert first is not second
    assert first["producers"] is not second["producers"]
    assert first["consumers"] is not second["consumers"]
    assert first["matrix"] is not second["matrix"]
    assert first["matrix"]["alpha"] is not first["matrix"]["beta"]
    for producer in first["matrix"]:
        assert first["matrix"][producer] is not second["matrix"][producer]
        for consumer in first["matrix"][producer]:
            first_cell = first["matrix"][producer][consumer]
            second_cell = second["matrix"][producer][consumer]
            assert first_cell is not second_cell
            assert first_cell["breaking_changes"] is not second_cell[
                "breaking_changes"
            ]
            assert first_cell["warnings"] is not second_cell["warnings"]

    assert json.loads(json.dumps(first)) == first


def test_producer_and_consumer_axes_are_independent_lists():
    result = build_compatibility_matrix(
        {
            "alpha": {"producer": make_producer(), "consumer": make_consumer()},
            "beta": {
                "producer": make_producer(version="2.0.0"),
                "consumer": make_consumer(version_range="^2.0.0"),
            },
        }
    )

    assert result["producers"] == result["consumers"] == ["alpha", "beta"]
    assert result["producers"] is not result["consumers"]

    result["producers"].append("gamma")

    assert result["consumers"] == ["alpha", "beta"]
    assert list(result["matrix"]) == ["alpha", "beta"]
    assert all("gamma" not in row for row in result["matrix"].values())


def test_build_does_not_mutate_inputs():
    manifests = {
        "beta": {
            "producer": make_producer(capabilities=["generate", "embed"]),
            "consumer": make_consumer(capabilities=["generate"]),
        },
        "alpha": {
            "producer_manifest": make_producer(version="0.9.0"),
            "consumer_requirements": make_consumer(version_range="^0.9.0"),
        },
    }
    snapshot = copy.deepcopy(manifests)
    build_compatibility_matrix(manifests)
    assert manifests == snapshot

    entries = [
        {
            "name": "beta",
            "producer": make_producer(),
            "consumer": make_consumer(),
        },
        {
            "name": "alpha",
            "producer_manifest": make_producer(),
            "consumer_requirements": make_consumer(),
        },
    ]
    entry_snapshot = copy.deepcopy(entries)
    build_compatibility_matrix(entries)
    assert entries == entry_snapshot


# --- render: happy paths -------------------------------------------------


def test_render_exact_example_grid():
    payload = {
        "producers": ["alpha", "beta"],
        "consumers": ["alpha", "beta"],
        "matrix": {
            "alpha": {
                "alpha": {"compatible": True},
                "beta": {"compatible": False},
            },
            "beta": {
                "alpha": {"compatible": False},
                "beta": {"compatible": True},
            },
        },
    }

    rendered = render_matrix_markdown(payload)

    assert rendered == (
        "| Producer \\ Consumer | alpha | beta |\n"
        "| --- | --- | --- |\n"
        "| alpha | compatible | incompatible |\n"
        "| beta | incompatible | compatible |"
    )
    assert not rendered.endswith("\n")


def test_render_empty_matrix_exactly():
    expected = "| Producer \\ Consumer |\n| --- |"
    assert (
        render_matrix_markdown({"producers": [], "consumers": [], "matrix": {}})
        == expected
    )
    assert render_matrix_markdown(build_compatibility_matrix({})) == expected


def test_renderer_sorts_shuffled_axes_and_matrix_keys():
    payload = {
        "producers": ["beta", "alpha"],
        "consumers": ["beta", "alpha"],
        "matrix": {
            "beta": {
                "beta": {"compatible": True},
                "alpha": {"compatible": False},
            },
            "alpha": {
                "beta": {"compatible": False},
                "alpha": {"compatible": True},
            },
        },
    }
    expected = (
        "| Producer \\ Consumer | alpha | beta |\n"
        "| --- | --- | --- |\n"
        "| alpha | compatible | incompatible |\n"
        "| beta | incompatible | compatible |"
    )

    assert render_matrix_markdown(payload) == expected

    independently_shuffled = copy.deepcopy(payload)
    independently_shuffled["producers"] = ["alpha", "beta"]
    independently_shuffled["consumers"] = ["beta", "alpha"]
    assert render_matrix_markdown(independently_shuffled) == expected


def test_renderer_accepts_build_results_with_full_cell_dicts():
    manifests = {
        "alpha": {"producer": make_producer(), "consumer": make_consumer()},
        "beta": {
            "producer": make_producer(version="2.0.0"),
            "consumer": make_consumer(version_range="^2.0.0"),
        },
    }

    result = build_compatibility_matrix(manifests)

    assert render_matrix_markdown(result) == (
        "| Producer \\ Consumer | alpha | beta |\n"
        "| --- | --- | --- |\n"
        "| alpha | compatible | incompatible |\n"
        "| beta | incompatible | compatible |"
    )


def test_renderer_escapes_backslashes_and_pipes_in_names():
    payload = render_payload(
        ["a|b", "c\\d"],
        cells={
            ("a|b", "a|b"): True,
            ("a|b", "c\\d"): False,
            ("c\\d", "a|b"): False,
            ("c\\d", "c\\d"): True,
        },
    )

    assert render_matrix_markdown(payload) == (
        "| Producer \\ Consumer | a\\|b | c\\\\d |\n"
        "| --- | --- | --- |\n"
        "| a\\|b | compatible | incompatible |\n"
        "| c\\\\d | incompatible | compatible |"
    )


def test_renderer_replaces_carriage_returns_and_newlines_with_spaces():
    payload = render_payload(["a\rb", "b\nc", "c\r\nd"])

    assert render_matrix_markdown(payload) == (
        "| Producer \\ Consumer | a b | b c | c  d |\n"
        "| --- | --- | --- | --- |\n"
        "| a b | compatible | incompatible | incompatible |\n"
        "| b c | incompatible | compatible | incompatible |\n"
        "| c  d | incompatible | incompatible | compatible |"
    )


def test_renderer_does_not_confuse_literal_backslash_n_with_a_newline():
    payload = render_payload(["a\\nb"])

    assert render_matrix_markdown(payload) == (
        "| Producer \\ Consumer | a\\\\nb |\n"
        "| --- | --- |\n"
        "| a\\\\nb | compatible |"
    )


def test_renderer_preserves_leading_and_trailing_spaces_in_names():
    payload = render_payload([" alpha "])

    assert render_matrix_markdown(payload) == (
        "| Producer \\ Consumer |  alpha  |\n"
        "| --- | --- |\n"
        "|  alpha  | compatible |"
    )


def test_renderer_is_deterministic_and_has_no_trailing_newline():
    payload = render_payload(["beta", "alpha"])

    first = render_matrix_markdown(payload)
    second = render_matrix_markdown(copy.deepcopy(payload))

    assert first == second
    assert not first.endswith(("\r", "\n"))
    assert first.count("\n") == 3


def test_renderer_does_not_mutate_input():
    payload = {
        "producers": ["beta", "alpha"],
        "consumers": ["beta", "alpha"],
        "matrix": {
            "beta": {
                "beta": {
                    "compatible": True,
                    "breaking_changes": [],
                    "warnings": [],
                },
                "alpha": {
                    "compatible": False,
                    "breaking_changes": ["version: mismatch"],
                    "warnings": ["version: pre-1.0"],
                },
            },
            "alpha": {
                "beta": {
                    "compatible": False,
                    "breaking_changes": ["version: mismatch"],
                    "warnings": [],
                },
                "alpha": {
                    "compatible": True,
                    "breaking_changes": [],
                    "warnings": [],
                },
            },
        },
    }
    snapshot = copy.deepcopy(payload)

    render_matrix_markdown(payload)

    assert payload == snapshot


# --- render: malformed input --------------------------------------------


@pytest.mark.parametrize("value", [None, [], "matrix", 7, object()])
def test_renderer_rejects_non_mapping_payloads(value):
    with pytest.raises((TypeError, ValueError)):
        render_matrix_markdown(value)


@pytest.mark.parametrize("field", ["producers", "consumers", "matrix"])
def test_renderer_rejects_missing_top_level_fields(field):
    payload = render_payload(["alpha"])
    del payload[field]
    with pytest.raises((TypeError, ValueError)):
        render_matrix_markdown(payload)


@pytest.mark.parametrize(
    "field, value",
    [
        ("producers", None),
        ("producers", "alpha"),
        ("producers", 7),
        ("consumers", None),
        ("consumers", "alpha"),
        ("matrix", None),
        ("matrix", []),
        ("matrix", "matrix"),
    ],
)
def test_renderer_rejects_invalid_top_level_field_types(field, value):
    payload = render_payload(["alpha"])
    payload[field] = value
    with pytest.raises((TypeError, ValueError)):
        render_matrix_markdown(payload)


@pytest.mark.parametrize("axis", ["producers", "consumers"])
@pytest.mark.parametrize(
    "name", ["", " ", "\t\r\n", None, 7, b"alpha", ["alpha"]]
)
def test_renderer_rejects_invalid_axis_names(axis, name):
    payload = render_payload(["alpha"])
    payload[axis] = [name]
    with pytest.raises((TypeError, ValueError)):
        render_matrix_markdown(payload)


@pytest.mark.parametrize("axis", ["producers", "consumers"])
def test_renderer_rejects_duplicate_axis_names(axis):
    payload = render_payload(["alpha"])
    payload[axis] = ["alpha", "alpha"]
    with pytest.raises((TypeError, ValueError)):
        render_matrix_markdown(payload)


def test_renderer_requires_rows_but_ignores_extra_rows():
    payload = render_payload(["alpha", "beta"])
    del payload["matrix"]["beta"]
    with pytest.raises((TypeError, ValueError)):
        render_matrix_markdown(payload)

    baseline = render_matrix_markdown(render_payload(["alpha", "beta"]))
    payload = render_payload(["alpha", "beta"])
    payload["matrix"]["gamma"] = {
        "alpha": {"compatible": True},
        "beta": {"compatible": True},
    }
    assert render_matrix_markdown(payload) == baseline


def test_renderer_rejects_non_mapping_rows():
    payload = render_payload(["alpha"])
    payload["matrix"]["alpha"] = [{"compatible": True}]
    with pytest.raises((TypeError, ValueError)):
        render_matrix_markdown(payload)


def test_renderer_requires_cells_but_ignores_extra_cells():
    payload = render_payload(["alpha", "beta"])
    del payload["matrix"]["alpha"]["beta"]
    with pytest.raises((TypeError, ValueError)):
        render_matrix_markdown(payload)

    baseline = render_matrix_markdown(render_payload(["alpha", "beta"]))
    payload = render_payload(["alpha", "beta"])
    payload["matrix"]["alpha"]["gamma"] = {"compatible": True}
    assert render_matrix_markdown(payload) == baseline


@pytest.mark.parametrize(
    "cell",
    [
        None,
        [],
        "compatible",
        7,
        True,
        {},
        {"breaking_changes": [], "warnings": []},
        {"compatible": None},
        {"compatible": 0},
        {"compatible": 1},
        {"compatible": "true"},
        {"compatible": "compatible"},
        {"compatible": []},
    ],
)
def test_renderer_rejects_cells_without_a_boolean_compatible_flag(cell):
    payload = render_payload(["alpha"])
    payload["matrix"]["alpha"]["alpha"] = cell
    with pytest.raises((TypeError, ValueError)):
        render_matrix_markdown(payload)