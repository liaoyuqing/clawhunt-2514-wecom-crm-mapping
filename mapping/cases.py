"""Executor for the 20 fabricated mapping cases.

The case set lives in cases/mapping_cases.json so that it is machine
readable: the acceptance criterion for this work order asks for twenty cases
that cover all five match_status values and that each carry an expected
action. Keeping them as data only would leave them dead text, so this module
replays every case through rules.match plus the status state machine and
returns the status and disposition the design actually produces.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import rules
from . import status as status_mod

REPO_ROOT = Path(__file__).resolve().parents[1]
CASES_PATH = REPO_ROOT / "cases" / "mapping_cases.json"

ACTIONS = ("create_suggestion", "auto_confirm", "mark_conflict", "keep_ignored", "noop")


def load_cases(path=None):
    """Read the case set; returns a list of dicts, order preserved."""
    target = Path(path) if path else CASES_PATH
    data = json.loads(target.read_text(encoding="utf-8"))
    return data["cases"]


def resolve(case):
    """Replay one case and return what the design produces.

    Result keys: status, action, rule, candidates, crm_contact_id, transitions.
    Every returned status is the outcome of a legal transition, so a case
    cannot claim a state the state machine would have refused.
    """
    payload = case["input"]
    ext = rules.ExtContact.from_dict(payload["ext_contact"])
    crm = [rules.CrmContact.from_dict(item) for item in payload.get("crm_contacts", [])]
    current = payload.get("current_status") or ext.match_status
    linked_deleted = bool(payload.get("linked_contact_deleted", False))

    result = rules.match(ext, crm)
    transitions = []
    crm_contact_id = ext.crm_contact_id

    def out(status, action, rule, candidates, transitions, **extra):
        row = {
            "status": status,
            "action": action,
            "rule": rule,
            "candidates": candidates,
            "crm_contact_id": crm_contact_id,
            "transitions": transitions,
        }
        row.update(extra)
        return row

    if linked_deleted and current == "confirmed":
        target = status_mod.transition("confirmed", "unmatched")
        transitions.append(("confirmed", target, "the CRM contact was deleted"))
        crm_contact_id = None
        return out(target, "noop", None, (), transitions)

    if current == "ignored":
        return out("ignored", "keep_ignored", result.rule, result.candidates, transitions,
                   suppressed=result.status)

    confirmed_as = payload.get("employee_confirmed_as") or payload["ext_contact"].get("employee_confirmed_as")
    if confirmed_as and current in ("suggested", "conflict"):
        target = status_mod.transition(current, "confirmed", human=True)
        transitions.append((current, target, "employee confirmed the suggestion"))
        crm_contact_id = confirmed_as
        return out(target, "auto_confirm", result.rule, result.candidates, transitions)

    if current == "confirmed":
        if result.status == "conflict":
            target = status_mod.transition("confirmed", "conflict")
            transitions.append(("confirmed", target, "a second candidate appeared"))
            return out(target, "mark_conflict", result.rule, result.candidates, transitions)
        if result.status == "confirmed":
            transitions.append(("confirmed", "confirmed", "idempotent replay"))
        return out("confirmed", "auto_confirm" if result.status == "confirmed" else "noop",
                   result.rule, result.candidates, transitions)

    target = result.status
    if target == "confirmed":
        status_mod.transition(current, "confirmed", rule=result.rule)
        crm_contact_id = result.candidates[0]
    else:
        status_mod.transition(current, target, rule=result.rule)
    transitions.append((current, target, result.reason))
    return out(target, rules.action_for(target), result.rule, result.candidates, transitions)


def run_all(path=None):
    """Replay every case; returns one row per case with expected vs actual."""
    rows = []
    for case in load_cases(path):
        actual = resolve(case)
        expected_crc = case.get("expected_crm_contact_id", "unset")
        # A suggestion does not write crm_contact_id (the column stays NULL until
        # an employee confirms), so the expectation is checked against the first
        # candidate instead: the case still has to name the same contact.
        actual_crc = actual["crm_contact_id"] or (
            actual["candidates"][0] if actual["candidates"] else None
        )
        row = {
            "case_id": case["case_id"],
            "expected_status": case["expected_status"],
            "actual_status": actual["status"],
            "expected_action": case["expected_action"],
            "actual_action": actual["action"],
            "expected_rule": case.get("expected_rule"),
            "actual_rule": actual["rule"],
            "expected_crm_contact_id": expected_crc,
            "actual_crm_contact_id": actual_crc,
            "expected_status_seen": actual["status"],
        }
        row["ok"] = (
            row["expected_status"] == row["actual_status"]
            and row["expected_action"] == row["actual_action"]
            and row["expected_rule"] in (None, row["actual_rule"])
            and (expected_crc == "unset" or expected_crc == row["actual_crm_contact_id"])
        )
        rows.append(row)
    return rows


def summarise(rows):
    """Counts quoted by the AC2 evidence log."""
    covered = sorted({row["actual_status"] for row in rows})
    return {
        "total": len(rows),
        "statuses_covered": len(covered),
        "statuses": covered,
        "all_have_action": all(bool(row["expected_action"]) for row in rows),
        "all_actions_known": all(row["expected_action"] in ACTIONS for row in rows),
        "executed": len(rows),
        "passed": sum(1 for row in rows if row["ok"]),
    }