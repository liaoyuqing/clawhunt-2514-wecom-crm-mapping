"""Acceptance criterion 2: twenty fabricated cases, five statuses, one action each."""

from __future__ import annotations

import json

import pytest

from mapping import cases as cases_mod

five = {"unmatched", "suggested", "confirmed", "conflict", "ignored"}


@pytest.fixture(scope="module")
def loaded():
    return cases_mod.load_cases()


@pytest.fixture(scope="module")
def executed(loaded):
    return cases_mod.run_all()


def test_exactly_twenty_cases(loaded):
    assert len(loaded) == 20


def test_case_ids_are_unique(loaded):
    ids = [case["case_id"] for case in loaded]
    assert len(set(ids)) == len(ids)


def test_all_five_statuses_are_covered(loaded):
    covered = {case["expected_status"] for case in loaded}
    assert covered == five
    for status in five:
        matching = [case for case in loaded if case["expected_status"] == status]
        assert matching, "no case covers " + status


def test_every_case_declares_a_known_action(loaded):
    for case in loaded:
        assert case["expected_action"], case["case_id"] + " has no expected_action"
        assert case["expected_action"] in cases_mod.ACTIONS, case["case_id"]


def test_every_case_carries_an_input_and_a_rationale(loaded):
    for case in loaded:
        assert case["input"]["ext_contact"]["external_userid"], case["case_id"]
        assert case["rationale"].strip(), case["case_id"]


def test_every_case_really_executes_to_its_expectation(executed):
    failures = [row for row in executed if not row["ok"]]
    assert failures == []
    assert len(executed) == 20


def test_summary_counts(executed):
    summary = cases_mod.summarise(executed)
    assert summary["total"] == 20
    assert summary["statuses_covered"] == 5
    assert summary["all_have_action"] is True
    assert summary["all_actions_known"] is True
    assert summary["passed"] == 20


def test_json_is_valid_and_versioned():
    payload = json.loads(cases_mod.CASES_PATH.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "1.0"
    assert len(payload["cases"]) == 20


def test_confirmed_cases_never_rely_on_the_similarity_rules_alone(loaded):
    for case in loaded:
        if case["expected_status"] != "confirmed":
            continue
        if case.get("expected_rule") == "L1_UNIONID":
            continue
        # Any confirmed case that came from L2/L3 has to declare the employee
        # decision, otherwise it would be an automatic merge in disguise.
        payload = case["input"]
        decided = payload.get("employee_confirmed_as") or payload["ext_contact"].get(
            "employee_confirmed_as"
        )
        assert decided, case["case_id"] + " confirms without a unionid or a human"
