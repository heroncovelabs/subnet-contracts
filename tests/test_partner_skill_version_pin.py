import copy
import hashlib

import pytest

from subnet_contracts.partner_skill_version_pin import (
    PinVerdict,
    check_openapi_compatibility,
    manifest_sha256,
    verify_version_pin,
)

MANIFEST = b'{"skill":"search","version":"1.4.0","source":"public repo"}'


def make_openapi(**overrides):
    doc = {
        "openapi": "3.0.3",
        "info": {"title": "Graded search skill", "version": "1.4.0"},
        "paths": {
            "/search": {
                "parameters": [{"name": "X-Trace", "in": "header"}],
                "get": {
                    "parameters": [
                        {"name": "q", "in": "query", "required": True},
                        {"name": "limit", "in": "query"},
                    ],
                    "responses": {"200": {"description": "ok"}, "400": {"description": "bad"}},
                },
                "post": {
                    "requestBody": {"content": {}},
                    "responses": {"201": {"description": "created"}},
                },
            },
            "/items/{id}": {
                "get": {
                    "parameters": [{"name": "id", "in": "path"}],
                    "responses": {"200": {"description": "ok"}},
                },
            },
        },
    }
    doc.update(overrides)
    return doc


def make_pin(**overrides):
    pin = {
        "skill": "search",
        "version": "1.4.0",
        "manifest_sha256": hashlib.sha256(MANIFEST).hexdigest(),
        "openapi": make_openapi(),
    }
    pin.update(overrides)
    return pin


def test_manifest_sha256_is_lowercase_hex_digest():
    assert manifest_sha256(b"") == hashlib.sha256(b"").hexdigest()
    assert manifest_sha256(bytearray(MANIFEST)) == hashlib.sha256(MANIFEST).hexdigest()


def test_manifest_sha256_rejects_text():
    with pytest.raises(ValueError, match="manifest: must be bytes"):
        manifest_sha256("private repo")


def test_identical_documents_are_compatible():
    assert check_openapi_compatibility(make_openapi(), make_openapi()) == []


def test_additive_changes_are_compatible():
    live = make_openapi(info={"title": "Graded search skill", "version": "1.5.2"})
    live["paths"]["/search"]["get"]["parameters"].append({"name": "page", "in": "query"})
    live["paths"]["/search"]["get"]["responses"]["206"] = {"description": "partial"}
    live["paths"]["/health"] = {"get": {"responses": {"200": {"description": "ok"}}}}
    live["openapi"] = "3.0.1"
    assert check_openapi_compatibility(make_openapi(), live) == []


def test_relaxing_requirements_is_compatible():
    live = make_openapi()
    live["paths"]["/search"]["get"]["parameters"][0]["required"] = False
    assert check_openapi_compatibility(make_openapi(), live) == []


def test_dialect_change_is_breaking():
    live = make_openapi(openapi="3.1.0")
    assert check_openapi_compatibility(make_openapi(), live) == [
        "openapi: dialect changed from 3.0 to 3.1"
    ]


def test_major_release_change_is_breaking():
    live = make_openapi(info={"version": "2.0.0"})
    assert check_openapi_compatibility(make_openapi(), live) == [
        "info.version: live major release differs from pinned"
    ]


def test_older_release_is_breaking():
    live = make_openapi(info={"version": "1.3.9"})
    assert check_openapi_compatibility(make_openapi(), live) == [
        "info.version: live release is older than pinned"
    ]


def test_removed_operation_is_breaking():
    live = make_openapi()
    del live["paths"]["/search"]["post"]
    del live["paths"]["/items/{id}"]
    assert check_openapi_compatibility(make_openapi(), live) == [
        "GET /items/{id}: operation removed",
        "POST /search: operation removed",
    ]


def test_newly_required_parameters_are_breaking():
    live = make_openapi()
    live["paths"]["/search"]["get"]["parameters"][1]["required"] = True
    live["paths"]["/search"]["parameters"].append({"name": "tenant", "in": "path"})
    assert check_openapi_compatibility(make_openapi(), live) == [
        "GET /search: parameter path.tenant is now required",
        "GET /search: parameter query.limit is now required",
        "POST /search: parameter path.tenant is now required",
    ]


def test_operation_parameter_overrides_path_level_parameter():
    live = make_openapi()
    live["paths"]["/search"]["get"]["parameters"].append(
        {"name": "X-Trace", "in": "header", "required": True}
    )
    assert check_openapi_compatibility(make_openapi(), live) == [
        "GET /search: parameter header.X-Trace is now required"
    ]


def test_required_request_body_is_breaking():
    live = make_openapi()
    live["paths"]["/search"]["post"]["requestBody"]["required"] = True
    assert check_openapi_compatibility(make_openapi(), live) == [
        "POST /search: request body is now required"
    ]


def test_removed_success_response_is_breaking_but_error_response_is_not():
    live = make_openapi()
    live["paths"]["/search"]["get"]["responses"] = {"204": {"description": "empty"}}
    assert check_openapi_compatibility(make_openapi(), live) == [
        "GET /search: success response 200 removed"
    ]


def test_integer_response_codes_are_normalised():
    live = make_openapi()
    live["paths"]["/items/{id}"]["get"]["responses"] = {200: {"description": "ok"}}
    assert check_openapi_compatibility(make_openapi(), live) == []


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda d: d.update(openapi="2.0"), r"live\.openapi: must be an OpenAPI 3\.x"),
        (lambda d: d.update(openapi=3), r"live\.openapi: must be an OpenAPI 3\.x"),
        (lambda d: d.pop("info"), r"live\.info: must be an object"),
        (lambda d: d.update(info={"version": "v1"}), r"live\.info\.version: must be"),
        (lambda d: d.pop("paths"), r"live\.paths: must be an object"),
        (lambda d: d["paths"].update(search={}), r"live\.paths: keys must be strings"),
        (lambda d: d["paths"].update({"/x": []}), r"live\.paths\./x: must be an object"),
        (lambda d: d["paths"]["/search"].update(get="op"), r"live\.paths\./search\.get: must be"),
        (
            lambda d: d["paths"]["/search"].update(parameters={}),
            r"live\.paths\./search\.parameters: must be a list",
        ),
        (
            lambda d: d["paths"]["/search"]["get"]["parameters"].append({"$ref": "#/p"}),
            r"live\.paths\./search\.get\.parameters\[2\]\.name: must be",
        ),
        (
            lambda d: d["paths"]["/search"]["get"]["parameters"].append(
                {"name": "a", "in": "body"}
            ),
            r"live\.paths\./search\.get\.parameters\[2\]\.in: must be one of",
        ),
        (
            lambda d: d["paths"]["/search"]["get"]["parameters"].append(
                {"name": "a", "in": "query", "required": "yes"}
            ),
            r"\.parameters\[2\]\.required: must be a boolean",
        ),
        (
            lambda d: d["paths"]["/search"]["post"].update(requestBody=[]),
            r"live\.paths\./search\.post\.requestBody: must be an object",
        ),
        (
            lambda d: d["paths"]["/search"]["post"].update(responses=None),
            r"live\.paths\./search\.post\.responses: must be an object",
        ),
    ],
)
def test_malformed_live_document_raises(mutate, message):
    live = make_openapi()
    mutate(live)
    with pytest.raises(ValueError, match=message):
        check_openapi_compatibility(make_openapi(), live)


def test_malformed_pinned_document_raises():
    with pytest.raises(ValueError, match="pinned: must be an object"):
        check_openapi_compatibility(None, make_openapi())


def test_error_messages_do_not_echo_values():
    live = make_openapi(info={"version": "hunter2"})
    with pytest.raises(ValueError) as excinfo:
        check_openapi_compatibility(make_openapi(), live)
    assert "hunter2" not in str(excinfo.value)


def test_verify_matching_pin_is_dispatchable():
    verdict = verify_version_pin(make_pin(), MANIFEST, make_openapi())
    assert verdict == PinVerdict(skill="search", version="1.4.0", problems=())
    assert verdict.dispatchable is True


def test_verify_checksum_mismatch_blocks_dispatch():
    verdict = verify_version_pin(make_pin(), MANIFEST + b" ", make_openapi())
    assert verdict.dispatchable is False
    assert verdict.problems == ("manifest_sha256: manifest checksum does not match pin",)


def test_verify_combines_checksum_and_schema_problems_sorted():
    live = make_openapi(openapi="3.1.0")
    del live["paths"]["/items/{id}"]
    verdict = verify_version_pin(make_pin(), b"tampered", live)
    assert verdict.problems == (
        "GET /items/{id}: operation removed",
        "manifest_sha256: manifest checksum does not match pin",
        "openapi: dialect changed from 3.0 to 3.1",
    )


def test_verify_is_deterministic_and_does_not_mutate_inputs():
    pin, live = make_pin(), make_openapi()
    pin_before, live_before = copy.deepcopy(pin), copy.deepcopy(live)
    first = verify_version_pin(pin, MANIFEST, live)
    second = verify_version_pin(pin, MANIFEST, live)
    assert first == second
    assert pin == pin_before and live == live_before


@pytest.mark.parametrize(
    "pin, message",
    [
        ([], r"pin: must be an object"),
        (make_pin(extra=1), r"pin: unknown fields extra"),
        ({"skill": "search"}, r"pin: missing fields version, manifest_sha256, openapi"),
        (make_pin(skill="Search!"), r"pin\.skill: must be a lowercase identifier"),
        (make_pin(skill=""), r"pin\.skill: must be a lowercase identifier"),
        (make_pin(version="1.4"), r"pin\.version: must be a MAJOR\.MINOR\.PATCH"),
        (make_pin(version="01.4.0"), r"pin\.version: must be a MAJOR\.MINOR\.PATCH"),
        (make_pin(version="1.4.0\n"), r"pin\.version: must be a MAJOR\.MINOR\.PATCH"),
        (make_pin(skill="search\n"), r"pin\.skill: must be a lowercase identifier"),
        (make_pin(manifest_sha256="ab" * 32 + "\n"), r"pin\.manifest_sha256: must be 64"),
        (make_pin(manifest_sha256="ab" * 31), r"pin\.manifest_sha256: must be 64"),
        (make_pin(manifest_sha256="AB" * 32), r"pin\.manifest_sha256: must be 64"),
        (make_pin(manifest_sha256=None), r"pin\.manifest_sha256: must be 64"),
        (make_pin(openapi="{}"), r"pinned: must be an object"),
    ],
)
def test_verify_rejects_malformed_pin(pin, message):
    with pytest.raises(ValueError, match=message):
        verify_version_pin(pin, MANIFEST, make_openapi())


def test_verify_rejects_non_bytes_manifest():
    with pytest.raises(ValueError, match="manifest: must be bytes"):
        verify_version_pin(make_pin(), MANIFEST.decode(), make_openapi())
