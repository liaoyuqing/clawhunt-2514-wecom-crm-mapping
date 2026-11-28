"""The draft DDL, executed on a real PostgreSQL 16, with its constraints probed.

These four tests are the storage-layer half of acceptance criterion 3. They do
not read the SQL text and assert that a string appears; they apply the DDL to an
empty schema and then try to write the rows the specification forbids.

They skip - loudly, with a reason - when no PostgreSQL server answers, so a
reviewer without a cluster sees "skipped" rather than a false "passed".
"""

from __future__ import annotations

import pytest

from mapping import ddl_verify

needs_pg = pytest.mark.skipif(
    not ddl_verify.available(),
    reason="no PostgreSQL server on " + ddl_verify.dsn() + " (set WC_PG_DSN to run these)",
)


@pytest.fixture(scope="module")
def report():
    return ddl_verify.verify()


@needs_pg
def test_ddl_applies_without_error_on_a_real_server(report):
    assert report["available"] is True
    assert report["ddl_ok"] is True, report.get("ddl_error")
    assert report["statements"] >= 12


@needs_pg
def test_columns_and_indexes_match_the_documented_shape(report):
    assert report["columns_ok"] is True, report["columns"]
    assert report["indexes_ok"] is True, report["indexes"]
    assert len(report["columns"]) == 17


@needs_pg
def test_confirmed_without_a_crm_contact_is_rejected_by_the_database(report):
    checks = {check["check"]: check for check in report["checks"]}
    reject = checks["confirmed without crm_contact_id is rejected"]
    assert reject["ok"] is True
    assert reject["actual_state"] == "23514"
    assert report["confirmed_without_crm"] == 0


@needs_pg
def test_partial_unique_index_allows_readding_after_a_soft_delete(report):
    labels = [check["check"] for check in report["checks"]]
    assert "a second live row for the same external_userid is rejected" in labels
    duplicate = [
        check for check in report["checks"]
        if check["check"] == "a second live row for the same external_userid is rejected"
    ][0]
    assert duplicate["ok"] is True
    assert duplicate["actual_state"] == "23505"
    accepted = [row["row"] for row in report["accepted"]]
    assert "re-add after soft delete" in accepted


@needs_pg
def test_every_documented_constraint_actually_fires(report):
    assert report["checks"]
    failed = [check for check in report["checks"] if not check["ok"]]
    assert failed == []
    assert report["passed"] is True


@needs_pg
def test_enum_and_unionid_guards_are_enforced(report):
    states = {check["check"]: check["actual_state"] for check in report["checks"]}
    assert states["match_status outside the five allowed values is rejected"] == "23514"
    assert states["unionid whose length is not 28 is rejected"] == "23514"
    assert states["crm_contact_id pointing at no CRM row is rejected"] == "23503"


@needs_pg
def test_report_renders_the_lines_quoted_in_the_evidence_log(report):
    text = ddl_verify.render(report)
    assert "columns_ok=True count=17" in text
    assert "confirmed_without_crm=0" in text
    assert text.strip().endswith("result=PASS")
