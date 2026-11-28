"""Acceptance criterion 3: no automatic merge on any path, doc, code or storage."""

from __future__ import annotations

import pytest

from mapping import doccheck, rules, status
from mapping.rules import CrmContact, ExtContact


def test_document_states_the_rule_in_these_words():
    result = doccheck.check_no_auto_merge_statement()
    assert result["has_statement"] is True
    assert result["missing_anchors"] == []
    assert result["ok"] is True


def test_the_document_also_states_it_in_the_summary_section():
    text = doccheck.read(doccheck.MAIN)
    head = text.split("## 1 ")[0]
    assert "绝不自动合并" in head
    assert "unionid" in head


SIMILAR_ONLY = [
    ("沈亦舟", "沈亦舟", "云启科技", "云启科技有限公司"),
    ("沈亦舟", "沈亦舟", None, "云启科技"),
    ("李玮", "李玮", "海临文化", "海临文化传播有限公司"),
    ("苏晚棠", "苏晚棠", "衡远实业集团", "衡远实业"),
    ("周予安", "周予安", "云启科技", "云启科技"),
    ("顾清和", "顾清和", "行知咨询", "行知咨询管理"),
    ("沈亦洲", "沈亦舟", "云启科技", "云启科技"),
    ("李伟", "李玮", "青梧供应链", "青梧供应链"),
    ("秦越", "秦越", "知微设计", "知微设计"),
    ("梁书禾", "梁书禾", "衡远实业", "衡远实业"),
]


@pytest.mark.parametrize("remark_name,crm_name,ext_corp,crm_corp", SIMILAR_ONLY)
def test_similarity_and_phone_rules_never_confirm(remark_name, crm_name, ext_corp, crm_corp):
    contacts = [
        CrmContact(contact_id="c1", name=crm_name, corp_name=crm_corp),
        CrmContact(contact_id="c2", name="其他联系人", corp_name="另一个企业"),
    ]
    ext = ExtContact(
        external_userid="wm-" + remark_name,
        corp_name=ext_corp,
        remark=remark_name + " 13700000000",
    )
    result = rules.match(ext, contacts)
    assert result.status in ("suggested", "conflict", "unmatched"), result
    assert result.status != "confirmed"


def test_unionid_is_the_only_rule_that_can_confirm():
    long_unionid = "u" * 28
    ext = ExtContact(external_userid="wm-x", unionid=long_unionid)
    result = rules.match(ext, [CrmContact(contact_id="c1", name="沈亦舟", unionid=long_unionid)])
    assert result.status == "confirmed"
    assert result.rule == rules.L1_UNIONID


def test_state_machine_refuses_every_unearned_confirmation():
    for current in status.STATUSES:
        if current == "unmatched":
            assert status.can_transition(current, "confirmed", rule="L1_UNIONID") is True
            assert status.can_transition(current, "confirmed", rule="L2_PHONE") is False
        else:
            assert status.can_transition(current, "confirmed") is False, current


def test_no_module_assigns_confirmed_outside_the_two_guarded_paths():
    """A source-level check: nothing but the L1 branch may say confirmed."""
    import pathlib

    package = pathlib.Path(rules.__file__).parent
    offenders = []
    for path in sorted(package.glob("*.py")):
        if path.name in ("rules.py", "status.py", "cases.py", "doccheck.py", "ddl_verify.py"):
            continue
        text = path.read_text(encoding="utf-8")
        if '"confirmed"' in text:
            offenders.append(path.name)
    assert offenders == []
