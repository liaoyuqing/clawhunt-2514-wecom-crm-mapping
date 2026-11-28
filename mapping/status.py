"""match_status state machine for wecom_external_contact.

The state machine is the second half of the never-merge-automatically
guarantee. rules.py refuses to emit confirmed from any rule other than the
unionid rule; this module refuses to *store* confirmed unless the caller says
either that the unionid rule produced it or that an employee clicked confirm.

Three transitions are dead by construction and covered by tests:
  unmatched -> confirmed   without a unionid hit it would skip the decision
  ignored   -> confirmed   would revive a row the employee already dismissed
  any       -> confirmed   when the caller names neither a human nor L1
"""

from __future__ import annotations

STATUSES = ("unmatched", "suggested", "confirmed", "conflict", "ignored")

L1_UNIONID = "L1_UNIONID"

ALLOWED = frozenset(
    [
        ("unmatched", "unmatched"),
        ("unmatched", "suggested"),
        ("unmatched", "conflict"),
        ("suggested", "suggested"),
        ("suggested", "confirmed"),
        ("suggested", "conflict"),
        ("suggested", "ignored"),
        ("suggested", "unmatched"),
        ("confirmed", "confirmed"),
        ("confirmed", "conflict"),
        ("confirmed", "ignored"),
        ("confirmed", "unmatched"),
        ("conflict", "conflict"),
        ("conflict", "confirmed"),
        ("conflict", "ignored"),
        ("conflict", "unmatched"),
        ("ignored", "ignored"),
        ("ignored", "suggested"),
    ]
)

FORBIDDEN = {
    ("unmatched", "confirmed"): "skips the employee confirmation step",
    ("ignored", "confirmed"): "revives a suggestion the employee already dismissed",
}

AUTO_MERGE_EXCEPTION = frozenset([("unmatched", "confirmed")])


class IllegalTransition(ValueError):
    """Raised when a caller tries a transition the state machine forbids."""


def _check(current, target):
    if current not in STATUSES:
        raise ValueError("unknown current status: " + repr(current))
    if target not in STATUSES:
        raise ValueError("unknown target status: " + repr(target))


def _allowed(current, target, human, rule):
    _check(current, target)
    if (current, target) in FORBIDDEN:
        return rule == L1_UNIONID and (current, target) in AUTO_MERGE_EXCEPTION
    if (current, target) not in ALLOWED:
        return False
    if target == "confirmed" and not (human or rule == L1_UNIONID):
        return False
    return True


def can_transition(current, target, human=False, rule=None):
    """True when current -> target is allowed for this caller.

    human marks an explicit employee decision, rule names the matching rule
    that produced the proposal. Reaching confirmed requires one of the two, so
    the phone and similarity rules can never land in confirmed on their own.
    """
    return _allowed(current, target, human, rule)


def transition(current, target, human=False, rule=None):
    """Apply a transition or raise IllegalTransition; returns the target."""
    _check(current, target)
    if not _allowed(current, target, human, rule):
        if (current, target) in FORBIDDEN:
            raise IllegalTransition(
                "forbidden transition " + current + " -> " + target + ": " + FORBIDDEN[(current, target)]
            )
        if (current, target) not in ALLOWED:
            raise IllegalTransition(
                "transition " + current + " -> " + target + " is not in ALLOWED"
            )
        raise IllegalTransition(
            "confirmed requires an employee decision or the unionid rule; "
            "human=" + repr(human) + " rule=" + repr(rule)
        )
    return target


def audit_entry(current, target, actor, rule=None, note=""):
    """The audit-log row this module hands over for one applied transition."""
    transition(current, target, human=(actor == "employee"), rule=rule)
    return {
        "from_status": current,
        "to_status": target,
        "actor": actor,
        "rule": rule,
        "note": note,
    }


def orphan_policy(follow_userids_after, current_status):
    """Employee-departure handling for one row.

    When the last follower leaves, the row keeps its match_status (a confirmed
    mapping stays confirmed and the CRM contact is untouched) and is flagged as
    orphaned for the takeover queue. It is never reassigned automatically.
    """
    return {
        "status": current_status,
        "orphaned": len(tuple(follow_userids_after)) == 0,
        "auto_reassign": False,
    }