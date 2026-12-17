import copy

import pytest

from subnet_contracts.manifest import (
    MAX_ENDPOINTS,
    MAX_ERROR_CODES,
    MAX_PATH_LENGTH,
    canonical_manifest_sha256,
    diff_manifests,
    validate_manifest,
)


def make_manifest(**overrides):
    doc = {
        "schema_version": "1.0.0",
        "netuid": 21,
        "capability_class": "inference",
        "auth_mode": "hotkey_signature",
        "endpoints": [
            {"name": "generate", "path": "/generate", "streaming": True},
            {"name": "health", "path": "/health", "streaming": False},
        ],
        "error_codes": ["RATE_LIMITED", "TIMEOUT"],
    }
    doc.update(overrides)
    return doc


# --- validate_manifest ---------------------------------------------------


def test_valid_manifest_has_no_errors():
    assert validate_manifest(make_manifest()) == []


def test_empty_error_codes_is_valid():
    assert validate_manifest(make_manifest(error_codes=[])) == []


@pytest.mark.parametrize("doc", [None, [], "manifest", 42, b"{}"])
def test_non_object_manifest_is_rejected(doc):
    assert validate_manifest(doc) == ["manifest: must be an object"]


def test_empty_manifest_reports_every_missing_field():
    assert validate_manifest({}) == [
        "schema_version: is required",
        "netuid: is required",
        "capability_class: is required",
        "auth_mode: is required",
        "endpoints: is required",
        "error_codes: is required",
    ]


@pytest.mark.parametrize("netuid", [0, 65535])
def test_netuid_boundaries_are_accepted(netuid):
    assert validate_manifest(make_manifest(netuid=netuid)) == []


@pytest.mark.parametrize(
    "netuid, message",
    [
        (-1, "netuid: must be between 0 and 65535"),
        (65536, "netuid: must be between 0 and 65535"),
        (True, "netuid: must be an integer"),
        (1.0, "netuid: must be an integer"),
        ("21", "netuid: must be an integer"),
    ],
)
def test_invalid_netuid(netuid, message):
    assert validate_manifest(make_manifest(netuid=netuid)) == [message]


@pytest.mark.parametrize("version", ["1", "1.0", "v1.0.0", "01.0.0", "1.0.0-rc1", 1, ""])
def test_invalid_schema_version(version):
    assert validate_manifest(make_manifest(schema_version=version)) == [
        "schema_version: must be a MAJOR.MINOR.PATCH version string"
    ]


@pytest.mark.parametrize("capability_class", ["", "Inference", "1x", "a" * 65, None])
def test_invalid_capability_class(capability_class):
    errors = validate_manifest(make_manifest(capability_class=capability_class))
    assert errors == ["capability_class: must be a lowercase identifier of 1-64 characters"]


@pytest.mark.parametrize("auth_mode", ["password", "", None, ["mtls"]])
def test_invalid_auth_mode(auth_mode):
    errors = validate_manifest(make_manifest(auth_mode=auth_mode))
    assert len(errors) == 1
    assert errors[0].startswith("auth_mode: must be one of")


@pytest.mark.parametrize(
    "endpoints, message",
    [
        ({}, "endpoints: must be a list"),
        ([], "endpoints: must contain at least one endpoint"),
        (["generate"], "endpoints[0]: must be an object"),
        ([{"name": "a", "path": "/a"}], "endpoints[0].streaming: is required"),
        (
            [{"name": "a", "path": "/a", "streaming": 1}],
            "endpoints[0].streaming: must be a boolean",
        ),
        (
            [{"name": "a b", "path": "/a", "streaming": False}],
            "endpoints[0].name: must be an identifier of 1-64 characters",
        ),
        (
            [
                {"name": "a", "path": "/a", "streaming": False},
                {"name": "a", "path": "/b", "streaming": False},
            ],
            "endpoints[1].name: duplicate endpoint name",
        ),
        (
            [
                {"name": "a", "path": "/a", "streaming": False},
                {"name": "b", "path": "/a", "streaming": False},
            ],
            "endpoints[1].path: duplicate endpoint path",
        ),
    ],
)
def test_invalid_endpoints(endpoints, message):
    assert validate_manifest(make_manifest(endpoints=endpoints)) == [message]


@pytest.mark.parametrize("path", ["generate", "/has space", "/q?x=1", "", None])
def test_invalid_endpoint_path(path):
    endpoints = [{"name": "a", "path": path, "streaming": False}]
    errors = validate_manifest(make_manifest(endpoints=endpoints))
    assert len(errors) == 1
    assert errors[0].startswith("endpoints[0].path: must start with '/'")


def test_endpoint_path_length_boundary():
    at_limit = "/" + "a" * (MAX_PATH_LENGTH - 1)
    endpoints = [{"name": "a", "path": at_limit, "streaming": False}]
    assert validate_manifest(make_manifest(endpoints=endpoints)) == []
    endpoints[0]["path"] = at_limit + "a"
    assert len(validate_manifest(make_manifest(endpoints=endpoints))) == 1


def test_endpoint_count_boundary():
    endpoints = [
        {"name": f"e{i}", "path": f"/e{i}", "streaming": False} for i in range(MAX_ENDPOINTS)
    ]
    assert validate_manifest(make_manifest(endpoints=endpoints)) == []
    endpoints.append({"name": "extra", "path": "/extra", "streaming": False})
    assert validate_manifest(make_manifest(endpoints=endpoints)) == [
        f"endpoints: must contain at most {MAX_ENDPOINTS} endpoints"
    ]


@pytest.mark.parametrize(
    "error_codes, message",
    [
        ("TIMEOUT", "error_codes: must be a list"),
        (["timeout"], "error_codes[0]: must be an UPPER_SNAKE_CASE identifier"),
        ([404], "error_codes[0]: must be an UPPER_SNAKE_CASE identifier"),
        (["TIMEOUT", "TIMEOUT"], "error_codes[1]: duplicate error code"),
    ],
)
def test_invalid_error_codes(error_codes, message):
    assert validate_manifest(make_manifest(error_codes=error_codes)) == [message]


def test_error_code_count_boundary():
    codes = [f"E{i}" for i in range(MAX_ERROR_CODES)]
    assert validate_manifest(make_manifest(error_codes=codes)) == []
    assert validate_manifest(make_manifest(error_codes=codes + ["EXTRA"])) == [
        f"error_codes: must contain at most {MAX_ERROR_CODES} codes"
    ]


def test_unknown_fields_are_rejected_in_sorted_order():
    doc = make_manifest(zeta=1, alpha=2)
    doc["endpoints"][0]["extra"] = True
    assert validate_manifest(doc) == [
        "manifest: unknown field 'alpha'",
        "manifest: unknown field 'zeta'",
        "endpoints[0]: unknown field 'extra'",
    ]


def test_errors_never_echo_values():
    secret = "sk-live-0123456789abcdef"
    doc = make_manifest(
        netuid=secret,
        auth_mode=secret,
        capability_class=secret,
        schema_version=secret,
        error_codes=[secret],
        endpoints=[{"name": secret, "path": secret, "streaming": secret}],
    )
    doc[secret] = "x"
    doc[1] = secret
    errors = validate_manifest(doc)
    assert errors
    assert all(secret not in error for error in errors)
    assert "manifest: unknown field <unprintable key>" in errors


def test_validate_does_not_mutate_input():
    doc = make_manifest()
    snapshot = copy.deepcopy(doc)
    validate_manifest(doc)
    canonical_manifest_sha256(doc)
    diff_manifests(doc, doc)
    assert doc == snapshot


# --- canonical_manifest_sha256 -------------------------------------------


def test_hash_is_hex_sha256_and_stable():
    digest = canonical_manifest_sha256(make_manifest())
    assert len(digest) == 64
    assert int(digest, 16) >= 0
    assert digest == canonical_manifest_sha256(make_manifest())


def test_hash_ignores_key_and_collection_order():
    doc = make_manifest()
    reordered = dict(reversed(list(doc.items())))
    reordered["endpoints"] = [dict(reversed(list(ep.items()))) for ep in reversed(doc["endpoints"])]
    reordered["error_codes"] = list(reversed(doc["error_codes"]))
    assert canonical_manifest_sha256(reordered) == canonical_manifest_sha256(doc)


def test_hash_changes_with_content():
    base = canonical_manifest_sha256(make_manifest())
    assert canonical_manifest_sha256(make_manifest(netuid=22)) != base
    endpoints = make_manifest()["endpoints"]
    endpoints[0]["streaming"] = False
    assert canonical_manifest_sha256(make_manifest(endpoints=endpoints)) != base


def test_hash_rejects_invalid_manifest_without_leaking_values():
    secret = "token-abc123"
    with pytest.raises(ValueError) as excinfo:
        canonical_manifest_sha256(make_manifest(auth_mode=secret))
    assert "auth_mode" in str(excinfo.value)
    assert secret not in str(excinfo.value)


def test_hash_rejects_non_object():
    with pytest.raises(ValueError, match="manifest: must be an object"):
        canonical_manifest_sha256(None)


# --- diff_manifests ------------------------------------------------------


def test_identical_manifests_have_no_diff():
    assert diff_manifests(make_manifest(), make_manifest()) == []


def test_reordered_collections_have_no_diff():
    after = make_manifest()
    after["endpoints"].reverse()
    after["error_codes"].reverse()
    assert diff_manifests(make_manifest(), after) == []


@pytest.mark.parametrize(
    "field, value",
    [
        ("netuid", 22),
        ("capability_class", "embedding"),
        ("auth_mode", "mtls"),
    ],
)
def test_scalar_changes_are_breaking(field, value):
    before = make_manifest()
    assert diff_manifests(before, make_manifest(**{field: value})) == [
        {
            "field": field,
            "change": "changed",
            "breaking": True,
            "before": before[field],
            "after": value,
        }
    ]


@pytest.mark.parametrize(
    "after_version, breaking",
    [("1.1.0", False), ("1.0.1", False), ("2.0.0", True), ("0.9.0", True)],
)
def test_schema_version_major_bump_is_breaking(after_version, breaking):
    assert diff_manifests(make_manifest(), make_manifest(schema_version=after_version)) == [
        {
            "field": "schema_version",
            "change": "changed",
            "breaking": breaking,
            "before": "1.0.0",
            "after": after_version,
        }
    ]


def test_endpoint_added_is_not_breaking_and_removed_is_breaking():
    before = make_manifest()
    after = make_manifest()
    removed = after["endpoints"].pop(1)
    added = {"name": "embed", "path": "/embed", "streaming": False}
    after["endpoints"].append(added)
    assert diff_manifests(before, after) == [
        {"field": "endpoints.embed", "change": "added", "breaking": False, "before": None, "after": added},
        {"field": "endpoints.health", "change": "removed", "breaking": True, "before": removed, "after": None},
    ]


def test_endpoint_path_and_streaming_changes_are_breaking():
    after = make_manifest()
    after["endpoints"][0]["path"] = "/v2/generate"
    after["endpoints"][0]["streaming"] = False
    assert diff_manifests(make_manifest(), after) == [
        {"field": "endpoints.generate.path", "change": "changed", "breaking": True, "before": "/generate", "after": "/v2/generate"},
        {"field": "endpoints.generate.streaming", "change": "changed", "breaking": True, "before": True, "after": False},
    ]


def test_error_code_changes():
    after = make_manifest(error_codes=["TIMEOUT", "OVERLOADED"])
    assert diff_manifests(make_manifest(), after) == [
        {"field": "error_codes.OVERLOADED", "change": "added", "breaking": False, "before": None, "after": "OVERLOADED"},
        {"field": "error_codes.RATE_LIMITED", "change": "removed", "breaking": True, "before": "RATE_LIMITED", "after": None},
    ]


def test_diff_is_sorted_and_deterministic():
    after = make_manifest(netuid=5, auth_mode="none", error_codes=[], schema_version="2.0.0")
    after["endpoints"][1]["streaming"] = True
    first = diff_manifests(make_manifest(), after)
    assert first == diff_manifests(make_manifest(), copy.deepcopy(after))
    assert [entry["field"] for entry in first] == [
        "auth_mode",
        "endpoints.health.streaming",
        "error_codes.RATE_LIMITED",
        "error_codes.TIMEOUT",
        "netuid",
        "schema_version",
    ]


def test_diff_rejects_invalid_inputs():
    with pytest.raises(ValueError, match="invalid before manifest"):
        diff_manifests({}, make_manifest())
    with pytest.raises(ValueError, match="invalid after manifest"):
        diff_manifests(make_manifest(), "not a manifest")
