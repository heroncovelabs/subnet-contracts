"""Deterministic tests for the approval -> Graded contract -> receipt linkage."""

import itertools

import pytest

from subnet_contracts.arbos_approval_receipt_link import (
    LinkIssue,
    SpendLink,
    validate_approval_receipt_links,
)

DIGEST_A = "a" * 64
DIGEST_B = "b" * 64
DIGEST_C = "c" * 64


def approval(grant_id="grant-1", digest=DIGEST_A):
    return {"grant_id": grant_id, "contract_digest": digest}


def contract(digest=DIGEST_A, grant_id="grant-1"):
    return {"contract_digest": digest, "grant_id": grant_id}


def receipt(receipt_id="rcpt-1", digest=DIGEST_A, grant_id="grant-1", status="settled"):
    return {"receipt_id": receipt_id, "contract_digest": digest, "grant_id": grant_id, "status": status}


def codes(report):
    return [issue.code for issue in report.issues]


# --- happy paths --------------------------------------------------------


def test_fully_linked_chain_is_ok():
    report = validate_approval_receipt_links([approval()], [contract()], [receipt()])

    assert report.ok is True
    assert report.links == (SpendLink("grant-1", DIGEST_A, "rcpt-1", "settled"),)
    assert report.to_dict() == {
        "ok": True,
        "links": [
            {"grant_id": "grant-1", "contract_digest": DIGEST_A, "receipt_id": "rcpt-1", "state": "settled"}
        ],
        "issues": [],
    }


def test_link_states_for_prepared_and_unprepared_grants():
    report = validate_approval_receipt_links(
        [approval("grant-2", DIGEST_B), approval("grant-1", DIGEST_A)],
        [contract(DIGEST_A, "grant-1")],
        [],
    )

    assert report.ok is True
    assert report.links == (
        SpendLink("grant-1", DIGEST_A, None, "prepared"),
        SpendLink("grant-2", DIGEST_B, None, "unprepared"),
    )


def test_empty_inputs_are_ok():
    report = validate_approval_receipt_links([], [], [])

    assert report.ok is True
    assert report.to_dict() == {"ok": True, "links": [], "issues": []}


def test_status_is_case_and_whitespace_insensitive():
    report = validate_approval_receipt_links([approval()], [contract()], [receipt(status="  SETTLED ")])

    assert report.ok is True
    assert report.links[0].state == "settled"


def test_extra_keys_are_ignored_and_inputs_not_mutated():
    approvals = [dict(approval(), note="public repo")]
    contracts = [dict(contract(), source="private repo")]
    receipts = [dict(receipt(), memo="Graded")]
    snapshot = [dict(r) for r in approvals + contracts + receipts]

    report = validate_approval_receipt_links(approvals, contracts, receipts)

    assert report.ok is True
    assert approvals + contracts + receipts == snapshot
    assert "public repo" not in repr(report.to_dict())


def test_input_order_does_not_change_report():
    approvals = [approval("grant-1", DIGEST_A), approval("grant-2", DIGEST_B), approval("grant-3", DIGEST_C)]
    contracts = [contract(DIGEST_A, "grant-1"), contract(DIGEST_B, "grant-9")]
    receipts = [receipt("rcpt-1", DIGEST_A), receipt("rcpt-2", DIGEST_A), receipt("rcpt-3", DIGEST_C)]
    expected = validate_approval_receipt_links(approvals, contracts, receipts).to_dict()

    for a, c, r in itertools.product(
        itertools.permutations(approvals), itertools.permutations(contracts), itertools.permutations(receipts)
    ):
        assert validate_approval_receipt_links(a, c, r).to_dict() == expected


def test_accepts_generators_and_tuples():
    report = validate_approval_receipt_links(iter([approval()]), (contract(),), (r for r in [receipt()]))

    assert report.ok is True


# --- linkage issues -----------------------------------------------------


def test_digest_mismatch_when_contract_claims_other_grant():
    report = validate_approval_receipt_links(
        [approval("grant-1", DIGEST_A)], [contract(DIGEST_A, "grant-2")], []
    )

    assert report.ok is False
    assert report.issues == (
        LinkIssue("contract_without_grant", DIGEST_A, "no approval for grant-2"),
        LinkIssue("digest_mismatch", "grant-1", f"contract {DIGEST_A} claims grant grant-2"),
    )
    assert report.links == (SpendLink("grant-1", DIGEST_A, None, "unprepared"),)


def test_contract_without_grant():
    report = validate_approval_receipt_links([], [contract(DIGEST_A, "grant-7")], [])

    assert report.issues == (LinkIssue("contract_without_grant", DIGEST_A, "no approval for grant-7"),)


def test_contract_not_approved_when_grant_approved_other_digest():
    report = validate_approval_receipt_links(
        [approval("grant-1", DIGEST_A)], [contract(DIGEST_B, "grant-1")], []
    )

    assert report.issues == (
        LinkIssue("contract_not_approved", DIGEST_B, f"grant grant-1 approved {DIGEST_A}"),
    )
    assert report.links == (SpendLink("grant-1", DIGEST_A, None, "unprepared"),)


def test_receipt_without_contract():
    report = validate_approval_receipt_links([approval()], [contract()], [receipt(digest=DIGEST_B)])

    assert report.issues == (LinkIssue("receipt_without_contract", "rcpt-1", f"no prepared contract {DIGEST_B}"),)
    assert report.links[0].state == "prepared"


def test_receipt_grant_mismatch():
    report = validate_approval_receipt_links([approval()], [contract()], [receipt(grant_id="grant-2")])

    assert report.issues == (
        LinkIssue("receipt_grant_mismatch", "rcpt-1", "receipt grant grant-2 != contract grant grant-1"),
    )
    assert report.links[0].receipt_id is None


def test_receipt_not_settled():
    report = validate_approval_receipt_links([approval()], [contract()], [receipt(status="pending")])

    assert codes(report) == ["receipt_not_settled"]
    assert report.links[0].state == "prepared"


def test_contract_settled_twice_reports_and_links_smallest_receipt():
    report = validate_approval_receipt_links(
        [approval()], [contract()], [receipt("rcpt-b"), receipt("rcpt-a")]
    )

    assert report.issues == (LinkIssue("contract_settled_twice", DIGEST_A, "settled by rcpt-a, rcpt-b"),)
    assert report.links == (SpendLink("grant-1", DIGEST_A, "rcpt-a", "settled"),)


def test_duplicates_are_reported_once_and_first_record_wins():
    report = validate_approval_receipt_links(
        [approval(), approval(), approval(digest=DIGEST_B)],
        [contract(), contract(grant_id="grant-2")],
        [receipt(), receipt(digest=DIGEST_C)],
    )

    assert report.issues == (
        LinkIssue("duplicate_contract_digest", DIGEST_A, "contract prepared more than once"),
        LinkIssue("duplicate_grant_id", "grant-1", "grant approved more than once"),
        LinkIssue("duplicate_receipt_id", "rcpt-1", "receipt recorded more than once"),
    )
    assert report.links == (SpendLink("grant-1", DIGEST_A, "rcpt-1", "settled"),)


def test_report_is_immutable():
    report = validate_approval_receipt_links([approval()], [contract()], [receipt()])

    with pytest.raises(AttributeError):
        report.links = ()  # type: ignore[misc]


# --- invalid input ------------------------------------------------------


@pytest.mark.parametrize("value", [None, 5, "grants", b"grants", {"grant_id": "grant-1"}])
def test_collection_must_be_iterable_of_mappings(value):
    with pytest.raises(TypeError, match="approvals: must be an iterable of mappings"):
        validate_approval_receipt_links(value, [], [])


def test_record_must_be_mapping():
    with pytest.raises(TypeError, match=r"contracts\[1\]: must be a mapping"):
        validate_approval_receipt_links([], [contract(), ["not", "a", "mapping"]], [])


@pytest.mark.parametrize(
    "record, message",
    [
        ({"contract_digest": DIGEST_A}, r"approvals\[0\]\.grant_id: is required"),
        ({"grant_id": "grant-1"}, r"approvals\[0\]\.contract_digest: is required"),
        ({"grant_id": "", "contract_digest": DIGEST_A}, r"approvals\[0\]\.grant_id: must be 1-128"),
        ({"grant_id": "-grant", "contract_digest": DIGEST_A}, r"approvals\[0\]\.grant_id: must be 1-128"),
        ({"grant_id": "grant 1", "contract_digest": DIGEST_A}, r"approvals\[0\]\.grant_id: must be 1-128"),
        ({"grant_id": "g" * 129, "contract_digest": DIGEST_A}, r"approvals\[0\]\.grant_id: must be 1-128"),
        ({"grant_id": "grant-1\n", "contract_digest": DIGEST_A}, r"approvals\[0\]\.grant_id: must be 1-128"),
        ({"grant_id": "grant-1", "contract_digest": "A" * 64}, r"contract_digest: must be a lowercase"),
        ({"grant_id": "grant-1", "contract_digest": "a" * 63}, r"contract_digest: must be a lowercase"),
        ({"grant_id": "grant-1", "contract_digest": "sha256:" + "a" * 64}, r"contract_digest: must be"),
    ],
)
def test_invalid_approval_values(record, message):
    with pytest.raises(ValueError, match=message):
        validate_approval_receipt_links([record], [], [])


def test_identifier_at_max_length_is_accepted():
    grant_id = "g" * 128
    report = validate_approval_receipt_links([approval(grant_id)], [contract(grant_id=grant_id)], [])

    assert report.links[0].grant_id == grant_id


@pytest.mark.parametrize("field", ["grant_id", "contract_digest"])
def test_non_string_fields_raise_type_error(field):
    record = contract()
    record[field] = 42
    with pytest.raises(TypeError, match=rf"contracts\[0\]\.{field}: must be a string"):
        validate_approval_receipt_links([], [record], [])


@pytest.mark.parametrize(
    "overrides, error, message",
    [
        ({"receipt_id": None}, TypeError, r"receipts\[0\]\.receipt_id: must be a string"),
        ({"receipt_id": "rcpt/1"}, ValueError, r"receipts\[0\]\.receipt_id: must be 1-128"),
        ({"status": "   "}, ValueError, r"receipts\[0\]\.status: must not be empty"),
        ({"status": True}, TypeError, r"receipts\[0\]\.status: must be a string"),
        ({"grant_id": "bad grant"}, ValueError, r"receipts\[0\]\.grant_id: must be 1-128"),
    ],
)
def test_invalid_receipt_values(overrides, error, message):
    with pytest.raises(error, match=message):
        validate_approval_receipt_links([], [], [dict(receipt(), **overrides)])


def test_missing_receipt_status_is_rejected():
    record = receipt()
    del record["status"]
    with pytest.raises(ValueError, match=r"receipts\[0\]\.status: is required"):
        validate_approval_receipt_links([], [], [record])
