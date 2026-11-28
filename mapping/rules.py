"""Three-level matching rules for WeCom external contact -> CRM contact.

Pure functions, no I/O, no clock. The single most important invariant of this
module: ONLY the unionid rule may return confirmed. The phone rule and the
name-similarity rule can return suggested or conflict and nothing else, so no
code path in this package is able to merge a CRM contact without a human
decision. The same invariant is re-enforced in the database by a CHECK
constraint (see docs/ddl/wecom_external_contact.sql).

Priority is strict L1 -> L2 -> L3. The first level that produces a hit returns
immediately; lower levels are not evaluated, so a weaker rule can never
override a stronger one and no similarity work is wasted.
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable

L1_UNIONID = "L1_UNIONID"
L2_PHONE = "L2_PHONE"
L3_NAME_CORP = "L3_NAME_CORP"

NAME_WEIGHT = 0.60
CORP_WEIGHT = 0.40
NAME_SIMILARITY_THRESHOLD = 0.72
NAME_SIMILARITY_FLOOR = 0.60

CORP_MARKERS = (
    "公司", "集团", "科技", "实业", "控股", "工作室", "中心", "协会", "商会", "研究院",
    "事务所", "商行", "商贸", "连锁", "酒店", "物业", "文化", "传媒", "供应链",
    "制造", "咨询", "设计", "科贸", "网络",
)
CORP_SUFFIXES = ("股份有限公司", "有限责任公司", "有限公司", "分公司", "公司")
SEPARATOR_CHARS = " \t\r\n-—_|/\\、,，;；:：()（）[]【】·"


@dataclass(frozen=True)
class ExtContact:
    """One row of wecom_external_contact as seen by the rule engine."""

    external_userid: str
    unionid: str | None = None
    corp_name: str | None = None
    remark: str | None = None
    follow_userids: tuple[str, ...] = ()
    tag_ids: tuple[int, ...] = ()
    first_add_time: str | None = None
    crm_contact_id: str | None = None
    match_status: str = "unmatched"
    last_synced_at: str | None = None

    @classmethod
    def from_dict(cls, data: dict) -> "ExtContact":
        return cls(
            external_userid=data["external_userid"],
            unionid=data.get("unionid"),
            corp_name=data.get("corp_name"),
            remark=data.get("remark"),
            follow_userids=tuple(data.get("follow_userids") or ()),
            tag_ids=tuple(data.get("tag_ids") or ()),
            first_add_time=data.get("first_add_time"),
            crm_contact_id=data.get("crm_contact_id"),
            match_status=data.get("current_status") or data.get("match_status") or "unmatched",
            last_synced_at=data.get("last_synced_at"),
        )


@dataclass(frozen=True)
class CrmContact:
    """Minimal S2-CRM contact stand-in (mock object, not the real table)."""

    contact_id: str
    name: str
    phone: str | None = None
    unionid: str | None = None
    corp_name: str | None = None
    deleted: bool = False

    @classmethod
    def from_dict(cls, data: dict) -> "CrmContact":
        return cls(
            contact_id=data["contact_id"],
            name=data["name"],
            phone=data.get("phone"),
            unionid=data.get("unionid"),
            corp_name=data.get("corp_name"),
            deleted=bool(data.get("deleted", False)),
        )


@dataclass(frozen=True)
class MatchResult:
    """Outcome of one rule evaluation."""

    status: str
    rule: str | None
    candidates: tuple[str, ...] = ()
    confidence: float = 0.0
    reason: str = ""

    def __post_init__(self) -> None:
        if self.status == "confirmed" and self.rule != L1_UNIONID:
            raise ValueError(
                "auto-merge invariant violated: confirmed may only come from "
                "L1_UNIONID, got rule=" + repr(self.rule)
            )


def normalise(text: str | None) -> str:
    """Lower-case and drop the whitespace / punctuation used inside names."""
    if not text:
        return ""
    out = []
    for ch in text:
        if ch in SEPARATOR_CHARS or ch == "\u3000":
            continue
        out.append(ch.lower())
    return "".join(out)


def strip_corp_suffix(name: str | None) -> str:
    """Drop the legal-form suffix so a shared 有限公司 cannot inflate a score."""
    text = normalise(name)
    for suffix in CORP_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            return text[: -len(suffix)]
    return text


def similarity(left: str | None, right: str | None) -> float:
    """SequenceMatcher ratio over normalised strings, 0.0 if either is empty."""
    a, b = normalise(left), normalise(right)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def digit_runs(text: str | None) -> list[str]:
    """Every maximal run of ASCII digits, in order."""
    if not text:
        return []
    runs: list[str] = []
    current: list[str] = []
    for ch in text:
        if ch.isdigit():
            current.append(ch)
        elif current:
            runs.append("".join(current))
            current = []
    if current:
        runs.append("".join(current))
    return runs


PHONE_JOINERS = "-\u2010\u2011\u2012\u2013\u2014\uff0d .()\uff08\uff09"


def extract_phone(text: str | None) -> str | None:
    """Return the first mainland mobile number embedded in free text.

    A run qualifies when it is exactly 11 digits and starts with 1 then 3-9.
    Employees copy numbers out of chat threads, so the usual separators inside
    a single number (spaces, hyphens, parentheses) are dropped first; commas
    and slashes are kept, because there they separate two different numbers.
    The scan is written out by hand so the module carries no compiled pattern
    and a lookalike number glued to a longer digit run cannot be truncated
    into a false hit.
    """
    if not text:
        return None
    joined = "".join(ch for ch in text if ch not in PHONE_JOINERS)
    for run in digit_runs(joined):
        if len(run) == 11 and run[0] == "1" and run[1] in "3456789":
            return run
    return None


def split_tokens(remark: str | None) -> list[str]:
    """Split a free-text employee remark on the punctuation employees use."""
    if not remark:
        return []
    tokens: list[str] = []
    current: list[str] = []
    for ch in remark:
        if ch in SEPARATOR_CHARS:
            if current:
                tokens.append("".join(current))
                current = []
            continue
        current.append(ch)
    if current:
        tokens.append("".join(current))
    return [t for t in tokens if t and not t.isdigit()]


def is_cjk(text: str) -> bool:
    return bool(text) and all("\u4e00" <= ch <= "\u9fff" for ch in text)


def split_remark(remark: str | None) -> tuple[str | None, str | None, str | None]:
    """Parse a remark into (phone, corp_hint, name_hint).

    Employees write remarks like 沈亦舟 云启科技 13800000001 or
    138-0000-0001 沈亦舟. The phone is lifted out first, then the remaining
    tokens are classified: the first token carrying a corporate marker becomes
    the corporate hint, the first 2-4 character pure-CJK token becomes the
    personal-name hint.
    """
    phone = extract_phone(remark)
    corp_hint: str | None = None
    name_hint: str | None = None
    for token in split_tokens(remark):
        if corp_hint is None and len(token) >= 4 and any(m in token for m in CORP_MARKERS):
            corp_hint = token
            continue
        if name_hint is None and 2 <= len(token) <= 4 and is_cjk(token):
            name_hint = token
    return (phone, corp_hint, name_hint)


def name_corp_score(ext_corp: str | None, name_hint: str | None, crm: CrmContact) -> float:
    """Combined 0..1 similarity between a remark/name pair and one CRM contact.

    When either side lacks a company name the score degrades to the personal
    name similarity alone (weights renormalised): a missing company must never
    manufacture confidence.
    """
    name_score = similarity(name_hint, crm.name)
    ext_corp_n = strip_corp_suffix(ext_corp)
    crm_corp_n = strip_corp_suffix(crm.corp_name)
    if not ext_corp_n or not crm_corp_n:
        return round(name_score, 4)
    return round(NAME_WEIGHT * name_score + CORP_WEIGHT * similarity(ext_corp_n, crm_corp_n), 4)


def match(ext: ExtContact, crm_contacts: Iterable[CrmContact]) -> MatchResult:
    """Apply L1 -> L2 -> L3 and return the first hit.

    L1 unionid exact hit on exactly one live CRM contact returns confirmed,
    the only automatic merge path the specification allows; more than one
    returns conflict. L2 phone parsed out of the employee remark returns
    suggested or conflict. L3 combined name + corp-name similarity at or above
    the threshold returns suggested or conflict. Nothing hit returns unmatched.
    """
    live = [c for c in crm_contacts if not c.deleted]

    if ext.unionid:
        hits = [c for c in live if c.unionid and c.unionid == ext.unionid]
        if len(hits) == 1:
            return MatchResult(
                status="confirmed",
                rule=L1_UNIONID,
                candidates=(hits[0].contact_id,),
                confidence=1.0,
                reason="unionid exact match with a mini-programme bound CRM contact",
            )
        if len(hits) > 1:
            return MatchResult(
                status="conflict",
                rule=L1_UNIONID,
                candidates=tuple(sorted(c.contact_id for c in hits)),
                confidence=1.0,
                reason="unionid matches more than one CRM contact, a human must pick one",
            )

    phone, corp_hint, name_hint = split_remark(ext.remark)

    if phone:
        hits = [c for c in live if c.phone and digit_runs(c.phone) and "".join(digit_runs(c.phone)) == phone]
        if len(hits) == 1:
            return MatchResult(
                status="suggested",
                rule=L2_PHONE,
                candidates=(hits[0].contact_id,),
                confidence=0.95,
                reason="phone in the employee remark equals a CRM contact phone",
            )
        if len(hits) > 1:
            return MatchResult(
                status="conflict",
                rule=L2_PHONE,
                candidates=tuple(sorted(c.contact_id for c in hits)),
                confidence=0.95,
                reason="phone matches more than one CRM contact, a human must pick one",
            )

    if name_hint:
        ext_corp = ext.corp_name or corp_hint
        scored: list[tuple[float, str]] = []
        for contact in live:
            score = name_corp_score(ext_corp, name_hint, contact)
            personal = similarity(name_hint, contact.name)
            if score >= NAME_SIMILARITY_THRESHOLD and personal >= NAME_SIMILARITY_FLOOR:
                scored.append((score, contact.contact_id))
        if len(scored) == 1:
            score, contact_id = scored[0]
            return MatchResult(
                status="suggested",
                rule=L3_NAME_CORP,
                candidates=(contact_id,),
                confidence=round(score, 4),
                reason="combined name+corp similarity at or above the threshold",
            )
        if len(scored) > 1:
            scored.sort()
            return MatchResult(
                status="conflict",
                rule=L3_NAME_CORP,
                candidates=tuple(sorted(cid for _, cid in scored)),
                confidence=round(scored[-1][0], 4),
                reason="several CRM contacts pass the similarity threshold",
            )

    return MatchResult(status="unmatched", rule=None, reason="no rule produced a hit")


def action_for(status: str) -> str:
    """Map a resulting match_status onto the callback disposition."""
    return {
        "confirmed": "auto_confirm",
        "suggested": "create_suggestion",
        "conflict": "mark_conflict",
        "ignored": "keep_ignored",
        "unmatched": "noop",
    }[status]