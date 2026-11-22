from decimal import Decimal as D

import pytest

from yoraito_expenses import policy as pol
from yoraito_expenses import states


def test_cannot_skip_states():
    with pytest.raises(states.TransitionError):
        states.check_transition("draft", "pay")
    with pytest.raises(states.TransitionError):
        states.check_transition("paid", "void")
    assert states.check_transition("rejected", "resubmit") == "draft"


def test_levels_by_amount():
    p = pol.Policy()
    assert pol.required_levels(D("100"), p) == ["manager"]
    assert pol.required_levels(D("501"), p) == ["manager", "finance"]
    assert pol.required_levels(D("5001"), p) == ["manager", "finance", "cfo"]


def test_auto_approve_below_limit():
    p = pol.Policy(auto_approve_limit=D("50"))
    assert pol.required_levels(D("50"), p) == []
    assert pol.required_levels(D("50.01"), p) == ["manager"]


def test_budget_breach_adds_finance_and_blocks_auto_approve():
    p = pol.Policy(auto_approve_limit=D("50"))
    over = pol.BudgetStatus(amount=D("1000"), committed=D("1000"))
    assert pol.required_levels(D("20"), p, over) == ["manager", "finance"]


def test_flags():
    p = pol.Policy(category_limits={"meals": D("100")})
    flags = pol.policy_flags(D("150"), "meals", False, p, pol.BudgetStatus(D("1000"), D("850")))
    assert len(flags) == 3


def test_segregation_of_duties():
    p = pol.Policy()
    with pytest.raises(pol.PolicyError):
        pol.check_can_approve("alice", "alice", [], {"manager"}, "manager", p)
    with pytest.raises(pol.PolicyError):
        pol.check_can_approve("bob", "alice", ["bob"], {"manager", "finance"}, "finance", p)
    with pytest.raises(pol.PolicyError):
        pol.check_can_approve("bob", "alice", [], {"employee"}, "manager", p)
    pol.check_can_approve("alice", "alice", [], {"manager"}, "manager", pol.Policy(segregation_of_duties=False))
