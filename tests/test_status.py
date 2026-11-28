"""The match_status state machine, including every transition it must refuse."""

from __future__ import annotations

import pytest

from mapping import status

ALL = status.STATUSES


def test_five_statuses_declared():
    assert set(status.STATUSES) == {
        "unmatched", "suggested", "confirmed", "conflict", "ignored"
    }


def test_unionid_constant_matches_the_rules_module():
    from mapping import rules
    assert status.L1_UNIONID == rules.L1_UNIONID


def test_happy_path_suggestion_then_employee_confirmation():
    assert status.transition("unmatched", "suggested") == "suggested"
    assert status.transition("suggested", "confirmed", human=True) == "confirmed"


def test_unionid_rule_may_confirm_without_a_human():
    assert status.transition("unmatched", "confirmed", rule="L1_UNIONID") == "confirmed"


def test_suggestion_rules_may_not_confirm_without_a_human():
    for rule in ("L2_PHONE", "L3_NAME_CORP", None):
        with pytest.raises(status.IllegalTransition):
            status.transition("suggested", "confirmed", rule=rule)


def test_unmatched_to_confirmed_without_unionid_is_refused():
    with pytest.raises(status.IllegalTransition) as excinfo:
        status.transition("unmatched", "confirmed")
    assert "employee" in str(excinfo.value) or "unionid" in str(excinfo.value)


def test_ignored_to_confirmed_is_refused_even_for_a_human():
    with pytest.raises(status.IllegalTransition):
        status.transition("ignored", "confirmed", human=True)


def test_confirmed_downgrades_on_crm_deletion():
    assert status.transition("confirmed", "unmatched") == "unmatched"


def test_conflict_requires_a_human_to_confirm():
    with pytest.raises(status.IllegalTransition):
        status.transition("conflict", "confirmed")
    assert status.transition("conflict", "confirmed", human=True) == "confirmed"


def test_ignored_stays_ignored_when_the_rule_hits_again():
    assert status.can_transition("ignored", "ignored") is True
    assert status.can_transition("ignored", "suggested") is True
    assert status.can_transition("ignored", "confirmed") is False


def test_unknown_statuses_raise():
    with pytest.raises(ValueError):
        status.transition("merged", "confirmed")
    with pytest.raises(ValueError):
        status.can_transition("unmatched", "linked")


def test_full_transition_matrix_only_allows_confirmed_with_a_reason():
    allowed = []
    blocked = []
    for current in ALL:
        for target in ALL:
            if status.can_transition(current, target):
                allowed.append((current, target))
                assert target != "confirmed", (
                    "a bare matrix lookup must never reach confirmed: %s -> %s"
                    % (current, target)
                )
            else:
                blocked.append((current, target))
    assert len(allowed) + len(blocked) == len(ALL) ** 2
    assert (("unmatched", "confirmed")) in blocked
    assert (("ignored", "confirmed")) in blocked


def test_audit_entry_records_actor_and_rule():
    entry = status.audit_entry("suggested", "confirmed", actor="employee", note="确认")
    assert entry == {
        "from_status": "suggested",
        "to_status": "confirmed",
        "actor": "employee",
        "rule": None,
        "note": "确认",
    }


def test_audit_entry_refuses_an_unearned_confirmation():
    with pytest.raises(status.IllegalTransition):
        status.audit_entry("suggested", "confirmed", actor="backfill")


def test_orphan_policy_keeps_the_status_and_never_reassigns():
    result = status.orphan_policy([], "confirmed")
    assert result["status"] == "confirmed"
    assert result["orphaned"] is True
    assert result["auto_reassign"] is False
    assert status.orphan_policy(["lisi"], "confirmed")["orphaned"] is False
