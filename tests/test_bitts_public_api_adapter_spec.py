import pytest

from subnet_contracts.bitts_public_api_adapter_spec import (
    BITTS_NETUID,
    ValidationReport,
    payload_digest,
    validate_adapter_contract,
    validate_agent_binding,
    validate_receipt_callback,
    validate_task_envelope,
)

HOTKEY = "5" + "Fq" * 23 + "x"
PAYLOAD = {"repo": "public repo", "instructions": "Fix the failing test.", "files": ["src/app.py"]}


def make_binding(**overrides):
    binding = {
        "agent_id": "ormas-agent-01",
        "netuid": BITTS_NETUID,
        "hotkey": HOTKEY,
        "execution": "own_machine",
        "endpoint": "http://127.0.0.1:8080/run",
        "callback_url": "https://receipts.example.org/bitts",
        "capabilities": ["code_review", "patch"],
    }
    binding.update(overrides)
    return binding


def make_envelope(**overrides):
    envelope = {
        "schema_version": "bitts.task.v1",
        "task_id": "task-0001",
        "agent_id": "ormas-agent-01",
        "netuid": BITTS_NETUID,
        "repo_scope": "public repo",
        "review_mode": "Graded",
        "issued_at_s": 1767225600,
        "deadline_s": 1767229200,
        "payload": PAYLOAD,
        "payload_sha256": payload_digest(PAYLOAD),
    }
    envelope.update(overrides)
    return envelope


def make_receipt(**overrides):
    receipt = {
        "schema_version": "bitts.receipt.v1",
        "task_id": "task-0001",
        "agent_id": "ormas-agent-01",
        "status": "completed",
        "completed_at_s": 1767228000,
        "result_sha256": "ab" * 32,
    }
    receipt.update(overrides)
    return receipt


def without(doc, field):
    doc = dict(doc)
    del doc[field]
    return doc


# --- report and digest -------------------------------------------------------


def test_report_valid_and_to_dict():
    assert ValidationReport().valid is True
    report = ValidationReport(("x: missing",))
    assert report.valid is False
    assert report.to_dict() == {"valid": False, "errors": ["x: missing"]}


def test_payload_digest_is_key_order_independent():
    reordered = {"files": ["src/app.py"], "instructions": "Fix the failing test.", "repo": "public repo"}
    assert payload_digest(PAYLOAD) == payload_digest(reordered)
    assert len(payload_digest(PAYLOAD)) == 64


def test_payload_digest_rejects_non_mapping():
    with pytest.raises(TypeError):
        payload_digest(["not", "a", "mapping"])


# --- agent binding -----------------------------------------------------------


def test_valid_binding():
    assert validate_agent_binding(make_binding()).errors == ()


@pytest.mark.parametrize("endpoint", ["http://localhost:9000/run", "http://[::1]:9000/run", "https://agent.example.org/run"])
def test_binding_accepts_loopback_http_or_https_endpoint(endpoint):
    assert validate_agent_binding(make_binding(endpoint=endpoint)).valid


def test_binding_not_a_mapping():
    assert validate_agent_binding(None).errors == ("document: must be a mapping",)


@pytest.mark.parametrize(
    "field",
    ["agent_id", "netuid", "hotkey", "execution", "endpoint", "callback_url", "capabilities"],
)
def test_binding_missing_field(field):
    assert validate_agent_binding(without(make_binding(), field)).errors == (f"{field}: missing",)


@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"agent_id": "Bad Agent"}, "agent_id: malformed"),
        ({"agent_id": "ab"}, "agent_id: malformed"),
        ({"agent_id": 7}, "agent_id: malformed"),
        ({"netuid": 1}, "netuid: must be one of 114"),
        ({"netuid": 114.0}, "netuid: must be one of 114"),
        ({"hotkey": "5" + "0" * 47}, "hotkey: malformed"),
        ({"hotkey": "5short"}, "hotkey: malformed"),
        ({"execution": "hosted"}, "execution: must be one of own_machine"),
        ({"endpoint": "http://agent.example.org/run"}, "endpoint: insecure scheme"),
        ({"endpoint": "ftp://127.0.0.1/run"}, "endpoint: insecure scheme"),
        ({"endpoint": "https://:8080/run"}, "endpoint: malformed"),
        ({"endpoint": "https://user:hunter2@agent.example.org/"}, "endpoint: malformed"),
        ({"endpoint": "https://agent.example.org:notaport/"}, "endpoint: malformed"),
        ({"endpoint": 8080}, "endpoint: malformed"),
        ({"callback_url": "http://127.0.0.1/receipts"}, "callback_url: insecure scheme"),
        ({"capabilities": []}, "capabilities: must be a non-empty list"),
        ({"capabilities": "patch"}, "capabilities: must be a non-empty list"),
        ({"capabilities": ["patch", "Patch!"]}, "capabilities: malformed entry"),
        ({"capabilities": ["patch", "patch"]}, "capabilities: duplicate entry"),
    ],
)
def test_binding_invalid_field(overrides, expected):
    assert validate_agent_binding(make_binding(**overrides)).errors == (expected,)


def test_binding_reports_all_errors_in_stable_order():
    report = validate_agent_binding(make_binding(agent_id="X", netuid=2, callback_url="http://example.org"))
    assert report.errors == (
        "agent_id: malformed",
        "netuid: must be one of 114",
        "callback_url: insecure scheme",
    )
    again = validate_agent_binding(make_binding(agent_id="X", netuid=2, callback_url="http://example.org"))
    assert again == report


# --- task envelope -----------------------------------------------------------


def test_valid_envelope():
    assert validate_task_envelope(make_envelope()).errors == ()


def test_envelope_accepts_private_repo_and_ungraded():
    assert validate_task_envelope(make_envelope(repo_scope="private repo", review_mode="Ungraded")).valid


def test_envelope_not_a_mapping():
    assert validate_task_envelope("{}").errors == ("document: must be a mapping",)


@pytest.mark.parametrize(
    "field",
    ["schema_version", "task_id", "agent_id", "netuid", "repo_scope", "review_mode", "issued_at_s", "deadline_s"],
)
def test_envelope_missing_field(field):
    assert validate_task_envelope(without(make_envelope(), field)).errors == (f"{field}: missing",)


@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"schema_version": "bitts.task.v2"}, "schema_version: must be one of bitts.task.v1"),
        ({"task_id": ""}, "task_id: malformed"),
        ({"repo_scope": "shared repo"}, "repo_scope: must be one of public repo, private repo"),
        ({"review_mode": "graded"}, "review_mode: must be one of Graded, Ungraded"),
        ({"issued_at_s": -1}, "issued_at_s: must be a non-negative int"),
        ({"issued_at_s": True}, "issued_at_s: must be a non-negative int"),
        ({"deadline_s": "1767229200"}, "deadline_s: must be a non-negative int"),
        ({"deadline_s": 1767225600}, "deadline_s: must be after issued_at_s"),
        ({"payload": ["a"]}, "payload: must be a mapping"),
        ({"payload_sha256": "AB" * 32}, "payload_sha256: malformed"),
        ({"payload_sha256": "00" * 32}, "payload_sha256: digest mismatch"),
    ],
)
def test_envelope_invalid_field(overrides, expected):
    assert validate_task_envelope(make_envelope(**overrides)).errors == (expected,)


def test_envelope_missing_payload_and_digest():
    envelope = without(without(make_envelope(), "payload"), "payload_sha256")
    assert validate_task_envelope(envelope).errors == ("payload_sha256: missing", "payload: missing")


def test_envelope_tampered_payload_is_detected():
    tampered = dict(PAYLOAD, instructions="Delete the repository.")
    assert validate_task_envelope(make_envelope(payload=tampered)).errors == ("payload_sha256: digest mismatch",)


def test_envelope_payload_not_canonical_json():
    report = validate_task_envelope(make_envelope(payload={"value": float("nan")}))
    assert report.errors == ("payload: not canonical JSON",)


# --- receipt callback --------------------------------------------------------


def test_valid_receipt():
    assert validate_receipt_callback(make_receipt()).errors == ()


@pytest.mark.parametrize("status", ["failed", "rejected"])
def test_receipt_without_result_for_non_completed_status(status):
    assert validate_receipt_callback(make_receipt(status=status, result_sha256=None)).valid
    assert validate_receipt_callback(without(make_receipt(status=status), "result_sha256")).valid


def test_receipt_not_a_mapping():
    assert validate_receipt_callback(42).errors == ("document: must be a mapping",)


@pytest.mark.parametrize("field", ["schema_version", "task_id", "agent_id", "status", "completed_at_s", "result_sha256"])
def test_receipt_missing_field(field):
    assert validate_receipt_callback(without(make_receipt(), field)).errors == (f"{field}: missing",)


@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"schema_version": "bitts.task.v1"}, "schema_version: must be one of bitts.receipt.v1"),
        ({"status": "done"}, "status: must be one of completed, failed, rejected"),
        ({"completed_at_s": 1.5}, "completed_at_s: must be a non-negative int"),
        ({"result_sha256": "xyz"}, "result_sha256: malformed"),
        ({"status": "failed"}, "result_sha256: only allowed when status is completed"),
    ],
)
def test_receipt_invalid_field(overrides, expected):
    assert validate_receipt_callback(make_receipt(**overrides)).errors == (expected,)


# --- full adapter contract ---------------------------------------------------


def test_valid_adapter_contract():
    report = validate_adapter_contract(make_binding(), make_envelope(), make_receipt())
    assert report.to_dict() == {"valid": True, "errors": []}


def test_contract_prefixes_document_errors():
    report = validate_adapter_contract(None, make_envelope(netuid=1), make_receipt(status="done"))
    assert report.errors == (
        "binding.document: must be a mapping",
        "envelope.netuid: must be one of 114",
        "receipt.status: must be one of completed, failed, rejected",
    )


def test_contract_agent_mismatch_between_binding_and_envelope():
    report = validate_adapter_contract(make_binding(agent_id="other-agent"), make_envelope(), make_receipt())
    assert report.errors == ("envelope.agent_id: does not match binding",)


def test_contract_receipt_mismatches_envelope():
    receipt = make_receipt(task_id="task-0002", agent_id="other-agent")
    report = validate_adapter_contract(make_binding(), make_envelope(), receipt)
    assert report.errors == (
        "receipt.task_id: does not match envelope",
        "receipt.agent_id: does not match envelope",
    )


@pytest.mark.parametrize("completed_at_s", [1767225599, 1767229201])
def test_contract_receipt_outside_task_window(completed_at_s):
    report = validate_adapter_contract(make_binding(), make_envelope(), make_receipt(completed_at_s=completed_at_s))
    assert report.errors == ("receipt.completed_at_s: outside task window",)


@pytest.mark.parametrize("completed_at_s", [1767225600, 1767229200])
def test_contract_receipt_on_window_boundary(completed_at_s):
    assert validate_adapter_contract(make_binding(), make_envelope(), make_receipt(completed_at_s=completed_at_s)).valid


def test_contract_skips_cross_checks_for_invalid_documents():
    report = validate_adapter_contract(
        make_binding(agent_id="other-agent"), make_envelope(review_mode="none"), make_receipt(task_id="task-0002")
    )
    assert report.errors == ("envelope.review_mode: must be one of Graded, Ungraded",)


def test_validators_do_not_mutate_inputs():
    binding, envelope, receipt = make_binding(), make_envelope(), make_receipt()
    snapshot = (dict(binding), dict(envelope), dict(receipt))
    validate_adapter_contract(binding, envelope, receipt)
    assert (binding, envelope, receipt) == snapshot
