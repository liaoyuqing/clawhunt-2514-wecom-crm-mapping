"""Acceptance criterion 1: the four required parts are present and substantial."""

from __future__ import annotations

import pytest

from mapping import doccheck

PARTS = ["table_structure", "matching_rules", "callbacks", "minimisation"]


@pytest.mark.parametrize("part", PARTS)
def test_required_part_present_and_substantial(part):
    result = doccheck.check_part(part)
    assert result["ok"], result
    assert result["chars"] >= result["min_chars"]
    assert result["missing_anchors"] == []


def test_design_document_links_the_ddl_and_the_case_set():
    text = doccheck.read(doccheck.MAIN)
    assert "docs/ddl/wecom_external_contact.sql" in text or "ddl/wecom_external_contact.sql" in text
    assert "mapping_cases.json" in text


def test_four_callback_sections_and_four_sequence_diagrams():
    result = doccheck.check_callback_sequence_diagrams()
    assert result["ok"], result
    assert result["diagrams"] >= 4
    assert len(result["callbacks_present"]) == 4


def test_ddl_draft_files_exist_with_the_two_key_constraints():
    result = doccheck.check_ddl_files()
    assert result["ddl_exists"] and result["schema_exists"]
    assert result["creates_table"]
    assert result["has_confirmed_check"]
    assert result["has_partial_unique"]


def test_whole_report_passes():
    assert doccheck.report()["ok"] is True
