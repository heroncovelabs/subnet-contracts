import pytest

from subnet_contracts.multi_tenant_key_scope_lint import (
    DEFAULT_PARTNER_SCOPES,
    PRIVILEGED_TOKEN_PREFIXES,
    ScopeFinding,
    lint_connector,
    lint_connectors,
)

ADMIN_TOKEN = PRIVILEGED_TOKEN_PREFIXES[0] + "x" * 8
VALIDATOR_TOKEN = PRIVILEGED_TOKEN_PREFIXES[1] + "y" * 8


def _manifest(**overrides):
    manifest = {
        "tenant_id": "tenant-a",
        "connector_id": "billing-sync",
        "requested_scopes": ["artifacts:read", "receipts:read"],
        "required_scopes": ["artifacts:read", "receipts:read"],
        "config": {"endpoint": "https://partner.example/hook", "retries": 3},
    }
    manifest.update(overrides)
    return manifest


def test_minimal_manifest_is_clean():
    report = lint_connector(_manifest())
    assert report.ok is True
    assert report.findings == ()
    assert report.to_dict() == {
        "connector_id": "billing-sync",
        "findings": [],
        "ok": True,
        "tenant_id": "tenant-a",
    }


def test_config_is_optional():
    manifest = _manifest()
    del manifest["config"]
    assert lint_connector(manifest).ok is True


def test_excess_scope_is_warning():
    report = lint_connector(_manifest(requested_scopes=["artifacts:read", "receipts:read", "webhooks:write"]))
    assert report.codes() == ("EXCESS_SCOPE",)
    assert report.findings[0].path == "requested_scopes[2]"
    assert report.findings[0].severity == "warning"
    assert report.ok is True


def test_missing_scope_is_error():
    report = lint_connector(_manifest(requested_scopes=["artifacts:read"]))
    assert report.codes() == ("MISSING_SCOPE",)
    assert report.findings[0].path == "required_scopes[1]"
    assert report.ok is False


def test_duplicate_scope_reported_once():
    report = lint_connector(
        _manifest(requested_scopes=["artifacts:read", "receipts:read", "artifacts:read"])
    )
    assert report.codes() == ("DUPLICATE_SCOPE",)
    assert report.ok is True


@pytest.mark.parametrize("scope", ["admin:write", "validator:read"])
def test_forbidden_scope(scope):
    report = lint_connector(_manifest(requested_scopes=["artifacts:read", "receipts:read", scope]))
    assert report.codes() == ("FORBIDDEN_SCOPE",)
    assert report.ok is False


def test_forbidden_wildcard_scope_reports_both():
    report = lint_connector(_manifest(requested_scopes=["artifacts:read", "receipts:read", "admin:*"]))
    assert sorted(report.codes()) == ["FORBIDDEN_SCOPE", "WILDCARD_SCOPE"]


@pytest.mark.parametrize("scope", ["artifacts:*", "*:read", "*:*"])
def test_wildcard_scope(scope):
    report = lint_connector(_manifest(requested_scopes=["artifacts:read", "receipts:read", scope]))
    assert report.codes() == ("WILDCARD_SCOPE",)
    assert report.ok is False


@pytest.mark.parametrize("scope", ["", "artifacts", "Artifacts:read", "a:b:c", " artifacts:read", "*"])
def test_malformed_scope(scope):
    report = lint_connector(_manifest(requested_scopes=["artifacts:read", "receipts:read", scope]))
    assert report.codes() == ("MALFORMED_SCOPE",)
    assert report.ok is False


def test_unknown_scope():
    report = lint_connector(_manifest(requested_scopes=["artifacts:read", "receipts:read", "ledger:read"]))
    assert report.codes() == ("UNKNOWN_SCOPE",)


def test_custom_catalog():
    manifest = _manifest(requested_scopes=["ledger:read"], required_scopes=["ledger:read"])
    assert lint_connector(manifest, allowed_scopes=["ledger:read"]).ok is True
    assert lint_connector(manifest).codes() == ("UNKNOWN_SCOPE",)


@pytest.mark.parametrize("catalog", [["admin:read"], ["artifacts:*"], ["bad scope"], [1]])
def test_custom_catalog_rejects_privileged_or_invalid(catalog):
    with pytest.raises(ValueError):
        lint_connector(_manifest(), allowed_scopes=catalog)


def test_catalog_string_rejected():
    with pytest.raises(TypeError):
        lint_connector(_manifest(), allowed_scopes="artifacts:read")


def test_default_catalog_has_no_privileged_scopes():
    for scope in DEFAULT_PARTNER_SCOPES:
        assert not scope.startswith(("admin:", "validator:"))
        assert "*" not in scope


@pytest.mark.parametrize("token", [ADMIN_TOKEN, VALIDATOR_TOKEN, ADMIN_TOKEN.upper()])
def test_embedded_token_by_prefix(token):
    report = lint_connector(_manifest(config={"auth": {"headers": ["x", token]}}))
    assert report.codes() == ("EMBEDDED_PRIVILEGED_TOKEN",)
    assert report.findings[0].path == "config.auth.headers[1]"
    assert report.ok is False


@pytest.mark.parametrize("key", ["admin_token", "validatorApiKey", "ADMIN-SECRET", "validator_password"])
def test_embedded_token_by_key_name(key):
    report = lint_connector(_manifest(config={key: "hunter2"}))
    assert report.codes() == ("EMBEDDED_PRIVILEGED_TOKEN",)
    assert report.findings[0].path == f"config.{key}"


@pytest.mark.parametrize(
    "config",
    [
        {"admin_token": ""},
        {"admin_email_list": "ops"},
        {"api_token": "hunter2"},
        {"validator_count": 3},
        {"note": "requires admin approval"},
    ],
)
def test_benign_config_values(config):
    assert lint_connector(_manifest(config=config)).findings == ()


def test_findings_never_echo_token_values():
    report = lint_connector(_manifest(config={"admin_token": "hunter2", "url": ADMIN_TOKEN}))
    rendered = repr(report.to_dict())
    assert "hunter2" not in rendered
    assert ADMIN_TOKEN not in rendered
    assert len(report.findings) == 2


def test_findings_sorted_and_deterministic():
    manifest = _manifest(
        requested_scopes=["validator:read", "webhooks:write", "artifacts:read"],
        required_scopes=["artifacts:read", "receipts:read"],
        config={"z": ADMIN_TOKEN, "a": {"validator_key": "hunter2"}},
    )
    first = lint_connector(manifest)
    second = lint_connector(manifest)
    assert first == second
    assert list(first.findings) == sorted(first.findings)
    assert [(f.path, f.code) for f in first.findings] == [
        ("config.a.validator_key", "EMBEDDED_PRIVILEGED_TOKEN"),
        ("config.z", "EMBEDDED_PRIVILEGED_TOKEN"),
        ("requested_scopes[0]", "FORBIDDEN_SCOPE"),
        ("requested_scopes[1]", "EXCESS_SCOPE"),
        ("required_scopes[1]", "MISSING_SCOPE"),
    ]


def test_finding_to_dict():
    finding = ScopeFinding("config.x", "EMBEDDED_PRIVILEGED_TOKEN", "error", "msg")
    assert finding.to_dict() == {
        "code": "EMBEDDED_PRIVILEGED_TOKEN",
        "message": "msg",
        "path": "config.x",
        "severity": "error",
    }


@pytest.mark.parametrize("manifest", [None, [], "manifest"])
def test_manifest_must_be_mapping(manifest):
    with pytest.raises(TypeError):
        lint_connector(manifest)


@pytest.mark.parametrize("field", ["tenant_id", "connector_id"])
def test_ids_required(field):
    manifest = _manifest()
    del manifest[field]
    with pytest.raises(TypeError):
        lint_connector(manifest)
    with pytest.raises(ValueError):
        lint_connector(_manifest(**{field: "  "}))


@pytest.mark.parametrize("field", ["requested_scopes", "required_scopes"])
@pytest.mark.parametrize("value", [None, "artifacts:read", {"artifacts:read"}, ["artifacts:read", 7]])
def test_scope_lists_validated(field, value):
    with pytest.raises(TypeError):
        lint_connector(_manifest(**{field: value}))


def test_config_must_be_mapping():
    with pytest.raises(TypeError):
        lint_connector(_manifest(config=["x"]))


def test_lint_connectors_sorted_and_flags_duplicates():
    reports = lint_connectors(
        [
            _manifest(tenant_id="tenant-b"),
            _manifest(),
            _manifest(connector_id="audit-feed"),
            _manifest(),
        ]
    )
    assert [(r.tenant_id, r.connector_id) for r in reports] == [
        ("tenant-a", "audit-feed"),
        ("tenant-a", "billing-sync"),
        ("tenant-a", "billing-sync"),
        ("tenant-b", "billing-sync"),
    ]
    assert reports[1].ok is True
    assert reports[2].codes() == ("DUPLICATE_CONNECTOR",)
    assert reports[3].ok is True


def test_lint_connectors_empty_and_invalid():
    assert lint_connectors([]) == ()
    with pytest.raises(TypeError):
        lint_connectors(_manifest())
    with pytest.raises(TypeError):
        lint_connectors([_manifest(), None])
