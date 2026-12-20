import pytest

from subnet_contracts.infra_change_order_justification import ChangeOrder, audit_order


def mk(base=100.0, req=110.0, just="Unforeseen soil", ev=True):
    return ChangeOrder("CO-1", base, req, just, ev)


def test_delta_math_and_row():
    row = audit_order(mk(base=300, req=310))
    assert row.order_id == "CO-1"
    assert row.cost_delta_pct == 3.33
    assert row.justified is True


def test_negative_delta():
    row = audit_order(mk(req=90))
    assert row.cost_delta_pct == -10.0
    assert row.severity == "acceptable"


@pytest.mark.parametrize(
    "req,sev",
    [(104.99, "acceptable"), (105, "minor"), (115, "minor"), (115.01, "major"), (150, "major")],
)
def test_severity_boundaries(req, sev):
    assert audit_order(mk(req=req)).severity == sev


@pytest.mark.parametrize("just", ["", "   ", "\n\t"])
def test_blank_justification(just):
    with pytest.raises(ValueError):
        audit_order(mk(just=just))


def test_missing_scope_evidence():
    with pytest.raises(ValueError):
        audit_order(mk(ev=False))


@pytest.mark.parametrize("base", [0, -5])
def test_invalid_base(base):
    with pytest.raises(ValueError):
        audit_order(mk(base=base))


def test_invalid_types():
    with pytest.raises(ValueError):
        audit_order(mk(req="10"))
    with pytest.raises(ValueError):
        audit_order(mk(req=-1))
