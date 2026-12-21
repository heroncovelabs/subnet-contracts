"""Deterministic tests for the partner wave spend ledger."""

import dataclasses

import pytest

from subnet_contracts.partner_wave_budget_ledger import (
    ACCEPTED,
    OPEN,
    PRIVATE_REPO,
    PUBLIC_REPO,
    REJECTED,
    SIGN_OFF,
    PartnerWaveBudgetLedger,
    WaveJob,
)

PUBLIC = "example-org/public-tools"
PRIVATE = "example-org/private-service"


def _ledger():
    ledger = PartnerWaveBudgetLedger()
    ledger.register_repo(PUBLIC, PUBLIC_REPO)
    ledger.register_repo(PRIVATE, PRIVATE_REPO)
    return ledger


def _populated():
    ledger = _ledger()
    ledger.set_wave_budget(PUBLIC, 1, 1000)
    ledger.quote("job-a", PUBLIC, 1, 400)
    ledger.quote("job-b", PUBLIC, 1, 300)
    ledger.quote("job-c", PUBLIC, 2, 500)
    ledger.quote("job-d", PRIVATE, 1, 250)
    ledger.accept("job-a", 350)
    ledger.reject("job-b")
    ledger.accept("job-d", 250)
    return ledger


def test_quote_accept_reject_lifecycle():
    ledger = _ledger()
    quoted = ledger.quote("job-1", PUBLIC, 1, 500)
    assert quoted == WaveJob("job-1", PUBLIC, 1, 500, OPEN, 0)

    accepted = ledger.accept("job-1", 420)
    assert accepted.status == ACCEPTED
    assert accepted.settled == 420
    assert ledger.job("job-1") == accepted

    ledger.quote("job-2", PUBLIC, 1, 300)
    rejected = ledger.reject("job-2")
    assert rejected.status == REJECTED
    assert rejected.settled == 0


def test_jobs_are_immutable_records():
    ledger = _ledger()
    job = ledger.quote("job-1", PUBLIC, 1, 100)
    with pytest.raises(dataclasses.FrozenInstanceError):
        job.settled = 50
    ledger.accept("job-1", 50)
    assert job.status == OPEN


def test_settlement_may_equal_ceiling_or_zero():
    ledger = _ledger()
    ledger.quote("full", PUBLIC, 1, 200)
    ledger.quote("free", PUBLIC, 1, 200)
    assert ledger.accept("full", 200).settled == 200
    assert ledger.accept("free", 0).settled == 0


def test_settlement_above_ceiling_is_refused():
    ledger = _ledger()
    ledger.quote("job-1", PUBLIC, 1, 200)
    with pytest.raises(ValueError, match="exceeds quoted ceiling"):
        ledger.accept("job-1", 201)
    assert ledger.job("job-1").status == OPEN


@pytest.mark.parametrize("close", ["accept", "reject"])
def test_closed_jobs_cannot_be_closed_again(close):
    ledger = _ledger()
    ledger.quote("job-1", PUBLIC, 1, 200)
    ledger.reject("job-1")
    with pytest.raises(ValueError, match="already rejected"):
        if close == "accept":
            ledger.accept("job-1", 10)
        else:
            ledger.reject("job-1")


def test_duplicate_job_id_is_refused():
    ledger = _ledger()
    ledger.quote("job-1", PUBLIC, 1, 200)
    with pytest.raises(ValueError, match="already quoted"):
        ledger.quote("job-1", PRIVATE, 2, 100)


def test_unknown_job_raises_key_error():
    ledger = _ledger()
    with pytest.raises(KeyError):
        ledger.job("missing")
    with pytest.raises(KeyError):
        ledger.accept("missing", 1)
    with pytest.raises(KeyError):
        ledger.reject("missing")


def test_unregistered_repo_raises_key_error():
    ledger = _ledger()
    with pytest.raises(KeyError, match="unregistered repo"):
        ledger.quote("job-1", "example-org/unknown", 1, 100)
    with pytest.raises(KeyError, match="unregistered repo"):
        ledger.set_wave_budget("example-org/unknown", 1, 100)


def test_register_repo_visibility_rules():
    ledger = _ledger()
    ledger.register_repo(PUBLIC, PUBLIC_REPO)
    with pytest.raises(ValueError, match="already registered as a public repo"):
        ledger.register_repo(PUBLIC, PRIVATE_REPO)
    with pytest.raises(ValueError, match="visibility must be one of"):
        ledger.register_repo("example-org/other", "internal")
    with pytest.raises(TypeError):
        ledger.register_repo("example-org/other", None)


@pytest.mark.parametrize("repo", ["", "   "])
def test_blank_repo_name_is_refused(repo):
    with pytest.raises(ValueError, match="repo must be a non-empty string"):
        PartnerWaveBudgetLedger().register_repo(repo, PUBLIC_REPO)


@pytest.mark.parametrize(
    ("job_id", "wave", "ceiling", "error"),
    [
        (7, 1, 100, TypeError),
        ("", 1, 100, ValueError),
        ("job", "1", 100, TypeError),
        ("job", True, 100, TypeError),
        ("job", 0, 100, ValueError),
        ("job", -1, 100, ValueError),
        ("job", 1, 1.5, TypeError),
        ("job", 1, False, TypeError),
        ("job", 1, -1, ValueError),
    ],
)
def test_quote_rejects_invalid_input(job_id, wave, ceiling, error):
    ledger = _ledger()
    with pytest.raises(error):
        ledger.quote(job_id, PUBLIC, wave, ceiling)
    assert ledger.summary()["totals"]["quoted_ceiling"] == 0


@pytest.mark.parametrize(("amount", "error"), [(-1, ValueError), (2.0, TypeError), (None, TypeError)])
def test_accept_rejects_invalid_amount(amount, error):
    ledger = _ledger()
    ledger.quote("job-1", PUBLIC, 1, 100)
    with pytest.raises(error):
        ledger.accept("job-1", amount)
    assert ledger.job("job-1").status == OPEN


def test_wave_budget_caps_open_and_settled_exposure():
    ledger = _ledger()
    ledger.set_wave_budget(PUBLIC, 1, 1000)
    ledger.quote("job-a", PUBLIC, 1, 600)
    with pytest.raises(ValueError, match="remaining budget 400"):
        ledger.quote("job-b", PUBLIC, 1, 401)
    ledger.quote("job-b", PUBLIC, 1, 400)

    ledger.accept("job-a", 450)
    ledger.quote("job-c", PUBLIC, 1, 150)
    with pytest.raises(ValueError, match="remaining budget 0"):
        ledger.quote("job-d", PUBLIC, 1, 1)

    ledger.reject("job-b")
    ledger.quote("job-d", PUBLIC, 1, 400)


def test_wave_budget_is_scoped_to_repo_and_wave():
    ledger = _ledger()
    ledger.set_wave_budget(PUBLIC, 1, 100)
    ledger.quote("other-wave", PUBLIC, 2, 5000)
    ledger.quote("other-repo", PRIVATE, 1, 5000)


def test_wave_budget_cannot_drop_below_commitments():
    ledger = _ledger()
    ledger.quote("job-a", PUBLIC, 1, 600)
    with pytest.raises(ValueError, match="below committed spend 600"):
        ledger.set_wave_budget(PUBLIC, 1, 599)
    ledger.set_wave_budget(PUBLIC, 1, 600)
    with pytest.raises(ValueError):
        ledger.set_wave_budget(PUBLIC, 1, -1)
    with pytest.raises(TypeError):
        ledger.set_wave_budget(PUBLIC, 1, "600")


def test_summary_totals_per_wave_and_repo():
    summary = _populated().summary()
    assert [entry["repo"] for entry in summary["repos"]] == [PRIVATE, PUBLIC]

    private, public = summary["repos"]
    assert private["visibility"] == PRIVATE_REPO
    assert public["visibility"] == PUBLIC_REPO

    wave_one, wave_two = public["waves"]
    assert wave_one == {
        "wave": 1,
        "budget": 1000,
        "quoted_ceiling": 700,
        "settled": 350,
        "open_ceiling": 0,
        "released_ceiling": 350,
        "open_count": 0,
        "accepted_count": 1,
        "rejected_count": 1,
    }
    assert wave_two == {
        "wave": 2,
        "budget": None,
        "quoted_ceiling": 500,
        "settled": 0,
        "open_ceiling": 500,
        "released_ceiling": 0,
        "open_count": 1,
        "accepted_count": 0,
        "rejected_count": 0,
    }
    assert public["totals"]["quoted_ceiling"] == 1200
    assert public["totals"]["settled"] == 350
    assert private["totals"]["settled"] == 250
    assert summary["totals"] == {
        "quoted_ceiling": 1450,
        "settled": 600,
        "open_ceiling": 500,
        "released_ceiling": 350,
        "open_count": 1,
        "accepted_count": 2,
        "rejected_count": 1,
    }


def test_summary_lists_budgeted_waves_and_idle_repos():
    ledger = _ledger()
    ledger.set_wave_budget(PRIVATE, 3, 900)
    summary = ledger.summary()
    private, public = summary["repos"]
    assert private["waves"][0]["wave"] == 3
    assert private["waves"][0]["budget"] == 900
    assert private["waves"][0]["quoted_ceiling"] == 0
    assert public["waves"] == []


def test_summary_is_order_independent_and_repeatable():
    first = _populated()
    second = PartnerWaveBudgetLedger()
    second.register_repo(PRIVATE, PRIVATE_REPO)
    second.register_repo(PUBLIC, PUBLIC_REPO)
    second.quote("job-d", PRIVATE, 1, 250)
    second.quote("job-c", PUBLIC, 2, 500)
    second.quote("job-b", PUBLIC, 1, 300)
    second.quote("job-a", PUBLIC, 1, 400)
    second.set_wave_budget(PUBLIC, 1, 1000)
    second.accept("job-d", 250)
    second.reject("job-b")
    second.accept("job-a", 350)
    assert first.summary() == second.summary()
    assert first.summary() == first.summary()
    assert first.render_report() == second.render_report()


def test_summary_returns_fresh_copies():
    ledger = _populated()
    summary = ledger.summary()
    summary["totals"]["settled"] = -1
    summary["repos"].clear()
    assert ledger.summary()["totals"]["settled"] == 600


def test_render_report_is_signed_and_uses_repo_terminology():
    report = _populated().render_report()
    assert report.splitlines()[-1] == f"-- {SIGN_OFF}"
    assert SIGN_OFF == "The Ormas team"
    assert f"{PUBLIC} (public repo)" in report
    assert f"{PRIVATE} (private repo)" in report
    assert (
        "  wave 1: quoted 700, settled 350, open 0, accepted 1, rejected 1, budget 1000"
        in report
    )
    assert "  wave 2: quoted 500, settled 0, open 500, accepted 0, rejected 0, budget none" in report
    assert "Total quoted 1450, settled 600, open 500" in report
    assert report.endswith("\n")
