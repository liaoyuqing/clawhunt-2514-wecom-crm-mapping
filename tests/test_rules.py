"""Three-level matching rules: priority, short-circuit and the auto-merge ban."""

from __future__ import annotations

import pytest

from mapping import rules
from mapping.rules import CrmContact, ExtContact


def crm(contact_id, name, phone=None, unionid=None, corp=None, deleted=False):
    return CrmContact(contact_id=contact_id, name=name, phone=phone,
                      unionid=unionid, corp_name=corp, deleted=deleted)


def ext(eid="wm-test", unionid=None, corp=None, remark=None):
    return ExtContact(external_userid=eid, unionid=unionid, corp_name=corp, remark=remark)


LONG_U = "u" * 28


def test_l1_returns_confirmed_for_single_unionid_hit():
    result = rules.match(
        ext(unionid=LONG_U),
        [crm("a", "沈亦舟", unionid=LONG_U), crm("b", "李玮")],
    )
    assert result.status == "confirmed"
    assert result.rule == rules.L1_UNIONID
    assert result.candidates == ("a",)
    assert result.confidence == 1.0


def test_l1_duplicate_unionid_is_conflict():
    result = rules.match(
        ext(unionid=LONG_U),
        [crm("a", "沈亦舟", unionid=LONG_U), crm("b", "沈亦舟", unionid=LONG_U)],
    )
    assert result.status == "conflict"
    assert result.candidates == ("a", "b")


def test_l2_phone_hit_is_suggested_never_confirmed():
    result = rules.match(
        ext(remark="沈亦舟 13800000001"),
        [crm("a", "沈亦舟", phone="13800000001")],
    )
    assert result.status == "suggested"
    assert result.rule == rules.L2_PHONE
    assert result.candidates == ("a",)


def test_l2_beats_l3_and_short_circuits():
    contacts = [crm("a", "沈亦舟", phone="13800000001", corp="云启科技")]
    result = rules.match(
        ext(corp="云启科技有限公司", remark="沈亦舟 云启科技 13800000001"),
        contacts,
    )
    assert result.rule == rules.L2_PHONE


def test_l1_beats_l2_and_l3():
    contacts = [crm("a", "沈亦舟", phone="13800000001", unionid=LONG_U, corp="云启科技")]
    result = rules.match(
        ext(unionid=LONG_U, corp="云启科技有限公司", remark="沈亦舟 13800000001"),
        contacts,
    )
    assert result.rule == rules.L1_UNIONID
    assert result.status == "confirmed"


def test_l3_high_similarity_is_only_suggested():
    result = rules.match(
        ext(corp="云启科技有限公司", remark="沈亦舟 云启科技"),
        [crm("a", "沈亦舟", corp="云启科技有限公司")],
    )
    assert result.status == "suggested"
    assert result.rule == rules.L3_NAME_CORP
    assert result.confidence >= rules.NAME_SIMILARITY_THRESHOLD


def test_l3_below_threshold_is_unmatched():
    result = rules.match(
        ext(corp="青梧供应链", remark="沈亦舟"),
        [crm("a", "秦越", corp="知微设计")],
    )
    assert result.status == "unmatched"
    assert result.rule is None


def test_l3_multiple_candidates_is_conflict():
    result = rules.match(
        ext(corp="衡远实业", remark="苏晚棠"),
        [crm("a", "苏晚棠", corp="衡远实业"), crm("b", "苏晚棠", corp="衡远实业")],
    )
    assert result.status == "conflict"
    assert len(result.candidates) == 2


def test_deleted_crm_contact_is_ignored():
    result = rules.match(
        ext(remark="沈亦舟 13800000001"),
        [crm("a", "沈亦舟", phone="13800000001", deleted=True)],
    )
    assert result.status == "unmatched"


def test_no_signal_at_all_is_unmatched():
    result = rules.match(ext(remark="陌生人"), [crm("a", "沈亦舟")])
    assert result.status == "unmatched"


def test_confirmed_from_non_unionid_rule_is_rejected_by_dataclass():
    with pytest.raises(ValueError):
        rules.MatchResult(status="confirmed", rule=rules.L2_PHONE, candidates=("a",))


def test_action_mapping_covers_all_five_statuses():
    for status in ("unmatched", "suggested", "confirmed", "conflict", "ignored"):
        assert rules.action_for(status) in (
            "create_suggestion", "auto_confirm", "mark_conflict", "keep_ignored", "noop"
        )


@pytest.mark.parametrize("separated", ["138-0000-0009", "138 0000 0009", "13800000009"])
def test_phone_extraction_tolerates_the_formats_employees_use(separated):
    assert rules.extract_phone("沈亦舟 " + separated) == "13800000009"


def test_phone_needs_the_full_eleven_digits():
    assert rules.extract_phone("1380000") is None
    assert rules.extract_phone("138000000091") is None


def test_remark_parsing_yields_phone_corp_and_name():
    phone, corp, name = rules.split_remark("沈亦舟 云启科技 13800000001")
    assert phone == "13800000001"
    assert corp == "云启科技"
    assert name == "沈亦舟"


def test_corp_suffix_is_stripped_before_comparison():
    assert rules.strip_corp_suffix("云启科技有限公司") == rules.strip_corp_suffix("云启科技")
    assert rules.strip_corp_suffix("云启科技") == "云启科技"


def test_missing_corp_degrades_to_name_only_score():
    left = rules.name_corp_score(None, "沈亦舟", crm("a", "沈亦舟", corp="云启科技"))
    right = rules.similarity("沈亦舟", "沈亦舟")
    assert abs(left - right) < 1e-6
